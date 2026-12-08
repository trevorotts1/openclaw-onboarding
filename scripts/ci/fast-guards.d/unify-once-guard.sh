#!/usr/bin/env bash
# ONB-UNIFYORDER: department AGENTS.md copies settle after one update pass.
# The filter lives in scripts/ci/fast-guards.json.
set -eo pipefail
cd "$GITHUB_WORKSPACE"
( # step: Syntax-check the files in the blast radius
set -e
bash -n update-skills.sh
bash -n tests/unit/unify-runs-once-after-canonical-final.test.sh
bash -n tests/unit/update-skills-pending-flag-staleness.test.sh
bash -n tests/unit/update-pending-strip-keeps-markers.test.sh
)
( # step: Unify runs once after the canonical file is final; second update writes nothing
set -eo pipefail
bash tests/unit/unify-runs-once-after-canonical-final.test.sh
)
( # step: UPDATE PENDING flag staleness
set -eo pipefail
bash tests/unit/update-skills-pending-flag-staleness.test.sh
)
( # step: One shared strip pattern; install.sh copy stays line-identical; markers survive the strip
set -eo pipefail
bash tests/unit/update-pending-strip-keeps-markers.test.sh
)
