#!/usr/bin/env bash
# A key never follows a redirect: shared-utils/safe_http.py, and the loader and switches in shared-utils/README.md.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
python3 -B tests/unit/safe-http.test.py
echo "safe-http-guard: PASS"
