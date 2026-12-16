#!/usr/bin/env bash
# test-cc-loopback-host.sh -- the loopback Host contract for Command Center calls.
# A registry without a loopback entry 403s unverified_tenant_registration for Host 127.0.0.1;
# the public tenant Host on the same socket gets 200. Functional (fixture HTTP server) + static.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
HELPER="$REPO/shared-utils/cc_loopback_host.py"
PASS=0; FAIL=0
ok() { PASS=$((PASS+1)); echo "PASS: $*"; }
bad() { FAIL=$((FAIL+1)); echo "FAIL: $*"; }
T="$(mktemp -d)"; trap 'kill $SRV 2>/dev/null; rm -rf "$T"' EXIT

mkenv() { printf '%s\n' "$2" > "$T/$1"; }
mkenv reg 'MC_TENANT_PUBLIC_URL=https://cc.example.test
MC_TENANT_REGISTRY_JSON={"cc.example.test":{"kind":"self","issuer":"i","audience":"a","subjects":["s"]}}'
mkenv empty 'MC_TENANT_PUBLIC_URL=https://cc.example.test
MC_TENANT_REGISTRY_JSON='
mkenv withlb 'MC_TENANT_REGISTRY_JSON={"127.0.0.1":{"kind":"self"},"cc.example.test":{"kind":"self"}}'
mkenv nopub 'MC_TENANT_REGISTRY_JSON={"cc.example.test":{"kind":"self"}}'
mkenv two 'MC_TENANT_REGISTRY_JSON={"a.example.test":{"kind":"self"},"b.example.test":{"kind":"self"}}'

h() { python3 -I "$HELPER" "$T/$1"; }
[[ "$(h reg)" == "cc.example.test" ]] && ok "registry without loopback -> public Host" || bad "reg: got '$(h reg)'"
[[ -z "$(h empty)" ]] && ok "empty registry -> no override" || bad "empty registry produced an override"
[[ -z "$(h withlb)" ]] && ok "registry with loopback -> no override" || bad "loopback registered but override emitted"
[[ "$(h nopub)" == "cc.example.test" ]] && ok "no public url, single self key -> that key" || bad "nopub"
[[ -z "$(h two)" ]] && ok "ambiguous (two self keys) -> no override" || bad "two selfs guessed"
[[ -z "$(h missing-file)" ]] && ok "missing file -> no override" || bad "missing file"

# Fixture server mimicking the middleware: 403 unless Host is registered.
cat > "$T/srv.py" <<'PY'
import http.server, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        host = self.headers.get('Host', '').split(':')[0]
        if host == 'cc.example.test':
            code, body = 200, b'{"ok":true,"sops":{"imported":1,"updated":0}}'
        else:
            code, body = 403, b'{"error":"unverified_tenant_registration"}'
        self.send_response(code); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
s = http.server.HTTPServer(('127.0.0.1', 0), H)
open(sys.argv[1], 'w').write(str(s.server_port))
s.serve_forever()
PY
python3 -I "$T/srv.py" "$T/port" & SRV=$!
for _ in $(seq 1 50); do [[ -s "$T/port" ]] && break; sleep 0.1; done
PORT="$(cat "$T/port" 2>/dev/null)"
code_for() { curl -sS -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$PORT/api/system/converge" -d '{}' "$@"; }
[[ "$(code_for)" == "403" ]] && ok "fixture: loopback Host gets 403" || bad "fixture 403 not reproduced"
HOST="$(h reg)"
[[ "$(code_for -H "Host: $HOST")" == "200" ]] && ok "fixture: public Host from helper gets 200" || bad "fixture public Host not 200"

# host_header_for (Python callers) and cc_loopback_host_args (bash callers).
hh() { python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import cc_loopback_host as m; print(m.host_header_for(sys.argv[2], (sys.argv[3],)))' "$REPO/shared-utils" "$@"; }
[[ "$(hh http://127.0.0.1:4000 "$T/reg")" == "{'Host': 'cc.example.test'}" ]] && ok "host_header_for: loopback + registry -> public Host" || bad "host_header_for reg: $(hh http://127.0.0.1:4000 "$T/reg")"
[[ "$(hh http://localhost:4000/api "$T/reg")" == "{'Host': 'cc.example.test'}" ]] && ok "host_header_for: localhost counts as loopback" || bad "host_header_for localhost"
[[ "$(hh https://cc.example.test "$T/reg")" == "{}" ]] && ok "host_header_for: public URL -> no Host" || bad "host_header_for public"
[[ "$(hh http://127.0.0.1:4000 "$T/empty")" == "{}" ]] && ok "host_header_for: empty registry -> no Host" || bad "host_header_for empty"
FAKEHOME="$T/home"; mkdir -p "$FAKEHOME/projects/command-center"
cp "$T/reg" "$FAKEHOME/projects/command-center/.env.local"
lbargs() { HOME="$FAKEHOME" bash -c '. "$1"; cc_loopback_host_args "$2"' _ "$REPO/shared-utils/cc-loopback-host.sh" "$1"; }
[[ "$(lbargs http://127.0.0.1:4000)" == "--header Host:cc.example.test" ]] && ok "cc_loopback_host_args: loopback -> Host args" || bad "cc_loopback_host_args: '$(lbargs http://127.0.0.1:4000)'"
[[ -z "$(lbargs https://cc.example.test)" ]] && ok "cc_loopback_host_args: public URL -> nothing" || bad "cc_loopback_host_args public"
[[ "$(code_for $(lbargs "http://127.0.0.1:$PORT"))" == "200" ]] && ok "fixture: bash helper args get 200" || bad "fixture bash helper not 200"

# Real callers against a recording fixture: every request must name the public Host.
cat > "$T/rec.py" <<'PY'
import http.server, json, sys
class H(http.server.BaseHTTPRequestHandler):
    def _go(self):
        self.rfile.read(int(self.headers.get('Content-Length') or 0))
        host = self.headers.get('Host', '').split(':')[0]
        open(sys.argv[2], 'a').write(host + ' ' + self.command + ' ' + self.path + '\n')
        code = 200 if host == 'cc.example.test' else 403
        body = json.dumps({"id": "t1", "status": "in_progress"} if code == 200 else {"error": "unverified_tenant_registration"}).encode()
        self.send_response(code); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
    do_GET = do_POST = do_PATCH = _go
    def log_message(self, *a): pass
s = http.server.HTTPServer(('127.0.0.1', 0), H)
open(sys.argv[1], 'w').write(str(s.server_port))
s.serve_forever()
PY
python3 -I "$T/rec.py" "$T/rport" "$T/rec.log" & SRV2=$!
trap 'kill $SRV $SRV2 2>/dev/null; rm -rf "$T"' EXIT
for _ in $(seq 1 50); do [[ -s "$T/rport" ]] && break; sleep 0.1; done
RPORT="$(cat "$T/rport" 2>/dev/null)"
HOME="$FAKEHOME" MISSION_CONTROL_URL="http://127.0.0.1:$RPORT" MC_API_TOKEN=fixture-token SKILL38_CC_TASK_ID_FILE="$T/s38-id" \
  bash "$REPO/38-conversational-ai-system/scripts/cc-task.sh" start >/dev/null 2>&1
if [[ -s "$T/rec.log" ]] && ! grep -qv '^cc.example.test ' "$T/rec.log"; then ok "bash caller (38 cc-task.sh): every call names the public Host"; else bad "bash caller sent: $(cat "$T/rec.log" 2>/dev/null | tr '\n' ';')"; fi
: > "$T/rec.log"
HOME="$FAKEHOME" python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import launch_events as m; print(m._post(sys.argv[2], "fixture-token", [], 5))' \
  "$REPO/shared-utils/signature_launch" "http://127.0.0.1:$RPORT/api/launch-runs/ingest" > "$T/py.out" 2>&1
[[ "$(cat "$T/py.out")" == "200" ]] && grep -q '^cc.example.test ' "$T/rec.log" && ok "python caller (launch_events): public Host, 200" || bad "python caller: $(cat "$T/py.out") $(cat "$T/rec.log" 2>/dev/null)"
: > "$T/rec.log"
HOME="$T/nohome" MISSION_CONTROL_URL="http://127.0.0.1:$RPORT" MC_API_TOKEN=fixture-token SKILL38_CC_TASK_ID_FILE="$T/s38-id2" \
  bash "$REPO/38-conversational-ai-system/scripts/cc-task.sh" start >/dev/null 2>&1
grep -q '^127.0.0.1 ' "$T/rec.log" && ! grep -q '^cc.example.test ' "$T/rec.log" && ok "no Command Center env on the box -> no Host override (old behaviour)" || bad "no-env case: $(cat "$T/rec.log" 2>/dev/null | tr '\n' ';')"

# Static wiring.
RFI="$REPO/32-command-center-setup/scripts/run-full-install.sh"
grep -q 'cc_loopback_host.py' "$RFI" && grep -q 'SOP_CONVERGE_ARGS+=(-H "Host: ' "$RFI" && ok "phase 6i converge carries the helper Host" || bad "phase 6i does not use the helper"
grep -q 'unverified_tenant_registration' "$RFI" && ok "phase 6i names the 403 root cause" || bad "no 403-specific diagnosis"
grep -q 'cc_loopback_host.py' "$REPO/scripts/mc-route.sh" && ok "mc-route.sh uses the helper" || bad "mc-route.sh missing helper"
# mc-route.sh reads the department list through _api BEFORE the ingest POST; both need the Host.
for f in scripts/mc-route.sh scripts/apply-routing-fix.sh scripts/apply-fleet-standards.sh; do
  awk '/^_api\(\) \{/,/^\}/' "$REPO/$f" | grep -q 'Host: \$_LB_HOST' && ok "$f: _api reads carry the Host" || bad "$f: _api sends no Host"
  grep -q 'skills/shared-utils' "$REPO/$f" && ok "$f: stamped copy finds the installed helper" || bad "$f: stamped copy cannot find the helper"
done
echo "Results: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
