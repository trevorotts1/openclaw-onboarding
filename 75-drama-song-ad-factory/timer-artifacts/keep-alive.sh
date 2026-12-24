#!/bin/sh
# keep-alive.sh - one tick of the engine's silent keep-alive. The computer's own timer runs it once
# a minute (install-keep-alive.sh puts that timer on; nothing else does).
#
#   No open run   it looks at one small file and ends. No other program starts, so nothing can go
#                 out on the network.
#   An open run   `factory.py resume --all`: does nothing when an engine is already working, and
#                 carries on from the ledger when the last one died. A run that waits for the client
#                 stays open, so every tick gives the engine's parts a turn: that is the clock the
#                 reminders run on. Then, once a day, Skill 74's look for new models, which itself
#                 goes online only when its last look is more than 7 days old. It waits for an open
#                 run because an idle computer stays off the network.
#
#   --now         start a tick on its own and come back at once: run-timer.sh calls this when an
#                 order has just landed. Does nothing where the keep-alive is not switched on.
#
# No window, no notice, no output. What went wrong is in <run root>/keep-alive.log.
set -u

RUNS="${OPENCLAW_HOME:-$HOME/.openclaw}/drama-runs"

if [ "${1:-}" = "--now" ]; then
  [ -f "$RUNS/.keep-alive-on" ] || exit 0
  if [ "$(uname -s)" = Darwin ]; then
    launchctl kickstart "gui/$(id -u)/com.blackceo.drama-studio.engine" >/dev/null 2>&1
  else
    /bin/sh "$0" </dev/null >/dev/null 2>&1 &
  fi
  exit 0
fi

# ledger.py writes "[]" when the last run is done. Anything else, a damaged file too, is for the
# engine to read.
[ -f "$RUNS/open-runs.json" ] || exit 0
FIRST=""
IFS= read -r FIRST < "$RUNS/open-runs.json" || :
[ "$FIRST" != "[]" ] || exit 0

SKILL="$(cd "$(dirname "$0")/.." && pwd)" || exit 1
LOG="$RUNS/keep-alive.log"
if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt 262144 ]; then
  tail -c 131072 "$LOG" > "$LOG.new" && cat "$LOG.new" > "$LOG"    # same file: an engine may hold it
  rm -f "$LOG.new"
fi

RC=0
python3 "$SKILL/scripts/core/intake_preflight/factory.py" resume --all >/dev/null 2>>"$LOG" || RC=$?
[ "$RC" -eq 0 ] || echo "$(date) the engine ended with code $RC" >> "$LOG"

LOOK="$SKILL/../74-kie-live-adapter/scripts/refresh_model_lists.py"
LOOKED="$RUNS/.model-lists-looked-at"
if [ -f "$LOOK" ] && [ -z "$(find "$LOOKED" -mtime -1 2>/dev/null)" ]; then
  : > "$LOOKED"
  python3 "$LOOK" >/dev/null 2>>"$LOG" || :
fi
exit "$RC"
