#!/usr/bin/env bash
# test-fleet-consolidation-receipt.sh — FX-08 test for the fleet consolidation receipt.
#
# Builds a throwaway box, takes a before and an after receipt, and proves the
# comparison matches across runtime writes and a state rewrite while still
# failing when a real build file changes. Temporary folder only.
#
#   bash scripts/test-fleet-consolidation-receipt.sh   # every line ok, exit 0
#
# Works on macOS /bin/bash 3.2 and on Linux bash. Standard library only.

set -u
LC_ALL=C
export LC_ALL

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
S23="$REPO_ROOT/23-ai-workforce-blueprint"
RECEIPT="$REPO_ROOT/scripts/fleet-consolidation-receipt.sh"
WC="$S23/scripts/workforce_completion.py"

TMP="${TMPDIR:-/tmp}/fxc-receipt-test.$$"
rm -rf "$TMP"
mkdir -p "$TMP"
TMP=$(cd "$TMP" && pwd)
trap 'rm -rf "$TMP"' EXIT INT TERM

FAILS=0
ok()  { printf 'ok %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1"; FAILS=$((FAILS + 1)); }
want_eq() {
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (want [$3] got [$2])"; fi
}

# 1. Build a box shaped like a finished build.
BOX="$TMP/box"
DEPT="$BOX/zero-human-company/acme/departments"
MKT="$DEPT/marketing"
mkdir -p "$MKT/sops" "$MKT/memory" "$MKT/logs" "$DEPT/my-own-team"
printf 'FXC_FIXTURE_SOPS_A_7c1e\n'      > "$MKT/sops/a.md"
printf 'FXC_FIXTURE_OWNER_PROC_4b9d\n' > "$MKT/owner-procedures.md"
printf 'FXC_FIXTURE_MEMORY_D_2f83\n'   > "$MKT/memory/d.md"
printf 'FXC_FIXTURE_MEMORY_MD_9a11\n'  > "$MKT/MEMORY.md"

state_write() {
  python3 -I - "$BOX/.workforce-build-state.json" "$1" <<'PY'
import json, sys
path, stamp = sys.argv[1], sys.argv[2]
data = {
    "interviewComplete": True,
    "buildArtifactVerification": {"digest": "sha256:fxc-fixture-digest", "verified": True},
    "lastRoll": stamp,
}
with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PY
}
state_write "before"
if [ -f "$BOX/.workforce-build-state.json" ] && [ -f "$MKT/sops/a.md" ]; then
  ok "1 box built"
else
  bad "1 box built"
fi

# 2. Before receipt.
BEFORE="$TMP/before.txt"
bash "$RECEIPT" --workspace "$BOX" > "$BEFORE" 2> "$TMP/before.err"
want_eq "2 before receipt exits 0" "$?" "0"

# 3. Runtime writes, a state rewrite with the same digest, and the skill install.
printf 'FXC_FIXTURE_MEMORY_D_2f83 second line\n' >> "$MKT/memory/d.md"
printf 'FXC_FIXTURE_LOG_X_55aa\n'               >  "$MKT/logs/x.md"
printf 'FXC_FIXTURE_MEMORY_MD_9a11 rewritten\n' >> "$MKT/MEMORY.md"
state_write "after"
mkdir -p "$BOX/skills"
cp -R "$S23" "$BOX/skills/"
ok "3 after-state applied"

# 4. After receipt and a clean compare.
AFTER="$TMP/after.txt"
bash "$RECEIPT" --workspace "$BOX" > "$AFTER" 2> "$TMP/after.err"
bash "$RECEIPT" --compare "$BEFORE" "$AFTER" > "$TMP/cmp.out" 2> "$TMP/cmp.err"
want_eq "4a compare matches across runtime writes and a state rewrite" "$?" "0"
if grep -qx 'MATCH' "$TMP/cmp.out"; then ok "4b compare prints MATCH"; else bad "4b compare prints MATCH"; fi
if grep -qx 'departments_shown: 10' "$AFTER"; then ok "4c departments_shown: 10"; else bad "4c departments_shown: 10"; fi
if grep -qx 'specialties_duplicated: 0' "$AFTER"; then ok "4d specialties_duplicated: 0"; else bad "4d specialties_duplicated: 0"; fi
if grep -qx 'custom_departments: 1 (my-own-team)' "$AFTER"; then
  ok "4e custom_departments: 1 (my-own-team)"
else
  bad "4e custom_departments: 1 (my-own-team)"
fi

# 5. Negative control one: a real build file changes.
printf 'FXC_FIXTURE_OWNER_PROC_4b9d changed\n' >> "$MKT/owner-procedures.md"
AFTER2="$TMP/after2.txt"
bash "$RECEIPT" --workspace "$BOX" > "$AFTER2" 2> "$TMP/after2.err"
bash "$RECEIPT" --compare "$BEFORE" "$AFTER2" > "$TMP/cmp2.out" 2> "$TMP/cmp2.err"
want_eq "5a a changed build file fails compare" "$?" "1"
if grep -qx 'DIFFER' "$TMP/cmp2.err"; then ok "5b compare prints DIFFER"; else bad "5b compare prints DIFFER"; fi

# 6. Negative control two: before-vs-before fails the board check.
bash "$RECEIPT" --compare "$BEFORE" "$BEFORE" > "$TMP/cmp3.out" 2> "$TMP/cmp3.err"
want_eq "6a before-vs-before exits 1" "$?" "1"
if grep -q '^BOARD:' "$TMP/cmp3.err"; then ok "6b BOARD line printed"; else bad "6b BOARD line printed"; fi

# 7. The receipt's runtime lists equal workforce_completion.py's lists.
if python3 -I - "$WC" "$RECEIPT" <<'PY'
import re, sys
wc = open(sys.argv[1], encoding="utf-8").read()
rc = open(sys.argv[2], encoding="utf-8").read()

def grab(text, marker):
    i = text.index(marker)
    j = text.index("{", i)
    k = text.index("}", j)
    block = text[j:k + 1]
    return set(re.findall(r'"([^"]*)"', block) + re.findall(r"'([^']*)'", block))

def grab_sh(text, var):
    # SF-1 passes the exclusions to the embedded python as shell variables
    # (EXCLUDE_DIRS="a b c"), so read the space-separated value between quotes.
    i = text.index(var + '="')
    j = i + len(var) + 2
    k = text.index('"', j)
    return set(text[j:k].split())

a = grab(wc, "DEPT_RUNTIME_DIRS=frozenset(")
b = grab_sh(rc, "EXCLUDE_DIRS")
c = grab(wc, "RUNTIME_FILE_NAMES=frozenset(")
d = grab_sh(rc, "EXCLUDE_FILES")
if a != b:
    print("runtime dirs differ: %s vs %s" % (sorted(a), sorted(b)), file=sys.stderr)
    sys.exit(1)
if c != d:
    print("runtime files differ: %s vs %s" % (sorted(c), sorted(d)), file=sys.stderr)
    sys.exit(1)
print("runtime lists: %d dirs, %d files" % (len(a), len(c)))
PY
then
  ok "7 runtime lists equal workforce_completion.py"
else
  bad "7 runtime lists equal workforce_completion.py"
fi

# 8. No receipt leaks the text of any fixture file.
if grep -q 'FXC_FIXTURE_' "$BEFORE" "$AFTER" "$AFTER2"; then
  bad "8 receipts do not leak fixture file text"
else
  ok "8 receipts do not leak fixture file text"
fi

if [ "$FAILS" -eq 0 ]; then
  printf 'PASS receipt test\n'
  exit 0
fi
printf 'FAIL %d assertion(s)\n' "$FAILS"
exit 1
