#!/usr/bin/env bash
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: B19 fresh-install branding reachable before interview gate
set -e
fg_step='B19 fresh-install branding reachable before interview gate'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards b19-cc-branding-guard: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
python3 -I tests/unit/check-b19-cc-branding.py "$(pwd)"
)
