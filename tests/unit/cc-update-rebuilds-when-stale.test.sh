#!/usr/bin/env bash
# cc-update-rebuilds-when-stale.test.sh - an update must rebuild the Command
# Center whenever its served build does not match the checkout, even when the
# checkout HEAD is already current (the code was pulled earlier, never built).
#
# THE BUG (operator Mac mini roll fleet-roll-20261206T123337Z-bfr): HEAD already
# contained the pinned release, so cc_route_update_through_canonical_path took
# the CC_AT_PIN early return, only stamped commandCenterBuildFresh=false and
# never rebuilt; the run ended done-degraded (ccBuildFresh(6)) on a 3-week-old
# build. Also: with no pin, the CC dir defaulted to projects/command-center
# although the real checkout (and the pm2 cwd) was projects/mission-control.
set -uo pipefail
P="[cc-update-rebuilds-when-stale]"; PASS=0; FAIL=0
pass() { PASS=$((PASS+1)); echo "$P PASS: $*"; }
fail() { FAIL=$((FAIL+1)); echo "$P FAIL: $*" >&2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RFI="$ROOT/32-command-center-setup/scripts/run-full-install.sh"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
command -v jq >/dev/null 2>&1 || { echo "$P FATAL: jq not on PATH" >&2; exit 1; }

for fn in _cc_mtime _cc_resolve_bash4 cc_route_update_through_canonical_path cc_live_health_ok \
          cc_served_build_current cc_discover_dashboard_dir; do
  awk -v f="$fn" '$0 ~ "^"f"\\(\\)" {p=1} p{print} p&&/^}$/{exit}' "$RFI" >> "$TMP/fn.sh"
  grep -q "^$fn()" "$TMP/fn.sh" || { echo "$P FATAL: $fn not found in $RFI" >&2; exit 1; }
done

mkdir -p "$TMP/bin" "$TMP/app/scripts/lib"
cat > "$TMP/bin/curl" <<'SH'
#!/bin/sh
case " $* " in *" -w "*) printf %s 200; exit 0 ;; esac
printf %s '{"status":"ok","migrations":{"pending":[],"gap":0}}'
SH
chmod +x "$TMP/bin/curl"
# build-inventory: VERIFIED only once update.sh has "rebuilt" (marker file).
cat > "$TMP/app/scripts/lib/build-inventory.sh" <<'SH'
#!/bin/sh
[ -f "$2/.rebuilt" ]
SH

run() { # run <update.sh body> [RUN_AT_PIN] -> sets RC, state in $TMP/state.json
  printf '#!/usr/bin/env bash\n%s\n' "$1" > "$TMP/app/update.sh"
  rm -rf "$TMP/app/.next" "$TMP/app/.rebuilt" "$TMP/app/update-ran"; mkdir -p "$TMP/app/.next"
  touch -t 202001010000 "$TMP/app/.next/BUILD_ID"
  echo '{}' > "$TMP/state.json"
  : > "$TMP/log"; PATH="$TMP/bin:$PATH" DASHBOARD_DIR="$TMP/app" DASHBOARD_PORT=1 STATE_FILE="$TMP/state.json" \
    LOG_FILE="$TMP/log" CC_PM2_NAME=x CC_AT_PIN="${2:-1}" bash -c '
      log() { echo "$1 $2" >> "$LOG_FILE"; }
      state_set() { local t; t="$(mktemp)"; jq "$1" "$STATE_FILE" > "$t" && mv "$t" "$STATE_FILE"; }
      source "$1"; cc_route_update_through_canonical_path' _ "$TMP/fn.sh" >/dev/null 2>&1
  RC=$?
}

GOOD='cd "$CC_APP_DIR"; touch update-ran; sleep 1; touch .next/BUILD_ID .rebuilt'
BAD='cd "$CC_APP_DIR"; touch update-ran; exit 1'

# 1. HEAD current (AT_PIN) but served build stale -> the rebuild MUST run and succeed.
run "$GOOD" 1
[[ -e "$TMP/app/update-ran" ]] && pass "AT_PIN + stale served build -> the rebuild ran" \
  || fail "AT_PIN + stale served build did not rebuild"
[[ "$RC" -eq 0 && "$(jq -r .commandCenterBuildFresh "$TMP/state.json")" == true ]] \
  && pass "AT_PIN + stale build -> rebuilt, rc=0, commandCenterBuildFresh=true" \
  || fail "after rebuild rc=$RC state=$(jq -c . "$TMP/state.json")"

# 2. HEAD current and served build already verifies -> no rebuild, rc=0.
printf '#!/bin/sh\nexit 0\n' > "$TMP/app/scripts/lib/build-inventory.sh"
run "$GOOD" 1
[[ ! -e "$TMP/app/update-ran" && "$RC" -eq 0 ]] \
  && pass "AT_PIN + served build verified -> no rebuild, rc=0" \
  || fail "verified build was rebuilt or failed (rc=$RC)"
printf '#!/bin/sh\n[ -f "$2/.rebuilt" ]\n' > "$TMP/app/scripts/lib/build-inventory.sh"

# 3. Stale build and the rebuild FAILS -> non-zero, never a quiet done-degraded.
run "$BAD" 1
[[ "$RC" -ne 0 && "$(jq -r .commandCenterBuildFresh "$TMP/state.json")" == false ]] \
  && pass "AT_PIN + stale build + failed rebuild -> rc=$RC (failure), BuildFresh=false" \
  || fail "failed rebuild was not a failure: rc=$RC state=$(jq -c . "$TMP/state.json")"

# 4. Not at pin, rebuild fails and build unproven -> non-zero.
run "$BAD" 0
[[ "$RC" -ne 0 ]] && pass "code changed + failed rebuild -> rc=$RC (failure)" \
  || fail "code changed + failed rebuild returned 0"

# 5. App dir discovery: no pin, pm2 cwd wins, then known roots.
mkdir -p "$TMP/home/projects/mission-control" "$TMP/pmcwd"
touch "$TMP/home/projects/mission-control/package.json" "$TMP/pmcwd/package.json"
got="$(HOME="$TMP/home" PATH="/usr/bin:/bin" bash -c 'source "$1"; cc_discover_dashboard_dir' _ "$TMP/fn.sh")"
[[ "$got" == "$TMP/home/projects/mission-control" ]] \
  && pass "no pin, no pm2 -> known root projects/mission-control (has package.json)" \
  || fail "discovery returned '$got'"
printf '#!/bin/sh\necho "[{\\"name\\":\\"blackceo-command-center\\",\\"pm2_env\\":{\\"pm_cwd\\":\\"%s\\"}}]"\n' "$TMP/pmcwd" > "$TMP/bin/pm2"; chmod +x "$TMP/bin/pm2"
got="$(HOME="$TMP/home" PATH="$TMP/bin:/usr/bin:/bin" bash -c 'source "$1"; cc_discover_dashboard_dir' _ "$TMP/fn.sh")"
[[ "$got" == "$TMP/pmcwd" ]] && pass "pm2 app cwd wins over known roots" || fail "pm2 discovery returned '$got'"
got="$(HOME="$TMP/empty" PATH="/usr/bin:/bin" bash -c 'source "$1"; cc_discover_dashboard_dir' _ "$TMP/fn.sh")"
[[ "$got" == "$TMP/empty/projects/command-center" ]] && pass "nothing found -> historical default" || fail "default returned '$got'"

echo "$P Results: $PASS passed, $FAIL failed"
[[ $FAIL -eq 0 ]]
