#!/usr/bin/env python3
"""verify-podcast-ghl-workflows.py -- LIVE QC gate for the podcast GHL snapshot.

Re-GETs the required podcast workflows in the podcast TEMPLATE sub-account via the
GHL internal rail (Firebase JWT -- the same backend.leadconnectorhq.com rail the
Skill-44 caf builder uses) and ASSERTS each matches its release role:
  * expected status (the two intake workflows are published; 04 and 06 are draft
    in a template, or published only with --notification-status=published; 07 and
    the Roundtable workflows 08 through 11 stay draft while their product is off,
    the default; --duo on and --roundtable on expect 07 and 08 published)
  * the trigger file is committed (triggersFilePath present)
  * EXACTLY one trigger, of the expected type, active only when published, and
    carrying exactly the expected conditions (survey filter, field, tag)
  * the required action steps for that workflow (see EXPECTED below)
  * a workflow is found by a stable name prefix; two matching workflows FAIL
    with both names instead of picking the first

WHY THIS EXISTS: the first podcast build shipped the required workflows as
INACTIVE shells with no triggers wired, and nothing detected it.  This gate
makes that failure loud -- and prints every difference found -- before a
snapshot is cut.  It is READ-ONLY (never writes).

Auth (never printed): reads a Firebase refresh token from the first present of
  --token-env  (default: PODCAST_ENGINE_GHL_FIREBASE_REFRESH_TOKEN,
                          GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN)
Secrets are sourced from $SECRETS_ENV or ~/.openclaw/secrets/.env if the vars are
not already exported.

--inventory FILE checks a locally saved account inventory (workflows, contact
fields and the product switches) without a live account and names every missing
workflow or contact field.

Exit 0 = every workflow PASS; exit 1 = any FAIL / auth error.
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

INTERVIEW_SURVEY = "ExAPmAV3Llo0tREenfJy"
PERSONAL_SURVEY = "vX5BuhxSeucMHrcKOwEn"
# The "Start a Roundtable" form in the template; it starts 08-Roundtable Start.
ROUNDTABLE_FORM = "AWrfvvr6KuPR3ihZoXJe"

# Contact fields the master template must carry; a missing one is named by key.
# podcast_guest_choice is the interview product choice workflow 01 sends as
# podcast_product; share_kit.py writes the three share fields.
TEMPLATE_CONTACT_FIELDS = (
    "podcast_guest_choice",
    "podcast_share_square",
    "podcast_share_story",
    "podcast_share_caption",
)

# One spec per required podcast workflow. `prefix` is the stable name prefix the
# workflow is found by (case-insensitive). `status`: "published", "draft", or
# "notification" (draft in a template; --notification-status=published when a
# client has published its own 04/06). `triggers.conditions` entries must each
# match one trigger condition and the trigger must carry exactly that many.
EXPECTED = [
    {
        "key": "01",
        "prefix": "01-Podcast Intake Submitted (Interview)",
        "status": "published",
        "triggers": {"count": 1, "type": "survey_submission",
                     "conditions": [{"operator": "is-any-of", "field_any": ("survey.id",),
                                     "value": INTERVIEW_SURVEY}]},
        "steps": {"webhook": 1, "add_contact_tag": 1},
    },
    {
        "key": "02",
        "prefix": "02-Podcast Intake Submitted (Personal)",
        "status": "published",
        "triggers": {"count": 1, "type": "survey_submission",
                     "conditions": [{"operator": "is-any-of", "field_any": ("survey.id",),
                                     "value": PERSONAL_SURVEY}]},
        "steps": {"webhook": 1},
    },
    {
        "key": "04",
        "prefix": "04-Podcast is Completed",
        "status": "notification",
        "triggers": {"count": 1, "type": "contact_changed",
                     "conditions": [
                         {"operator": "has-changed",
                          "field_any": ("podcast survey episode url", "uquza9x80h4jwq52rbmi")},
                         {"operator": "index-of-true", "field_any": ("contact.tags",),
                          "value": "podcast-survey-submission-completed"},
                     ]},
        "steps": {"add_contact_tag": 1, "email": 1, "sms": 1},
    },
    {
        "key": "06",
        "prefix": "06-Podcast_Episode_Is_Ready",
        "status": "notification",
        "triggers": {"count": 1, "type": "contact_tag",
                     "conditions": [{"operator": "index-of-true",
                                     "field_any": ("tagsadded", "tag added"),
                                     "value": "podcast episode is ready"}]},
        "steps": {"email": 1, "sms": 1},
    },
    {
        "key": "07",
        "prefix": "07-Guest Interview Invite",
        "status": "draft",
        "triggers": {"count": 1, "type": "inbound_webhook", "conditions": []},
        "steps": {"sms": 3, "email": 3, "wait": 2, "if_else": 2},
    },
    {
        "key": "08",
        "prefix": "08-Roundtable Start",
        "status": "draft",
        "triggers": {"count": 1, "type": "form_submission",
                     "conditions": [{"operator": "is-any-of", "field_any": ("form.id",),
                                     "value": ROUNDTABLE_FORM}]},
        "steps": {"webhook": 1},
    },
    {
        "key": "09",
        "prefix": "09-Roundtable Invite",
        "status": "draft",
        "triggers": {"count": 1, "type": "inbound_webhook", "conditions": []},
        "steps": {"sms": 1, "email": 1, "webhook": 1},
    },
    {
        "key": "10",
        "prefix": "10-Roundtable Reminder",
        "status": "draft",
        "triggers": {"count": 1, "type": "inbound_webhook", "conditions": []},
        "steps": {"wait": 2, "sms": 2, "email": 2, "if_else": 2},
    },
    {
        "key": "11",
        "prefix": "11-Roundtable All Done",
        "status": "draft",
        "triggers": {"count": 1, "type": "contact_changed",
                     "conditions": [
                         {"operator": "==",
                          "field_any": ("podcast guest voice state", "yfdzfr1sh8inm57de0rn"),
                          "value": "ready"},
                         {"operator": "==",
                          "field_any": ("podcast product", "aeyau7znvc8lqflzpd50"),
                          "value": "roundtable"},
                     ]},
        "steps": {"sms": 1, "email": 1},
    },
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


def resolve_workflow(rows, prefix):
    """Find the single workflow whose name starts with `prefix` (case-insensitive).

    Returns (row, problem). Two matches return no row and a clear problem naming
    both: never pick the first copy.
    """
    target = prefix.strip().lower()
    hits = [r for r in rows if str(r.get("name") or "").strip().lower().startswith(target)] if target else []
    if not hits:
        return None, "missing workflow: no name starts with %r" % prefix
    if len(hits) > 1:
        detail = ", ".join("%s (%s)" % (h.get("id"), h.get("name")) for h in hits)
        return None, ("ambiguous: %d workflows match %r: %s -- refusing to pick the first"
                      % (len(hits), prefix, detail))
    return hits[0], ""


def _bare_field_key(entry):
    if isinstance(entry, dict):
        entry = entry.get("fieldKey") or entry.get("key") or entry.get("name") or ""
    key = str(entry or "").strip()
    return key[len("contact."):] if key.startswith("contact.") else key


def missing_template_fields(entries):
    """Keys in TEMPLATE_CONTACT_FIELDS absent from an account's contact fields."""
    present = {_bare_field_key(entry) for entry in (entries or [])}
    return [key for key in TEMPLATE_CONTACT_FIELDS if key not in present]


def _product_used(products, name):
    entry = products.get(name) if isinstance(products, dict) else None
    if isinstance(entry, dict):
        return entry.get("used") is True
    return entry is True


def expected_workflow_status(spec, notification_status="draft", duo_on=False,
                              roundtable_on=False):
    """Expected status for one spec with the product switches, both off by default."""
    if spec.get("status") == "notification":
        return notification_status
    if spec.get("key") == "07" and duo_on:
        return "published"
    if spec.get("key") == "08" and roundtable_on:
        return "published"
    return spec["status"]


def check_template_inventory(inventory, duo_on=None, roundtable_on=None):
    """Differences for a locally saved template or account inventory.

    `inventory` is a JSON object with `workflows` rows (name, status),
    `contact_fields` entries, and optional `products` ({duo: {used}, roundtable:
    {used}}). Returns difference strings naming every missing workflow or contact
    field. Status is only compared when the workflow row carries one.
    """
    if not isinstance(inventory, dict):
        return ["inventory must be a JSON object"]
    rows = inventory.get("workflows")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    products = inventory.get("products") if isinstance(inventory.get("products"), dict) else {}
    if duo_on is None:
        duo_on = _product_used(products, "duo")
    if roundtable_on is None:
        roundtable_on = _product_used(products, "roundtable")
    diffs = []
    for spec in EXPECTED:
        row, problem = resolve_workflow(rows, spec["prefix"])
        if problem:
            diffs.append("%s: %s" % (spec["prefix"], problem))
            continue
        want = expected_workflow_status(spec, "draft", bool(duo_on), bool(roundtable_on))
        got = row.get("status")
        if got is not None and got != want:
            diffs.append("%s: status %r, expected %r" % (spec["prefix"], got, want))
    for key in missing_template_fields(inventory.get("contact_fields")):
        diffs.append("missing contact field: %s" % key)
    return diffs


def _condition_matches(expected, cond):
    if "operator" in expected and cond.get("operator") != expected["operator"]:
        return False
    if "field_any" in expected:
        hay = ("%s %s" % (cond.get("field") or "", cond.get("title") or "")).lower()
        if not any(sub.lower() in hay for sub in expected["field_any"]):
            return False
    if "value" in expected:
        want = str(expected["value"]).lower()
        got = cond.get("value")
        vals = got if isinstance(got, list) else [got]
        if not any(str("" if v is None else v).lower() == want for v in vals):
            return False
    return True


def _cond_desc(cond):
    bits = [str(cond.get("operator") or "")]
    bits += [str(f) for f in cond.get("field_any", ())]
    if "value" in cond:
        bits.append("= %s" % cond["value"])
    return " ".join(b for b in bits if b)


def check_workflow(spec, wf, triggers, expected_status=None):
    """Return the list of differences between one workflow and its spec; empty means PASS."""
    if not isinstance(wf, dict) or not wf:
        return ["workflow not found or unreadable"]
    diffs = []
    want_status = expected_status or spec["status"]
    if wf.get("status") != want_status:
        diffs.append("status %r, expected %r" % (wf.get("status"), want_status))
    if not wf.get("triggersFilePath"):
        diffs.append("trigger not committed (triggersFilePath missing)")

    tspec = spec["triggers"]
    trigs = triggers if isinstance(triggers, list) else []
    if len(trigs) != tspec["count"]:
        diffs.append("trigger count %d, expected exactly %d" % (len(trigs), tspec["count"]))
    elif tspec["count"] == 1:
        t = trigs[0] if isinstance(trigs[0], dict) else {}
        want_active = want_status == "published"
        if t.get("type") != tspec["type"]:
            diffs.append("trigger type %r, expected %r" % (t.get("type"), tspec["type"]))
        if t.get("active") is not want_active:
            diffs.append("trigger active=%r, expected %r for status %r"
                         % (t.get("active"), want_active, want_status))
        conds = t.get("conditions") if isinstance(t.get("conditions"), list) else []
        want_conds = tspec.get("conditions") or []
        for wc in want_conds:
            if not any(_condition_matches(wc, c if isinstance(c, dict) else {}) for c in conds):
                diffs.append("missing trigger condition: %s" % _cond_desc(wc))
        if len(conds) != len(want_conds):
            diffs.append("trigger has %d condition(s), expected exactly %d: %s"
                         % (len(conds), len(want_conds),
                            json.dumps([_cond_desc(c) if isinstance(c, dict) else str(c) for c in conds])))

    templates = ((wf.get("workflowData") or {}).get("templates") or []) if isinstance(wf.get("workflowData"), dict) else []
    counts = {}
    for step in templates:
        if isinstance(step, dict):
            typ = step.get("type") or (step.get("attributes") or {}).get("type")
            counts[typ] = counts.get(typ, 0) + 1
    for typ, need in spec["steps"].items():
        have = counts.get(typ, 0)
        if have < need:
            diffs.append("steps: %s = %d, need at least %d (found: %s)"
                         % (typ, have, need,
                            ", ".join("%s=%d" % (k, counts[k]) for k in sorted(counts, key=str))))
    return diffs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--location", default=os.environ.get("GHL_LOCATION_ID") or os.environ.get("PODCAST_ENGINE_GHL_LOCATION_ID") or "")
    ap.add_argument("--token-env", default="PODCAST_ENGINE_GHL_FIREBASE_REFRESH_TOKEN,GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN")
    ap.add_argument(
        "--notification-status", choices=("draft", "published"), default="draft",
        help="expected status for 04/06; draft is the safe source-template default",
    )
    ap.add_argument("--duo", choices=("off", "on"), default=None,
                    help="the client uses Podcast Duo; on expects 07 published (default off: draft)")
    ap.add_argument("--roundtable", choices=("off", "on"), default=None,
                    help="the client uses Podcast Roundtable; on expects 08 published (default off: draft)")
    ap.add_argument("--inventory", default=None,
                    help="check a locally saved account inventory JSON (workflows, contact_fields, products) "
                         "instead of a live account")
    args = ap.parse_args()
    duo_override = None if args.duo is None else args.duo == "on"
    roundtable_override = None if args.roundtable is None else args.roundtable == "on"
    if args.inventory:
        try:
            with open(args.inventory, "r", encoding="utf-8") as fh:
                inventory = json.load(fh)
        except (OSError, ValueError) as exc:
            print(f"FAIL: inventory file cannot be read: {type(exc).__name__}", file=sys.stderr)
            return 1
        diffs = check_template_inventory(
            inventory, duo_on=duo_override, roundtable_on=roundtable_override)
        print(f"== podcast template inventory check -- {args.inventory} ==")
        print(f"[{'PASS' if not diffs else 'FAIL'}] template workflows and contact fields")
        for diff in diffs:
            print(f"        differs: {diff}")
        print("\nRESULT:", "ALL PASS" if not diffs else "FAILURES PRESENT")
        return 0 if not diffs else 1
    duo_on = bool(duo_override)
    roundtable_on = bool(roundtable_override)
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

    print(f"== LIVE podcast-workflow QC -- location {loc} ({len(rows)} workflows) ==")
    all_ok = True
    for spec in EXPECTED:
        expected_status = expected_workflow_status(
            spec, args.notification_status, duo_on, roundtable_on)
        match, problem = resolve_workflow(rows, spec["prefix"])
        if problem:
            print(f"[FAIL] {spec['key']} {spec['prefix']}")
            print(f"        differs: {problem}")
            all_ok = False
            continue
        wid = match.get("id")
        wcode, wf = _get(tok, f"/workflow/{loc}/{wid}")
        tcode, trigs = _get(tok, f"/workflow/{loc}/trigger?workflowId={wid}")
        diffs = []
        if wcode != 200:
            diffs.append("workflow GET http=%s" % wcode)
        if tcode != 200:
            diffs.append("trigger GET http=%s" % tcode)
        if not diffs:
            diffs = check_workflow(spec, wf, trigs, expected_status)
        ok = not diffs
        all_ok = all_ok and ok
        steps = (wf.get("workflowData") or {}).get("templates", []) if isinstance(wf, dict) else []
        trigs_list = trigs if isinstance(trigs, list) else []
        print(f"[{'PASS' if ok else 'FAIL'}] {spec['key']} {spec['prefix']} (id {wid})")
        print(f"        status={wf.get('status')} expected-status={expected_status} "
              f"steps={len(steps) if isinstance(steps, list) else 0} triggers={len(trigs_list)}")
        for d in diffs:
            print(f"        differs: {d}")

    print("\nRESULT:", "ALL PASS" if all_ok else "FAILURES PRESENT")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
