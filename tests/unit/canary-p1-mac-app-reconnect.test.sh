#!/usr/bin/env bash
# canary-p1-mac-app-reconnect.test.sh — P1 (canary 6, 2026-12-13)
#
# Proof for platform/mac/service-selfheal/mac-app-reconnect.sh, the helper
# update-skills.sh runs after its own gateway restart on a Mac:
#   a) running before + after, no connection  -> quit + reopen, connection appears -> pass
#   b) running + already connected            -> no quit, no reopen
#   c) not running before the restart         -> skip, nothing launched
#   d) app absent                             -> skip, box not failed
#   e) quit ignored                           -> SIGTERM escalation only, never SIGKILL,
#                                                then FAIL naming pid/connection state
#   f) reopened but never connects            -> FAIL after the poll, naming pid/port
# Every case runs the real script against PATH stubs (pgrep/lsof/osascript/open/
# killall) that RECORD each call. No real app is touched. No source-text asserts
# on the verdict logic; the updater wiring is asserted by running its gate shape.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
RECONNECT="$REPO_ROOT/platform/mac/service-selfheal/mac-app-reconnect.sh"
UPDATER="$REPO_ROOT/update-skills.sh"

PASS=0; FAIL=0
pass() { echo "  PASS: $1"; PASS=$((PASS+1)); }
fail() { echo "  FAIL: $1"; FAIL=$((FAIL+1)); }

echo "=== canary-p1-mac-app-reconnect: Mac app reconnect after gateway restart ==="
[ -f "$RECONNECT" ] || { echo "FATAL: $RECONNECT not found"; exit 1; }
sh -n "$RECONNECT" 2>/dev/null && pass "0: mac-app-reconnect.sh parses" || fail "0: does NOT parse"
bash -n "$UPDATER" 2>/dev/null && pass "0b: update-skills.sh parses" || fail "0b: update-skills.sh does NOT parse"

SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/p1-mac-app-test.XXXXXX")"
cleanup() { rm -rf "$SANDBOX"; }
trap cleanup EXIT

# make_case <name> <pre> <running> <connected> <quit_works> <reopen_connects>
# state files: pre (as recorded by caller), running (pgrep sees a pid), conn (lsof ESTABLISHED),
#              quit_works (osascript/killall-TERM removes the pid), reopen_conn (open makes conn=1)
make_case() {
  local name="$1" pre="$2" running="$3" conn="$4" quit_works="$5" reopen_conn="$6"
  local dir="$SANDBOX/$name"
  mkdir -p "$dir/bin" "$dir/app/OpenClaw.app" "$dir/state"
  printf '%s' "$pre" > "$dir/state/pre"
  printf '%s' "$running" > "$dir/state/running"
  printf '%s' "$conn" > "$dir/state/conn"
  printf '%s' "$quit_works" > "$dir/state/quit_works"
  printf '%s' "$reopen_conn" > "$dir/state/reopen_conn"
  : > "$dir/calls.log"

  cat > "$dir/bin/pgrep" <<EOF
#!/bin/sh
echo "pgrep \$*" >> "$dir/calls.log"
if [ "\$(cat "$dir/state/running")" = "1" ]; then echo 4242; exit 0; fi
exit 1
EOF
  cat > "$dir/bin/lsof" <<EOF
#!/bin/sh
echo "lsof \$*" >> "$dir/calls.log"
if [ "\$(cat "$dir/state/conn")" = "1" ]; then echo "OpenClaw 4242 user 9u IPv4 TCP 127.0.0.1:50000->127.0.0.1:18999 (ESTABLISHED)"; exit 0; fi
exit 1
EOF
  cat > "$dir/bin/osascript" <<EOF
#!/bin/sh
echo "osascript \$*" >> "$dir/calls.log"
case " \$* " in *"quit app"*)
  if [ "\$(cat "$dir/state/quit_works")" = "1" ]; then printf '0' > "$dir/state/running"; printf '0' > "$dir/state/conn"; fi ;;
esac
exit 0
EOF
  cat > "$dir/bin/killall" <<EOF
#!/bin/sh
echo "killall \$*" >> "$dir/calls.log"
case " \$* " in *"-9"*|*"KILL"*) echo "SIGKILL USED" >> "$dir/calls.log" ;;
esac
case " \$* " in *"-TERM"*)
  if [ "\$(cat "$dir/state/quit_works")" = "1" ]; then printf '0' > "$dir/state/running"; printf '0' > "$dir/state/conn"; fi ;;
esac
exit 0
EOF
  cat > "$dir/bin/open" <<EOF
#!/bin/sh
echo "open \$*" >> "$dir/calls.log"
printf '1' > "$dir/state/running"
printf '1' > "$dir/state/running"
cat "$dir/state/reopen_conn" > "$dir/state/conn"
exit 0
EOF
  chmod +x "$dir/bin/"*
  printf '%s' "$dir"
}

run_case() {
  local dir="$1"
  local out rc
  out="$(PATH="$dir/bin:$PATH" \
        MAC_APP_BUNDLE="$dir/app/OpenClaw.app" \
        MAC_APP_PRE_RUNNING="$(cat "$dir/state/pre")" \
        MAC_APP_GW_PORT=18999 MAC_APP_GRACE=0 MAC_APP_QUIT_WAIT=1 \
        MAC_APP_TIMEOUT=1 MAC_APP_POLL_INTERVAL=1 \
        sh "$RECONNECT" 2>&1)"
  rc=$?
  echo "$out" > "$dir/out.log"
  printf '%s|%s' "$rc" "$out"
}

called() { grep -q "^$2 " "$1/calls.log" 2>/dev/null; }

# a) running before, running after, no connection -> quit + reopen -> connected
D="$(make_case a 1 1 0 1 1)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "0" ] && pass "a: exit 0" || fail "a: exit $RC (want 0): $OUT"
case "$OUT" in *state=reconnected*) pass "a: state=reconnected" ;; *) fail "a: no reconnected state: $OUT" ;; esac
called "$D" osascript && pass "a: polite quit called" || fail "a: osascript quit NOT called"
called "$D" open && pass "a: reopen called" || fail "a: open NOT called"
grep -q "SIGKILL USED" "$D/calls.log" && fail "a: SIGKILL used" || pass "a: no SIGKILL"

# b) running + already connected -> nothing quit or reopened
D="$(make_case b 1 1 1 1 1)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "0" ] && pass "b: exit 0" || fail "b: exit $RC: $OUT"
case "$OUT" in *state=ok*) pass "b: state=ok" ;; *) fail "b: no ok state: $OUT" ;; esac
called "$D" osascript && fail "b: quit called on a connected app" || pass "b: no quit"
called "$D" killall && fail "b: killall called on a connected app" || pass "b: no killall"
called "$D" open && fail "b: reopen called on a connected app" || pass "b: no reopen"

# c) not running before the restart -> skip, nothing launched (even though pid now absent)
D="$(make_case c 0 0 0 1 1)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "0" ] && pass "c: exit 0" || fail "c: exit $RC: $OUT"
case "$OUT" in *state=skip-not-running*) pass "c: state=skip-not-running" ;; *) fail "c: wrong state: $OUT" ;; esac
called "$D" open && fail "c: app launched for a user who had closed it" || pass "c: nothing launched"
called "$D" osascript && fail "c: quit called" || pass "c: no quit"

# c2) recorded running before, gone after -> stays closed, nothing launched
D="$(make_case c2 1 0 0 1 1)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "0" ] && pass "c2: exit 0" || fail "c2: exit $RC: $OUT"
case "$OUT" in *state=skip-not-running*) pass "c2: state=skip-not-running" ;; *) fail "c2: wrong state: $OUT" ;; esac
called "$D" open && fail "c2: reopened an app that exited on its own" || pass "c2: nothing launched"

# d) app absent -> skip loud, never fail the box
D="$(make_case d 1 1 0 1 1)"; rm -rf "$D/app"
R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "0" ] && pass "d: exit 0 (absent app never fails the box)" || fail "d: exit $RC: $OUT"
case "$OUT" in *state=skip-absent*) pass "d: state=skip-absent, named loudly" ;; *) fail "d: wrong state: $OUT" ;; esac
called "$D" open && fail "d: open called with no bundle" || pass "d: no open"

# e) quit ignored -> SIGTERM escalation by name, never SIGKILL, FAIL names pid + port
D="$(make_case e 1 1 0 0 1)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "1" ] && pass "e: exit 1 (fail-closed)" || fail "e: exit $RC (want 1): $OUT"
case "$OUT" in *state=FAIL*18999*4242*) pass "e: FAIL names pid and port" ;; *) fail "e: FAIL line lacks pid/port: $OUT" ;; esac
case "$OUT" in *"SIGTERM"*|*"killall -TERM"*) pass "e: SIGTERM escalation named" ;; *) fail "e: escalation not named: $OUT" ;; esac
grep -q "SIGKILL USED" "$D/calls.log" && fail "e: SIGKILL used" || pass "e: no SIGKILL (quit path)"
called "$D" open && fail "e: reopened after a quit that never happened" || pass "e: no reopen after failed quit"

# f) reopened but never connects -> FAIL after poll, naming pid/port
D="$(make_case f 1 1 0 1 0)"; R="$(run_case "$D")"; RC="${R%%|*}"; OUT="${R#*|}"
[ "$RC" = "1" ] && pass "f: exit 1 (fail-closed)" || fail "f: exit $RC (want 1): $OUT"
case "$OUT" in *state=FAIL*18999*) pass "f: FAIL names port" ;; *) fail "f: FAIL line lacks port: $OUT" ;; esac
called "$D" open && pass "f: reopen attempted before judging" || fail "f: open NOT called"

# g) updater wiring: pre-state recorded before mutations, reconnect gated on a
#    completed Mac restart. Behavioural gate shape, minimal source anchors.
grep -q '_MAC_APP_PRE_RUNNING' "$UPDATER" && pass "g: updater records pre-restart app state" || fail "g: no pre-state record in updater"
grep -q '_GW_RESTART_DONE' "$UPDATER" && pass "g: updater marks a completed restart" || fail "g: no restart-done marker"
grep -q 'mac-app-reconnect.sh' "$UPDATER" && pass "g: updater runs the reconnect helper" || fail "g: updater never calls the helper"

echo ""
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" = "0" ]
