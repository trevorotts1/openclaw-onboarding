#!/usr/bin/env bash
# An update replaces an older Skill 75 and loses nothing of the client's (real old versions from git history).
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards s75-old-box-gets-release failed (exit $fg_rc)"' EXIT
python3 -B tests/unit/s75-old-box-gets-release.test.py
python3 -I -B 75-drama-song-ad-factory/tests/test_x11_install_gate.py
python3 -I -B 75-drama-song-ad-factory/tests/test_x11_preserve_inventory.py
python3 -I -B 75-drama-song-ad-factory/tests/test_x11_preserve_contract_parity.py
bash tests/unit/updater-preserves-skill75-interrupt-state.test.sh
