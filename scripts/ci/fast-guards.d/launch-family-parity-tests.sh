#!/usr/bin/env bash
# Folded from .github/workflows/launch-family-parity.yml (the local sync-test step; the cross-repository parity run is in .github/workflows/external-parity.yml).
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Sync tests
echo "--- step: Sync tests"
set -e
fg_step='Sync tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards launch-family-parity-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -m pip install --quiet pytest==8.3.4
python3 -m pytest tests/test_launch_family_sync.py -q
)
