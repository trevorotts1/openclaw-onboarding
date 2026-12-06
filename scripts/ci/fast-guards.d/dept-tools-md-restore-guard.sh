#!/usr/bin/env bash
# FR2 (2026-12-06): after OpenClaw doctor merges TOOLS.md into AGENTS.md, department agents get
# their own TOOLS.md back from the sha-verified archive and AGENTS.md back to the template; main
# and non-department agents are never touched; update-skills.sh runs it after the
# ten-department step. New guard, no old workflow; the filter lives in scripts/ci/fast-guards.json.
set -e
cd "$GITHUB_WORKSPACE"
( # step: Syntax-check every file in the blast radius
set -e
bash -n update-skills.sh
python3 -m py_compile scripts/restore-dept-tools-md.py tests/unit/restore-dept-tools-md.test.py
)
( # step: 19 cases incl. three mutation proofs and the real updater function
set -e
python3 tests/unit/restore-dept-tools-md.test.py
)
