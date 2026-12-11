#!/usr/bin/env bash
# Folded from .github/workflows/skill72-motion-graphics-tests.yml (jobs fast-gate, clean-install). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: fast-gate
( # step: Install Python dependencies
echo "--- step: "'Install Python dependencies'
set -e
fg_step='Install Python dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill72-motion-graphics-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
pip install "jsonschema==4.10.3"
)
( # step: Run the fast gate
echo "--- step: "'Run the fast gate'
set -e
fg_step='Run the fast gate'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill72-motion-graphics-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export CI=true
bash 72-motion-video-plus/tests/ci/run-fast-gate.sh
)
# job: clean-install
( # step: Install Python dependencies
echo "--- step: "'Install Python dependencies'
set -e
fg_step='Install Python dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill72-motion-graphics-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
pip install "jsonschema==4.10.3"
)
( # step: Run the clean-install test
echo "--- step: "'Run the clean-install test'
set -e
fg_step='Run the clean-install test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill72-motion-graphics-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export MOTION_RUNTIME_SKIP_APT=1
bash 72-motion-video-plus/tests/clean-install/run-clean-install.sh
)
