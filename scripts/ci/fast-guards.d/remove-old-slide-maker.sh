#!/usr/bin/env bash
# An update and a re-install take the retired slide maker's own files off a box, and nothing a client made.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards remove-old-slide-maker failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/remove-old-slide-maker.test.py
