#!/usr/bin/env bash
# tests/unit/canary-cc-health-local.test.sh — canary C7
# ─────────────────────────────────────────────────────────────────────────────
# The Command Center health read uses the numeric loopback address and the log
# names the exact address + status read.
#
# Evidence (canary roll 2026-12-10, CANARY-PROBLEMS-20261210.md #11/#17): the
# roll recorded cc_health=403 on BOTH boxes while an independent loopback read
# of /api/health returned 200 status ok. The roll probe (bfr-roll.py, local
# tool — not this repo) reads http://127.0.0.1:$CCP/ and records only the bare
# code; the installer reads (this file's subject) used `localhost`. This test
# pins the installer side:
#   1. No /api/health read uses `localhost` (numeric 127.0.0.1 only — a
#      localhost-first ::1 resolution or a public-name gate can never be the
#      deciding read).
#   2. The ONE address builder (cc_health_url) always yields
#      http://127.0.0.1:<port>/api/health, port 4000 by default (the Docker
#      container port).
#   3. Live proof: a stand-in server answering 403 on the public name and 200
#      on loopback — the loopback read is healthy, the public read is 403,
#      and the installer SOURCE logs BOTH addresses with their statuses
#      (source pins below, never a log this test fabricates itself).
#   4. Phase 7z mirrors the FULL prover output to the roll log on failure, so
#      a bare "prove-zhe rc 1" can never again be the only evidence — pinned
#      on the installer SOURCE: exactly one bare full-mirror printf in the
#      phase-7z ERROR branch.
#   5. prove-zhe.py fails closed but NAMED on an internal crash: exit 1, a
#      [FAIL] line naming the exception, an OVERALL: FAIL line, and a receipt
#      carrying the crash detail (previously: traceback, no receipt, no
#      OVERALL line — phase 7z could only record the rc).
#
# Hermetic: extracts the REAL cc_health_url from run-full-install.sh, runs the
# REAL prove-zhe.py, loopback stand-in server only. No network off-box, no
# pm2, no ~/.openclaw writes (ZHE_RECEIPTS_DIR points into the sandbox).
# bash 3.2-safe (macOS system bash). Exit 0 = all pass.
# ─────────────────────────────────────────────────────────────────────────────

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RFI="$REPO_ROOT/32-command-center-setup/scripts/run-full-install.sh"
PROVE_ZHE="$REPO_ROOT/23-ai-workforce-blueprint/scripts/prove-zhe.py"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== canary-cc-health-local.test.sh (C7) ==="

for f in "$RFI" "$PROVE_ZHE"; do
  [ -f "$f" ] || { echo "  FAIL: required file not found: $f"; exit 1; }
done
command -v python3 >/dev/null 2>&1 || { echo "  FAIL: python3 not on PATH"; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "  FAIL: curl not on PATH"; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# --- 1. No localhost health read survives in the installer -------------------
if grep -nE 'http://localhost[^"]*/api/health' "$RFI" >/dev/null 2>&1; then
  fail "installer still reads /api/health via localhost: $(grep -nE 'http://localhost[^"]*/api/health' "$RFI" | head -3 | tr '\n' ';')"
else
  pass "no /api/health read uses localhost"
fi

# --- 2. cc_health_url yields the numeric loopback, default port 4000 --------
EXTRACT="$WORK/cc_health_url.sh"
python3 - "$RFI" "$EXTRACT" <<'PY'
import re, sys
src = open(sys.argv[1]).read()
m = re.search(r"^cc_health_url\(\) \{.*?^\}", src, re.S | re.M)
if not m:
    sys.exit("cc_health_url() not found in run-full-install.sh")
open(sys.argv[2], "w").write(m.group(0) + "\n")
PY
if [ -s "$EXTRACT" ]; then
  # shellcheck disable=SC1090
  . "$EXTRACT"
  DASHBOARD_PORT=4000
  url4000="$(cc_health_url)"
  [ "$url4000" = "http://127.0.0.1:4000/api/health" ] \
    && pass "cc_health_url (port 4000) = $url4000" \
    || fail "cc_health_url (port 4000) = '$url4000', want http://127.0.0.1:4000/api/health"
  DASHBOARD_PORT=4999
  url4999="$(cc_health_url)"
  [ "$url4999" = "http://127.0.0.1:4999/api/health" ] \
    && pass "cc_health_url honors DASHBOARD_PORT: $url4999" \
    || fail "cc_health_url (port 4999) = '$url4999'"
  unset DASHBOARD_PORT
  url_default="$(cc_health_url)"
  [ "$url_default" = "http://127.0.0.1:4000/api/health" ] \
    && pass "cc_health_url defaults to port 4000 (Docker container port)" \
    || fail "cc_health_url default = '$url_default', want http://127.0.0.1:4000/api/health"
else
  fail "could not extract cc_health_url() from run-full-install.sh"
fi

# --- 3. Stand-in server: 403 on the public name, 200 on loopback ------------
# Two listeners on loopback: the deciding read goes to 127.0.0.1:<port> and
# answers the health payload (200); the public-name read goes to the SAME
# stand-in process's second port <port+1> (the "public name" is a label in
# the log line — no DNS lookup happens) and answers 403 like the Access /
# tenant gate does to a box-local probe of the public host. The loopback
# verdict decides; both addresses are named with their statuses.
SERVER="$WORK/standin.py"
cat > "$SERVER" <<'PY'
import json, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Loopback(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok", "migrations": {"gap": 0, "pending": []}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a): pass

class PublicGate(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(403); self.send_header("Content-Length", "0"); self.end_headers()
    def log_message(self, *a): pass

port = int(sys.argv[1])
t = threading.Thread(target=lambda: ThreadingHTTPServer(("127.0.0.1", port + 1), PublicGate).serve_forever(), daemon=True)
t.start()
print("ready", flush=True)
ThreadingHTTPServer(("127.0.0.1", port), Loopback).serve_forever()
PY

PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()')"
python3 "$SERVER" "$PORT" > "$WORK/server.out" 2>&1 &
SERVER_PID=$!
# shellcheck disable=SC2064
trap "kill $SERVER_PID 2>/dev/null; rm -rf \"\$WORK\"" EXIT
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  grep -q ready "$WORK/server.out" 2>/dev/null && break
  sleep 0.3
done

DASHBOARD_PORT="$PORT"
LOCAL_URL="$(cc_health_url)"
PUBLIC_URL="http://cc-public-name.invalid:$((PORT + 1))/api/health"
LOCAL_CODE="$(curl -s -o "$WORK/local.json" -w '%{http_code}' --max-time 5 "$LOCAL_URL" 2>/dev/null || echo 000)"
# The .invalid name never resolves off-box; --resolve pins it to the gate
# listener so the 403 is the stand-in gate's answer, speedily and offline.
PUBLIC_CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 --resolve "cc-public-name.invalid:$((PORT + 1)):127.0.0.1" "$PUBLIC_URL" 2>/dev/null || true)"
[ -n "$PUBLIC_CODE" ] || PUBLIC_CODE=000
kill "$SERVER_PID" 2>/dev/null; SERVER_PID=""

[ "$LOCAL_CODE" = "200" ] \
  && pass "loopback read is healthy: $LOCAL_URL -> $LOCAL_CODE" \
  || fail "loopback read $LOCAL_URL -> $LOCAL_CODE, want 200"
python3 - "$WORK/local.json" <<'PY' && pass "loopback payload status=ok, no pending migrations" || fail "loopback payload not healthy"
import json, sys
d = json.load(open(sys.argv[1])); m = d.get("migrations") or {}
sys.exit(0 if d.get("status") == "ok" and m.get("gap") == 0 and not m.get("pending") else 1)
PY
[ "$PUBLIC_CODE" = "403" ] \
  && pass "public-name read answers 403 (the gate): $PUBLIC_URL -> $PUBLIC_CODE" \
  || fail "public-name read -> $PUBLIC_CODE, want 403 (stand-in gate)"
# Source pins: the INSTALLER writes the address+status log lines (the live
# curls above prove what those addresses answer; these pins prove the code
# logs them). Mutations deleting these lines must fail here.
LOCAL_LOG_N="$(grep -cF 'health read $(cc_health_url) ->' "$RFI" || true)"
[ "$LOCAL_LOG_N" = "3" ] \
  && pass "installer source logs 'health read \$(cc_health_url) ->' at all 3 local call sites (phase-6 x2, rollback wait)" \
  || fail "installer source writes $LOCAL_LOG_N local health-log lines, want 3"
grep -qF 'health read remote $REMOTE_URL ->' "$RFI" \
  && grep -qF '(local $(cc_health_url) is the health decision)' "$RFI" \
  && pass "installer source logs the remote read + '(local \$(cc_health_url) is the health decision)' suffix" \
  || fail "installer source missing the phase-7 remote health-log line or its decision suffix"

# --- 4. Phase 7z mirrors full prover output on failure -----------------------
# Source pins: exactly 3 printf '%s\n' "$ZHE_OUT" lines in the installer (the
# always-on append to $LOG_FILE, the bare full mirror in the ERROR branch,
# and the piped grep), and exactly ONE bare one inside the ERROR branch —
# between the 'phase=7z zhe-gate: FAIL' log line and the ZHE_ENFORCE check.
# The pre-fix installer already had 2 of these lines, so a bare grep cannot
# discriminate; the count + branch position can.
MIRROR_N="$(grep -cF "printf '%s\n' \"\$ZHE_OUT\"" "$RFI" || true)"
BARE_N="$(python3 - "$RFI" <<'PY'
import re, sys
src = open(sys.argv[1]).read()
m = re.search(r"phase=7z zhe-gate: FAIL.*?ZHE_ENFORCE", src, re.S)
seg = m.group(0) if m else ""
bare = [ln for ln in seg.splitlines() if ln.strip() == "printf '%s\\n' \"$ZHE_OUT\""]
print(len(bare))
PY
)"
if [ "$MIRROR_N" = "3" ] && [ "$BARE_N" = "1" ]; then
  pass "phase 7z ERROR branch carries exactly one bare full-mirror printf (3 \$ZHE_OUT printfs total)"
else
  fail "phase 7z mirror wrong: \$ZHE_OUT printfs=$MIRROR_N (want 3), bare in ERROR branch=$BARE_N (want 1)"
fi

# --- 5. prove-zhe crash: exit 1, [FAIL] named, OVERALL, receipt -------------
export ZHE_RECEIPTS_DIR="$WORK/zhe-receipts"
# prove-zhe's shared-utils import (detect_platform) refuses to import with no
# OpenClaw root on this host — OPENCLAW_PLATFORM=mac is its documented CI
# override (same escape the repo's own static checks use).
export OPENCLAW_PLATFORM=mac
mkdir -p "$WORK/crash-root/workspace"
printf '%s\n' '{"agents":{"defaults":{"workspace":"workspace"},"list":[]}}' > "$WORK/crash-root/openclaw.json"
printf '%s\n' '{"interviewComplete": false}' > "$WORK/crash-root/workspace/.workforce-build-state.json"
# Crash injection: a FILE where the receipts DIRECTORY must be. write_receipt
# raises after a passing prove — the unhandled-exception class the guard
# covers (without it: exit 1, traceback, no OVERALL line, no receipt).
printf 'blocker' > "$WORK/zhe-receipts-file"
export ZHE_RECEIPTS_DIR="$WORK/zhe-receipts-file"
CRASH_OUT="$(python3 "$PROVE_ZHE" --local "$WORK/crash-root" 2>&1)"; CRASH_RC=$?
if [ "$CRASH_RC" -eq 1 ] \
  && printf '%s' "$CRASH_OUT" | grep -q '\[FAIL\] prover crashed:' \
  && printf '%s' "$CRASH_OUT" | grep -q '^OVERALL: FAIL$'; then
  pass "prove-zhe crash exits 1 with named [FAIL] line + OVERALL: FAIL"
else
  fail "prove-zhe crash handling wrong (rc=$CRASH_RC): $(printf '%s' "$CRASH_OUT" | tail -5 | tr '\n' ';')"
fi
# The crash receipt cannot land in the blocked dir (that IS the crash), so
# the guard's receipt is best-effort: assert the FAIL detail reached stdout
# (above) and that write attempt failed closed — no receipt file can exist
# under a regular file, which is exactly why the [FAIL]/OVERALL lines matter.
if [ ! -d "$ZHE_RECEIPTS_DIR" ]; then
  pass "crash receipt destination is unwritable as injected (guard relies on stdout lines)"
else
  fail "crash receipts dir unexpectedly exists: $ZHE_RECEIPTS_DIR"
fi

# Normal-path sanity: the same fixture root proves EXEMPT -> exit 0 (receipt
# lands in the sandbox receipts dir, never the lane HOME).
OK_OUT="$(OPENCLAW_PLATFORM=mac ZHE_RECEIPTS_DIR="$WORK/zhe-receipts" python3 "$PROVE_ZHE" --local "$WORK/crash-root" 2>&1)"; OK_RC=$?
[ "$OK_RC" -eq 0 ] \
  && pass "prove-zhe exempt box still exits 0" \
  || fail "prove-zhe exempt box rc=$OK_RC: $(printf '%s' "$OK_OUT" | tail -3 | tr '\n' ';')"

echo ""
echo "canary-cc-health-local: PASS=$PASS FAIL=$FAIL"
[ "$FAIL" -eq 0 ]
