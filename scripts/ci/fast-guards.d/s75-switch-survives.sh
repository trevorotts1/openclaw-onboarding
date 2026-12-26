#!/usr/bin/env bash
# Skill 75's engine switch survives an update and a reinstall (FIX 22, lists/drama.md line 4).
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards s75-switch-survives failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/s75-switch-survives.test.py
