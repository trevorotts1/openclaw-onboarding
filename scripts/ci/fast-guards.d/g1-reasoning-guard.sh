#!/usr/bin/env bash
# G1 reasoning guard: stripped entries restored, agentDir catalogs checked +
# regenerated, owner/mode preserved across writes. Temp fixtures only.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Run G1 reasoning guard tests
echo "--- step: Run G1 reasoning guard tests"
set -e
fg_step='Run G1 reasoning guard tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards g1-reasoning-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/g1-reasoning-guard.test.py
python3 -B tests/unit/test_g1_reasoning_guard.py
python3 -B tests/unit/test_g1_agentdir_shipping.py
echo "g1-reasoning-guard: PASS"
)
