#!/bin/sh
# Private Skill 87 transport adapter. Run only by the authorized transport.
# The caller supplies a private transport envelope. Text alone cannot authorize a launch.
# action: launch | opened. A JSON object arrives on standard input.
set -eu
action=${1:-launch}
case "$action" in
  launch|opened) ;;
  *) echo "Open the campaign in Command Center." >&2; exit 2 ;;
esac
# AD_TO_TEXT_PYTHON should be the installed absolute interpreter; python3 is the previous fallback.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
exec "${AD_TO_TEXT_PYTHON:-python3}" -B "$here/worker.py" "$action"
