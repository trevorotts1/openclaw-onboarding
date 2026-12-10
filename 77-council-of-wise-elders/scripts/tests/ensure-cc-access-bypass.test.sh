#!/usr/bin/env bash
# DEC6 LINK-B: the interview-path bypass application in scripts/ensure-cc-access.sh.
# Runs against a COPY of the fake Cloudflare service (fake-cloudflare-api.py) on an
# ephemeral loopback port, so no real Cloudflare call is possible.
#   bash scripts/tests/ensure-cc-access-bypass.test.sh      (exit 0 = all PASS)
#
# Asserts the unit's proof: dry run prints the plan and writes nothing; --apply creates
# the bypass app once; a second --apply creates nothing. Also asserts the whole-address
# login app is untouched and keeps its bare-host domain, and that an app already
# holding interview paths without a bypass is reported DRIFT, never duplicated.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/../ensure-cc-access.sh"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/cc-access-bypass.XXXXXX")"
# Hermetic HOME: delete only the folder mktemp just made, and only when it is
# non-empty and under the temp root. `trap '... rm -rf "$HOME"'` deleted the
# REAL home on 2026-12-07 whenever mktemp failed and HOME was never replaced.
TEST_HOME="$(mktemp -d "${TMPDIR:-/tmp}/cc-access-bypass-home.XXXXXX")"
export HOME="$TEST_HOME"
cp "$HERE/fake-cloudflare-api.py" "$WORK/fake-cloudflare-api.py"
mkdir -p "$WORK/out" "$WORK/tmp" "$WORK/state"
TOKEN="qc-bypass-TOKEN-456"
FAKE_PID=""; FAILS=0; N=0
stop_fake() { [ -z "$FAKE_PID" ] || { kill "$FAKE_PID" 2>/dev/null; wait "$FAKE_PID" 2>/dev/null; FAKE_PID=""; }; }
trap 'stop_fake; case "$TEST_HOME" in ""|/) ;; *) [ -d "$TEST_HOME" ] && rm -rf "$TEST_HOME" ;; esac; rm -rf "$WORK"' EXIT
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
check() { local d="$1"; shift; N=$((N + 1)); if "$@" >/dev/null 2>&1; then pass "$d"; else fail "$d"; fi; }

Z="zerohumanworkforce.com"
OP="ops@cx-bypass.example"
H="linkb.$Z"
for t in jq python3 curl timeout; do command -v "$t" >/dev/null 2>&1 || { echo "missing $t" >&2; exit 3; }; done

cat > "$WORK/emails.json" <<JSON
{"operator":["$OP"],"clients":{"linkb":["owner-linkb@cx-bypass.example"]}}
JSON

# One Command Center host on a remote tunnel with a :4000 ingress rule. app=1 adds a
# whole-address login app (the existing-app case); app=2 adds an app that already holds
# interview paths with an ALLOW policy (the drift case).
fixture() {  # [app]
  local out='{"token":"'"$TOKEN"'","account":"qc-acct","zone":{"id":"zone-real","name":"'"$Z"'"},"dns":[],"tunnels":{},"apps":[],"policies":{},"idps":[{"id":"idp-otp","type":"onetimepin","name":"otp"}],"fail":{}}'
  out="$(jq -c --arg h "$H" --arg z "$Z" '
    .dns += [{id:"d-linkb",type:"CNAME",name:$h,content:"0123456789abcdef0123456789abcdef.cfargotunnel.com",proxied:true}]
    | .tunnels["0123456789abcdef0123456789abcdef"] =
        {source:"cloudflare",config:{ingress:[{hostname:$h,service:"http://localhost:4000"},{service:"http_status:404"}]}}' <<<"$out")"
  case "${1:-}" in
    1) out="$(jq -c --arg h "$H" --arg z "$Z" --arg op "$OP" '
         .apps += [{id:"app-login",name:"Command Center - linkb",domain:$h,type:"self_hosted",session_duration:"720h"}]
         | .policies["app-login"] = [{id:"p-login",name:"Allowed users",decision:"allow",precedence:1,
             include:[{email:{email:$op}},{email:{email:"owner-linkb@cx-bypass.example"}}]}]' <<<"$out")" ;;
    2) out="$(jq -c --arg h "$H" --arg z "$Z" --arg op "$OP" '
         .apps += [{id:"app-hold",name:"x",domain:($h+"/interview"),type:"self_hosted",
             destinations:[{type:"public",uri:($h+"/interview")},{type:"public",uri:($h+"/interview/*")}]}]
         | .policies["app-hold"] = [{id:"p-hold",name:"Allowed users",decision:"allow",precedence:1,
             include:[{email:{email:$op}}]}]' <<<"$out")" ;;
    3) # this script's OWN bypass app from an earlier release: the six old paths only
       out="$(jq -c --arg h "$H" --arg z "$Z" --arg op "$OP" '
         .apps += [{id:"app-byp",name:"Interview bypass - linkb",domain:($h+"/interview"),type:"self_hosted",
             destinations:[
               {type:"public",uri:($h+"/interview")},{type:"public",uri:($h+"/interview/*")},
               {type:"public",uri:($h+"/onboarding")},{type:"public",uri:($h+"/onboarding/*")},
               {type:"public",uri:($h+"/owner-login")},{type:"public",uri:($h+"/owner-login/*")},
               {type:"public",uri:($h+"/api/interview")},{type:"public",uri:($h+"/api/interview/*")},
               {type:"public",uri:($h+"/api/auth")},{type:"public",uri:($h+"/api/auth/*")},
               {type:"public",uri:($h+"/_next")},{type:"public",uri:($h+"/_next/*")}]}]
         | .policies["app-byp"] = [{id:"p-byp",name:"Interview paths bypass",decision:"bypass",precedence:1,
             include:[{everyone:{}}]}]
         | .apps += [{id:"app-login",name:"Command Center - linkb",domain:$h,type:"self_hosted",session_duration:"720h"}]
         | .policies["app-login"] = [{id:"p-login",name:"Allowed users",decision:"allow",precedence:1,
             include:[{email:{email:$op}}]}]' <<<"$out")" ;;
  esac
  printf '%s\n' "$out"
}

start_fake() {
  stop_fake
  LOG="$WORK/log.$N.$RANDOM"; STATE="$WORK/state.$N.$RANDOM.json"; : > "$LOG"
  local pf="$WORK/port.$RANDOM"
  python3 -I "$WORK/fake-cloudflare-api.py" --fixture "$1" --log "$LOG" --port-file "$pf" --state-out "$STATE" &
  FAKE_PID=$!
  local i; for i in $(seq 1 100); do [ -s "$pf" ] && break; sleep 0.05; done
  PORT="$(cat "$pf")"
}
run_script() {
  OUT="$WORK/out/case.$N.$RANDOM"
  timeout 120 env CF_API_BASE="http://127.0.0.1:$PORT/client/v4" COUNCIL_ACCESS_STATE_DIR="$WORK/state" \
      COUNCIL_CC_EMAILS_FILE="$WORK/emails.json" COUNCIL_CC_OPERATOR_EMAILS="" \
      COUNCIL_GHL_ENV_FILE="$WORK/no-ghl.env" COUNCIL_GHL_API_BASE="http://127.0.0.1:9" \
      CLOUDFLARE_API_TOKEN="$TOKEN" CLOUDFLARE_ACCOUNT_ID=qc-acct CLOUDFLARE_ZONE_ID=wrong-zone \
      COUNCIL_ACCESS_ENV_FILE=/nonexistent TMPDIR="$WORK/tmp" "$SCRIPT" "$@" >"$OUT" 2>&1
  RC=$?
}
state() { jq -c "$1" "$STATE"; }
nonget() { grep -Evc '^GET ' "$LOG"; }
bypass_line() { grep -q "^CC_BYPASS: $H $1" "$OUT"; }
byp_apps() { state '[.apps[] | select((.domain // "") | startswith("'$H'/"))] | length'; }
byp_pols() { state '[.policies[][] | select(.decision == "bypass") | select([.include[]? | select(has("everyone"))] | length > 0)] | length'; }
login_domains() { state '[.apps[] | select((.domain // "") == "'$H'")] | length'; }

echo "== 1. syntax"
check "/bin/bash -n passes" /bin/bash -n "$SCRIPT"

echo "== 2. dry run: prints the plan, writes nothing"
fixture > "$WORK/f.json"; start_fake "$WORK/f.json"
run_script
check "dry-run exit 0" test "$RC" = 0
check "CC_BYPASS linkb PLANNED (the plan is printed)" bypass_line PLANNED
check "no write reached the API (GET only)" test "$(nonget)" = 0
check "no bypass app exists" test "$(byp_apps)" = 0
check "summary carries the bypass counts line" grep -q '^bypass: created=0 extended=0 already=0 planned=0 drift=0 failed=0$\|^bypass: created=0 extended=0 already=0 planned=1' "$OUT"

echo "== 3. --apply creates the bypass app exactly once"
start_fake "$WORK/f.json"
run_script --apply
check "apply exit 0" test "$RC" = 0
check "CC_BYPASS linkb CREATED" bypass_line CREATED
check "exactly one bypass app for the host" test "$(byp_apps)" = 1
check "one POST for the bypass app + one POST for the login app (2 writes)" test "$(nonget)" = 2
check "the bypass app is self_hosted, named 'Interview bypass - linkb'" test "$(state '.apps[] | select((.domain // "") | startswith("'$H'/")) | [.type,.name] | join("|")')" = '"self_hosted|Interview bypass - linkb"'
check "its public destinations cover every interview path, bare and with a wildcard" bash -c "test \"\$(jq -r '.apps[] | select((.domain // \"\") | startswith(\"'$H'/\")) | .destinations | map(select(.type==\"public\") | .uri) | sort | join(\",\")' '$STATE')\" = '$H/_next,$H/_next/*,$H/api/auth,$H/api/auth/*,$H/api/interview,$H/api/interview/*,$H/api/logo,$H/api/logo/*,$H/favicon.svg,$H/favicon.svg/*,$H/interview,$H/interview/*,$H/onboarding,$H/onboarding/*,$H/owner-login,$H/owner-login/*'"
check "its policy is bypass, everyone" test "$(byp_pols)" = 1
check "the whole-address login app is untouched: bare-host domain, allow policy, no bypass" bash -c "test \"$(login_domains)\" = 1 && test \"\$(jq -r '[.apps[] | select((.domain // \"\") == \"'$H'\")][0].id as \$id | .policies[\$id][0].decision' '$STATE')\" = allow && test \"\$(jq -r '[.apps[] | select((.domain // \"\") == \"'$H'\")][0].id as \$id | .policies[\$id][0].include | map(.email.email) | length' '$STATE')\" = 2"
check "the host's login app line is still CREATED" grep -q "^CC_ACCESS: $H CREATED" "$OUT"

echo "== 4. second --apply creates nothing"
cp "$STATE" "$WORK/after.json"; start_fake "$WORK/after.json"
run_script --apply
check "second run exit 0" test "$RC" = 0
check "second run sends zero writes" test "$(nonget)" = 0
check "CC_BYPASS linkb ALREADY_PRESENT" bypass_line ALREADY_PRESENT
check "still exactly one bypass app" test "$(byp_apps)" = 1

echo "== 5. an app already holding interview paths without a bypass: DRIFT, never duplicated"
fixture 2 > "$WORK/f2.json"; start_fake "$WORK/f2.json"
run_script --apply
check "CC_BYPASS linkb DRIFT" bypass_line DRIFT
check "no bypass app was created over the existing one" test "$(byp_apps)" = 1
check "the existing app's allow policy is untouched" test "$(state '.policies["app-hold"][0].decision')" = '"allow"'

echo "== 6. this script's own bypass app from an earlier release is EXTENDED, never replaced"
fixture 3 > "$WORK/f3.json"; start_fake "$WORK/f3.json"
run_script --apply
check "extend run exit 0" test "$RC" = 0
check "CC_BYPASS linkb EXTENDED" bypass_line EXTENDED
check "one PUT to the app, zero POSTs (no new app, no new policy)" bash -c "test \"\$(grep -cx 'PUT /client/v4/accounts/qc-acct/access/apps/app-byp' '$LOG')\" = 1 && test \"\$(grep -c '^POST ' '$LOG' || true)\" = 0"
check "still exactly one bypass app" test "$(byp_apps)" = 1
check "the two missing paths (bare and wildcard) were appended" bash -c "test \"\$(jq -r '.apps[] | select(.id==\"app-byp\") | .destinations | map(.uri) | map(select(startswith(\"'$H'/api/logo\") or startswith(\"'$H'/favicon.svg\"))) | length' '$STATE')\" = 4"
check "every old destination is still there, in the old order first" bash -c "test \"\$(jq -r '.apps[] | select(.id==\"app-byp\") | .destinations[0:12] | map(.uri) | join(\",\")' '$STATE')\" = '$H/interview,$H/interview/*,$H/onboarding,$H/onboarding/*,$H/owner-login,$H/owner-login/*,$H/api/interview,$H/api/interview/*,$H/api/auth,$H/api/auth/*,$H/_next,$H/_next/*'"
check "the bypass policy is untouched" test "$(byp_pols)" = 1
check "the whole-address login app is untouched" bash -c "test \"\$(jq -r '.apps[] | select(.id==\"app-login\") | [.domain,.name] | join(\"|\")' '$STATE')\" = '$H|Command Center - linkb' && test \"\$(jq -r '.policies[\"app-login\"][0].decision' '$STATE')\" = allow"
check "a second run after the extend creates nothing" bash -c "cp '$STATE' '$WORK/after3.json'"; start_fake "$WORK/after3.json"; run_script --apply
check "second run after extend: ALREADY_PRESENT" bypass_line ALREADY_PRESENT
check "second run after extend: zero writes" test "$(nonget)" = 0

echo
if [ "$FAILS" = 0 ]; then echo "ALL $N CHECKS PASSED"; else echo "$FAILS of $N FAILED"; fi
[ "$FAILS" = 0 ]
