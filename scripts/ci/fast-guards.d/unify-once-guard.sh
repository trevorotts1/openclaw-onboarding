#!/usr/bin/env bash
# ONB-UNIFYORDER: department AGENTS.md copies settle after one update pass.
# The filter lives in scripts/ci/fast-guards.json.
set -e
cd "$GITHUB_WORKSPACE"
( # step: Syntax-check the files in the blast radius
set -e
bash -n update-skills.sh
bash -n tests/unit/unify-runs-once-after-canonical-final.test.sh
bash -n tests/unit/update-skills-pending-flag-staleness.test.sh
)
( # step: Unify runs once after the canonical file is final; second update writes nothing
set -e
bash tests/unit/unify-runs-once-after-canonical-final.test.sh 2>&1 | tee /dev/stderr
)
( # step: UPDATE PENDING flag staleness
set -e
bash tests/unit/update-skills-pending-flag-staleness.test.sh 2>&1 | tee /dev/stderr
)
