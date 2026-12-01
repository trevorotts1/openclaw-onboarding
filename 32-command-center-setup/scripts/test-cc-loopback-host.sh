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

# Static wiring.
RFI="$REPO/32-command-center-setup/scripts/run-full-install.sh"
grep -q 'cc_loopback_host.py' "$RFI" && grep -q 'SOP_CONVERGE_ARGS+=(-H "Host: ' "$RFI" && ok "phase 6i converge carries the helper Host" || bad "phase 6i does not use the helper"
grep -q 'unverified_tenant_registration' "$RFI" && ok "phase 6i names the 403 root cause" || bad "no 403-specific diagnosis"
grep -q 'cc_loopback_host.py' "$REPO/scripts/mc-route.sh" && ok "mc-route.sh uses the helper" || bad "mc-route.sh missing helper"
echo "Results: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
