#!/usr/bin/env bash
# Runs every unit test under the Presentation runner tests folder on GitHub. Each unit adds its own
# folder there, so the folder is found and swept, never named. Step bodies run in their own subshell
# like a workflow step (own cwd, env and shell options). A failing step prints a ::error:: annotation
# naming the guard and the step, so blame stays exact.
# Every test file runs under its own time limit (PRESENTATION_RUNNER_TEST_TIMEOUT seconds, default
# 300: the slowest honest file seen on GitHub took 44s, so this is headroom, not a tight bound). A
# file that times out is named on its own ::error:: line, counts as failed, and the sweep goes on,
# so one hung file can never hold the whole run again.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
export PYTHONDONTWRITEBYTECODE=1
RUN_TESTS="23-ai-workforce-blueprint/templates/role-library/presentations/scripts/runner/tests"
( # step: Install the test packages (pytest, PyYAML, Pillow, pypdf and jsonschema: what the runner tests import beyond the standard library)
echo "--- step: "'Install the test packages (pytest, PyYAML, Pillow, pypdf and jsonschema: what the runner tests import beyond the standard library)'
set -e
fg_step='Install the test packages (pytest, PyYAML, Pillow, pypdf and jsonschema: what the runner tests import beyond the standard library)'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards presentation-runner-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -c 'import pytest, yaml, PIL, pypdf, jsonschema' 2>/dev/null || python3 -m pip install --quiet pytest pyyaml pillow pypdf jsonschema
)
( # step: Run every runner test file on its own
echo "--- step: "'Run every runner test file on its own'
set -e
fg_step='Run every runner test file on its own'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards presentation-runner-tests: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
set -uo pipefail
per_file_timeout="${PRESENTATION_RUNNER_TEST_TIMEOUT:-300}"
count=0
failed=0
while IFS= read -r t; do
  [ -n "$t" ] || continue
  count=$((count + 1))
  echo "── $t"
  # stdin is /dev/null: a test file must never read (or leave a child reading) the sweep's own pipe.
  if timeout -k 10s "${per_file_timeout}s" python3 -m pytest -q -p no:cacheprovider "$t" </dev/null; then
    rc=0
  else
    rc=$?
  fi
  if [ "$rc" -eq 124 ] || [ "$rc" -eq 137 ]; then
    echo "::error::fast-guards presentation-runner-tests: test file timed out after ${per_file_timeout}s: $t"
    failed=$((failed + 1))
  elif [ "$rc" -ne 0 ]; then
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
