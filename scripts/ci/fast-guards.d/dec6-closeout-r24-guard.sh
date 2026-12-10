#!/usr/bin/env bash
# R24: the December 6 close-out stays fail-closed.
# Runs the tool's own test; a pass there means a unit not merged, a wrong
# denominator or an open pin can never produce "Merged 100 percent".
set -e
cd "$GITHUB_WORKSPACE"
python3 -m py_compile shared-utils/dec6_closeout.py
python3 -m py_compile tests/unit/dec6-closeout-r24.test.py
echo "compile OK"
python3 tests/unit/dec6-closeout-r24.test.py
