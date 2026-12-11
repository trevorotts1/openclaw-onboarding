#!/usr/bin/env bash
# Folded from .github/workflows/box-update-cadence.yml (job cadence). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: cadence
( # step: Run the cadence tests
echo "--- step: "'Run the cadence tests'
set -e
fg_step='Run the cadence tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards box-update-cadence: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/box-update-cadence.test.py
)
