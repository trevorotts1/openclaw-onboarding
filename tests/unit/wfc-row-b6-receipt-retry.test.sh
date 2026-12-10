#!/usr/bin/env bash
# ROW-B6 (order B6): a half-finished move is picked up again on the next update.
#
# The updater's department step checked one receipt file and wrote a different
# one (update-skills.sh: check with no --receipt reads <tree>/.migrate-departments-
# to-ten.receipt; apply passed --receipt <oc-root>/logs/migrate-departments-to-ten
# .receipt), so a tree whose re-index never completed could never be retried: the
# next update saw no receipt, said "already", and the pending job was lost.
#
# This sources the REAL oc_migrate_departments_to_ten from update-skills.sh and
# runs TWO updates over TWO trees on one box:
#   tree A: the first update's re-index fails -> status reindex-pending
#   tree B: clean
# The second update must RETURN TO tree A and finish it (status migrated, the
# re-index actually runs again). On main tree A is reported "already" and its
# re-index never runs again.
#
# The receipt must live in the tree (the file --check reads), never in the shared
# logs folder.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATE="$ROOT/update-skills.sh"
FAILED=0
PASSED=0

say()  { printf '%s\n' "$*"; }
pass() { PASSED=$((PASSED + 1)); say "PASS: $*"; }
fail() { FAILED=$((FAILED + 1)); say "FAIL: $*"; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/minim4-ROW-B6.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

bash -n "$UPDATE" && pass "bash -n update-skills.sh" || fail "bash -n update-skills.sh"

FUNCS="$TMP/functions.sh"
awk '
  /^oc_departments_status\(\)/            {on=1}
  /^oc_run_warn\(\)/                    {on=1}
  /^oc_departments_progress_running\(\)/  {on=1}
  /^oc_migrate_departments_to_ten\(\)/    {on=1}
  on {print}
  on && /^}/ {on=0; print ""}
' "$UPDATE" > "$FUNCS"
grep -q '^oc_migrate_departments_to_ten()' "$FUNCS" && pass "extracted the real department step" \
  || fail "extracted the real department step"

# One box: HOME + OC_CONFIG, two company trees under <oc>/workspace/zero-human-company.
BOX="$TMP/box"
HOME_B="$BOX/home"
OC="$HOME_B/.openclaw"
TA="$OC/workspace/zero-human-company/acme/departments"
TB="$OC/workspace/zero-human-company/beta/departments"
mkdir -p "$HOME_B" "$BOX/bin" "$BOX/run"

# fake openclaw (the step probes it only for the default re-index)
cat > "$BOX/bin/openclaw" <<'FAKE'
#!/usr/bin/env bash
exit 0
FAKE
chmod +x "$BOX/bin/openclaw"

# The fake commands are RELATIVE names ("sh reindex.sh") because this box's own
# path may contain spaces and the migration splits --reindex-cmd with shlex.
# The test cd's into $BOX/run before every run, so the names resolve there.
cat > "$BOX/run/reindex.sh" <<'FAKE'
#!/bin/sh
# Log every call; the FIRST call fails (the re-index never completed), later
# calls succeed (the operator fixed whatever broke it).
n=$(wc -l < reindex.log 2>/dev/null | tr -d ' ')
n=${n:-0}
echo "call $n $1" >> reindex.log
[ "$n" -eq 0 ] && exit 1
exit 0
FAKE
cat > "$BOX/run/health.sh" <<'FAKE'
#!/bin/sh
exit 0
FAKE
chmod +x "$BOX/run/reindex.sh" "$BOX/run/health.sh"
: > "$BOX/run/reindex.log"   # wc -l on a missing file is empty, not 0; the first call must see 0

mk_flat_tree() {
  local tree="$1"
  python3 - "$ROOT/23-ai-workforce-blueprint/scripts" "$tree" <<'PY'
import json, pathlib, sys
sys.path.insert(0, sys.argv[1])
import department_groups
root = pathlib.Path(sys.argv[2])
data = json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))
for dept in data["departments"].values():
    for specialty in dept["specialties"]:
        (root / specialty / "01-role").mkdir(parents=True, exist_ok=True)
        (root / specialty / "01-role" / "SOP.md").write_text("sop %s\n" % specialty, encoding="utf-8")
(root / "acme-widgets" / "01-role").mkdir(parents=True, exist_ok=True)
(root / "acme-widgets" / "01-role" / "SOP.md").write_text("acme\n", encoding="utf-8")
PY
}

update_once() {   # <run name>
  local name="$1"
  (
    cd "$BOX/run" || exit 1
    export HOME="$HOME_B"
    export PATH="$BOX/bin:$PATH"
    export OC_CONFIG="$OC"
    export MASTER_FILES_DIR=""
    export ZERO_HUMAN_COMPANY_DIR=""
    export SKILLS_DIR="$ROOT"
    export OC_MIGRATE_HEALTH_CMD="sh health.sh"
    export OC_MIGRATE_REINDEX_CMD="sh reindex.sh"
    unset WORKFORCE_BUILD_STATE_FILE OC_MIGRATE_REBIND_CMD OC_MIGRATE_STATE_DB ONBOARDING_DIR EXTRACTED_DIR
    # shellcheck disable=SC1090
    . "$FUNCS"
    : > "$BOX/$name.status"
    oc_migrate_departments_to_ten >"$BOX/$name.log" 2>&1
    # a copy of the status rows this run wrote
    cp "$OC/departments-migration.status" "$BOX/$name.status" 2>/dev/null || true
  )
}

status_word_for() {   # <run name> <tree>
  awk -F'\t' -v t="$2" '$3==t {w=$2} END {print w}' "$BOX/$1.status" 2>/dev/null
}

mk_flat_tree "$TA"
mk_flat_tree "$TB"

rm -f "$OC/departments-migration.status"

# --- update 1: tree A's re-index fails; tree B is clean ---------------------
update_once run1
w=$(status_word_for run1 "$TA")
[ "$w" = "reindex-pending" ] && pass "run 1: tree A ends reindex-pending" \
                             || fail "run 1: tree A status '$w' (want reindex-pending)"
w=$(status_word_for run1 "$TB")
[ "$w" = "migrated" ] && pass "run 1: tree B migrated" || fail "run 1: tree B status '$w'"

# --- the receipt is the TREE's own file, the one --check reads --------------
[ -f "$TA/.migrate-departments-to-ten.receipt" ] \
  && pass "run 1: tree A's receipt is <tree>/.migrate-departments-to-ten.receipt" \
  || fail "run 1: no per-tree receipt in tree A"
[ ! -f "$OC/logs/migrate-departments-to-ten.receipt" ] \
  && pass "run 1: no shared receipt in <oc-root>/logs (check and apply use one file)" \
  || fail "run 1: a shared receipt was written where --check never looks"

# --- update 2: the next update must return to tree A ------------------------
calls_before=$(wc -l < "$BOX/run/reindex.log" 2>/dev/null | tr -d ' ')
update_once run2
calls_after=$(wc -l < "$BOX/run/reindex.log" 2>/dev/null | tr -d ' ')
w=$(status_word_for run2 "$TA")
[ "$w" = "migrated" ] && pass "run 2: the half-finished tree A is picked up again and finishes migrated" \
                     || fail "run 2: tree A status '$w' (want migrated -- the retry never fired)"
[ "$calls_after" -gt "$calls_before" ] \
  && pass "run 2: the re-index actually ran again for tree A ($calls_before -> $calls_after calls)" \
  || fail "run 2: the re-index never ran again ($calls_before -> $calls_after calls)"

# --- update 3: a box left half-finished by the OLD updater -------------------
# Before this fix the only receipt was the shared one in the logs folder, and the
# tree was already moved (so --check has no moves to report). A box in that state
# must still be retried on the first update after the fix: the step adopts the
# shared receipt into the tree it names, --check then sees reindex pending.
TB2="$OC/workspace/zero-human-company/gamma/departments"
mk_flat_tree "$TB2"
# Move it the way the old updater did: apply once, then keep ONLY a shared receipt.
( cd "$BOX/run" && python3 "$ROOT/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py" \
    --apply --departments "$TB2" --reindex-cmd "sh reindex.sh" --embedding-health-cmd "sh health.sh" \
    >"$BOX/gamma-apply.log" 2>&1 )
mkdir -p "$OC/logs"
python3 - "$TB2/.migrate-departments-to-ten.receipt" "$OC/logs/migrate-departments-to-ten.receipt" <<'PY'
import json, sys
per_tree, legacy = sys.argv[1], sys.argv[2]
data = json.load(open(per_tree, encoding="utf-8"))
data["reindexPending"] = True          # the half-finished job the old updater lost
json.dump(data, open(legacy, "w", encoding="utf-8"))
PY
rm -f "$TB2/.migrate-departments-to-ten.receipt"   # the old updater never wrote one
calls_before=$(wc -l < "$BOX/run/reindex.log" 2>/dev/null | tr -d ' ')
calls_before=${calls_before:-0}
update_once run3
w=$(status_word_for run3 "$TB2")
[ "$w" = "migrated" ] && pass "run 3: a legacy shared receipt is adopted and the half-finished tree finishes (status '$w')" \
                     || fail "run 3: legacy receipt ignored -- status '$w' (want migrated)"
calls_after=$(wc -l < "$BOX/run/reindex.log" 2>/dev/null | tr -d ' ')
[ "$calls_after" -gt "$calls_before" ] \
  && pass "run 3: the adopted tree's re-index ran again ($calls_before -> $calls_after calls)" \
  || fail "run 3: the adopted tree's re-index never ran again ($calls_before -> $calls_after calls)"

say ""
say "=============================================="
say "PASSED=$PASSED FAILED=$FAILED"
[ "$FAILED" -eq 0 ] && say "RESULT PASS" || say "RESULT FAIL"
[ "$FAILED" -eq 0 ] || exit 1
