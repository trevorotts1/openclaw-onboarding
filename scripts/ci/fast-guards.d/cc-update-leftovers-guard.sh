#!/usr/bin/env bash
# FLEETFIX ONB-CCLEFTOVERS: the Command Center update keeps a client-edited file that upstream deleted
# and clears an interrupted earlier update (unmerged index / merge in progress) without losing edits.
set -e
export GIT_CONFIG_GLOBAL="$(mktemp "${TMPDIR:-/tmp}/guard-gitconfig.XXXXXX")"
trap 'rm -f "$GIT_CONFIG_GLOBAL"' EXIT
cd "$GITHUB_WORKSPACE"
set -euo pipefail
bash scripts/test-cc-update-leftovers.sh
# These three exercise functions this change touches (the update-skills.sh gate, the content-recheck probe)
# and were not run by any guard before: wire them so a regression fails CI.
bash tests/unit/cc-dirty-ff-when-safe.test.sh
bash tests/unit/content-recheck-convergence-probes.test.sh
bash scripts/test-cc-at-pin-stale-currency.sh
echo "cc-update-leftovers-guard: PASS"
