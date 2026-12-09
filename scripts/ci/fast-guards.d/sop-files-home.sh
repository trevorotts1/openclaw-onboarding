#!/usr/bin/env bash
# sop-files-home.sh — every shipped procedure file's real path is under a department folder.
#
# WS12. The consolidation put each procedure file under
# 23-ai-workforce-blueprint/department-groups/<one of the eleven>/..., with a
# relative link left at the old path so old readers keep resolving. This guard
# answers three questions on ONE checkout, in this order, and fails on any no:
#
#   1. sop_zero_loss.py --repo-root .   every BEFORE file still exists, unchanged
#      unless a SOP-CHANGES row names it, and every '### SOP' section survives.
#   2. sop_path_alias.py --check .      every alias pair still resolves: the old
#      path is a link (or the named exception) onto the new path.
#   3. the placement walk below         every procedure file (.md/.json with a
#      '### SOP' heading or SOP in its name) reached through a link resolves
#      INSIDE one of the eleven department-groups/<id>/ folders. A file reached
#      through a link is counted once, at its real path.
#
# Exit 0 every check passes. Exit 1 any fails (each failing file is printed).
# Exit 2 the guard cannot run (no checkout, no python3, no baseline folder).
#
# Usage: bash scripts/ci/fast-guards.d/sop-files-home.sh [repo-root]
set -uo pipefail

ROOT="${1:-${GITHUB_WORKSPACE:-$(git rev-parse --show-toplevel 2>/dev/null)}}"
if [ -z "${ROOT:-}" ] || [ ! -d "$ROOT" ]; then
  echo "sop-files-home: not inside a git checkout (exit 2)" >&2
  exit 2
fi
cd "$ROOT" || exit 2
command -v python3 >/dev/null 2>&1 || { echo "sop-files-home: python3 missing (exit 2)" >&2; exit 2; }

SCRIPTS="$ROOT/23-ai-workforce-blueprint/scripts"
BASELINE="$ROOT/23-ai-workforce-blueprint/department-groups/_baseline"
for needed in "$SCRIPTS/sop_zero_loss.py" "$SCRIPTS/sop_path_alias.py" "$BASELINE/SOP-MAP.csv.gz"; do
  [ -f "$needed" ] || { echo "sop-files-home: missing $needed (exit 2)" >&2; exit 2; }
done

echo "--- step: zero-loss gate (sop_zero_loss.py --repo-root .)"
python3 -I "$SCRIPTS/sop_zero_loss.py" --repo-root "$ROOT"
zl=$?
if [ "$zl" -ne 0 ]; then
  echo "sop-files-home: FAIL zero-loss gate exited $zl" >&2
  exit 1
fi

echo "--- step: alias pairs still resolve (sop_path_alias.py --check .)"
python3 -I "$SCRIPTS/sop_path_alias.py" --check "$ROOT"
pa=$?
if [ "$pa" -ne 0 ]; then
  echo "sop-files-home: FAIL alias check exited $pa" >&2
  exit 1
fi

echo "--- step: every shipped procedure file's real path is under department-groups/<id>/"
# The placement rule lives in the tool, so this guard and the tool's own test
# read the same code path; the guard only decides the exit code.
python3 -I "$SCRIPTS/sop_files_home.py" --placement-check --repo "$ROOT"
pl=$?
if [ "$pl" -ne 0 ]; then
  echo "sop-files-home: FAIL placement check exited $pl" >&2
  exit 1
fi
exit 0
