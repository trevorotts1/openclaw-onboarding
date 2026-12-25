#!/usr/bin/env bash
# A key never follows a redirect: shared-utils/safe_http.py, the loader and switches in shared-utils/README.md,
# and no new unlisted urlopen()/build_opener() outside shared-utils/safe_http_places.txt.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
python3 -B tests/unit/safe-http.test.py
python3 -B tests/unit/safe-http-places.test.py
echo "safe-http-guard: PASS"
