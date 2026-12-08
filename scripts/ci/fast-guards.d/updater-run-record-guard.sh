#!/usr/bin/env bash
# ONB-RUNRECORD: update-skills.sh end-of-run record (running -> finished with true exit code, incl. TERM/HUP/INT).
set -e
cd "$GITHUB_WORKSPACE"
bash -n update-skills.sh
bash tests/unit/update-skills-run-record.test.sh
