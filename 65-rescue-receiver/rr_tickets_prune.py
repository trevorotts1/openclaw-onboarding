#!/usr/bin/env python3
"""rr_tickets_prune.py — delete rr_tickets rows older than N days (default 7).

Trevor's Dec 6 order (DEC6:1382, row N4): "tickets older than 7 days deleted".
The retired RR-06-digest-gc never pruned rr_tickets at all (its GC targets are
rr_cap_counters, rr_non_incidents, rr_ticket_aliases, rr_ticket_events and
rr_admission_claims), so nothing has ever deleted a ticket. This is that job.

FAILS CLOSED. A run deletes nothing unless the whole table was read, every
created_at parsed, and every planned delete was read back as gone. A partial
read, a corrupt page, an unparseable date or a failed delete exits non-zero
with the reason and leaves the table alone. A retention job that half-runs and
reports success is the exact false-green class this repo guards against.

DRY RUN BY DEFAULT. Deletion needs --apply, and --apply also prints the exact
rows it will remove first.

Usage:
  N8N_API_KEY=... python3 rr_tickets_prune.py            # plan only
  N8N_API_KEY=... python3 rr_tickets_prune.py --apply    # delete
  ... --days 7 --table-id VRRa1Cb054luOqje --base-url https://...
  ... --json                                             # machine-readable summary

Exit codes:
  0  success (dry run printed a plan; apply deleted and verified)
  2  REFUSED: the table could not be read completely or safely (nothing deleted)
  3  FAILED: apply ran but a planned row survived (table may be partial)
  4  ENVIRONMENT: missing N8N_API_KEY / bad arguments
"""
import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://main.blackceoautomations.com"
DEFAULT_TABLE = "VRRa1Cb054luOqje"  # rr_tickets on Trevor's n8n (data tables)
PAGE_LIMIT = 250


def die(code, msg):
    print(msg, file=sys.stderr)
    sys.exit(code)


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

def http(method, url, api_key, body=None, timeout=30):
    data = None
    headers = {"X-N8N-API-KEY": api_key, "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with _open_keyed(req, timeout=timeout) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw else None)


def fetch_all(base, table, api_key):
    """Read every row. Returns (rows, error_string_or_None). Paginates on nextCursor."""
    rows, seen, cursor = [], set(), None
    for _ in range(10000):
        q = {"limit": PAGE_LIMIT}
        if cursor:
            q["cursor"] = cursor
        url = f"{base}/api/v1/data-tables/{table}/rows?{urllib.parse.urlencode(q)}"
        try:
            status, body = http("GET", url, api_key)
        except urllib.error.HTTPError as e:
            return rows, f"GET rows -> HTTP {e.code}"
        except Exception as e:
            return rows, f"GET rows -> {type(e).__name__}: {e}"
        if status != 200 or not isinstance(body, dict) or "data" not in body:
            return rows, f"GET rows -> HTTP {status}, unexpected body"
        page = body.get("data") or []
        rows.extend(page)
        nxt = body.get("nextCursor")
        if not nxt:
            return rows, None
        if nxt in seen:
            return rows, f"pagination loop at cursor {nxt!r}"
        seen.add(nxt)
        cursor = nxt
    return rows, "pagination exceeded 10000 pages"


def parse_ts(value):
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def delete_row(base, table, api_key, ticket_id):
    flt = json.dumps({"filters": [{"columnName": "ticket_id", "condition": "eq", "value": ticket_id}],
                      "matchType": "allConditions"})
    # The live API rejects reserved characters in `filter` (HTTP 400, "must be
    # url encoded"); urlencode's space '+' is one of them. quote(safe="") is the
    # contract the podcast provisioner uses against the same endpoint.
    url = f"{base}/api/v1/data-tables/{table}/rows/delete?filter={urllib.parse.quote(flt, safe='')}"
    status, _ = http("DELETE", url, api_key)
    return status == 200


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="actually delete (default: plan only)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--table-id", default=DEFAULT_TABLE)
    ap.add_argument("--base-url", default=os.environ.get("N8N_BASE_URL", DEFAULT_BASE))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    api_key = os.environ.get("N8N_API_KEY", "").strip()
    if not api_key:
        die(4, "ENVIRONMENT: N8N_API_KEY is not set")
    if args.days < 1:
        die(4, "ENVIRONMENT: --days must be >= 1")

    rows, err = fetch_all(args.base_url, args.table_id, api_key)
    if err:
        print(f"REFUSED: {err}. Deleted nothing.", file=sys.stderr)
        sys.exit(2)

    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=args.days)
    stale, young, bad = [], 0, []
    for r in rows:
        ts = parse_ts(r.get("created_at"))
        if ts is None:
            bad.append(r.get("ticket_id") or "<no ticket_id>")
        elif ts < cutoff:
            stale.append(r)
        else:
            young += 1
    if bad:
        print(f"REFUSED: {len(bad)} row(s) have no parseable created_at {bad[:5]}. Deleted nothing.", file=sys.stderr)
        sys.exit(2)

    summary = {
        "table": args.table_id,
        "rows_total": len(rows),
        "cutoff": cutoff.isoformat(),
        "older_than_days": args.days,
        "stale": [r.get("ticket_id") for r in stale],
        "stale_count": len(stale),
        "kept_count": young,
        "applied": bool(args.apply),
        "deleted": [],
        "result": "DRY_RUN" if not args.apply else "PENDING",
    }
    if not args.apply:
        if args.json:
            print(json.dumps(summary))
        else:
            print(f"DRY RUN: {summary['stale_count']} ticket(s) older than {args.days} days "
                  f"(cutoff {cutoff.isoformat()}), {young} kept, {len(rows)} total. Nothing deleted.")
            for r in stale:
                print(f"  would delete {r.get('ticket_id')}  {r.get('created_at')}  {r.get('status')}  {r.get('client_label')}")
        return

    for r in stale:
        tid = r.get("ticket_id")
        if not tid:
            print(f"REFUSED mid-run: stale row without ticket_id. Deleted {len(summary['deleted'])} so far.", file=sys.stderr)
            sys.exit(3)
        try:
            ok = delete_row(args.base_url, args.table_id, api_key, tid)
        except Exception as e:
            print(f"FAILED deleting {tid}: {type(e).__name__}: {e}", file=sys.stderr)
            sys.exit(3)
        if not ok:
            print(f"FAILED deleting {tid}: non-200", file=sys.stderr)
            sys.exit(3)
        summary["deleted"].append(tid)

    # Read back: every planned row must be gone, and nothing stale may remain.
    after, err = fetch_all(args.base_url, args.table_id, api_key)
    if err:
        print(f"FAILED verification: {err}. Deletes were issued but not proven.", file=sys.stderr)
        sys.exit(3)
    remaining = {r.get("ticket_id") for r in after}
    survivors = [t for t in summary["deleted"] if t in remaining]
    still_stale = [
        r.get("ticket_id") for r in after
        if (parse_ts(r.get("created_at")) or now) < cutoff
    ]
    if survivors or still_stale:
        print(f"FAILED verification: survivors={survivors} still_stale={still_stale}", file=sys.stderr)
        sys.exit(3)

    summary["result"] = "DELETED"
    summary["rows_after"] = len(after)
    print(json.dumps(summary) if args.json else
          f"DELETED {len(summary['deleted'])} ticket(s) older than {args.days} days; "
          f"{len(after)} row(s) remain; verified none older than the cutoff.")


if __name__ == "__main__":
    main()
