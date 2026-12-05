#!/usr/bin/env bash
# test-fleet-consolidation-receipt.sh — F-07 test for the fleet consolidation receipt.
#
# Builds a throwaway flat box, takes a receipt, migrates it with the real
# migration script, takes a second receipt, and proves:
#   receipt -> migrate -> receipt -> --compare prints MATCH, exit 0
#   an unmigrated after receipt (layout flat) fails the compare, exit 1
#   an after receipt with one dangling old-path link fails, exit 1
#   a changed build artifact still fails, exit 1
#   --precheck passes only when the three gated check runs are success
# Temporary folder only.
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
MIGRATE="$S23/scripts/migrate-departments-to-ten.py"
WC="$S23/scripts/workforce_completion.py"

TMP="${TMPDIR:-/tmp}/fcr-receipt-test.$$"
rm -rf "$TMP"
mkdir -p "$TMP"
TMP=$(cd "$TMP" && pwd)
trap 'rm -rf "$TMP"' EXIT INT TERM
export HOME="$TMP/home"
mkdir -p "$HOME"

FAILS=0
ok()  { printf 'ok %s\n' "$1"; }
bad() { printf 'FAIL %s\n' "$1"; FAILS=$((FAILS + 1)); }
want_eq() {
  if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (want [$3] got [$2])"; fi
}

# 1. Build a flat box: one specialty for each of the ten departments.
BOX="$TMP/box"
DEPT="$BOX/zero-human-company/acme/departments"
for s in video customer-support legal research marketing scheduling-dispatch \
         personal-assistant healer sales funnels; do
  mkdir -p "$DEPT/$s"
done
MKT="$DEPT/marketing"
mkdir -p "$MKT/sops" "$MKT/memory" "$MKT/logs" "$DEPT/my-own-team"
printf 'FXC_FIXTURE_SOPS_A_7c1e\n'      > "$MKT/sops/a.md"
printf 'FXC_FIXTURE_OWNER_PROC_4b9d\n' > "$MKT/owner-procedures.md"
printf 'FXC_FIXTURE_MEMORY_D_2f83\n'   > "$MKT/memory/d.md"
printf 'FXC_FIXTURE_MEMORY_MD_9a11\n'  > "$MKT/MEMORY.md"
printf 'FXC_FIXTURE_OWN_5c22\n'        > "$DEPT/my-own-team/own.md"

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
  ok "1 box built (flat, ten specialties + one custom team)"
else
  bad "1 box built"
fi

# 2. Before receipt: the box is honestly flat.
BEFORE="$TMP/before.txt"
bash "$RECEIPT" --workspace "$BOX" > "$BEFORE" 2> "$TMP/before.err"
want_eq "2a before receipt exits 0" "$?" "0"
if grep -qx 'layout: flat' "$BEFORE"; then ok "2b before receipt says layout: flat"; else bad "2b before receipt says layout: flat"; fi
if grep -qx 'departments_shown: 10' "$BEFORE"; then ok "2c departments_shown counted from the box"; else bad "2c departments_shown counted from the box"; fi
if grep -qx 'old_path_links: 0' "$BEFORE"; then ok "2d no old-path links yet"; else bad "2d no old-path links yet"; fi

# 3. Negative control: an unmigrated after receipt fails the compare on layout.
FLAT_AFTER="$TMP/flat-after.txt"
bash "$RECEIPT" --workspace "$BOX" > "$FLAT_AFTER" 2> "$TMP/flat-after.err"
bash "$RECEIPT" --compare "$BEFORE" "$FLAT_AFTER" > "$TMP/cmp-flat.out" 2> "$TMP/cmp-flat.err"
want_eq "3a unmigrated after receipt fails compare" "$?" "1"
if grep -q 'not the ten-department layout' "$TMP/cmp-flat.err"; then
  ok "3b failure names the layout"
else
  bad "3b failure names the layout"
fi

# 4. Migrate with the real script (no re-index / health side effects in a test).
bash "$RECEIPT" --workspace "$BOX" > /dev/null 2>&1
python3 -I "$MIGRATE" --apply --departments "$DEPT" \
  --reindex-cmd true --embedding-health-cmd true \
  --receipt "$TMP/migrate.receipt" > "$TMP/migrate.out" 2> "$TMP/migrate.err"
want_eq "4a migration exits 0" "$?" "0"

# Runtime writes and a state rewrite after the migration must not disturb it.
printf 'FXC_FIXTURE_MEMORY_D_2f83 second line\n' >> "$MKT/memory/d.md"
printf 'FXC_FIXTURE_LOG_X_55aa\n'               >  "$MKT/logs/x.md"
printf 'FXC_FIXTURE_MEMORY_MD_9a11 rewritten\n' >> "$MKT/MEMORY.md"
state_write "after"
mkdir -p "$BOX/skills"
cp -R "$S23" "$BOX/skills/"
ok "4b after-state applied"

# 5. After receipt and a clean compare across the migration and runtime writes.
AFTER="$TMP/after.txt"
bash "$RECEIPT" --workspace "$BOX" > "$AFTER" 2> "$TMP/after.err"
bash "$RECEIPT" --compare "$BEFORE" "$AFTER" > "$TMP/cmp.out" 2> "$TMP/cmp.err"
want_eq "5a compare matches across migrate + runtime writes + a state rewrite" "$?" "0"
if grep -qx 'MATCH' "$TMP/cmp.out"; then ok "5b compare prints MATCH"; else bad "5b compare prints MATCH"; fi
if grep -qx 'layout: ten' "$AFTER"; then ok "5c after receipt says layout: ten"; else bad "5c after receipt says layout: ten"; fi
if grep -qx 'dangling_links: 0' "$AFTER"; then ok "5d zero dangling links"; else bad "5d zero dangling links"; fi
if grep -qx 'old_path_links: 10' "$AFTER"; then ok "5e ten old-path links"; else bad "5e ten old-path links"; fi
if grep -qx 'departments_shown: 10' "$AFTER"; then ok "5f departments_shown still counted from the box"; else bad "5f departments_shown still counted from the box"; fi
if grep -qx 'specialties_duplicated: 0' "$AFTER"; then ok "5g specialties_duplicated: 0"; else bad "5g specialties_duplicated: 0"; fi
if grep -qx 'custom_departments: 1 (my-own-team)' "$AFTER"; then
  ok "5h custom_departments: 1 (my-own-team)"
else
  bad "5h custom_departments: 1 (my-own-team)"
fi

# 6. Negative control: one dangling old-path link fails the compare.
ln -s nowhere-at-all "$DEPT/ghost"
DANGLING="$TMP/after-dangling.txt"
bash "$RECEIPT" --workspace "$BOX" > "$DANGLING" 2> "$TMP/dangling.err"
if grep -qx 'dangling_links: 1' "$DANGLING"; then ok "6a receipt sees the dangling link"; else bad "6a receipt sees the dangling link"; fi
bash "$RECEIPT" --compare "$BEFORE" "$DANGLING" > "$TMP/cmp-dangling.out" 2> "$TMP/cmp-dangling.err"
want_eq "6b one dangling link fails compare" "$?" "1"
if grep -q 'dangling old-path links' "$TMP/cmp-dangling.err"; then
  ok "6c failure names the dangling links"
else
  bad "6c failure names the dangling links"
fi
rm -f "$DEPT/ghost"

# 7. Negative control: a real build file changes.
printf 'FXC_FIXTURE_OWNER_PROC_4b9d changed\n' >> "$MKT/owner-procedures.md"
AFTER2="$TMP/after2.txt"
bash "$RECEIPT" --workspace "$BOX" > "$AFTER2" 2> "$TMP/after2.err"
bash "$RECEIPT" --compare "$BEFORE" "$AFTER2" > "$TMP/cmp2.out" 2> "$TMP/cmp2.err"
want_eq "7a a changed build file fails compare" "$?" "1"
if grep -qx 'DIFFER' "$TMP/cmp2.err"; then ok "7b compare prints DIFFER"; else bad "7b compare prints DIFFER"; fi

# 8. The receipt's runtime lists equal workforce_completion.py's lists.
if python3 -I - "$WC" "$RECEIPT" <<'PY'
import sys
wc = open(sys.argv[1], encoding="utf-8").read()
rc = open(sys.argv[2], encoding="utf-8").read()

def grab(text, marker):
    i = text.index(marker)
    j = text.index("{", i)
    k = text.index("}", j)
    block = text[j:k + 1]
    return set(__import__("re").findall(r'"([^"]*)"', block) + __import__("re").findall(r"'([^']*)'", block))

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
  ok "8 runtime lists equal workforce_completion.py"
else
  bad "8 runtime lists equal workforce_completion.py"
fi

# 9. No receipt leaks the text of any fixture file.
if grep -q 'FXC_FIXTURE_' "$BEFORE" "$AFTER" "$AFTER2"; then
  bad "9 receipts do not leak fixture file text"
else
  ok "9 receipts do not leak fixture file text"
fi

# 10. --precheck gate: one gh api call, all three runs must be success.
BIN="$TMP/bin"
mkdir -p "$BIN"
cat > "$BIN/gh" <<'EOF'
#!/usr/bin/env bash
case "${GH_STUB_MODE:-success}" in
  fail)
    printf '%s\n' '{"check_runs":[{"name":"wfc-consolidation-guard","conclusion":"success"},{"name":"wfc-consolidation-e2e","status":"completed","conclusion":"failure"},{"name":"fast-guards (all folded guards)","conclusion":"success"}]}'
    ;;
  missing)
    printf '%s\n' '{"check_runs":[{"name":"wfc-consolidation-guard","conclusion":"success"},{"name":"fast-guards (all folded guards)","conclusion":"success"}]}'
    ;;
  lookalike)
    printf '%s\n' '{"check_runs":[{"name":"wfc-consolidation-guard","conclusion":"success"},{"name":"wfc-consolidation-e2e","conclusion":"success"},{"name":"fast-guards-other","conclusion":"success"}]}'
    ;;
  *)
    printf '%s\n' '{"check_runs":[{"name":"wfc-consolidation-guard","conclusion":"success"},{"name":"wfc-consolidation-e2e","conclusion":"success"},{"name":"fast-guards (all folded guards)","conclusion":"success"}]}'
    ;;
esac
exit 0
EOF
chmod +x "$BIN/gh"
PATH="$BIN:$PATH" GH_STUB_MODE=success FCR_REPO=f07/test \
  bash "$RECEIPT" --workspace "$BOX" --precheck deadbeef > "$TMP/precheck-ok.txt" 2> "$TMP/precheck-ok.err"
want_eq "10a precheck passes on three green runs" "$?" "0"
if grep -qx 'commit: deadbeef' "$TMP/precheck-ok.txt"; then
  ok "10b precheck writes the commit into the receipt"
else
  bad "10b precheck writes the commit into the receipt"
fi
PATH="$BIN:$PATH" GH_STUB_MODE=fail FCR_REPO=f07/test \
  bash "$RECEIPT" --workspace "$BOX" --precheck deadbeef > "$TMP/precheck-bad.txt" 2> "$TMP/precheck-bad.err"
want_eq "10c precheck fails on a red e2e run" "$?" "1"
if grep -q 'PRECHECK FAIL' "$TMP/precheck-bad.err"; then
  ok "10d failure names the precheck"
else
  bad "10d failure names the precheck"
fi
PATH="$BIN:$PATH" GH_STUB_MODE=missing FCR_REPO=f07/test \
  bash "$RECEIPT" --workspace "$BOX" --precheck deadbeef > /dev/null 2> "$TMP/precheck-missing.err"
want_eq "10e precheck fails when a gate is missing" "$?" "1"
PATH="$BIN:$PATH" GH_STUB_MODE=lookalike FCR_REPO=f07/test \
  bash "$RECEIPT" --workspace "$BOX" --precheck deadbeef > /dev/null 2> "$TMP/precheck-look.err"
want_eq "10f fast-guards-other alone does not count as fast-guards" "$?" "1"

if [ "$FAILS" -eq 0 ]; then
  printf 'PASS receipt test\n'
  exit 0
fi
printf 'FAIL %d assertion(s)\n' "$FAILS"
exit 1
