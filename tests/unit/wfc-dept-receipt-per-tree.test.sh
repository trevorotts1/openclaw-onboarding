#!/usr/bin/env bash
# B6/B7 (Addendum WS20-d; WS4-a is already on main, 4220): the updater's
# departments step must pass NO shared --receipt path, so check and apply read
# and write the same PER-TREE receipt (<tree>/.migrate-departments-to-ten.receipt)
# and a rollback of one tree can never be overwritten by the next tree's run.
#
# Sources the REAL oc_migrate_departments_to_ten with a temp HOME and a fake
# openclaw, on a box with TWO companies, then proves:
#   1. each tree holds its own receipt after the step (none shared);
#   2. a rollback undoes one company's move and leaves the other's alone;
#   3. re-running the step keeps each tree's FIRST applied receipt in place
#      (a stamped sibling is added, the first receipt is never overwritten).
#
# Run: bash tests/unit/wfc-dept-receipt-per-tree.test.sh
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATE="$ROOT/update-skills.sh"
FAILED=0
PASSED=0

say()  { printf '%s\n' "$*"; }
pass() { PASSED=$((PASSED + 1)); say "PASS: $*"; }
fail() { FAILED=$((FAILED + 1)); say "FAIL: $*"; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/minim4-B7-receipt.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

# --- bash -n -------------------------------------------------------------
bash -n "$UPDATE" && pass "bash -n update-skills.sh" || fail "bash -n update-skills.sh"

# --- the real function, sourced from the real file ------------------------
FUNCS="$TMP/functions.sh"
awk '
  /^oc_departments_status\(\)/            {on=1}
  /^oc_departments_progress_running\(\)/  {on=1}
  /^oc_migrate_departments_to_ten\(\)/    {on=1}
  /^oc_assert_no_dangling_skill_links\(\)/{on=1}
  on {print}
  on && /^}/ {on=0; print ""}
' "$UPDATE" > "$FUNCS"

for fn in oc_departments_status oc_departments_progress_running \
          oc_migrate_departments_to_ten oc_assert_no_dangling_skill_links; do
  grep -q "^${fn}()" "$FUNCS" && pass "extracted $fn" || fail "extracted $fn"
done

# --- fakes -----------------------------------------------------------------
FAKE_HEALTH="$TMP/fake-health.sh"
printf '#!/bin/sh\nexit 0\n' > "$FAKE_HEALTH"; chmod +x "$FAKE_HEALTH"
FAKE_REINDEX="$TMP/fake-reindex.sh"
printf '#!/bin/sh\nexit 0\n' > "$FAKE_REINDEX"; chmod +x "$FAKE_REINDEX"

PY="$ROOT/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"

# The migration splits its command templates with shlex, so a lane path with
# spaces in it must be quoted inside the template string.
q() { printf "'%s'" "$1"; }

mk_flat_tree() {
  local tree="$1"
  mkdir -p "$tree"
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
PY
}

receipt_root() {
  python3 - "$1" <<'PY'
import json, sys
try:
    with open(sys.argv[1]) as fh:
        print(json.load(fh).get("departmentsRoot", ""))
except Exception:
    print("")
PY
}

is_ten() {
  # Every physical container folder exists as a real container. The count
  # follows department_layout.physical_container_ids(): WS4B (PR 4211) made
  # `general` a real folder, so the migrated tree holds eleven containers,
  # not the ten the old naming map produced. (Name kept: the layout is still
  # the "migrate to ten" layout this test was written for.)
  python3 - "$ROOT/23-ai-workforce-blueprint/scripts" "$1" <<'PY'
import pathlib, sys
sys.path.insert(0, sys.argv[1])
import department_layout
root = pathlib.Path(sys.argv[2])
want = department_layout.physical_container_ids()
n = 0
for dept in want:
    p = root / dept
    if p.is_dir() and not p.is_symlink() and department_layout.is_department_container(p):
        n += 1
sys.exit(0 if n == len(want) else 1)
PY
}

run_step() {
  local home="$1"
  mkdir -p "$TMP/bin"
  cat > "$TMP/bin/openclaw" <<'FAKE'
#!/usr/bin/env bash
exit 0
FAKE
  chmod +x "$TMP/bin/openclaw"
  (
    export HOME="$home"
    export PATH="$TMP/bin:$PATH"
    export OC_CONFIG="$home/.openclaw"
    export MASTER_FILES_DIR=""
    export ZERO_HUMAN_COMPANY_DIR=""
    export SKILLS_DIR="$ROOT"
    export OC_MIGRATE_HEALTH_CMD="$(q "$FAKE_HEALTH")"
    export OC_MIGRATE_REINDEX_CMD="$(q "$FAKE_REINDEX")"
    unset WORKFORCE_BUILD_STATE_FILE
    . "$FUNCS"
    oc_migrate_departments_to_ten
  )
}

# --- two companies on one box ---------------------------------------------
HOME2="$TMP/home2"
mkdir -p "$HOME2"
TA="$HOME2/.openclaw/workspace/zero-human-company/acme/departments"
TB="$HOME2/.openclaw/workspace/zero-human-company/beta/departments"
mk_flat_tree "$TA"
mk_flat_tree "$TB"

run_step "$HOME2" >"$TMP/run1.log" 2>&1

is_ten "$TA" && pass "run 1: tree A in the ten layout" || fail "run 1: tree A not in the ten layout"
is_ten "$TB" && pass "run 1: tree B in the ten layout" || fail "run 1: tree B not in the ten layout"

RA="$TA/.migrate-departments-to-ten.receipt"
RB="$TB/.migrate-departments-to-ten.receipt"
[ -f "$RA" ] && pass "run 1: receipt inside tree A" || fail "run 1: no receipt inside tree A"
[ -f "$RB" ] && pass "run 1: receipt inside tree B" || fail "run 1: no receipt inside tree B"
[ "$(receipt_root "$RA")" = "$TA" ] && pass "run 1: tree A's receipt names tree A" || fail "run 1: tree A's receipt names the wrong root (got '$(receipt_root "$RA")')"
[ "$(receipt_root "$RB")" = "$TB" ] && pass "run 1: tree B's receipt names tree B" || fail "run 1: tree B's receipt names the wrong root (got '$(receipt_root "$RB")')"

SHARED="$HOME2/.openclaw/logs/migrate-departments-to-ten.receipt"
[ ! -e "$SHARED" ] && pass "run 1: no shared receipt written to logs/" || fail "run 1: shared receipt written to logs/ (one receipt for all trees)"

# A rollback of ONE tree leaves the other alone.
OUT="$(python3 -I "$PY" --rollback --departments "$TA" 2>&1)" && rc=0 || rc=$?
[ "$rc" = "0" ] && pass "rollback: tree A receipt undoes tree A (rc=0)" || fail "rollback: tree A rc=$rc ($OUT)"
is_ten "$TB" && pass "rollback: tree B still in the ten layout after A was rolled back" \
              || fail "rollback: tree B was undone by tree A's rollback"
[ -f "$RB" ] && pass "rollback: tree B's receipt still there" || fail "rollback: tree B's receipt is gone"

# A second apply run NEVER overwrites the first applied receipts.
if [ -f "$RA" ] && [ -f "$RB" ]; then
  SUM_A="$(sha256sum "$RA" | awk '{print $1}')"
  SUM_B="$(sha256sum "$RB" | awk '{print $1}')"
  # Tree A was rolled back above; re-apply it so run 2 touches both trees.
  python3 -I "$PY" --apply --departments "$TA" \
      --reindex-cmd "$(q "$FAKE_REINDEX")" --embedding-health-cmd "$(q "$FAKE_HEALTH")" >/dev/null 2>&1
  run_step "$HOME2" >"$TMP/run2.log" 2>&1
  [ "$(sha256sum "$RA" | awk '{print $1}')" = "$SUM_A" ] \
    && pass "run 2: tree A's first receipt is unchanged" \
    || fail "run 2: tree A's first receipt was overwritten"
  [ "$(sha256sum "$RB" | awk '{print $1}')" = "$SUM_B" ] \
    && pass "run 2: tree B's first receipt is unchanged" \
    || fail "run 2: tree B's first receipt was overwritten"
else
  fail "prep: receipts missing before the never-overwrite check"
fi

# --- the fix text: no whole-function re-run --------------------------------
SOURCED="$(sed -n '/^oc_migrate_departments_to_ten() {/,/^oc_run_warn\|^oc_convert_core_company/p' "$UPDATE" | head -120)"
if printf '%s' "$SOURCED" | grep -Eq '^[[:space:]]*--receipt[[:space:]]'; then
  fail "fix text: the function's apply call still passes an explicit --receipt"
else
  pass "fix text: the function's apply call passes no --receipt"
fi

# --- WS20-d's own scenario: a tree left "reindex pending" is returned to -----
# Tree C's apply ends rc=4 (reindex pending); tree D is applied cleanly AFTER
# it. C's next --check must still exit 4 (the next update returns to it),
# and D's must exit 0. On main both trees share one receipt, so D's clean
# receipt overwrites C's pending word and C's check exits 0.
HOME3="$TMP/home3"
mkdir -p "$HOME3"
TC="$HOME3/.openclaw/workspace/zero-human-company/acme/departments"
TD="$HOME3/.openclaw/workspace/zero-human-company/beta/departments"
mk_flat_tree "$TC"
mk_flat_tree "$TD"
FAKE_REINDEX_FAIL="$TMP/fake-reindex-fail.sh"
printf '#!/bin/sh\nexit 127\n' > "$FAKE_REINDEX_FAIL"; chmod +x "$FAKE_REINDEX_FAIL"
python3 -I "$PY" --apply --departments "$TC" \
    --reindex-cmd "$(q "$FAKE_REINDEX_FAIL")" --embedding-health-cmd "$(q "$FAKE_HEALTH")" >/dev/null 2>&1
RC_C_APPLY=$?
python3 -I "$PY" --apply --departments "$TD" \
    --reindex-cmd "$(q "$FAKE_REINDEX")" --embedding-health-cmd "$(q "$FAKE_HEALTH")" >/dev/null 2>&1
RC_D_APPLY=$?
python3 -I "$PY" --check --departments "$TC" >/dev/null 2>&1; RC_C=$?
python3 -I "$PY" --check --departments "$TD" >/dev/null 2>&1; RC_D=$?
[ "$RC_C_APPLY" = "4" ] && pass "reindex-pending: tree C's apply ended rc=4" \
                        || fail "reindex-pending: tree C apply rc=$RC_C_APPLY (want 4)"
[ "$RC_D_APPLY" = "0" ] && pass "reindex-pending: tree D's apply ended rc=0" \
                        || fail "reindex-pending: tree D apply rc=$RC_D_APPLY (want 0)"
[ "$RC_C" = "4" ] && pass "reindex-pending: the next update returns to tree C (check rc=4)" \
                  || fail "reindex-pending: tree C check rc=$RC_C (want 4; D's run overwrote C's receipt)"
[ "$RC_D" = "0" ] && pass "reindex-pending: tree D's check is clean (rc=0)" \
                  || fail "reindex-pending: tree D check rc=$RC_D (want 0)"

say "RESULT: $PASSED passed, $FAILED failed"
[ "$FAILED" = "0" ]
