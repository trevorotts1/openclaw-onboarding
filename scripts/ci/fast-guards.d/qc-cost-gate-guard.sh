#!/usr/bin/env bash
# Folded guard: quality checks and fixes cost less than the build (order R10;
# build document 9B, audit part 07 row 1, part 09 row R57).
# The December job wrote its caps in a brief and measured 4.59 to 1. If this
# module or its suite disappears, the order is back to prose only.
set -e
cd "${GITHUB_WORKSPACE:-.}"
python3 -I shared-utils/qc_cost_gate.py --self-test
python3 -I tests/unit/qc-cost-gate.test.py
