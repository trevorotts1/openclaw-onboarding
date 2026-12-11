#!/usr/bin/env bash
# Folded from .github/workflows/onb-stubclean-guard.yml (job onb-stubclean-guard). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: onb-stubclean-guard
( # step: Stub cleanup and gate agreement (sandbox trees)
echo "--- step: "'Stub cleanup and gate agreement (sandbox trees)'
set -e
fg_step='Stub cleanup and gate agreement (sandbox trees)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubclean-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_onb_stubclean.py
)
( # step: The repair's own tests still pass
echo "--- step: "'The repair'"'"'s own tests still pass'
set -e
fg_step='The repair'"'"'s own tests still pass'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubclean-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_repair_placeholder_sops.py
)
