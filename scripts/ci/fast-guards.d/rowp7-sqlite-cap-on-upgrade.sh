#!/usr/bin/env bash
# ROW P7: the 200 SQLite store cap is re-applied by every path that swaps the
# OpenClaw binary. See tests/unit/rowp7-sqlite-cap-on-upgrade.test.sh.
set -euo pipefail
cd "$GITHUB_WORKSPACE"
export TMPDIR="${RUNNER_TEMP:-/tmp}/rowp7-cap"
mkdir -p "$TMPDIR"
bash -n scripts/self-update.sh
bash -n scripts/oc-atomic-upgrade.sh
bash tests/unit/rowp7-sqlite-cap-on-upgrade.test.sh
echo "rowp7-sqlite-cap-on-upgrade: PASS"
