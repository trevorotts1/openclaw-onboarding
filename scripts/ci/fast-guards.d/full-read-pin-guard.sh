#!/usr/bin/env bash
# FULL-READ, NO-SKIP RULE pin: the pinner, the rule text, the roll/install wiring and the keepers.
# Hermetic: every test builds its own fixture AGENTS.md files in a temp dir.
set -euo pipefail
cd "$GITHUB_WORKSPACE"
python3 -m py_compile scripts/pin-full-read-rule.py
bash -n scripts/full-read-pin-tick.sh
bash -n platform/mac/full-read-pin/install-full-read-pin.sh
bash -n update-skills.sh
bash -n install.sh
python3 -I -W ignore tests/unit/test_pin_full_read_rule.py
bash tests/unit/full-read-pin-integration.test.sh
python3 scripts/pin-full-read-rule.py --file AGENTS.md --check
echo "full-read-pin-guard: PASS"
