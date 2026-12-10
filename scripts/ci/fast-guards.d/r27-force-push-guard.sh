#!/usr/bin/env bash
# Folded from .github/workflows/r27-safety-audit.yml (the offline, network-free half).
# Proves scripts/check-force-push.py DISCRIMINATES: 14 cases drive a fake `gh` so
# the checker is shown red on a real force-push, on a lone direct merge, and on an
# unread feed, and green only when the feed was actually read and clean.
#
# The LIVE audit (real GitHub activity for the three repositories) is the workflow
# r27-safety-audit.yml's scheduled job; it needs a token and is not run here.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
( # step: Discrimination suite
echo "--- step: Discrimination suite"
set -e
set -o pipefail
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards r27-force-push-guard: step \"Discrimination suite\" failed (exit $fg_rc)"' EXIT
set -euo pipefail
python3 -I -B tests/unit/check-force-push.test.py
echo "✓ check-force-push.py goes red on a force-push, a lone direct merge and an UNREAD feed, and green only on a read, clean window (order R27)"
)
