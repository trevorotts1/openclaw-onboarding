#!/usr/bin/env bash
# Folded from .github/workflows/presentation-engine-pin-parity.yml (the local unit-test step; the cross-repository verdict is in .github/workflows/external-parity.yml).
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: The check's own tests (fail on the stale pin, pass on a moving one)
echo "--- step: The check's own tests (fail on the stale pin, pass on a moving one)"
set -e
fg_step='The check'"'"'s own tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards presentation-engine-pin-parity-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -I -B tests/unit/presentation-engine-pin-parity.test.py
)
