#!/usr/bin/env bash
# Folded from .github/workflows/wfc-consolidation-guard.yml (job wfc-consolidation-guard). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: wfc-consolidation-guard
( # step: Interview gate
echo "--- step: "'Interview gate'
set -e
fg_step='Interview gate'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_interview_gate.py
)
( # step: Resume fixture
echo "--- step: "'Resume fixture'
set -e
fg_step='Resume fixture'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_resume_fixture.py
)
( # step: Answers to config
echo "--- step: "'Answers to config'
set -e
fg_step='Answers to config'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_answers_to_config.py
)
( # step: Department groups
echo "--- step: "'Department groups'
set -e
fg_step='Department groups'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 23-ai-workforce-blueprint/scripts/department_groups.py --check
)
( # step: Guide writer and checker agree
echo "--- step: "'Guide writer and checker agree'
set -e
fg_step='Guide writer and checker agree'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 23-ai-workforce-blueprint/scripts/test-how-to-use-writer-check-agree.sh
)
( # step: Fleet consolidation receipt
echo "--- step: "'Fleet consolidation receipt'
set -e
fg_step='Fleet consolidation receipt'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash scripts/test-fleet-consolidation-receipt.sh
)
( # step: Migrate departments to ten
echo "--- step: "'Migrate departments to ten'
set -e
fg_step='Migrate departments to ten'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_migrate_departments_to_ten.py
)
( # step: Department layout
echo "--- step: "'Department layout'
set -e
fg_step='Department layout'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_department_layout.py
)
( # step: Digest invariant under regroup
echo "--- step: "'Digest invariant under regroup'
set -e
fg_step='Digest invariant under regroup'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_digest_invariant_under_regroup.py
)
( # step: Ten-department build
echo "--- step: "'Ten-department build'
set -e
fg_step='Ten-department build'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test-ten-department-build.py
)
( # step: WF-11 layout parity
echo "--- step: "'WF-11 layout parity'
set -e
fg_step='WF-11 layout parity'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash 23-ai-workforce-blueprint/scripts/test-wf11-layout-parity.sh
)
( # step: How-to-use docs writer and checker
echo "--- step: "'How-to-use docs writer and checker'
set -e
fg_step='How-to-use docs writer and checker'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_generate_how_to_use_docs.py
)
( # step: SOP catalogs
echo "--- step: "'SOP catalogs'
set -e
fg_step='SOP catalogs'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_sop_catalogs.py
)
( # step: SOP files home
echo "--- step: "'SOP files home'
set -e
fg_step='SOP files home'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_sop_files_home.py
)
( # step: WF-13 layout equivalence
echo "--- step: "'WF-13 layout equivalence'
set -e
fg_step='WF-13 layout equivalence'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/test_wf13_layout_equivalence.py
)
( # step: WF-12 scripts work in both layouts
echo "--- step: "'WF-12 scripts work in both layouts'
set -e
fg_step='WF-12 scripts work in both layouts'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/wf12-scripts-both-layouts.test.sh
)
( # step: WF-12 install preserves SOP symlinks
echo "--- step: "'WF-12 install preserves SOP symlinks'
set -e
fg_step='WF-12 install preserves SOP symlinks'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/wf12-install-preserves-sop-symlinks.test.sh
)
( # step: Double persona routing
echo "--- step: "'Double persona routing'
set -e
fg_step='Double persona routing'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/test_double_persona_routing.py
)
( # step: Every pattern-discovered wfc test
echo "--- step: "'Every pattern-discovered wfc test'
set -e
fg_step='Every pattern-discovered wfc test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
found=0
for test_file in 23-ai-workforce-blueprint/scripts/test_wfc_*.py; do
  [ -e "$test_file" ] || continue
  found=$((found + 1))
  echo "== $test_file"
  python3 -B "$test_file"
done
for test_file in tests/unit/wfc-*.test.sh; do
  [ -e "$test_file" ] || continue
  found=$((found + 1))
  echo "== $test_file"
  bash "$test_file"
done
if [ "$found" -eq 0 ]; then
  echo "FAIL: found no test_wfc_*.py or tests/unit/wfc-*.test.sh" >&2
  exit 1
fi
echo "pattern-discovered wfc tests: $found"
)
( # step: SOP no lost lines
echo "--- step: "'SOP no lost lines'
set -e
fg_step='SOP no lost lines'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards wfc-consolidation-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -B 23-ai-workforce-blueprint/scripts/sop_no_lost_lines.py --repo-root .
)
