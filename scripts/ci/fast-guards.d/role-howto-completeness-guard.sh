#!/usr/bin/env bash
# Folded from .github/workflows/role-howto-completeness-guard.yml (job role-howto-completeness). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: role-howto-completeness
( # step: No placeholder, thin or missing role playbook ships
echo "--- step: "'No placeholder, thin or missing role playbook ships'
set -e
fg_step='No placeholder, thin or missing role playbook ships'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards role-howto-completeness-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 tests/unit/role-library-howto-completeness.test.py
)
( # step: The repair fills placeholders and thin role documents (nothing is retired)
echo "--- step: "'The repair fills placeholders and thin role documents (nothing is retired)'
set -e
fg_step='The repair fills placeholders and thin role documents (nothing is retired)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards role-howto-completeness-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 tests/unit/test_repair_placeholder_sops.py
)
