#!/usr/bin/env bash
# tests/unit/no-home-delete.test.sh
#
# ORDER R21 (Trevor): "Cleanup never deletes active work."
# On 2026-12-07 at 12:29 PM Eastern an agent ran `rm -rf "$HOME"` and wiped
# the operator home folder (audit part-07 row 34, part-08 row 38).
#
# This test fails on main and passes on the branch:
#   A. main has no repository-wide guard for a whole-home delete, so the exact
#      Dec 7 command is caught by nothing in CI (.githooks/pre-commit and
#      qc-static N28 only cover OpenClaw install paths).
#   B. `trap 'rm -rf "$HOME"' EXIT` is a REAL hazard, not a style nit: mktemp
#      is executed at the same moment HOME is exported, so when mktemp fails
#      HOME is either unset (rm refuses) or still the real home (rm deletes it).
#      Two tracked tests carried that line on main.
#
# Hermetic: reads the repository only. It never runs a delete of anything.

set -uo pipefail
REPO="${REPO:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$REPO" || { echo "FATAL: cannot cd to $REPO"; exit 2; }

PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); echo "  ok $*"; }
bad() { FAIL=$((FAIL+1)); echo "  FAIL $*"; }

GUARD=scripts/ci/fast-guards.d/no-home-delete-guard.sh

echo "--- A. the repository guard exists and discriminates"
[ -f "$GUARD" ] && ok "guard present: $GUARD" || bad "guard missing: $GUARD (main catches only OpenClaw install paths)"
if [ -f "$GUARD" ]; then
  out="$(bash "$GUARD" --selftest 2>&1)"; rc=$?
  [ "$rc" -eq 0 ] && echo "$out" | grep -q 'SELFTEST PASS' \
    && ok "guard selftest PASS (it flags the Dec 7 command and clears a mktemp delete)" \
    || { bad "guard selftest rc=$rc"; echo "$out" | tail -5; }
  out="$(bash "$GUARD" 2>&1)"; rc=$?
  [ "$rc" -eq 0 ] && ok "guard scan PASS on the tree: no tracked whole-home delete" \
    || { bad "guard scan rc=$rc"; echo "$out" | head -8; }
fi

echo "--- B. the two tracked traps delete their own mktemp, never the real HOME"
# `trap '... rm -rf "$HOME"'` -> HOME must be assigned from a variable holding
# a directory this script created, and the trap must delete that variable.
for f in tests/unit/rr-e15d-pickup-retired.test.sh \
         77-council-of-wise-elders/scripts/tests/ensure-cc-access-bypass.test.sh; do
  [ -f "$f" ] || { bad "missing $f"; continue; }
  # Comments explain the old hazard; only real code counts.
  if grep -vE '^[[:space:]]*#' "$f" | grep -nE 'rm -rf[^#]*"\$HOME"|rm -rf[^#]*[[:space:]]\$HOME([^_A-Za-z]|$)' >/dev/null 2>&1; then
    bad "$f still contains a recursive delete of \$HOME"
  else
    ok "$f never deletes \$HOME itself"
  fi
  grep -qE 'TEST_HOME="\$\(mktemp -d' "$f" \
    && ok "$f exports HOME from its own mktemp (TEST_HOME)" \
    || bad "$f does not hold its temp home in TEST_HOME"
  grep -qE 'case "\$TEST_HOME" in ""\|/\)' "$f" \
    && ok "$f refuses to delete an empty or root TEST_HOME" \
    || bad "$f does not guard TEST_HOME against empty or /"
done

echo "--- C. the guard is registered where CI will run it"
python3 - "$REPO" <<'PY'
import json, os, sys
repo = sys.argv[1]
d = json.load(open(os.path.join(repo, "scripts/ci/fast-guards.json")))
e = [x for x in d if x.get("name") == "no-home-delete-guard"]
if not e:
    print("  FAIL no-home-delete-guard is not registered in scripts/ci/fast-guards.json")
    sys.exit(1)
e = e[0]
script = e.get("script")
if not script or not os.path.isfile(os.path.join(repo, script)):
    print("  FAIL registered entry names a missing script: %r" % script)
    sys.exit(1)
for ev in ("push", "pull_request"):
    n = (e.get("events") or {}).get(ev) or {}
    if not any(p.endswith("tests/unit/rr-e15d-pickup-retired.test.sh") for p in (n.get("paths") or [])):
        print("  FAIL %s paths do not select the guard for a change to the fixed test" % ev)
        sys.exit(1)
print("  ok registered, script exists, both events select it for the fixed files")
PY
[ $? -eq 0 ] && PASS=$((PASS+1)) || FAIL=$((FAIL+1))

echo
echo "RESULT: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
