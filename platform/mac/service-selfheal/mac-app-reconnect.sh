#!/bin/sh
# mac-app-reconnect.sh — after a gateway restart on a Mac, bring the OpenClaw Mac app back.
#
# Canary 6 (2026-12-13): the update restarted the gateway and the app stayed running with no
# established connection to it ("OpenClaw app not reconnected (it is running but holds no
# established connection to the gateway on port 18789)" — the roll's READY check, which is the
# judge; this script is the repair that runs in the updater right after its own restart, so the
# judge sees a connected app). Reconnecting an already-open app is the one fix (Dec 8: only
# reopening the app cleared the stuck window; mac-app-check.sh only reads the log and never acts).
#
# Rules: never touches credentials, tokens or profiles; only where the app is present; an app the
# person had closed before the restart stays closed (nothing is launched for them); no SIGKILL.
#
# Env seams (defaults are the real commands/values; tests stub PATH and these):
#   MAC_APP_BUNDLE          bundle path (default: /Applications/OpenClaw.app, then ~/Applications/OpenClaw.app)
#   MAC_APP_PRE_RUNNING     1/0 recorded by the caller BEFORE the restart (unset = probe pgrep now)
#   MAC_APP_GW_PORT         gateway port (default 18789)
#   MAC_APP_GRACE           seconds to let the app reconnect on its own before quitting it (default 10)
#   MAC_APP_QUIT_WAIT       seconds to wait for exit after quit, and again after SIGTERM (default 15)
#   MAC_APP_TIMEOUT         seconds to poll for an established connection after reopening (default 120)
#   MAC_APP_POLL_INTERVAL   seconds between polls (default 2)
#
# Output: one state line first (state=ok|reconnected|skip-not-running|skip-absent|FAIL|unread ...).
# Exit: 0 ok/skipped, 1 FAIL (still not reconnected), 2 unread (state could not be read).
set -u

BUNDLE="${MAC_APP_BUNDLE:-}"
if [ -z "$BUNDLE" ]; then
  if [ -d "/Applications/OpenClaw.app" ]; then BUNDLE="/Applications/OpenClaw.app"
  elif [ -d "$HOME/Applications/OpenClaw.app" ]; then BUNDLE="$HOME/Applications/OpenClaw.app"
  fi
fi
if [ -z "$BUNDLE" ] || [ ! -d "$BUNDLE" ]; then
  echo "state=skip-absent OpenClaw app not installed on this Mac (looked in /Applications/OpenClaw.app and \$HOME/Applications/OpenClaw.app): nothing to reconnect, box not failed for it"
  exit 0
fi

PORT="${MAC_APP_GW_PORT:-18789}"
GRACE="${MAC_APP_GRACE:-10}"
QUIT_WAIT="${MAC_APP_QUIT_WAIT:-15}"
TIMEOUT="${MAC_APP_TIMEOUT:-120}"
POLL="${MAC_APP_POLL_INTERVAL:-2}"

app_pids() {
  # echoes pids (rc 0), nothing with rc 1 = not running, rc 2 = unread
  _out="$(pgrep -x OpenClaw 2>/dev/null)"; _rc=$?
  if [ "$_rc" -eq 0 ]; then printf '%s\n' "$_out" | tr '\n' ' '; return 0; fi
  if [ "$_rc" -eq 1 ]; then return 1; fi
  return 2
}

app_connected() {
  # $1..n pids. rc 0 connected, 1 not connected, 2 unread (mirrors the roll CLIENT read)
  command -v lsof >/dev/null 2>&1 || return 2
  for _pid in "$@"; do
    _out="$(lsof -a -p "$_pid" -iTCP:"$PORT" -sTCP:ESTABLISHED 2>/dev/null)"; _rc=$?
    if [ "$_rc" -eq 0 ]; then
      case "$_out" in *ESTABLISHED*) return 0 ;; esac
    elif [ "$_rc" -eq 1 ]; then
      : # no established socket for this pid; try the next
    else
      return 2
    fi
  done
  return 1
}

poll_iters() { awk -v t="$1" -v p="$POLL" 'BEGIN { n = int(t / p); if (n < 1) n = 1; print n }'; }

wait_conn() {
  # up to $1 seconds; rc 0 connected, 1 timed out still readable, 2 unread
  _max="$(poll_iters "$1")"; _i=0
  while [ "$_i" -le "$_max" ]; do
    _pids="$(app_pids)" || { [ $? -eq 2 ] && return 2; return 1; }
    # shellcheck disable=SC2086
    app_connected $_pids && return 0 || { [ $? -eq 2 ] && return 2; }
    [ "$_i" -eq "$_max" ] && break
    sleep "$POLL"; _i=$((_i + 1))
  done
  return 1
}

wait_gone() {
  # up to $1 seconds for the app process to exit; rc 0 gone, 1 still running, 2 unread
  _max="$(poll_iters "$1")"; _i=0
  while [ "$_i" -le "$_max" ]; do
    app_pids >/dev/null && _still=1 || _still=0
    [ "$_still" -eq 0 ] && return 0
    [ "$_i" -eq "$_max" ] && break
    sleep "$POLL"; _i=$((_i + 1))
  done
  return 1
}

# --- pre-restart state: the caller recorded it; without that, probe now.
PRE="${MAC_APP_PRE_RUNNING:-}"
if [ -z "$PRE" ]; then
  _pids="$(app_pids)"; _rc=$?
  if [ "$_rc" -eq 0 ]; then PRE=1
  elif [ "$_rc" -eq 1 ]; then PRE=0
  else
    echo "state=unread OpenClaw app not reconnected: the process list could not be read before reconnecting (pgrep failed); nothing was quit or launched"
    exit 2
  fi
fi
if [ "$PRE" != "1" ]; then
  echo "state=skip-not-running the OpenClaw app was not running before the gateway restart, so it stays closed (nothing launched). bundle=$BUNDLE"
  exit 0
fi

# --- running before: connected already, briefly connecting, or stuck?
_pids="$(app_pids)"; _rc=$?
if [ "$_rc" -eq 2 ]; then
  echo "state=unread OpenClaw app not reconnected: the process list could not be read (pgrep failed); nothing was quit or launched"
  exit 2
fi
if [ "$_rc" -eq 0 ]; then
  # shellcheck disable=SC2086
  app_connected $_pids; _crc=$?
  if [ "$_crc" -eq 0 ]; then
    echo "state=ok the OpenClaw app is running and connected (established connection to the gateway on port $PORT, pid: $_pids); nothing quit or reopened"
    exit 0
  elif [ "$_crc" -eq 2 ]; then
    echo "state=unread OpenClaw app not reconnected: the app connection could not be read (lsof missing or failed, pid: $_pids); nothing was quit or launched"
    exit 2
  fi
  if [ "$GRACE" != "0" ]; then
    wait_conn "$GRACE"; _crc=$?
    if [ "$_crc" -eq 0 ]; then
      echo "state=ok the OpenClaw app reconnected on its own after the gateway restart (port $PORT); nothing quit or reopened"
      exit 0
    elif [ "$_crc" -eq 2 ]; then
      echo "state=unread OpenClaw app not reconnected: the app connection could not be read during the grace wait (pid: $_pids); nothing was quit or launched"
      exit 2
    fi
  fi
else
  echo "state=skip-not-running the OpenClaw app was running before the gateway restart but is not running now; it stays closed (nothing launched). bundle=$BUNDLE"
  exit 0
fi

# --- stuck (running, no connection): quit gracefully, escalate to SIGTERM only, then reopen.
echo "The OpenClaw app is running but not connected to the gateway (port $PORT, pid: $_pids) — quitting and reopening it..."
if command -v osascript >/dev/null 2>&1; then
  osascript -e 'quit app "OpenClaw"' >/dev/null 2>&1 || true
else
  killall -TERM OpenClaw >/dev/null 2>&1 || true
fi
if ! wait_gone "$QUIT_WAIT"; then
  echo "The app did not quit after the polite quit — escalating to SIGTERM (killall -TERM OpenClaw); SIGKILL is never used."
  killall -TERM OpenClaw >/dev/null 2>&1 || true
  if ! wait_gone "$QUIT_WAIT"; then
    _pids="$(app_pids 2>/dev/null || true)"
    echo "state=FAIL OpenClaw app not reconnected (it is running but holds no established connection to the gateway on port $PORT): the app would not quit even after SIGTERM (pid: ${_pids:-none}); it was NOT killed harder and NOT reopened — quit the OpenClaw app by hand, then reopen it"
    exit 1
  fi
fi

if ! open -g -a "$BUNDLE" >/dev/null 2>&1; then
  echo "state=FAIL OpenClaw app not reconnected (the app was quit but could not be reopened: open -g -a $BUNDLE failed; gateway port $PORT) — reopen the OpenClaw app by hand"
  exit 1
fi

wait_conn "$TIMEOUT"; _crc=$?
_pids="$(app_pids 2>/dev/null || true)"
if [ "$_crc" -eq 0 ]; then
  echo "state=reconnected the OpenClaw app was quit and reopened and now holds an established connection to the gateway on port $PORT (pid: $_pids)"
  exit 0
fi
if [ "$_crc" -eq 2 ]; then
  echo "state=unread OpenClaw app not reconnected: after reopening, the app connection could not be read (lsof missing or failed, pid: ${_pids:-none}, port $PORT)"
  exit 2
fi
echo "state=FAIL OpenClaw app not reconnected (it is running but holds no established connection to the gateway on port $PORT): reopened it and waited ${TIMEOUT}s; pid: ${_pids:-none}, connection: none established — reopen or restart the app by hand, then re-run the update check"
exit 1
