#!/usr/bin/env bash
# FLEETFIX ONB-SQLITECAP: the OpenClaw SQLite store-cap fixer (scripts/oc-sqlite-store-cap.py).
# The tests copy the real 2026.12.5 broker files into a throw-away prefix, patch, prove idempotence,
# prove refusals leave every byte alone, and run the real reserve function under node.
set -euo pipefail
cd "$GITHUB_WORKSPACE"
python3 -m py_compile scripts/oc-sqlite-store-cap.py
bash -n update-skills.sh
bash -n scripts/oc-atomic-upgrade.sh
python3 -W ignore -I tests/unit/oc-sqlite-store-cap.test.py
echo "oc-sqlite-store-cap: PASS"
