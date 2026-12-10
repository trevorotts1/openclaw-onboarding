#!/usr/bin/env bash
# VPS FIX 5 (spec item 5): the qwen-mm skill-collision fixer + its wiring.
# Runs the unit suite (canonical rename, idempotence, legacy migration,
# updater/atomic/self-update hooks with mutation controls). One guard per
# file per the fast-guards.d convention; registered in the sibling .json.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
export TMPDIR="${TMPDIR:-${RUNNER_TEMP:-/tmp}}"
bash -n scripts/fix-qwen-skill-collision.sh update-skills.sh install.sh \
  scripts/oc-atomic-upgrade.sh scripts/self-update.sh \
  tests/unit/fix-qwen-skill-collision.test.sh
echo "bash -n: PASS"
bash tests/unit/fix-qwen-skill-collision.test.sh
echo "fix-qwen-skill-collision-guard: PASS"
