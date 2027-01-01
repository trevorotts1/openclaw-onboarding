#!/usr/bin/env bash
# Master-files selector guard (repo fix U9-2, skill 36 QC finding 2).
#
# lib-shared.sh find_master_files() and 36-ghl-mcp-setup/qc-ghl-mcp-setup.sh
# each took the first fuzzy master-files match (head -1), so a stale
# look-alike folder beat the live tree. One shared selector now prefers the
# folder holding bootstrap-references/ and refuses (rc 3, names both) when two
# folders qualify. The test is RED on main 5d92ef22c7ce and GREEN with the fix.
set -e
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"
(
echo "--- step: master-files selector test"
set -e
fg_step='master-files selector test'
trap 'fg_rc=$?; [ "$fg_rc" -eq 0 ] || echo "::error::fast-guards master-files-selector: step \"$fg_step\" failed (exit $fg_rc)"' EXIT
bash tests/unit/master-files-selector.test.sh
)
