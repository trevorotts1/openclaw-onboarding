#!/usr/bin/env bash
# Folded from .github/workflows/onboarding-reliability-contracts.yml (job reliability-contracts). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# Mac boxes ship Python 3.9, so the whole job runs twice: once with python3 = 3.9, once with the system python3.
fg_py39=""
for c in "$(command -v python3.9 2>/dev/null)" "${RUNNER_TOOL_CACHE:-/opt/hostedtoolcache}"/Python/3.9.*/x64/bin/python3.9 /usr/bin/python3.9; do
  [ -n "$c" ] && [ -x "$c" ] && { fg_py39="$c"; break; }
done
[ -n "$fg_py39" ] || { echo "::error::fast-guards onboarding-reliability-contracts: no python3.9 on this runner (setup-python 3.9 did not run)"; exit 1; }
( # pass 1: python3 is Python 3.9
set -e
fg_shim="$(mktemp -d)"
ln -s "$fg_py39" "$fg_shim/python3"
ln -s "$fg_py39" "$fg_shim/python"
export PATH="$fg_shim:$PATH"
echo "=== pass 1: $(python3 --version)"
# job: reliability-contracts
( # step: Atomic state, runner ownership, routing and completion contracts
echo "--- step: "'Atomic state, runner ownership, routing and completion contracts'
set -e
fg_step='Atomic state, runner ownership, routing and completion contracts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 23-ai-workforce-blueprint/scripts/test_reliability_contracts.py
)
( # step: Company retirement and recovery cleanup contracts
echo "--- step: "'Company retirement and recovery cleanup contracts'
set -e
fg_step='Company retirement and recovery cleanup contracts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 23-ai-workforce-blueprint/scripts/test_postinterview_recovery.py
)
( # step: Retained authoritative JSON delivery receipts
echo "--- step: "'Retained authoritative JSON delivery receipts'
set -e
fg_step='Retained authoritative JSON delivery receipts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 37-zhc-closeout/scripts/test_delivery_receipts.py
)
( # step: Read-only authoritative SQLite delivery receipts
echo "--- step: "'Read-only authoritative SQLite delivery receipts'
set -e
fg_step='Read-only authoritative SQLite delivery receipts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 37-zhc-closeout/scripts/test_sqlite_delivery_receipts.py
)
)
( # pass 2: the system python3
set -e
echo "=== pass 2: $(python3 --version)"
# The old workflow ran a 3.9 leg and a 3.12 leg. If python3 is still 3.9 here, pass 2 repeats pass 1 and proves nothing.
[ "$(python3 -c 'import sys; print(sys.version_info[:2])')" != "$("$fg_py39" -c 'import sys; print(sys.version_info[:2])')" ] || { echo "::error::fast-guards onboarding-reliability-contracts: pass 2 resolved python3 to the same version as pass 1 (3.9); the system python3 leg did not run"; exit 1; }
# job: reliability-contracts
( # step: Atomic state, runner ownership, routing and completion contracts
echo "--- step: "'Atomic state, runner ownership, routing and completion contracts'
set -e
fg_step='Atomic state, runner ownership, routing and completion contracts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 23-ai-workforce-blueprint/scripts/test_reliability_contracts.py
)
( # step: Company retirement and recovery cleanup contracts
echo "--- step: "'Company retirement and recovery cleanup contracts'
set -e
fg_step='Company retirement and recovery cleanup contracts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 23-ai-workforce-blueprint/scripts/test_postinterview_recovery.py
)
( # step: Retained authoritative JSON delivery receipts
echo "--- step: "'Retained authoritative JSON delivery receipts'
set -e
fg_step='Retained authoritative JSON delivery receipts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 37-zhc-closeout/scripts/test_delivery_receipts.py
)
( # step: Read-only authoritative SQLite delivery receipts
echo "--- step: "'Read-only authoritative SQLite delivery receipts'
set -e
fg_step='Read-only authoritative SQLite delivery receipts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards onboarding-reliability-contracts: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 37-zhc-closeout/scripts/test_sqlite_delivery_receipts.py
)
)

