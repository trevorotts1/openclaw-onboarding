#!/usr/bin/env bash
# Folded guard: one checker proof step, mechanical checks first, one brief per role
# (order R14; build-document C3, C4, C5, C7). Same two steps the December workflows
# ran; if the module is gone, the order is back to "in 22 of 133 scripts".
set -e
cd "${GITHUB_WORKSPACE:-.}"
python3 -I shared-utils/qc_proof_step.py --self-test
python3 -I tests/unit/qc-proof-step.test.py
