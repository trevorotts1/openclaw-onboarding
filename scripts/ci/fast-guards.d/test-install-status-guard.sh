#!/usr/bin/env bash
# P11: a test install on a named box is proven, unproven or red from the roll's own receipts.
set -e
cd "$GITHUB_WORKSPACE"
python3 -B tests/unit/test-test-install-status.py
echo "test-install-status-guard: PASS"
