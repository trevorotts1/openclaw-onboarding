#!/usr/bin/env bash
# Folded from .github/workflows/skill6-recipes-portability.yml (job browser-fixture). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: browser-fixture
( # step: Install Python runtime dependencies
echo "--- step: "'Install Python runtime dependencies'
set -e
fg_step='Install Python runtime dependencies'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill6-recipes-portability: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export SKILL6_BROWSER_FIXTURE=1
python -m pip install playwright requests pytest Pillow
)
( # step: Install Chromium and Linux runtime libraries
echo "--- step: "'Install Chromium and Linux runtime libraries'
set -e
fg_step='Install Chromium and Linux runtime libraries'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill6-recipes-portability: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export SKILL6_BROWSER_FIXTURE=1
python -m playwright install --with-deps chromium
)
( # step: Run offline contracts and mandatory real Chromium fixtures
echo "--- step: "'Run offline contracts and mandatory real Chromium fixtures'
set -e
fg_step='Run offline contracts and mandatory real Chromium fixtures'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill6-recipes-portability: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export SKILL6_BROWSER_FIXTURE=1
python -m unittest discover -s 06-ghl-install-pages/tools/playwright_recipes -p 'test_*.py' -v
)
( # step: Preserve canonical authentication and token-only contracts
echo "--- step: "'Preserve canonical authentication and token-only contracts'
set -e
fg_step='Preserve canonical authentication and token-only contracts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill6-recipes-portability: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export SKILL6_BROWSER_FIXTURE=1
python -m pytest -q 06-ghl-install-pages/tests/test_wf_b_ghl_auth_bridge_b05_b19.py 06-ghl-install-pages/tests/test_ghl_auth_orchestrator.py 06-ghl-install-pages/tests/test_inject_ghl_auth_no_reload.py 06-ghl-install-pages/tests/test_ghl_auth_fallback_gates.py 06-ghl-install-pages/tests/test_ghl_auth_fallback_happy_and_selfheal.py 06-ghl-install-pages/tests/test_guard_ghl_auth_fallback.py
)
