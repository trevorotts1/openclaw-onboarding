#!/usr/bin/env bash
# tests/unit/skill70-qc-em-dash-gate.test.sh
#
# Skill 70 QC check 6: the no-em-dash punctuation gate scans the skill's own
# tests/ folder too. The test-wire.sh pointer fixture writes its dash as a
# Python escape so the gate stays strict and the shipped skill passes.
# Proves both cases:
#   A. the shipped skill's QC exits 0 and the no-em-dash check reports PASS,
#      and the fixture's escape still renders U+2014 at runtime
#   B. a literal em dash in a tests/ fixture still FAILS the gate (exit 1)
#      and the FAIL line names the offending file
# Exit 0 = both cases proven. Exit 1 = a case failed.

set -u
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/../.." && pwd)"
SRC="$REPO_ROOT/70-lean-core-file-system"
PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); echo "  ok   $*"; }
bad() { FAIL=$((FAIL + 1)); echo "  FAIL $*"; }

echo "skill70-qc-em-dash-gate battery"
[ -f "$SRC/qc-70-lean-core-file-system.sh" ] || { echo "FAIL: QC script missing at $SRC"; exit 1; }

WORK="$(mktemp -d 2>/dev/null || mktemp -d -t skill70qcgate)"
trap 'rm -rf "$WORK"' EXIT

# Case A: the shipped skill passes its own punctuation gate.
cp -R "$SRC" "$WORK/clean"
out="$(bash "$WORK/clean/qc-70-lean-core-file-system.sh" 2>&1)"; rc=$?
if [ "$rc" -eq 0 ] && printf '%s\n' "$out" | grep -q 'PASS no em dashes in the skill'; then
  ok "escaped fixture: QC exits 0 with no-em-dash PASS"
else
  bad "escaped fixture: QC exit $rc (expected 0 with no-em-dash PASS)"
  printf '%s\n' "$out" | sed 's/^/       | /'
fi

# The escape is only an escape in the fixture source; it still renders the
# real dash in the pointer text it writes at run time.
out="$(python3 - "$WORK/clean/tests/test-wire.sh" <<'PY'
import sys
src = open(sys.argv[1], encoding="utf-8").read()
assert "\u2014" not in src, "literal em dash byte in fixture source"
assert "\\u2014" in src, "fixture escape missing"
line = [l for l in src.splitlines() if "read it BEFORE acting" in l]
assert len(line) == 1, "fixture pointer line not found"
lit = line[0].split(" + sys.argv[2] + ", 1)[1].strip()
assert eval(lit) == " \u2014 read it BEFORE acting.\n", "escape does not render U+2014"
print("RENDERED_OK")
PY
)"; rc=$?
if [ "$rc" -eq 0 ] && printf '%s\n' "$out" | grep -q 'RENDERED_OK'; then
  ok "fixture escape renders U+2014 at runtime"
else
  bad "fixture escape check (exit $rc): $out"
fi

# Case B: the gate is still strict -- a literal em dash in tests/ fails QC.
cp -R "$SRC" "$WORK/dirty"
EM="$(printf '\342\200\224')"
printf '# gate probe %s literal\n' "$EM" >> "$WORK/dirty/tests/fake-openclaw.py"
out="$(bash "$WORK/dirty/qc-70-lean-core-file-system.sh" 2>&1)"; rc=$?
if [ "$rc" -eq 1 ] && printf '%s\n' "$out" | grep -q 'FAIL em dash found in:' \
   && printf '%s\n' "$out" | grep -q 'tests/fake-openclaw.py'; then
  ok "literal em dash in tests/ still fails the gate and names the file"
else
  bad "literal em dash in tests/ not caught (exit $rc)"
  printf '%s\n' "$out" | sed 's/^/       | /'
fi

echo "skill70-qc-em-dash-gate battery: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]
