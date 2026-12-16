#!/usr/bin/env bash
# The ZHC welcome: update path and new-client path, once only, shared marker. Fake openclaw, fake chat ids.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
export HOME="$(mktemp -d)"
bash -n 37-zhc-closeout/scripts/run-closeout.sh
python3 -I -B -m py_compile shared-utils/zhc_welcome/zhc_welcome.py
python3 -I -B shared-utils/zhc_welcome/test_zhc_welcome.py
python3 -I -B shared-utils/zhc_welcome/test_zhc_welcome_built.py
