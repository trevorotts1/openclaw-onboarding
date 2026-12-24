#!/usr/bin/env python3
"""Skill 74 - check KIE's docs index for models we do not list (R-REG-2, free).

Once a week, and at run start when the last check is more than 7 days old, read
KIE's documentation index (https://docs.kie.ai/llms.txt) and compare its market
model pages with the model lists in Skills 66, 67, 68 and 74. A model seen
there that none of our lists hold is written to the operator's report as one
plain line. No list is edited here, nothing is sent to KIE, and a failed check
never stops a run.

Run start and the keep-alive timer call it the same way:
    python3 scripts/refresh_model_lists.py
It refreshes only when the saved check is older than 7 days (or missing);
otherwise it returns at once with no network call. `--force` always refreshes.

State and report default under $KIE_LIVE_CACHE_DIR (else
~/.openclaw/cache/kie-live-adapter); override with --state/--report or
KIE_MODEL_REFRESH_STATE / KIE_OPERATOR_REPORT. Exit 0 for every outcome.
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_model_registry as B  # noqa: E402
import kie_live_adapter as K  # noqa: E402

SCHEMA_VERSION = "1.0.0"
INDEX_URL = "https://docs.kie.ai/llms.txt"
REFRESH_EVERY_DAYS = 7
REFRESH_EVERY_S = REFRESH_EVERY_DAYS * 24 * 3600
STATE_FILE = "model-list-refresh.json"
REPORT_FILE = "operator-report.txt"
LIST_SOURCES = (
    ("66-kie-image", "models.json", "models"),
    ("67-kie-video", "models.json", "models"),
    ("68-kie-audio", "models.json", "entries"),
    ("74-kie-live-adapter", os.path.join("references", "kie-model-registry.json"), "models"),
)


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _norm(text):
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _url_key(url):
    """A docs page URL -> its model page key (market/provider/slug), or None."""
    parts = urllib.parse.urlsplit(url or "")
    if parts.netloc != "docs.kie.ai" or not parts.path.startswith("/market/"):
        return None
    key = parts.path[len("/market/"):].strip("/")
    if key.endswith(".md"):
        key = key[:-3]
    return key or None


def _cache_dir(env=None):
    env = os.environ if env is None else env
    return env.get("KIE_LIVE_CACHE_DIR") or os.path.join(
        env.get("HOME") or os.path.expanduser("~"), ".openclaw", "cache", "kie-live-adapter")


def default_state_path(env=None):
    env = os.environ if env is None else env
    return env.get("KIE_MODEL_REFRESH_STATE") or os.path.join(_cache_dir(env), STATE_FILE)


def default_report_path(env=None):
    env = os.environ if env is None else env
    return env.get("KIE_OPERATOR_REPORT") or os.path.join(_cache_dir(env), REPORT_FILE)


def default_skills_root():
    return os.path.abspath(os.path.join(HERE, "..", ".."))


def our_models(skills_root):
    """Every row in the four model lists: [{id, source_url, list}]."""
    rows = []
    for skill, rel, key in LIST_SOURCES:
        try:
            with open(os.path.join(skills_root, skill, rel), encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        for row in (doc.get(key) or []):
            if not isinstance(row, dict):
                continue
            mid = row.get("canonical_model_id") or row.get("id")
            url = row.get("source_url") or (row.get("schema") or {}).get("source_url") or ""
            if mid or url:
                rows.append({"id": mid, "source_url": url, "list": skill})
    return rows


def known_keys(rows):
    """Normalized names we already hold: model ids and the docs pages they cite."""
    keys = set()
    for row in rows:
        if row.get("id"):
            keys.add(_norm(row["id"]))
        page = _url_key(row.get("source_url"))
        if page:
            keys.add(_norm(page))
    return keys


def models_in_index(index_text):
    """Market model pages in llms.txt: [{key, title, url}], one per page key."""
    out, seen = [], set()
    for title, url in B.docs_pages(index_text or ""):
        key = _url_key(url)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append({"key": key, "title": " ".join(str(title).split()), "url": url})
    out.sort(key=lambda m: m["key"])
    return out


def is_known(page_key, keys):
    """True when one of our lists holds this docs page."""
    parts = page_key.split("/")
    cands = {_norm(page_key), _norm(parts[-1])}
    if len(parts) > 1:
        cands.add(_norm("/".join(parts[-2:])))
    return bool(cands & keys)


def plain_line(model):
    """One plain line for the operator's report."""
    return "New model on KIE, not in our lists: %s (%s) %s" % (
        model["key"], model["title"] or model["key"], model["url"])


def read_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(path, state):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def append_report(path, lines):
    if not lines:
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for line in lines:
            f.write(line + "\n")
    return True


def is_due(last_refresh, now=None, max_age_s=REFRESH_EVERY_S):
    """True when nothing is on record or the last check is more than max_age_s old."""
    now = time.time() if now is None else now
    return last_refresh is None or (now - float(last_refresh)) > max_age_s


def refresh(now=None, transport=None, skills_root=None, state_path=None, report_path=None,
            index_url=INDEX_URL, force=False, max_age_s=REFRESH_EVERY_S):
    """Check the index when due (or forced). Never raises; returns a plain result dict."""
    now = time.time() if now is None else now
    state_path = state_path or default_state_path()
    report_path = report_path or default_report_path()
    skills_root = skills_root or default_skills_root()
    result = {"ok": False, "refreshed": False, "due": True, "index_url": index_url,
              "state": state_path, "report": report_path, "last_refresh": None,
              "last_refresh_at": None, "models_seen": 0, "new_models": [], "lines": []}
    state = read_state(state_path)
    try:
        last = float(state.get("last_refresh"))
    except (TypeError, ValueError):
        last = None
    result["last_refresh"], result["last_refresh_at"] = last, state.get("last_refresh_at")
    if not force and not is_due(last, now, max_age_s):
        result.update(ok=True, due=False, reason="last refresh is not older than 7 days")
        return result
    try:
        status, raw = (transport or K.UrllibTransport()).request("GET", index_url, {}, None, 60)
        if status != 200:
            raise K.KieError("docs_unreachable", "docs index HTTP %s" % status)
        seen = models_in_index(raw.decode("utf-8", "replace"))
        if not seen:
            raise K.KieError("index_unreadable", "no model pages found in the docs index")
        rows = our_models(skills_root)
        if not rows:
            raise K.KieError("model_lists_missing", "no model lists found under %s" % skills_root)
        keys = known_keys(rows)
        new = [m for m in seen if not is_known(m["key"], keys)]
        lines = [plain_line(m) for m in new]
        append_report(report_path, lines)
        write_state(state_path, {
            "schema_version": SCHEMA_VERSION, "index_url": index_url,
            "last_refresh": now, "last_refresh_at": iso(now),
            "models_seen": len(seen), "new_models": [m["key"] for m in new]})
        result.update(ok=True, refreshed=True, due=True, last_refresh=now, last_refresh_at=iso(now),
                      models_seen=len(seen), new_models=new, lines=lines, reported=bool(lines))
        return result
    except Exception as exc:  # noqa: BLE001  (a refresh problem never stops a run)
        result.update(ok=False, refreshed=False, due=True,
                      error="%s: %s" % (getattr(exc, "code", type(exc).__name__),
                                        getattr(exc, "msg", exc)))
        return result


def main(argv=None, transport=None, out=None):
    ap = argparse.ArgumentParser(prog="refresh_model_lists.py", description=__doc__.splitlines()[0])
    ap.add_argument("--force", action="store_true", help="check even when the last check is under 7 days old")
    ap.add_argument("--index-url", default=INDEX_URL)
    ap.add_argument("--skills-root", help="folder holding the numbered skill folders")
    ap.add_argument("--state", help="refresh state file")
    ap.add_argument("--report", help="operator report file")
    ap.add_argument("--max-age-days", type=float, default=REFRESH_EVERY_DAYS)
    ap.add_argument("--now", type=float, help="clock in epoch seconds (tests)")
    a = ap.parse_args(argv)
    result = refresh(now=a.now, transport=transport, skills_root=a.skills_root, state_path=a.state,
                     report_path=a.report, index_url=a.index_url, force=a.force,
                     max_age_s=a.max_age_days * 86400)
    (out or sys.stdout).write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
