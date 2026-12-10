#!/usr/bin/env bash
# WS24-d: the candidate copy of ensure-cc-access.sh (Cloudflare Access job).
# Order H3 / addendum 24-d. The live file the 30-minute launchd job runs
# (~/.claude/state/council-elders/install/skill/77-council-of-wise-elders/scripts/
# ensure-cc-access.sh) is an October 25 copy with no interview-path bypass. The
# candidate is Onboarding main's copy, which carries BYPASS_PATHS and the
# CC_BYPASS plan. Installing it is Part D line 1 (Trevor's word) and is NOT done
# by this unit or this test.
#
#   bash tests/unit/dec8-ws24-d-ensure-cc-access.test.sh    (exit 0 = all PASS)
#
# Fails on main: working/dec8-ws24/24-d/ensure-cc-access.sh does not exist there.
# No real Cloudflare call is possible: CF_API_BASE points at the repo's own
# fake-cloudflare-api.py on an ephemeral loopback port, and the state dir, emails
# file and HOME-equivalent receipts all live under $TMPDIR.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
CANDIDATE="$ROOT/working/dec8-ws24/24-d/ensure-cc-access.sh"
SKILLCOPY="$ROOT/77-council-of-wise-elders/scripts/ensure-cc-access.sh"
FAKE="$ROOT/77-council-of-wise-elders/scripts/tests/fake-cloudflare-api.py"
# The script sources ../../shared-utils/cc-tunnel-ingress.sh relative to its own
# location, so it is staged in the layout it is installed into:
#   <skillroot>/77-council-of-wise-elders/scripts/ensure-cc-access.sh
#   <skillroot>/shared-utils/cc-tunnel-ingress.sh
INGRESS="$ROOT/shared-utils/cc-tunnel-ingress.sh"

FAILS=0; N=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
check() { local d="$1"; shift; N=$((N + 1)); if "$@" >/dev/null 2>&1; then pass "$d"; else fail "$d"; fi; }

echo "== 0. candidate is present (fails on main)"
check "candidate exists at working/dec8-ws24/24-d/ensure-cc-access.sh" test -f "$CANDIDATE"
if [ ! -f "$CANDIDATE" ]; then
  echo
  echo "$FAILS of $N FAILED"
  exit 1
fi

echo "== 1. the candidate is Onboarding main's copy, with the bypass"
# Informational, never a gate: the byte identity is provenance recorded in the commit
# and proof file. What this unit must keep true forever is the CONTENT and BEHAVIOUR
# below, which do not break when skill 77 is edited for an unrelated reason.
if cmp -s "$CANDIDATE" "$SKILLCOPY"; then
  echo "INFO  candidate is byte-identical to 77-council-of-wise-elders/scripts/ensure-cc-access.sh"
else
  echo "INFO  candidate differs from today's skill copy on this branch (drift to check at install time)"
fi
check "candidate carries BYPASS_PATHS" grep -q 'BYPASS_PATHS=(' "$CANDIDATE"
check "candidate carries the CC_BYPASS output line" grep -q 'CC_BYPASS: ' "$CANDIDATE"
check "/bin/bash -n passes" /bin/bash -n "$CANDIDATE"

for t in jq python3 curl timeout; do
  command -v "$t" >/dev/null 2>&1 || { echo "missing $t" >&2; exit 3; }
done

# DRIVE ONLY: never fall back to /tmp. The caller sets TMPDIR inside the lane.
[ -n "${TMPDIR:-}" ] || { echo "TMPDIR is not set: set it to the lane tmp (drive only)" >&2; exit 3; }
WORK="$(mktemp -d "$TMPDIR/ws24d.XXXXXX")" || exit 3
FAKE_PID=""
stop_fake() { [ -z "$FAKE_PID" ] || { kill "$FAKE_PID" 2>/dev/null; wait "$FAKE_PID" 2>/dev/null; FAKE_PID=""; }; }
trap 'stop_fake; rm -rf "$WORK"' EXIT
mkdir -p "$WORK/out" "$WORK/tmp" "$WORK/state"
# Staged install layout the candidate runs from (see INGRESS above).
STAGE="$WORK/stage"
mkdir -p "$STAGE/77-council-of-wise-elders/scripts" "$STAGE/shared-utils"
cp "$CANDIDATE" "$STAGE/77-council-of-wise-elders/scripts/ensure-cc-access.sh"
cp "$INGRESS" "$STAGE/shared-utils/cc-tunnel-ingress.sh"
chmod +x "$STAGE/77-council-of-wise-elders/scripts/ensure-cc-access.sh"
TOKEN="qc-ws24d-TOKEN"
Z="zerohumanworkforce.com"
H="linkb.$Z"
OP="ops@cx-ws24d.example"
cat > "$WORK/emails.json" <<JSON
{"operator":["$OP"],"clients":{"linkb":["owner-linkb@cx-ws24d.example"]}}
JSON
# One proven Command Center host on a remote tunnel with a :4000 ingress rule, no app yet.
# Seed the document as a herestring: jq with no input reads an empty stdin and would
# emit nothing (the repo's own tests pass their fixture the same way).
SEED='{"token":"'"$TOKEN"'","account":"qc-acct","zone":{"id":"zone-real","name":"'"$Z"'"},"dns":[],"tunnels":{},"apps":[],"policies":{},"idps":[{"id":"idp-otp","type":"onetimepin","name":"otp"}],"fail":{}}'
jq -c --arg h "$H" --arg z "$Z" '
  .dns += [{id:"d-linkb",type:"CNAME",name:$h,content:"0123456789abcdef0123456789abcdef.cfargotunnel.com",proxied:true}]
  | .tunnels["0123456789abcdef0123456789abcdef"] =
      {source:"cloudflare",config:{ingress:[{hostname:$h,service:"http://localhost:4000"},{service:"http_status:404"}]}}' \
  <<<"$SEED" > "$WORK/fixture.json"
check "fixture written (jq seed is JSON)" bash -c '[ -s "$1" ] && jq -e . "$1"' _ "$WORK/fixture.json"

LOG="$WORK/log"; STATE="$WORK/state.json"; PF="$WORK/port"; : > "$LOG"
python3 -I "$FAKE" --fixture "$WORK/fixture.json" --log "$LOG" --port-file "$PF" --state-out "$STATE" &
FAKE_PID=$!
for i in $(seq 1 100); do [ -s "$PF" ] && break; sleep 0.05; done
PORT="$(cat "$PF" 2>/dev/null)"
check "fake Cloudflare API came up on loopback" test -n "$PORT"

echo "== 2. the candidate run WITHOUT --apply prints the CC_BYPASS plan and writes nothing"
timeout 120 env CF_API_BASE="http://127.0.0.1:$PORT/client/v4" COUNCIL_ACCESS_STATE_DIR="$WORK/state" \
    COUNCIL_CC_EMAILS_FILE="$WORK/emails.json" COUNCIL_CC_OPERATOR_EMAILS="" \
    COUNCIL_GHL_ENV_FILE="$WORK/no-ghl.env" COUNCIL_GHL_API_BASE="http://127.0.0.1:9" \
    CLOUDFLARE_API_TOKEN="$TOKEN" CLOUDFLARE_ACCOUNT_ID=qc-acct CLOUDFLARE_ZONE_ID=wrong-zone \
    COUNCIL_ACCESS_ENV_FILE=/nonexistent TMPDIR="$WORK/tmp" \
    "$STAGE/77-council-of-wise-elders/scripts/ensure-cc-access.sh" > "$WORK/out/dryrun.txt" 2>&1
RC=$?
check "dry run exits 0" test "$RC" = 0
check "prints CC_BYPASS: $H PLANNED" grep -q "^CC_BYPASS: $H PLANNED" "$WORK/out/dryrun.txt"
check "no write reached the API (every request was a GET)" test "$(grep -Evc '^GET ' "$LOG")" = 0
check "no Access application exists after the dry run" test "$(jq -r '.apps | length' "$STATE")" = 0
check "the host's login app is only PLANNED, never created" grep -q "^CC_ACCESS: $H PLANNED" "$WORK/out/dryrun.txt"
check "the bypass counts line is printed" grep -q '^bypass: ' "$WORK/out/dryrun.txt"
check "the bypass covers all 12 interview-path URIs (6 paths, bare + /*)" grep -q 'for 12 path(s)' "$WORK/out/dryrun.txt"

echo "== 3. the stale October 25 file the job actually runs has no bypass (control)"
# The live file is not in this repository; when it is readable (operator box only), prove
# the gap this unit exists for. On CI and any other checkout this control is skipped.
LIVE="$HOME/.claude/state/council-elders/install/skill/77-council-of-wise-elders/scripts/ensure-cc-access.sh"
if [ -r "$LIVE" ]; then
  check "live copy on this machine lacks BYPASS_PATHS (the gap 24-d closes)" bash -c '! grep -q "BYPASS_PATHS" "$1"' _ "$LIVE"
else
  echo "SKIP  live copy not readable here (not the operator box) — control not applicable"
fi

echo
if [ "$FAILS" = 0 ]; then echo "ALL $N CHECKS PASSED"; else echo "$FAILS of $N FAILED"; fi
[ "$FAILS" = 0 ]
