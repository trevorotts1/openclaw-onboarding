#!/bin/sh
set -eu
cd "$(dirname "$0")"
# The caller supplies a private transport envelope. Text alone cannot authorize a launch.
case "${1:-launch}" in
  launch|opened) exec "${AD_TO_TEXT_PYTHON:-python3}" -B worker.py "${1:-launch}" ;;
  *) echo "Open the campaign in Command Center." >&2; exit 2 ;;
esac
