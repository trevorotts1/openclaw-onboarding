#!/usr/bin/env bash
# FLEETFIX ONB-CCLEFTOVERS: the Command Center update keeps a client-edited file that upstream deleted
# and clears an interrupted earlier update (unmerged index / merge in progress) without losing edits.
set -e
export GIT_CONFIG_GLOBAL="$(mktemp "${TMPDIR:-/tmp}/guard-gitconfig.XXXXXX")"
trap 'rm -f "$GIT_CONFIG_GLOBAL"' EXIT
cd "$GITHUB_WORKSPACE"
set -euo pipefail
bash scripts/test-cc-update-leftovers.sh
echo "cc-update-leftovers-guard: PASS"
