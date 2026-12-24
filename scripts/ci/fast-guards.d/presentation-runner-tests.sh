#!/usr/bin/env bash
# Runs every unit test under the Presentation runner tests folder on GitHub. Each unit adds its own
# folder there, so the folder is found and swept, never named. Step bodies run in their own subshell
# like a workflow step (own cwd, env and shell options). A failing step prints a ::error:: annotation
# naming the guard and the step, so blame stays exact.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
export PYTHONDONTWRITEBYTECODE=1
RUN_TESTS="23-ai-workforce-blueprint/templates/role-library/presentations/scripts/runner/tests"
( # step: Install pytest (the one package the runner tests need beyond the standard library)
echo "--- step: "'Install pytest (the one package the runner tests need beyond the standard library)'
set -e
fg_step='Install pytest (the one package the runner tests need beyond the standard library)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards presentation-runner-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -c 'import pytest' 2>/dev/null || python3 -m pip install --quiet pytest
)
( # step: Run every runner test file on its own
echo "--- step: "'Run every runner test file on its own'
set -e
fg_step='Run every runner test file on its own'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards presentation-runner-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -uo pipefail
count=0
failed=0
while IFS= read -r t; do
  [ -n "$t" ] || continue
  count=$((count + 1))
  echo "── $t"
  if ! python3 -m pytest -q -p no:cacheprovider "$t"; then
    failed=$((failed + 1))
  fi
done < <(find "$RUN_TESTS" -type f \( -name 'test_*.py' -o -name '*_test.py' \) -not -path '*/__pycache__/*' | sort)
if [ "$count" -eq 0 ]; then
  echo "::error::fast-guards presentation-runner-tests: no test files found under $RUN_TESTS"
  exit 1
fi
echo "runner tests: $count files, $((count - failed)) passed, $failed failed"
[ "$failed" -eq 0 ] || exit 1
)
