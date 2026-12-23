#!/usr/bin/env bash
# Folded from .github/workflows/core-company-e2e.yml (job e2e). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: e2e
( # step: Run the end-to-end test
echo "--- step: "'Run the end-to-end test'
set -e
fg_step='Run the end-to-end test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
set -uo pipefail
mkdir -p "$TMPDIR"
python3 tests/e2e/core-company/test_core_company_e2e.py
)
( # step: Item 52 converter progress streams to the job log
echo "--- step: "'Item 52 converter progress streams to the job log'
set -e
fg_step='Item 52 converter progress streams to the job log'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
bash tests/unit/item52-converter-progress-streams.test.sh
)
( # step: Item 73 retired ids read done before restored
echo "--- step: "'Item 73 retired ids read done before restored'
set -e
fg_step='Item 73 retired ids read done before restored'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
bash tests/unit/item73-retired-ids-done-first.test.sh
)
( # step: Fable PR B moved-file digest proof
echo "--- step: "'Fable PR B moved-file digest proof'
set -e
fg_step='Fable PR B moved-file digest proof'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec21-fable-b-digest-proof.test.py
)
( # step: Fable PR L converter operating faults
echo "--- step: "'Fable PR L converter operating faults'
set -e
fg_step='Fable PR L converter operating faults'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec21-fable-l-converter-faults.test.py
)
( # step: Fable PR F planner blind spot and proof command
echo "--- step: "'Fable PR F planner blind spot and proof command'
set -e
fg_step='Fable PR F planner blind spot and proof command'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec21-fable-f-planner-blind-spot.test.py
)
( # step: U4 settings proof tolerates updater-owned fields and re-bases them
echo "--- step: "'U4 settings proof tolerates updater-owned fields and re-bases them'
set -e
fg_step='U4 settings proof tolerates updater-owned fields and re-bases them'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u4-settings-proof-resnapshot.test.py
)
( # step: Dec 22 U6 routing walk re-points jobs on retired junk ids, never restores
echo "--- step: "'Dec 22 U6 routing walk re-points jobs on retired junk ids, never restores'
set -e
fg_step='Dec 22 U6 routing walk re-points jobs on retired junk ids, never restores'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u6-routing-walk-repoint.test.py
)
( # step: Dec 22 U26 every live workspace is headed by a live agent card
echo "--- step: "'Dec 22 U26 every live workspace is headed by a live agent card'
set -e
fg_step='Dec 22 U26 every live workspace is headed by a live agent card'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u26-workspace-heads.test.py
)
( # step: Fable PR G2 reconcile before gate
echo "--- step: "'Fable PR G2 reconcile before gate'
set -e
fg_step='Fable PR G2 reconcile before gate'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec21-fable-g2-reconcile-before-gate.test.py
)
( # step: Dec 22 U19 prove skips disabled jobs and names a missing archive
echo "--- step: "'Dec 22 U19 prove skips disabled jobs and names a missing archive'
set -e
fg_step='Dec 22 U19 prove skips disabled jobs and names a missing archive'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u19-prove-cond3-cond4.test.py
)
( # step: Dec 22 U24 converter junk retirement, store-only CEO job re-point, live head card
echo "--- step: "'Dec 22 U24 converter junk retirement, store-only CEO job re-point, live head card'
set -e
fg_step='Dec 22 U24 converter junk retirement, store-only CEO job re-point, live head card'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u24-converter-junk-jobs-card-headed.test.py
)
( # step: Dec 22 U25 a slow gateway delete is waited for, never re-issued
echo "--- step: "'Dec 22 U25 a slow gateway delete is waited for, never re-issued'
set -e
fg_step='Dec 22 U25 a slow gateway delete is waited for, never re-issued'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u25-retire-slow-gateway-delete.test.py
)
( # step: Dec 22 U28 retire-agent.py waits out a slow gateway delete and finishes it later
echo "--- step: "'Dec 22 U28 retire-agent.py waits out a slow gateway delete and finishes it later'
set -e
fg_step='Dec 22 U28 retire-agent.py waits out a slow gateway delete and finishes it later'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I scripts/test_retire_agent.py
python3 -I tests/unit/dec22-u28-retire-agent-slow-gateway-delete.test.py
)
( # step: Dec 22 U30 retire, undo, retire again finishes; undo restores list-row allow lists
echo "--- step: "'Dec 22 U30 retire, undo, retire again finishes; undo restores list-row allow lists'
set -e
fg_step='Dec 22 U30 retire, undo, retire again finishes; undo restores list-row allow lists'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u30-retire-undo-retire.test.py
)
( # step: Dec 22 U31 a channel account a live agents.list agent also uses is never removed
echo "--- step: "'Dec 22 U31 a channel account a live agents.list agent also uses is never removed'
set -e
fg_step='Dec 22 U31 a channel account a live agents.list agent also uses is never removed'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-company-e2e: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
export TMPDIR="${RUNNER_TEMP:-${TMPDIR:-/tmp}}"
mkdir -p "$TMPDIR"
python3 -I tests/unit/dec22-u31-shared-account-reads-agents-list.test.py
)
