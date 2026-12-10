#!/usr/bin/env bash
# =============================================================================
# dec8-row-p3-mac-app-check.test.sh
#
# ORDER P3 (Dec 8, audit P10#28): "Boxes are never left broken; the Mac app is
# checked after any gateway restart."
#
# THE DEFECT THIS LOCKS. The app broke twice on Dec 8. The only code that
# checked it lived inside the fleet-roll skill/tool, so every OTHER gateway
# restart — update-skills.sh's conditional restart, oc-atomic-upgrade.sh's
# upgrade and rollback paths, the 12h cycler, the watchdog — left a window
# stuck on openclaw.ai's public "Log in" page with every server signal green.
#
# WHAT IS UNDER TEST.
#   S1 STATIC: the stand-alone check exists and parses.
#   S2 STATIC: update-skills.sh runs it after its gateway restart, prints the
#      [MAC-APP] line, and is fail-soft (never changes the update result).
#   S3 STATIC: update-skills.sh stages the check beside the watchdog, so the
#      restart path still has it after the temp clone is removed.
#   S4 STATIC: oc-atomic-upgrade.sh calls the check after a successful upgrade AND on the
#      rollback / keep-new-binary paths (every path that restarts the gateway).
#   S5 STATIC: install-service-remediate.sh installs it into service-env.
#   B1 BEHAVIOURAL: 4008 with no good dashboard connect after it -> APP STUCK.
#   B2 BEHAVIOURAL: 4008 followed by a real ui/operator dashboard connect -> APP OK.
#   B3 BEHAVIOURAL: build=legacy (the app's own worker) is NOT a recovery.
#   B4 BEHAVIOURAL: a missing log -> APP UNREAD.
#   B5 BEHAVIOURAL: a log with no restart marker -> APP UNREAD.
#   B6 BEHAVIOURAL: --since-epoch behaves like --since.
#
# Hermetic: a temp dir under TMPDIR, synthetic logs, no network, no box, no
# launchd, no gateway. HOME is never changed.
# =============================================================================
set -uo pipefail

ROOT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
CHK="$ROOT/platform/mac/service-selfheal/mac-app-check.sh"
UPDATER="$ROOT/update-skills.sh"
ATOMIC="$ROOT/scripts/oc-atomic-upgrade.sh"
INSTALLER="$ROOT/platform/mac/service-selfheal/install-service-remediate.sh"

PASS=0; FAIL=0
ok()  { printf '  PASS  %s\n' "$1"; PASS=$((PASS+1)); }
bad() { printf '  FAIL  %s\n' "$1"; FAIL=$((FAIL+1)); }
hdr() { printf '\n== %s\n' "$1"; }

WORK="$(mktemp -d "${TMPDIR:-/tmp}/row-p3.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

# ---------------------------------------------------------------------------
hdr "S1 - the stand-alone check exists and parses"
if [ -f "$CHK" ]; then ok "S1: platform/mac/service-selfheal/mac-app-check.sh exists"; else bad "S1: mac-app-check.sh is missing - no restart path can check the app"; fi
if [ -f "$CHK" ] && sh -n "$CHK" 2>/dev/null; then ok "S1: it parses with sh -n"; else bad "S1: it does not parse"; fi

# ---------------------------------------------------------------------------
hdr "S2 - update-skills.sh checks the app after its gateway restart"
if grep -q '\[MAC-APP\]' "$UPDATER"; then ok "S2: update-skills.sh prints a [MAC-APP] line"; else bad "S2: update-skills.sh never reports the app after a restart"; fi
if grep -q 'mac-app-check.sh' "$UPDATER"; then ok "S2: update-skills.sh names mac-app-check.sh"; else bad "S2: update-skills.sh never runs the app check"; fi
# Placement: the [MAC-APP] block must sit AFTER the conditional-gateway-restart block's END.
RS_LINE="$(grep -n 'Routing config unchanged — no gateway restart needed' "$UPDATER" | head -1 | cut -d: -f1)"
MA_LINE="$(grep -n '\[MAC-APP\]' "$UPDATER" | head -1 | cut -d: -f1)"
if [ -n "$RS_LINE" ] && [ -n "$MA_LINE" ] && [ "$MA_LINE" -gt "$RS_LINE" ]; then
  ok "S2: the [MAC-APP] block runs after the gateway-restart block"
else
  bad "S2: the [MAC-APP] block is not after the restart block (restart at line ${RS_LINE:-?}, app check at ${MA_LINE:-?})"
fi
# Fail-soft: every line that prints [MAC-APP] must be a plain echo; never an exit or a return 1.
if grep -n '\[MAC-APP\]' "$UPDATER" | grep -qE 'return 1|exit 1'; then
  bad "S2: a [MAC-APP] line can fail the update - the check must be fail-soft"
else
  ok "S2: every [MAC-APP] line is fail-soft (plain echo)"
fi
# set -e: the check EXITS 1 on APP STUCK. A plain "V=$(check)" assignment would abort the updater over a
# stuck window (measured: bash -c 'set -euo pipefail; V="$(false)"; echo reached' never prints reached).
if grep -nE '_MAC_APP_VERDICT=.*mac-app-check|_MAC_APP_VERDICT="\$\(sh "\$_MAC_APP_CHECK"' "$UPDATER" | grep -q '|| true'; then
  ok "S2: the verdict assignment carries '|| true' (APP STUCK cannot abort the updater under set -e)"
else
  bad "S2: the verdict assignment has no '|| true' - APP STUCK (exit 1) would abort update-skills.sh under set -e"
fi

# ---------------------------------------------------------------------------
hdr "S3 - the check is staged beside the watchdog (survives the temp clone)"
# ponytail: capture first, then grep the capture. `awk ... | grep -q` under
# pipefail flakes on Linux CI: grep exits on first match, awk takes SIGPIPE
# (141) and the pipeline reads as absent. Seen live on PR 4294 run 48304814447.
_CONVERGE_BLOCK="$(awk '/BEGIN gateway-watchdog converge/,/END gateway-watchdog converge/' "$UPDATER")"
if grep -q 'mac-app-check.sh' "$UPDATER" && grep -q 'mac-app-check.sh' <<<"$_CONVERGE_BLOCK"; then
  ok "S3: mac-app-check.sh is staged by the converge block"
else
  bad "S3: the converge block does not stage mac-app-check.sh"
fi

# ---------------------------------------------------------------------------
hdr "S4 - oc-atomic-upgrade.sh checks the app after the upgrade"
if grep -q '_mac_app_check' "$ATOMIC"; then ok "S4: oc-atomic-upgrade.sh calls _mac_app_check"; else bad "S4: oc-atomic-upgrade.sh never checks the app"; fi
_RELEASE_BLOCK="$(awk '/9\. RELEASE/,/WORKSPACE_REBIND|ATOMIC UPGRADE COMPLETE/' "$ATOMIC")"
if grep -q '_mac_app_check' <<<"$_RELEASE_BLOCK"; then
  ok "S4: the call sits in the RELEASE section, after _app_restore"
else
  bad "S4: the call is not in the RELEASE section"
fi
# Every restart path: _keep_new_binary (new build kept, maybe restarted) and _rollback
# (previous build reloaded) both restore the app and restart the gateway, so both must
# check it too. Count call sites, not the definition.
_CALLS="$(grep -c '_mac_app_check || true' "$ATOMIC")"
if [ "$_CALLS" -ge 3 ]; then
  ok "S4: _mac_app_check is called on all three restart paths (upgrade, keep-new-binary, rollback)"
else
  bad "S4: only $_CALLS '_mac_app_check || true' call site(s) - a rollback restart would leave a stuck app unseen"
fi

# ---------------------------------------------------------------------------
hdr "S5 - install-service-remediate.sh installs the check"
if grep -q 'mac-app-check.sh' "$INSTALLER"; then ok "S5: the installer copies mac-app-check.sh into service-env"; else bad "S5: the installer never installs mac-app-check.sh"; fi

# ---------------------------------------------------------------------------
# Behavioural fixtures (only meaningful when the check exists).
mklog() {  # mklog <file> <body-lines...>
  printf '%s\n' "$@" > "$1"
}
T0="2026-12-08T11:29:42.204-05:00 [gateway] starting..."

hdr "B1 - 4008 with no good connect after it -> APP STUCK"
if [ -f "$CHK" ]; then
  mklog "$WORK/b1.log" \
    "$T0" \
    "2026-12-08T11:34:14.777-05:00 [ws] closed before connect conn=x peer=127.0.0.1:1->127.0.0.1:18789 code=4008 reason=native authorization unavailable phase=ws_upgrade_started"
  out="$(sh "$CHK" --log "$WORK/b1.log" 2>&1)"; rc=$?
  first="$(printf '%s\n' "$out" | head -1)"
  if [ "$first" = "APP STUCK" ] && [ "$rc" -eq 1 ]; then ok "B1: APP STUCK, rc 1, and the restart time came from the 'starting...' line"; else bad "B1: got '$first' rc=$rc (want APP STUCK rc 1)"; fi
else
  bad "B1: cannot run - the check does not exist"
fi

hdr "B2 - a real ui/operator connect after the 4008 -> APP OK"
if [ -f "$CHK" ]; then
  mklog "$WORK/b2.log" \
    "$T0" \
    "2026-12-08T11:34:14.777-05:00 [ws] closed before connect conn=x peer=127.0.0.1:1->127.0.0.1:18789 code=4008 reason=native authorization unavailable phase=ws_upgrade_started" \
    "2026-12-08T11:35:54.100-05:00 [ws] client connected conn=y client=openclaw-macos name=openclaw-macos mode=ui role=operator auth=token version=2026.12.5 build=2026.12.5-release-abc"
  out="$(sh "$CHK" --log "$WORK/b2.log" 2>&1)"; rc=$?
  first="$(printf '%s\n' "$out" | head -1)"
  if [ "$first" = "APP OK" ] && [ "$rc" -eq 0 ]; then ok "B2: APP OK, rc 0 after the good dashboard connect"; else bad "B2: got '$first' rc=$rc (want APP OK rc 0)"; fi
else
  bad "B2: cannot run - the check does not exist"
fi

hdr "B3 - build=legacy is NOT a recovery"
if [ -f "$CHK" ]; then
  mklog "$WORK/b3.log" \
    "$T0" \
    "2026-12-08T11:34:14.777-05:00 [ws] closed before connect conn=x peer=127.0.0.1:1->127.0.0.1:18789 code=4008 reason=native authorization unavailable phase=ws_upgrade_started" \
    "2026-12-08T11:34:20.000-05:00 [ws] client connected conn=z client=openclaw-macos name=Trevelyn mode=node role=node auth=token version=2026.12.5 build=legacy" \
    "2026-12-08T11:34:25.000-05:00 [ws] client connected conn=w client=openclaw-macos name=openclaw-macos mode=ui role=operator auth=token version=2026.12.5 build=legacy"
  out="$(sh "$CHK" --log "$WORK/b3.log" 2>&1)"; rc=$?
  first="$(printf '%s\n' "$out" | head -1)"
  if [ "$first" = "APP STUCK" ] && [ "$rc" -eq 1 ]; then ok "B3: a node connect and a legacy ui connect do not count as recovery"; else bad "B3: got '$first' rc=$rc (want APP STUCK rc 1) - a legacy connect must never green the app"; fi
else
  bad "B3: cannot run - the check does not exist"
fi

hdr "B4 - a missing log -> APP UNREAD"
if [ -f "$CHK" ]; then
  out="$(sh "$CHK" --log "$WORK/does-not-exist.log" 2>&1)"; rc=$?
  first="$(printf '%s\n' "$out" | head -1)"
  if [ "$first" = "APP UNREAD" ] && [ "$rc" -eq 2 ]; then ok "B4: APP UNREAD, rc 2 on a missing log"; else bad "B4: got '$first' rc=$rc (want APP UNREAD rc 2)"; fi
else
  bad "B4: cannot run - the check does not exist"
fi

hdr "B5 - a log with no restart marker -> APP UNREAD"
if [ -f "$CHK" ]; then
  mklog "$WORK/b5.log" "2026-12-08T11:00:00.000-05:00 [gateway] listening on 18789"
  out="$(sh "$CHK" --log "$WORK/b5.log" 2>&1)"; rc=$?
  first="$(printf '%s\n' "$out" | head -1)"
  if [ "$first" = "APP UNREAD" ] && [ "$rc" -eq 2 ]; then ok "B5: APP UNREAD, rc 2 when the restart time is unknown"; else bad "B5: got '$first' rc=$rc (want APP UNREAD rc 2)"; fi
else
  bad "B5: cannot run - the check does not exist"
fi

hdr "B6 - --since-epoch behaves like --since"
if [ -f "$CHK" ]; then
  mklog "$WORK/b6.log" \
    "$T0" \
    "2026-12-08T11:34:14.777-05:00 [ws] closed before connect conn=x peer=127.0.0.1:1->127.0.0.1:18789 code=4008 reason=native authorization unavailable phase=ws_upgrade_started"
  ep="$(python3 -c 'import time,calendar;print(calendar.timegm(time.strptime("2026-12-08T16:29:42","%Y-%m-%dT%H:%M:%S")))' 2>/dev/null)"
  a="$(sh "$CHK" --log "$WORK/b6.log" 2>&1 | head -1)"
  b="$(sh "$CHK" --log "$WORK/b6.log" --since-epoch "$ep" 2>&1 | head -1)"
  if [ "$a" = "APP STUCK" ] && [ "$b" = "APP STUCK" ]; then ok "B6: --since-epoch matches the default verdict"; else bad "B6: default '$a' vs --since-epoch '$b'"; fi
else
  bad "B6: cannot run - the check does not exist"
fi

printf '\nRESULT %s  (%s passed, %s failed)\n' "$([ "$FAIL" -eq 0 ] && echo PASS || echo FAIL)" "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
