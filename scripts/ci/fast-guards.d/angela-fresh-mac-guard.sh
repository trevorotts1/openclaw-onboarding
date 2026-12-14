#!/usr/bin/env bash
# QC4529 round 2: regression guard for ORDER-ANGELA-MAC-INSTALL-BUGS (B1-B19).
# Runs the fresh-Mac installer regression suite so installer-behaviour fixes
# cannot silently rot again (QC found this suite wired into NO CI guard).
set -e
cd "$GITHUB_WORKSPACE"
( # step: Shell syntax
set -e -o pipefail
set -euo pipefail
bash -n install.sh
bash -n update-skills.sh
bash -n tests/unit/angela-fresh-mac-bugs.test.sh
)
( # step: Angela fresh-Mac installer regression suite (B1-B19)
set -e -o pipefail
set -euo pipefail
bash tests/unit/angela-fresh-mac-bugs.test.sh
)
