#!/usr/bin/env bash
# Skill 71's design system: every test folder under the shared design folder, then the design-system tests in
# Skill 71's own tests folder. Each folder is found, not listed, and gets its own pytest run: a new design piece is
# covered the day it lands, and a folder whose tests cannot be collected fails (pytest exit 5) instead of passing empty.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Install test packages
echo "--- step: "'Install test packages'
set -e
fg_step='Install test packages'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill71-design-system-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -c 'import pytest, PIL, jsonschema' 2>/dev/null || python3 -m pip install --quiet pytest==8.3.4 pillow==10.4.0 jsonschema==4.10.3
)
( # step: Every test folder under the shared design folder
echo "--- step: "'Every test folder under the shared design folder'
set -eo pipefail
fg_step='Every test folder under the shared design folder'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill71-design-system-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
folders=$(find shared-utils/signature_launch/design -type f -name 'test_*.py' -exec dirname {} \; | sort -u)
[ -n "$folders" ] || { echo "no test folder found under shared-utils/signature_launch/design"; exit 1; }
while IFS= read -r folder; do
  echo "--- folder: $folder"
  python3 -m pytest -q "$folder" < /dev/null
done <<< "$folders"
)
( # step: Skill 71 design-system tests
echo "--- step: "'Skill 71 design-system tests'
set -e
fg_step='Skill 71 design-system tests'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards skill71-design-system-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
# script | its test. launch_context.py is the reader of design.css and tokens.py, and pins design.css by hash.
# A script in the tree without its test fails; a pair that is not in the tree yet is named, never silent.
while IFS='|' read -r script test; do
  if [ -f "71-blackceo-signature-page/tests/$test" ]; then
    echo "--- test: $test"
    python3 -m pytest -q "71-blackceo-signature-page/tests/$test" < /dev/null
  elif [ -f "71-blackceo-signature-page/scripts/$script" ]; then
    echo "71-blackceo-signature-page/scripts/$script has no tests/$test"
    exit 1
  else
    echo "--- not in the tree yet: $test"
  fi
done <<'PAIRS'
launch_context.py|test_launch_profile.py
wireframe_spec.py|test_wireframe_build_spec.py
web_images.py|test_web_images.py
visual_check.py|test_visual_check.py
validate_design.py|test_validate_design.py
assemble_page.py|test_assemble_page.py
visual_repair.py|test_design_system_switch.py
blind_compare.py|test_blind_compare.py
swarm_runner.py|test_swarm_runner_session_id.py
PAIRS
)
