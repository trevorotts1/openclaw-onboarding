#!/usr/bin/env bash
# install-full-read-pin.sh
# No-sudo installer for the Mac FULL-READ, NO-SKIP RULE keeper
# (LaunchAgent com.openclaw.full-read-pin). Keeps the rule as the first and the
# last block of every agent AGENTS.md: fires on a change to a watched AGENTS.md
# and every 300 seconds. Idempotent; regenerates WatchPaths on every run (a new
# agent workspace is picked up on the next roll). Never creates an AGENTS.md.
#
# Override the label to adopt an existing keeper instead of running a second one:
#   FULL_READ_PIN_LABEL=<existing label> bash install-full-read-pin.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
LABEL="${FULL_READ_PIN_LABEL:-com.openclaw.full-read-pin}"
TEMPLATE="$HERE/com.openclaw.full-read-pin.plist.template"
OC_CONFIG_DIR="${OC_CONFIG:-$HOME/.openclaw}"
SCRIPTS_DEST="$OC_CONFIG_DIR/scripts"
PLIST_PATH="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_DIR="$HOME/.openclaw/logs"
LOG_PATH="$LOG_DIR/full-read-pin.log"
UID_VAL="$(id -u)"

[[ "$(uname -s)" == "Darwin" ]] || { echo "SKIP: not macOS (VPS boxes use the command cron agents-md-full-read-pin)"; exit 0; }
[[ -d /data/.openclaw ]] && { echo "SKIP: container (/data/.openclaw present) - the command cron covers it"; exit 0; }
[[ "$UID_VAL" != "0" ]] || { echo "SKIP: running as root; the keeper is a per-user LaunchAgent"; exit 0; }
[[ -f "$TEMPLATE" ]] || { echo "ERROR: $TEMPLATE not found" >&2; exit 1; }

PY="$(command -v python3 || true)"
[[ -n "$PY" && -x "$PY" ]] || { echo "ERROR: python3 not found" >&2; exit 1; }
PY="$(cd "$(dirname "$PY")" && pwd)/$(basename "$PY")"
"$PY" -c 'import sys; sys.exit(0)' || { echo "ERROR: python3 does not run" >&2; exit 1; }

# Stage the pinner and its rule text next to each other under the box's scripts dir.
mkdir -p "$SCRIPTS_DEST" "$LOG_DIR" "$HOME/Library/LaunchAgents"
REPO_SCRIPTS="$HERE/../../../scripts"
for f in pin-full-read-rule.py full-read-no-skip-rule.md; do
  if [[ -f "$REPO_SCRIPTS/$f" && ! "$REPO_SCRIPTS/$f" -ef "$SCRIPTS_DEST/$f" ]]; then
    cp -f "$REPO_SCRIPTS/$f" "$SCRIPTS_DEST/$f"
  fi
done
chmod 755 "$SCRIPTS_DEST/pin-full-read-rule.py" 2>/dev/null || true
PINNER="$SCRIPTS_DEST/pin-full-read-rule.py"
[[ -f "$PINNER" ]] || { echo "ERROR: $PINNER not found" >&2; exit 1; }

# WatchPaths: real path of every AGENTS.md the pinner would pin.
WATCH_XML=""
while IFS= read -r wp; do
  [[ -n "$wp" ]] || continue
  esc="${wp//&/&amp;}"; esc="${esc//</&lt;}"; esc="${esc//>/&gt;}"
  WATCH_XML+="    <string>${esc}</string>"$'\n'
done < <("$PY" "$PINNER" --list 2>/dev/null || true)
[[ -n "$WATCH_XML" ]] || WATCH_XML="    <string>$HOME/.openclaw/AGENTS.md</string>"$'\n'

TMP_PLIST="$(mktemp "${TMPDIR:-/tmp}/full-read-pin.XXXXXX")"
"$PY" - "$TEMPLATE" "$TMP_PLIST" "$PY" "$PINNER" "$LOG_PATH" "$WATCH_XML" "$LABEL" "$OC_CONFIG_DIR" <<'PYEOF'
import sys
tpl, out, py, pinner, log, watch, label, ocroot = sys.argv[1:9]
s = open(tpl, encoding="utf-8").read()
for k, v in (("__LABEL__", label), ("__OC_ROOT__", ocroot), ("__PYTHON__", py), ("__SCRIPT_PATH__", pinner), ("__LOG_PATH__", log)):
    s = s.replace(k, v.replace("&", "&amp;"))
s = s.replace("    <string>__WATCH_PATHS__</string>", watch.rstrip("\n"))
open(out, "w", encoding="utf-8").write(s)
PYEOF
plutil -lint "$TMP_PLIST" >/dev/null || { echo "ERROR: generated plist failed plutil -lint" >&2; rm -f "$TMP_PLIST"; exit 1; }

if cmp -s "$TMP_PLIST" "$PLIST_PATH" 2>/dev/null && launchctl print "gui/${UID_VAL}/${LABEL}" >/dev/null 2>&1; then
  rm -f "$TMP_PLIST"
  echo "OK: $LABEL already current and loaded"
  exit 0
fi

if launchctl print "gui/${UID_VAL}/${LABEL}" >/dev/null 2>&1; then
  launchctl bootout "gui/${UID_VAL}/${LABEL}" 2>/dev/null || true
fi
mv -f "$TMP_PLIST" "$PLIST_PATH"
chmod 644 "$PLIST_PATH"
launchctl bootstrap "gui/${UID_VAL}" "$PLIST_PATH"
sleep 1
if launchctl print "gui/${UID_VAL}/${LABEL}" >/dev/null 2>&1; then
  echo "OK: $LABEL loaded (WatchPaths + every 300s). Log: $LOG_PATH"
else
  echo "WARN: $LABEL bootstrap did not verify; re-run: bash $HERE/install-full-read-pin.sh" >&2
  exit 1
fi
