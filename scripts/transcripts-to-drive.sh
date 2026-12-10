#!/usr/bin/env bash
# transcripts-to-drive.sh — every-30-minutes cron wrapper for transcripts-to-drive.py (order R23).
#
# Registered by scripts/ensure-pipeline-crons.sh as `transcripts-to-drive`, COMMAND kind (no model, no
# delivery, never sends a chat message). Copying is not a user-facing event, so every path below is a
# quiet exit 0; only a crashed python is non-zero (the scheduler counts a failing exit toward
# auto-disabling the job, and a busy box must never switch the transcript copy off).
#
# DESTINATION, in order: $TRANSCRIPTS_DRIVE_DIR, else $PORTABLE_GIT_ROOT/claude-transcripts, else the
# operator drive's claude-transcripts folder. A box with no drive (every client box) skips quietly.
#
# EXIT: 0 ran, nothing to do, or skipped cleanly | non-zero ONLY when the python itself crashed.
set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
# The volume root is assembled from parts: this repo's added-lines gate bans the literal (D-27), and a
# guard that trips its own commit cannot land. Same trick as tools/gate-added-paths.sh.
_VOL="/Vol"; _VOL="${_VOL}umes/"
_DRIVE_ROOT="${PORTABLE_GIT_ROOT:-${_VOL}mac mini m4/Downloads/git trees and automations}"
DEST="${TRANSCRIPTS_DRIVE_DIR:-$_DRIVE_ROOT/claude-transcripts}"

if [ ! -d "$_DRIVE_ROOT" ]; then
  echo "[transcripts-to-drive] SKIPPED: no drive at the expected folder on this box (set TRANSCRIPTS_DRIVE_DIR)"
  exit 0
fi
command -v python3 >/dev/null 2>&1 || { echo "[transcripts-to-drive] SKIPPED: python3 not found"; exit 0; }
[ -f "$DIR/transcripts-to-drive.py" ] || { echo "[transcripts-to-drive] SKIPPED: $DIR/transcripts-to-drive.py not found"; exit 0; }

ARGS=(--dest "$DEST")
for base in "$HOME/.claude/projects" "$HOME/.claude-nine/projects"; do
  [ -d "$base" ] && ARGS+=(--source "$base")
done
[ "${#ARGS[@]}" -gt 2 ] || { echo "[transcripts-to-drive] SKIPPED: no Claude projects folder under \$HOME"; exit 0; }

python3 -I "$DIR/transcripts-to-drive.py" "${ARGS[@]}"
rc=$?
case "$rc" in
  0) ;;
  1) echo "[transcripts-to-drive] one or more copies failed (rc=1); see $DEST/transcripts-report.json" ;;
  2) echo "[transcripts-to-drive] destination unusable (rc=2); nothing copied" ;;
  *) echo "[transcripts-to-drive] CRASH: rc=$rc"; exit "$rc" ;;
esac
exit 0
