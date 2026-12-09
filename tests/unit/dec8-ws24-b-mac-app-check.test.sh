#!/usr/bin/env bash
# WS24-b: mac-app-check.sh — the stand-alone Mac app check for AFTER ANY gateway restart.
#
# Order P3 (audit P10#28): "the app broke twice on December 8 and the check exists only inside rolls."
# The rule is the in-flight roll check's rule, unchanged (lanes/WS9 candidate bfr-roll.py APPLOG_SRC):
#   a code=4008 "native authorization unavailable" after the restart is STUCK unless a later
#   dashboard-window connect (client=openclaw-macos mode=ui role=operator build=<real build id>) follows.
#
#   bash tests/unit/dec8-ws24-b-mac-app-check.test.sh    (exit 0 = all PASS)
#
# Fails on main: working/dec8-ws24/24-b/mac-app-check.sh does not exist there.
# Everything is a fixture under $TMPDIR. The live gateway log is never read and nothing is installed.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
CAND="$ROOT/working/dec8-ws24/24-b/mac-app-check.sh"

FAILS=0; N=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
check() { local d="$1"; shift; N=$((N + 1)); if "$@" >/dev/null 2>&1; then pass "$d"; else fail "$d"; fi; }

echo "== 0. candidate is present (fails on main)"
check "candidate exists at working/dec8-ws24/24-b/mac-app-check.sh" test -f "$CAND"
if [ ! -f "$CAND" ]; then echo; echo "$FAILS of $N FAILED"; exit 1; fi
check "candidate parses (bash -n)" bash -n "$CAND"
check "candidate is executable" test -x "$CAND"

if [ -z "${TMPDIR:-}" ]; then
  fail "TMPDIR is set (Part 0A: this test never writes to \$HOME, /tmp or the repo)"
  echo; echo "$FAILS of $N FAILED"; exit 1
fi
T="$TMPDIR/ws24b-test"
rm -rf "$T"; mkdir -p "$T"

# The verdict the script prints, without running the window capture (--log-only = the log rule alone).
verdict() { "$CAND" --log-only "$@" 2>&1 | head -1; }
rc_of() { "$CAND" --log-only "$@" >/dev/null 2>&1; echo $?; }

# ---- fixtures: the EXACT real lines of 2026-12-08T17:12:30.803-05:00 and the 17:16:03.976-05:00 recovery ----
BAD='2026-12-08T17:12:30.803-05:00 [ws] closed before connect conn=775335ca peer=127.0.0.1:52050->127.0.0.1:18789 remote=127.0.0.1 fwd=n/a origin=http://127.0.0.1:18789 host=127.0.0.1:18789 ua=Mozilla/5.0 code=4008 reason=native authorization unavailable phase=ws_upgrade_started suppressed=5 durationMs=60 handshake=pending'
GOOD_UI='2026-12-08T17:16:03.976-05:00 [ws] client connected conn=e72696e0 client=openclaw-macos name=openclaw-macos mode=ui role=operator auth=token version=2026.12.5 platform=macOS 27.2.1 build=2026.12.5-release-7dea2a3e6a26 remote=127.0.0.1'
LEGACY_UI='2026-12-08T17:12:50.987-05:00 [ws] client connected conn=8a0c397a client=openclaw-macos name=Trevelyn’s Mac mini (2) mode=ui role=operator auth=token version=2026.12.5 platform=macOS 27.2.1 build=legacy remote=127.0.0.1'
CLI_LINE='2026-12-08T17:13:00.000-05:00 [ws] client connected conn=ccc client=cli name=cli mode=cli role=operator auth=token version=2026.12.5 platform=macos build=legacy remote=127.0.0.1'
START='2026-12-08T17:12:00.000-05:00 [gateway] starting...'

# ---- A. the four restart times of Dec 8, truncated to the moment of each 4008: STUCK ----
echo "== A. a 4008 with no good dashboard connect after it: STUCK (the four Dec 8 restart times)"
for pair in \
  "07:58:25.064|07:58:20" \
  "11:34:14.777|11:34:10" \
  "15:59:24.954|15:59:20" \
  "17:12:30.803|17:12:20" ; do
  stamp="2026-12-08T${pair%%|*}-05:00"; since="2026-12-08T${pair##*|}"
  name="stuck-${pair%%|*}"; name="${name//:/-}"
  { printf '%s\n' "$since.000-05:00 [gateway] starting..."
    printf '%s\n' "$BAD" | sed "s/2026-12-08T17:12:30.803-05:00/$stamp/"; } > "$T/$name.log"
  check "STUCK at restart-before $since" test "$(verdict --since "$since" --log "$T/$name.log")" = "APP STUCK"
  check "exit 1 at restart-before $since" test "$(rc_of --since "$since" --log "$T/$name.log")" = "1"
done

echo "== B. the same 4008 followed by a good dashboard connect: OK"
{ printf '%s\n' "$START" "$BAD" "$GOOD_UI"; } > "$T/good-after.log"
check "OK when the dashboard window connects again" test "$(verdict --since 2026-12-08T17:12:00 --log "$T/good-after.log")" = "APP OK"
check "exit 0 when the dashboard window connects again" test "$(rc_of --since 2026-12-08T17:12:00 --log "$T/good-after.log")" = "0"

echo "== C. what does NOT prove the window came back"
{ printf '%s\n' "$START" "$BAD" "$LEGACY_UI"; } > "$T/legacy-only.log"
check "the app's own native client (build=legacy) is not recovery: STUCK" test "$(verdict --since 2026-12-08T17:12:00 --log "$T/legacy-only.log")" = "APP STUCK"
{ printf '%s\n' "$START" "$BAD" "$CLI_LINE"; } > "$T/cli-only.log"
check "a later CLI connection is not recovery: STUCK" test "$(verdict --since 2026-12-08T17:12:00 --log "$T/cli-only.log")" = "APP STUCK"
{ printf '%s\n' "$START" "$GOOD_UI" "$BAD"; } > "$T/good-then-bad.log"
check "a good connect BEFORE the refusal does not count: STUCK" test "$(verdict --since 2026-12-08T17:12:00 --log "$T/good-then-bad.log")" = "APP STUCK"
{ printf '%s\n' "$(printf '%s' "$BAD" | sed 's/2026-12-08T17:12:30.803-05:00/2026-12-08T17:00:00.000-05:00/')" "$START"; } > "$T/before-restart.log"
check "a 4008 before --since is not this window's: OK" test "$(verdict --since 2026-12-08T17:12:00 --log "$T/before-restart.log")" = "APP OK"

echo "== D. UNREAD is never a pass"
check "a missing log is UNREAD" test "$(verdict --log "$T/not-there.log")" = "APP UNREAD"
check "a missing log exits 2" test "$(rc_of --log "$T/not-there.log")" = "2"
printf '%s\n' "2026-12-08T17:00:00.000-05:00 [gateway] hello" > "$T/no-marker.log"
check "a log with no restart marker is UNREAD" test "$(verdict --log "$T/no-marker.log")" = "APP UNREAD"
check "an unreadable --until is UNREAD" test "$(verdict --since 2026-12-08T17:12:00 --until luncheon --log "$T/good-after.log")" = "APP UNREAD"
check "--until before --since is UNREAD" test "$(verdict --since 2026-12-08T17:12:00 --until 2026-12-08T17:00:00 --log "$T/good-after.log")" = "APP UNREAD"
check "an unreadable --since is UNREAD" test "$(verdict --since nonsense --log "$T/good-after.log")" = "APP UNREAD"

echo "== E. the default mode never calls it OK without seeing the window"
# A window owner that cannot exist makes the capture find nothing: a clean log must then be UNREAD, not OK.
CLEAN="$T/clean.log"; printf '%s\n' "$START" "$GOOD_UI" > "$CLEAN"
OUT="$(MAC_APP_CHECK_OWNER="NoSuchApp-24b-$$" TMPDIR="$T" "$CAND" --since 2026-12-08T17:12:00 --log "$CLEAN" --capture-dir "$T/cap" 2>&1)"
FIRST="$(printf '%s\n' "$OUT" | head -1)"
check "a clean log with no window seen is UNREAD" test "$FIRST" = "APP UNREAD"
check "and it says the window was not seen" grep -q "window was not seen" <<<"$OUT"
OUT2="$(MAC_APP_CHECK_OWNER="NoSuchApp-24b-$$" TMPDIR="$T" "$CAND" --since 2026-12-08T17:12:00 --log "$T/legacy-only.log" --capture-dir "$T/cap" 2>&1)"
check "a STUCK verdict does not depend on the window being seen" test "$(printf '%s\n' "$OUT2" | head -1)" = "APP STUCK"

echo "== F. the fix's presence is read, never assumed"
OUT3="$(MAC_APP_CHECK_OWNER="NoSuchApp-24b-$$" "$CAND" --log-only --since 2026-12-08T17:12:00 --log "$CLEAN" 2>&1)"
check "the version the app connected with is reported" grep -q "2026.12.5" <<<"$OUT3"
check "a stable 2026.12.5 is called out as NOT carrying the fix" grep -q "NOT in stable 2026.12.5" <<<"$OUT3"
sed 's/version=2026.12.5/version=2026.12.6-beta.3/' "$CLEAN" > "$T/beta.log"
check "a beta build at or above 2026.12.6-beta.3 is called out as the fixed line" grep -q "2026.12.6-beta.3" <("$CAND" --log-only --since 2026-12-08T17:12:00 --log "$T/beta.log" 2>&1)

echo "== G. the script never prints a secret and never touches a live file"
check "no credential-shaped assignment in the candidate" bash -c "! grep -Eq '(TOKEN|KEY|SECRET|PASSWORD)=' '$CAND'"
check "the candidate writes nothing outside the paths it is given" bash -c "! grep -Eq '> *(~|/tmp|/var|\\\$HOME)' '$CAND'"

rm -rf "$T"
echo
if [ "$FAILS" -eq 0 ]; then echo "ALL PASS ($N checks)"; exit 0; fi
echo "$FAILS of $N FAILED"
exit 1
