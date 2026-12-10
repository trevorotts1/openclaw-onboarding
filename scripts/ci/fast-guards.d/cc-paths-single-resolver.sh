#!/usr/bin/env bash
# WS16 guard: ONE resolver for the Command Center's folder and database.
#
# Fails when a NEW file (outside shared-utils/cc_paths.py and tests) hardcodes
# either literal folder name:
#     projects/command-center
#     mission-control.db
# The existing hits are frozen in cc-paths-baseline.txt (one "<path>\t<name>" per
# line, generated once from this checkout). Each is listed in the WS16 ticket as
# a hand-off for the file's owner; the allow-list SHRINKS as each lands. A hit
# that disappears is fine (the baseline stays the ceiling); a hit that appears
# anywhere else fails the guard.
#
# Read-only: it greps, it writes nothing.
set -euo pipefail
cd "${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel)}"

BASE=scripts/ci/fast-guards.d/cc-paths-baseline.txt
test -f "$BASE" || { echo "cc-paths-single-resolver: FAIL (baseline $BASE missing)"; exit 1; }

scan() {
  local needle="$1"
  git grep -lF -- "$needle" -- . \
    ':!tests/*' ':!*/tests/*' ':!shared-utils/cc_paths.py' ':!scripts/ci/fast-guards.d/*' \
    || true
}

{
  scan "projects/command-center" | sed 's/$/\tprojects\/command-center/'
  scan "mission-control.db"      | sed 's/$/\tmission-control.db/'
} | sort -u > "${TMPDIR:-/tmp}/cc-paths-hits.$$.txt"

NEW=$(comm -23 "${TMPDIR:-/tmp}/cc-paths-hits.$$.txt" <(sort -u "$BASE") || true)
rm -f "${TMPDIR:-/tmp}/cc-paths-hits.$$.txt"

if [ -n "$NEW" ]; then
  echo "cc-paths-single-resolver: FAIL — new hardcoded Command Center path(s)."
  echo "Use shared-utils/cc_paths.py (cc_dir()/cc_db_path()) instead:"
  printf '%s\n' "$NEW" | sed 's/^/  /'
  exit 1
fi

echo "cc-paths-single-resolver: PASS (no new hits; $(wc -l < "$BASE" | tr -d ' ') existing listed in the WS16 ticket)"
