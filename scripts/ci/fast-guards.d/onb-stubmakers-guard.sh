#!/usr/bin/env bash
# Folded from .github/workflows/onb-stubmakers-guard.yml (job onb-stubmakers-guard). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: onb-stubmakers-guard
( # step: Stub-maker tests
echo "--- step: "'Stub-maker tests'
set -e
fg_step='Stub-maker tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubmakers-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_onb_stubmakers.py
)
( # step: Department layout tests
echo "--- step: "'Department layout tests'
set -e
fg_step='Department layout tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubmakers-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_department_layout.py
)
( # step: Role workspace symlink tests
echo "--- step: "'Role workspace symlink tests'
set -e
fg_step='Role workspace symlink tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubmakers-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
cd 23-ai-workforce-blueprint/scripts && python3 -B test_role_workspace_symlinks.py
)
( # step: Front door selftest
echo "--- step: "'Front door selftest'
set -e
fg_step='Front door selftest'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onb-stubmakers-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B shared-utils/oct4_frontdoor.py --selftest
)
