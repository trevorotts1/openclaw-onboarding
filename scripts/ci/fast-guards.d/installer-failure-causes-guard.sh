#!/usr/bin/env bash
# ONB-FAILINSTALLERS: runs the installer failure-cause tests on the Linux CI runner.
# The >128KB cron-list check only fails on Linux (one environment string is capped at 128KB there),
# so it must run here, not only on a Mac. Added to the fold as a new guard (no old workflow).
set -e
cd "$GITHUB_WORKSPACE"
( # step: installer failure causes (output replay, unzip shim, cron list size, client-input exit, digest, skill 77 QC)
set -e -o pipefail
bash tests/unit/installer-failure-causes.test.sh
)
( # step: every skill 06 maintenance installer runs
set -e -o pipefail
bash tests/unit/skill6-maintenance-installers-all-run.test.sh
)
