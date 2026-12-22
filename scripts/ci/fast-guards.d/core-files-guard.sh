#!/usr/bin/env bash
# Folded from .github/workflows/core-files-guard.yml (job core-files). Step bodies are the workflow's run: blocks, verbatim and in order;
# each runs in its own subshell like a workflow step (own cwd, env and shell options). A failing step prints a
# ::error:: annotation naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
# job: core-files
( # step: The own-file tool, its tests, the templates and the work block
echo "--- step: "'The own-file tool, its tests, the templates and the work block'
set -eo pipefail
fg_step='The own-file tool, its tests, the templates and the work block'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
export HOME="$(mktemp -d)"
python3 -I -B -m py_compile 23-ai-workforce-blueprint/scripts/core_files.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_files.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_files_ws19b.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_row_a8_ceo_owner_tools.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_wfc_core_files_missing_own.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_agent_files.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_roster.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_department_floor_core_roster.py
python3 -I -B tests/unit/test_core14_every_agent_work_block.py
)
( # step: A1 - a client box ends at about 15 agents
echo "--- step: "'A1 - a client box ends at about 15 agents'
set -eo pipefail
fg_step='A1 - a client box ends at about 15 agents'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
export HOME="$(mktemp -d)"
python3 -I -B 23-ai-workforce-blueprint/scripts/test_wfc_core09_convert.py \
  Converter.test_c16_a_client_box_ends_at_about_fifteen_agents
)
( # step: A1 - the roll's one conversion call consolidates the box
echo "--- step: "'A1 - the roll'"'"'s one conversion call consolidates the box'
set -eo pipefail
fg_step='A1 - the roll'"'"'s one conversion call consolidates the box'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
bash tests/unit/core-company-roll-hook.test.sh
)
( # step: CEO routing - the CEO role, one name per agent, repair of a half-converted box
echo "--- step: "'CEO routing - the CEO role, one name per agent, repair of a half-converted box'
set -eo pipefail
fg_step='CEO routing - the CEO role, one name per agent, repair of a half-converted box'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
export HOME="$(mktemp -d)"
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_ceo_routing.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_ceo_cc_reconcile.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_ceo_front_door_kept.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_wfc_f1_multi_tree.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_migrate_transformation_rows.py
python3 -I -B 23-ai-workforce-blueprint/scripts/test_core_convert_three_defects.py
python3 -I -B tests/unit/z06-schedule-inventory-and-bindings.test.py
python3 -I -B tests/unit/dec22-u2-ceo-id-not-main.test.py
)
( # step: Anti-vacuity - the suite goes RED on a real defect
echo "--- step: "'Anti-vacuity - the suite goes RED on a real defect'
set -eo pipefail
fg_step='Anti-vacuity - the suite goes RED on a real defect'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
export HOME="$(mktemp -d)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# Copy the two scripts a defect can be injected into, mutate the copy,
# and require the suite (run against that copy) to fail. The checkout
# itself is never mutated.
mkdir -p "$TMP/scripts"
cp -R 23-ai-workforce-blueprint "$TMP/23-ai-workforce-blueprint"
cp -R shared-utils "$TMP/shared-utils"
cp -R tests "$TMP/tests"
cp AGENTS.md "$TMP/AGENTS.md"
python3 - "$TMP/23-ai-workforce-blueprint/scripts/core_files.py" <<'PY'
import sys
path = sys.argv[1]
source = open(path, encoding="utf-8").read()
old = "SHARED_NAMES = (\"AGENTS.md\", \"TOOLS.md\", \"USER.md\")"
if source.count(old) != 1:
    sys.exit("self-test fixture stale: SHARED_NAMES is not in the expected shape")
open(path, "w", encoding="utf-8").write(
    source.replace(old, "SHARED_NAMES = ()"))
print("injected: shared block set emptied, so a 380k file can never shrink")
PY
if python3 -I -B "$TMP/23-ai-workforce-blueprint/scripts/test_core_files.py" >"$TMP/out.txt" 2>&1; then
  echo "VACUOUS SUITE: an emptied shared block set left every test green." >&2
  tail -30 "$TMP/out.txt" >&2
  exit 1
fi
grep -q "test_i1_380k_file_shrinks_and_keeps_own_text" "$TMP/out.txt" || {
  echo "Suite failed, but not on the injected shrink defect:" >&2
  tail -30 "$TMP/out.txt" >&2
  exit 1
}
echo "  OK  the suite goes red when the shrink proof is broken"
)
( # step: Anti-vacuity 2 - the chain receipt carry-forward is proved
echo "--- step: "'Anti-vacuity 2 - the chain receipt carry-forward is proved'
set -eo pipefail
fg_step='Anti-vacuity 2 - the chain receipt carry-forward is proved'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards core-files-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
export HOME="$(mktemp -d)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp -R 23-ai-workforce-blueprint "$TMP/23-ai-workforce-blueprint"
cp -R shared-utils "$TMP/shared-utils"
cp -R tests "$TMP/tests"
cp AGENTS.md "$TMP/AGENTS.md"
python3 - "$TMP/23-ai-workforce-blueprint/scripts/core_files.py" <<'PY'
import sys
path = sys.argv[1]
source = open(path, encoding="utf-8").read()
old = "            earlier_chain = [row for row in (earlier.get(\"chain\") or [])\n                             if isinstance(row, dict)]\n            chain_changes = earlier_chain + chain_changes\n"
if source.count(old) != 1:
    sys.exit("self-test fixture stale: the chain carry-forward is not in the expected shape")
open(path, "w", encoding="utf-8").write(source.replace(old, ""))
print("injected: the second --apply wipes the first run's chain rows again")
PY
if python3 -I -B "$TMP/23-ai-workforce-blueprint/scripts/test_core_files.py" >"$TMP/out.txt" 2>&1; then
  echo "VACUOUS SUITE: a wiped chain list left every test green." >&2
  tail -30 "$TMP/out.txt" >&2
  exit 1
fi
grep -q "test_i4c_chain_rewritten_file_survives_apply_apply_rollback" "$TMP/out.txt" || {
  echo "Suite failed, but not on the injected chain-wipe defect:" >&2
  tail -30 "$TMP/out.txt" >&2
  exit 1
}
echo "  OK  the suite goes red when the chain carry-forward is removed"
)
