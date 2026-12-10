#!/usr/bin/env bash
# H10: every dec6 / link / closeout / receipt test file is run by something.
#
# Folded into fast-guards (the always-boot job) so the structural check runs on
# every pull request even when `dec6-unit-tests` is path-filtered by nothing —
# the workflow runs the ten; this guard proves the LIST cannot silently grow.
# The logic lives in scripts/ci/dec6-tests-wired.py; this wrapper only runs it
# from $GITHUB_WORKSPACE like every other folded guard.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
python3 -B scripts/ci/dec6-tests-wired.py
