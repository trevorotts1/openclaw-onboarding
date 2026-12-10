#!/usr/bin/env bash
# Fix pull requests (non-batch/ heads) run ONLY the required checks plus fast-guards: every
# pull_request workflow except the three required-check workflows and fast-guards must skip
# its jobs for non-batch/ heads; batch/ pull requests run every job.
set -e
cd "${GITHUB_WORKSPACE:-.}"
python3 scripts/ci/batch-required-only-check.py
python3 scripts/ci/batch-required-only-check.py --self-test
