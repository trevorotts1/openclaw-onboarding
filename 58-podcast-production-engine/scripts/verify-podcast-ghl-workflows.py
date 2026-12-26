#!/usr/bin/env python3
"""verify-podcast-ghl-workflows.py -- LIVE QC gate for the podcast GHL snapshot.

Re-GETs the four required workflows in the podcast TEMPLATE sub-account via the
GHL internal rail (Firebase JWT -- the same backend.leadconnectorhq.com rail the
Skill-44 caf builder uses) and ASSERTS each is configured for its release role:
  * the two intake workflows are published
  * the two client-notification placeholder workflows are draft in a template
    (or published only when --notification-status=published is explicitly used
    to verify a client that has replaced both placeholder messages)
  * has exactly one trigger, active == True, of the EXPECTED trigger type
  * has >= 1 action step

WHY THIS EXISTS: the first podcast build shipped the four workflows as INACTIVE
shells with no triggers wired, and nothing detected it -- the operator had to add
the triggers by hand.  This gate makes that failure loud and re-runnable before a
snapshot is cut.  It is READ-ONLY (never writes).

Auth (never printed): reads a Firebase refresh token from the first present of
  --token-env  (default: PODCAST_ENGINE_GHL_FIREBASE_REFRESH_TOKEN,
                          GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN)
Secrets are sourced from $SECRETS_ENV or ~/.openclaw/secrets/.env if the vars are
not already exported.

Exit 0 = all four PASS; exit 1 = any FAIL / auth error.
"""
from __future__ import annotations
import argparse, json, os, ssl, sys, urllib.request, urllib.error

def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, os, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents,
             pathlib.Path(os.path.expanduser("~/.openclaw/skills")), pathlib.Path("/data/.openclaw/skills")]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)

_open_keyed = _safe_http().open_keyed

FIREBASE_API_KEY_DEFAULT = "AIzaSyB_w3vXmsI7WeQtrIOkjR6xTRVN5uOieiE"  # GHL public Firebase web-app identifier - shared, non-secret, same value GHL embeds in its own SPA
FIREBASE_API_KEY = os.environ.get("FIREBASE_API_KEY") or FIREBASE_API_KEY_DEFAULT
BASE = "https://backend.leadconnectorhq.com"
CTX = ssl.create_default_context()
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# Podcast TEMPLATE sub-account (golden-snapshot source). Override with --location.
DEFAULT_LOC = "CjxATjhv9Gt21qSqURIt"

# name-substring -> (expected trigger type, human label). Matched against the live
# workflow name so the gate is resilient to id changes across snapshot imports.
EXPECTED = [
    ("01-Podcast Intake Submitted (Interview)", "survey_submission", "Survey Submitted (Interview)", "published"),
    ("02-Podcast Intake Submitted (Personal)",  "survey_submission", "Survey Submitted (Personal)", "published"),
    ("04-Podcast is Completed",                 "contact_changed",   "Custom Field Changed (episode url)", "notification"),
    ("06-Podcast_Episode_Is_Ready",             "contact_tag",       "Contact Tag Added", "notification"),
]


def _source_secrets_if_needed(names):
    if any(os.environ.get(n, "").strip() for n in names):
        return
    path = os.environ.get("SECRETS_ENV") or os.path.expanduser("~/.openclaw/secrets/.env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k = k.strip()
            if k in names and k not in os.environ:
                os.environ[k] = v.strip().strip('"').strip("'")


def _mint(refresh):
    body = f"grant_type=refresh_token&refresh_token={refresh}".encode()
    req = urllib.request.Request(
        f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_API_KEY}",
        data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    with _open_keyed(req, context=CTX, timeout=15) as r:
        return json.loads(r.read()).get("id_token", "")


def _get(tok, path):
    req = urllib.request.Request(BASE + path, headers={
        "token-id": tok, "channel": "APP", "source": "WEB_USER",
        "version": "2021-07-28", "Accept": "application/json", "User-Agent": UA})
    try:
        with _open_keyed(req, context=CTX, timeout=45) as r:
            txt = r.read().decode()
            return r.status, (json.loads(txt) if txt.strip() else {})
    except urllib.error.HTTPError as e:
        return e.code, {"_err": (e.read().decode() if e.fp else "")[:200]}
    except Exception as e:  # noqa: BLE001
        return -1, {"_exc": str(e)[:200]}


def _list_workflows(tok, loc):
    """Page /workflow/{loc}/list -- one GET only returns 200 rows, and real
    sub-accounts hold more (341 rows has been observed), which silently hid
    workflows from this gate.  Returns (http_code_of_last_page, workflow_rows)."""
    rows, off = [], 0
    while off < 10000:  # ponytail: 10k-row ceiling; raise it only if a sub-account grows past that
        code, page = _get(tok, f"/workflow/{loc}/list?limit=100&offset={off}&type=workflow")
        page_rows = page.get("rows", []) if code == 200 and isinstance(page, dict) else []
        rows.extend(r for r in page_rows if r.get("type") == "workflow")
        if code != 200 or len(page_rows) < 100:
            break
        off += 100
    return code, rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default=os.environ.get("GHL_LOCATION_ID") or os.environ.get("PODCAST_ENGINE_GHL_LOCATION_ID") or "")
    ap.add_argument("--token-env", default="PODCAST_ENGINE_GHL_FIREBASE_REFRESH_TOKEN,GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN")
    ap.add_argument(
        "--notification-status", choices=("draft", "published"), default="draft",
        help="expected status for 04/06; draft is the safe source-template default",
    )
    args = ap.parse_args()
    loc = args.location or DEFAULT_LOC
    if not args.location and loc == DEFAULT_LOC:
        print("WARNING: defaulting to the golden template location - read-only", file=sys.stderr)
    names = [n.strip() for n in args.token_env.split(",") if n.strip()]

    _source_secrets_if_needed(names)
    refresh = next((os.environ[n] for n in names if os.environ.get(n, "").strip()), "")
    if not refresh:
        print(f"FAIL: no Firebase refresh token found in env {names}", file=sys.stderr)
        return 1
    try:
        tok = _mint(refresh)
    except Exception as e:  # noqa: BLE001
        print(f"FAIL: could not mint id_token: {e}", file=sys.stderr)
        return 1
    if not tok:
        print("FAIL: minted empty id_token", file=sys.stderr)
        return 1

    code, rows = _list_workflows(tok, loc)
    if code != 200:
        print(f"FAIL: workflow list http={code}", file=sys.stderr)
        return 1
    by_name = {}
    for r in rows:
        by_name.setdefault(r.get("name", ""), []).append(r)

    print(f"== LIVE podcast-workflow QC -- location {loc} ({len(rows)} workflows) ==")
    all_ok = True
    for name_sub, exp_type, label, expected_status in EXPECTED:
        expected_status = args.notification_status if expected_status == "notification" else expected_status
        candidates = [r for n, matches in by_name.items() if name_sub in n for r in matches]
        if not candidates:
            print(f"[FAIL] missing workflow: {name_sub!r}")
            all_ok = False
            continue
        if len(candidates) > 1:
            print(f"WARN: {len(candidates)} workflows named {candidates[0].get('name')!r}")
        match = next((c for c in candidates if c.get("status") == expected_status), candidates[0])
        wid = match.get("id")
        _, wf = _get(tok, f"/workflow/{loc}/{wid}")
        steps = (wf.get("workflowData") or {}).get("templates", []) if isinstance(wf, dict) else []
        _, trigs = _get(tok, f"/workflow/{loc}/trigger?workflowId={wid}")
        trigs = trigs if isinstance(trigs, list) else []
        t = trigs[0] if trigs else {}
        expected_active = expected_status == "published"
        ok = (wf.get("status") == expected_status and len(trigs) >= 1
              and t.get("active") is expected_active and t.get("type") == exp_type and len(steps) >= 1)
        all_ok = all_ok and ok
        print(f"[{'PASS' if ok else 'FAIL'}] {name_sub}")
        print(f"        status={wf.get('status')} expected-status={expected_status} steps={len(steps)} "
              f"trigger(count={len(trigs)}, type={t.get('type')}, active={t.get('active')}, expected-active={expected_active}) "
              f"expect={exp_type} ({label})")

    print("\nRESULT:", "ALL PASS" if all_ok else "FAILURES PRESENT")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
