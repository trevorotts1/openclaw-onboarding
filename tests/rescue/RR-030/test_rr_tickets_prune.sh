#!/usr/bin/env bash
# tests/rescue/RR-030/test_rr_tickets_prune.sh
#
# ROW N4 (Trevor, Dec 6 DEC6:1382): "tickets older than 7 days deleted."
# Proves 65-rescue-receiver/rr_tickets_prune.py against a hermetic fake n8n that
# speaks the real data-tables API subset (GET rows with cursor paging, DELETE
# rows/delete?filter=). Fails on main: the pruner does not exist there.
#
# What it asserts:
#   A. dry run (the default) plans the stale rows and deletes NOTHING
#   B. --apply deletes exactly the rows older than the cutoff and keeps the rest
#   C. after --apply, every planned ticket is gone and none older than the cutoff remains
#   D. failures are closed: a dead server, a corrupt page and an unparseable
#      created_at each delete nothing and exit non-zero
#   E. --days is honored (a 1-day window deletes more than a 30-day window)
#   F. the n8n API key never leaks into stdout/stderr
#
# Hermetic: HOME is a temp dir, the fake server is loopback only, no real n8n.

set -uo pipefail
REPO="${REPO:-$(cd "$(dirname "$0")/../../.." && pwd)}"
cd "$REPO" || { echo "FATAL: cannot cd to $REPO"; exit 2; }
# Hermetic HOME: delete only the folder mktemp just made, and only when it is
# non-empty and under the temp root. `trap 'rm -rf "$HOME"'` deleted the REAL
# home on 2026-12-07 whenever mktemp failed and HOME was never replaced.
TEST_HOME="$(mktemp -d "${TMPDIR:-/tmp}/rr030-home.XXXXXX")" || { echo "FATAL: cannot mktemp"; exit 2; }
export HOME="$TEST_HOME"
TMP="$(mktemp -d)"
SRV_PID=""
cleanup() { [ -n "$SRV_PID" ] && kill "$SRV_PID" 2>/dev/null; case "$TEST_HOME" in ""|/) ;; *) [ -d "$TEST_HOME" ] && rm -rf "$TEST_HOME" ;; esac; rm -rf "$TMP"; }
trap cleanup EXIT

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $*"; }

PRUNE="65-rescue-receiver/rr_tickets_prune.py"
[ -f "$PRUNE" ] || { echo "FAIL: $PRUNE missing"; exit 1; }
command -v python3 >/dev/null || { echo "FAIL: python3 missing"; exit 1; }

# --- fake n8n ---------------------------------------------------------------
cat > "$TMP/fake_n8n.py" <<'PY'
import json, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
STATE = sys.argv[1]; PORT = int(sys.argv[2])
def load():
    return json.load(open(f"{STATE}/rows.json"))
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p = urlparse(self.path)
        if not p.path.endswith("/rows"): return self._send(404, {"error":"not found"})
        if __import__("os").path.exists(f"{STATE}/corrupt"):
            b = b"<html>not json</html>"
            self.send_response(200); self.send_header("Content-Type","text/html")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b); return
        q = parse_qs(p.query); rows = load(); start = int(q.get("cursor",["0"])[0])
        lim = int(q.get("limit",["250"])[0]); chunk = rows[start:start+lim]
        nxt = start+lim if start+lim < len(rows) else None
        self._send(200, {"data": chunk, "nextCursor": nxt})
    def do_DELETE(self):
        from urllib.parse import unquote
        p = urlparse(self.path)
        if not p.path.endswith("/rows/delete"): return self._send(404, {"error":"not found"})
        # Same contract the live n8n enforces: filter arrives percent-encoded
        # with no '+' (urlencode's space) or reserved chars.
        raw = p.query.split("filter=",1)[1]
        if "+" in raw: return self._send(400, {"message":"filter must be url encoded"})
        flt = json.loads(unquote(raw))
        val = flt["filters"][0]["value"]; rows = load()
        rows = [r for r in rows if r.get("ticket_id") != val]
        json.dump(rows, open(f"{STATE}/rows.json","w")); self._send(200, True)
HTTPServer(("127.0.0.1", PORT), H).serve_forever()
PY

start_server() {
  python3 -I "$TMP/fake_n8n.py" "$TMP" "$1" & SRV_PID=$!
  for _ in $(seq 1 50); do
    python3 -I -c "import socket,sys; s=socket.socket(); sys.exit(0 if s.connect_ex(('127.0.0.1',$1))==0 else 1)" && return 0
    sleep 0.1
  done
  return 1
}

seed() {  # stale + young rows, newest first is irrelevant
  python3 -I - "$TMP" <<'PY'
import json, sys, datetime
now = datetime.datetime.now(datetime.timezone.utc)
def iso(days): return (now - datetime.timedelta(days=days)).isoformat().replace("+00:00","Z")
rows = [
 {"ticket_id":"T-old-1","created_at":iso(40),"status":"CLOSED","client_label":"A"},
 {"ticket_id":"T-old-2","created_at":iso(10),"status":"ESCALATED","client_label":"B"},
 {"ticket_id":"T-old-3","created_at":iso(8),"status":"NEEDS_HUMAN","client_label":"C"},
 {"ticket_id":"T-new-1","created_at":iso(3),"status":"OPEN","client_label":"D"},
 {"ticket_id":"T-new-2","created_at":iso(0.1),"status":"ESCALATED","client_label":"E"},
]
json.dump(rows, open(sys.argv[1]+"/rows.json","w"))
PY
}

ids() { python3 -I -c "import json,sys; print(' '.join(sorted(r['ticket_id'] for r in json.load(open('$TMP/rows.json')))))"; }

echo "--- A. dry run plans, deletes nothing"
seed; start_server 18741 || { bad "fake server did not start"; exit 1; }
before="$(ids)"
out="$(N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18741 --table-id TBL --days 7 --json 2>&1)"
rc=$?
[ $rc -eq 0 ] && ok "dry run exit 0" || bad "dry run exit $rc: $out"
python3 -I -c '
import json,sys
d=json.loads(sys.argv[1]); assert sorted(d["stale"])==["T-old-1","T-old-2","T-old-3"], d["stale"]
assert d["deleted"]==[] and d["result"]=="DRY_RUN", d
' "$out" && ok "plan named exactly T-old-1 T-old-2 T-old-3" || bad "plan wrong: $out"
[ "$(ids)" = "$before" ] && ok "dry run deleted nothing" || bad "dry run mutated table"

echo "--- B/C. apply deletes exactly the stale rows and is verified"
out="$(N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18741 --table-id TBL --days 7 --apply --json 2>&1)"
rc=$?
[ $rc -eq 0 ] && ok "apply exit 0" || bad "apply exit $rc: $out"
if python3 -I -c '
import json,sys
d=json.loads(sys.argv[1])
assert sorted(d["deleted"])==["T-old-1","T-old-2","T-old-3"], d["deleted"]
assert d["result"]=="DELETED", d
' "$out"; then ok "apply summary verified"; else bad "apply summary wrong: $out"; fi
[ "$(ids)" = "T-new-1 T-new-2" ] && ok "only young rows remain" || bad "table holds: $(ids)"

echo "--- E. --days 30 keeps the 10- and 8-day rows, deletes only the 40-day one"
kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""
seed; start_server 18742 || { bad "server 2 did not start"; exit 1; }
N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18742 --table-id TBL --days 30 --apply --json >/dev/null 2>&1
[ "$(ids)" = "T-new-1 T-new-2 T-old-2 T-old-3" ] && ok "--days 30 deleted only T-old-1" || bad "days=30 left: $(ids)"
kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""

echo "--- D1. dead server refuses and deletes nothing"
seed; before="$(ids)"
N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18749 --table-id TBL --apply >/dev/null 2>&1
[ $? -eq 2 ] && ok "dead server exit 2" || bad "dead server not refused"
[ "$(ids)" = "$before" ] && ok "dead server deleted nothing" || bad "dead server mutated"

echo "--- D2. corrupt page refuses and deletes nothing"
start_server 18743 || { bad "server 3 did not start"; exit 1; }
touch "$TMP/corrupt"; before="$(ids)"
N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18743 --table-id TBL --apply >/dev/null 2>&1
[ $? -eq 2 ] && ok "corrupt page exit 2" || bad "corrupt page not refused"
[ "$(ids)" = "$before" ] && ok "corrupt page deleted nothing" || bad "corrupt page mutated"
rm -f "$TMP/corrupt"
kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""

echo "--- D3. unparseable created_at refuses and deletes nothing"
python3 -I -c "
import json
json.dump([{'ticket_id':'T-bad','created_at':'not-a-date','status':'OPEN'},
           {'ticket_id':'T-new-1','created_at':'2026-12-08T00:00:00Z','status':'OPEN'}],
          open('$TMP/rows.json','w'))"
before="$(ids)"; start_server 18744 || { bad "server 4 did not start"; exit 1; }
N8N_API_KEY=test-key python3 -I "$PRUNE" --base-url http://127.0.0.1:18744 --table-id TBL --apply >/dev/null 2>&1
[ $? -eq 2 ] && ok "bad date exit 2" || bad "bad date not refused"
[ "$(ids)" = "$before" ] && ok "bad date deleted nothing" || bad "bad date mutated"
kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""

echo "--- F. the API key never reaches output"
seed; start_server 18745 || { bad "server 5 did not start"; exit 1; }
leak="$(N8N_API_KEY=SUPERSECRET-abc123 python3 -I "$PRUNE" --base-url http://127.0.0.1:18745 --table-id TBL --json 2>&1 | grep -c SUPERSECRET || true)"
[ "$leak" = "0" ] && ok "key never printed" || bad "key leaked into output"
kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""

echo
echo "PASS=$PASS FAIL=$FAIL"
[ $FAIL -eq 0 ] && { echo "RESULT PASS"; exit 0; } || { echo "RESULT FAIL"; exit 1; }
