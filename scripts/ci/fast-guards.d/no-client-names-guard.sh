#!/usr/bin/env bash
# No roster client name and no 9-10 digit Telegram id in lines this PR/push adds.
# The roster is held only as SHA-256 hashes (no-client-names-guard.hashes, a JSON
# data file with a .hashes suffix so fast_guards.py load() does not read it as a
# guard entry); scripts/ci/no_client_names_guard.py documents the matching.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
python3 -I scripts/ci/no_client_names_guard.py --selftest
python3 -I scripts/ci/no_client_names_guard.py
echo "no-client-names-guard: PASS"
