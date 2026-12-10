#!/usr/bin/env bash
# ROW-A26 (2026-12-09): the CORE-07 rule reaches General's head workspace.
# General has no department container; its head's own seven files live at
# operations-delivery/general-task, two levels down, where the old skip could
# not reach -- so a head writing them flipped a finished client to "partial".
# This guard runs the proof (which also proves the released origin/main copy
# still flips, so the gap cannot silently come back) plus the two CORE-07 and
# WF-05 digests it must not change. New guard, no old workflow; the filter
# lives in scripts/ci/fast-guards.json.
set -e
cd "$GITHUB_WORKSPACE"
( # step: Syntax-check the blast radius
set -e
python3 -m py_compile \
  23-ai-workforce-blueprint/scripts/workforce_completion.py \
  23-ai-workforce-blueprint/scripts/test_wfc_a26_general_head_home.py
)
( # step: ROW-A26 proof (released main flips, v4 does not, v1-v3 unchanged)
set -e
cd 23-ai-workforce-blueprint/scripts
python3 test_wfc_a26_general_head_home.py
)
( # step: the CORE-07 and WF-05 contracts this change must not move
set -e
cd 23-ai-workforce-blueprint/scripts
python3 test_wfc_head_files_never_flip.py
python3 test_digest_invariant_under_regroup.py
)
