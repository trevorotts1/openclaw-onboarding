#!/usr/bin/env bash
# install-keep-alive.sh - switch the engine's keep-alive on for this computer. ONLY on Trevor's go.
#
#   bash install-keep-alive.sh [--dry-run|--apply]     --dry-run is the default and changes nothing
#
# --apply puts ONE entry on the computer's own timer, and it runs keep-alive.sh once a minute:
#   Mac         a LaunchAgent, com.blackceo.drama-studio.engine
#   container   one line in this user's crontab, tagged drama-studio-engine; other lines stay
#
# Nobody runs this for you: install.sh and update-skills.sh do not. --apply leaves a mark,
# <run root>/.keep-alive-on, and only where that mark is does install-timer.sh --register (every
# install and update calls it) run this again. That is what brings the cron line back after a
# container was rebuilt. `uninstall.sh --apply` takes the entry and the mark away.
#
# It also takes off the old skill75-keepalive job, whose work the engine does. That job stays while
# an order is still on the old flow, because it sends that client's messages, and until the engine
# has had its first order here. The next update tries again.
#
# Exit: 0 it is on (or the plan was printed) · 2 it is not, and the last line says why
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LABEL="com.blackceo.drama-studio.engine"
TAG="drama-studio-engine"
OC="${OPENCLAW_HOME:-$HOME/.openclaw}"
RUNS="$OC/drama-runs"
RUN_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$HOME/linuxbrew/.linuxbrew/bin:$HOME/.npm-global/bin:$OC/npm-global/bin"

say() { echo "keep-alive: $*"; }
die() { echo "keep-alive: $*" >&2; exit 2; }

case "${1:---dry-run}" in
  --dry-run) APPLY=0 ;;
  --apply)   APPLY=1 ;;
  *) die "unknown option $1 (--dry-run or --apply)" ;;
esac
[ "$(id -u)" != 0 ] || die "run this as the user OpenClaw runs as, not as root"

if [ "$(uname -s)" = Darwin ]; then
  PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
  WANT="$(sed -e "s|__TICK__|$HERE/keep-alive.sh|" -e "s|__OPENCLAW_HOME__|$OC|" \
              -e "s|__HOME__|$HOME|" -e "s|__PATH__|$RUN_PATH|" "$HERE/mac/$LABEL.plist.template")"
  WHERE="$PLIST"
else
  WANT="* * * * * HOME=\"$HOME\" OPENCLAW_HOME=\"$OC\" PATH=\"$RUN_PATH\" /bin/sh \"$HERE/keep-alive.sh\" >/dev/null 2>&1 # $TAG"
  WHERE="the crontab of $(id -un)"
fi
if [ "$APPLY" = 0 ]; then
  say "nothing changed. --apply would put this in $WHERE:"
  printf '%s\n' "$WANT"
  exit 0
fi

mkdir -p "$RUNS"
: > "$RUNS/.keep-alive-on"

if [ "$(uname -s)" = Darwin ]; then
  JOB="gui/$(id -u)/$LABEL"
  loaded() { launchctl print "$JOB" >/dev/null 2>&1; }
  if [ "$(cat "$PLIST" 2>/dev/null || true)" != "$WANT" ]; then
    mkdir -p "$(dirname "$PLIST")"
    printf '%s\n' "$WANT" > "$PLIST"
    if loaded; then
      launchctl bootout "$JOB" >/dev/null 2>&1 || true
      for _ in 1 2 3 4 5; do loaded || break; sleep 1; done     # it leaves in its own time
    fi
  fi
  loaded || launchctl bootstrap "gui/$(id -u)" "$PLIST" || loaded || die "launchd did not take $PLIST"
else
  command -v crontab >/dev/null 2>&1 || die "there is no crontab command here, so there is no timer to use"
  HAVE="$(crontab -l 2>&1)" || case "$HAVE" in
    *"no crontab"*|*"No such file"*) HAVE="" ;;
    *) die "the crontab could not be read, so it was not touched: $HAVE" ;;
  esac
  NEXT="$([ -z "$HAVE" ] || printf '%s\n' "$HAVE" | sed "/# $TAG\$/d"; printf '%s\n' "$WANT")"
  [ "$NEXT" = "$HAVE" ] || printf '%s\n' "$NEXT" | crontab -
  if ! command -v pgrep >/dev/null 2>&1; then
    say "could not see whether cron is running in this container; check that by hand"
  elif ! pgrep -x 'crond?' >/dev/null 2>&1; then
    die "the line is in the crontab, but cron is not running in this container, so nothing will run it"
  fi
fi

if command -v "${OPENCLAW_BIN:-openclaw}" >/dev/null 2>&1; then
  if python3 - "$RUNS" <<'PY'
import json, os, sys
root = sys.argv[1]
try:
    with open(os.path.join(root, ".keepalive", "run-registry.json"), encoding="utf-8") as f:
        runs = json.load(f)["runs"]
except FileNotFoundError:
    runs = {}
engine = {name for name in os.listdir(root) if os.path.exists(os.path.join(root, name, "ledger.jsonl"))}
old = {name for name, row in runs.items() if name not in engine
       and row.get("state") not in ("complete", "expired", "canceled")
       and os.path.isdir(os.path.join(root, name))}
sys.exit(bool(old or not engine))
PY
  then
    bash "$HERE/uninstall.sh" --apply --old-only || say "the old skill75-keepalive job could not be taken off yet"
  else
    say "the old skill75-keepalive job stays: orders here are still on the old flow"
  fi
fi
say "on, once a minute, in $WHERE"
