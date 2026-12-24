#!/usr/bin/env bash
# Folded from .github/workflows/wfc-consolidation-guard.yml (job wfc-consolidation-e2e). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: wfc-consolidation-e2e
( # step: Promoted alias evidence mutation tests
echo "--- step: Promoted alias evidence mutation tests"
export PYTHONDONTWRITEBYTECODE=1
python3 -I -B scripts/test-wfc-alias-evidence.py
)
( # step: End-to-end migration proof (fixture only)
echo "--- step: "'End-to-end migration proof (fixture only)'
set -e
fg_step='End-to-end migration proof (fixture only)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export PYTHONDONTWRITEBYTECODE=1
bash scripts/test-consolidation-end-to-end.sh --fixture
)
( # step: Consolidation guards
echo "--- step: "'Consolidation guards'
set -e
fg_step='Consolidation guards'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export PYTHONDONTWRITEBYTECODE=1
bash scripts/test-consolidation-end-to-end.sh --repo-guards
)
( # step: Every baseline old path still resolves
echo "--- step: "'Every baseline old path still resolves'
set -e
fg_step='Every baseline old path still resolves'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export PYTHONDONTWRITEBYTECODE=1
bash scripts/test-old-paths-resolve.sh
)
