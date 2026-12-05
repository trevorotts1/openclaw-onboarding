#!/usr/bin/env bash
# F-05: one resolver; the updater finds every tree and reports the outcome
# (BLOCKER I-02, I-09, I-24, I-29, I-42, part of I-26).
#
# Prove line (FABLE-FIX-PLAN-20261205.md):
#     bash tests/unit/wfc-updater-migration.test.sh
#
# Sources the REAL oc_migrate_departments_to_ten from update-skills.sh with a
# temp HOME and a fake `openclaw`, once per layout:
#   <workspace>/departments, master-files under ~/Downloads, $MASTER_FILES_DIR,
#   $ZERO_HUMAN_COMPANY_DIR, legacy ~/clawd, and a box with two company folders.
# Asserts ten real department folders and the status word `migrated` each time
# (both companies on the two-company box). Empty HOME -> `skipped-no-tree` and
# the searched-places list printed. `bash -n update-skills.sh` exit 0.
#
# Negative control: restore the old four-root list and the first two layouts
# must fail.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
UPDATE="$ROOT/update-skills.sh"
FAILED=0
PASSED=0

say()  { printf '%s\n' "$*"; }
pass() { PASSED=$((PASSED + 1)); say "PASS: $*"; }
fail() { FAILED=$((FAILED + 1)); say "FAIL: $*"; }

TMP="$(mktemp -d "${TMPDIR:-/tmp}/minim4-WFC-3101-f05.XXXXXX")"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT

# --- bash -n -------------------------------------------------------------
if bash -n "$UPDATE"; then pass "bash -n update-skills.sh"; else fail "bash -n update-skills.sh"; fi

# --- the real function, sourced from the real file ------------------------
# update-skills.sh runs main() at the bottom, so extract the three functions
# the test needs into a sourcable file rather than executing the whole roll.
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
  if grep -q "^${fn}()" "$FUNCS"; then pass "extracted $fn"; else fail "extracted $fn"; fi
done

# --- fakes for the two post-move commands -------------------------------
FAKE_HEALTH="$TMP/fake-health.sh"
printf '#!/bin/sh\nexit 0\n' > "$FAKE_HEALTH"; chmod +x "$FAKE_HEALTH"
FAKE_REINDEX="$TMP/fake-reindex.sh"
printf '#!/bin/sh\nexit 0\n' > "$FAKE_REINDEX"; chmod +x "$FAKE_REINDEX"

# --- a fake openclaw -----------------------------------------------------
mk_fake_openclaw() {
  local dir="$1"
  mkdir -p "$dir"
  cat > "$dir/openclaw" <<'FAKE'
#!/usr/bin/env bash
case "$1 $2" in
  "memory index") exit 0 ;;
  *) exit 0 ;;
esac
FAKE
  chmod +x "$dir/openclaw"
}

# make a company departments tree with the 30 standard specialties, flat,
# plus one custom folder that must survive
mk_flat_tree() {
  local tree="$1"
  mkdir -p "$tree"
  python3 - "$tree" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
here = pathlib.Path(__file__).resolve().parent if "__file__" in dir() else None
sys.path.insert(0, str(pathlib.Path("/Volumes/mac mini m4/Downloads/git trees and automations/workforce-consolidation-20261203/lanes/WFC-3101/23-ai-workforce-blueprint/scripts")))
PY
  local py="$ROOT/23-ai-workforce-blueprint/scripts"
  python3 - "$py" "$tree" <<'PY'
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

count_ten() {
  # number of the ten department ids that exist as REAL folders with children
  local tree="$1" py="$ROOT/23-ai-workforce-blueprint/scripts" n
  n=$(python3 - "$py" "$tree" <<'PY'
import pathlib, sys
sys.path.insert(0, sys.argv[1])
import department_layout
root = pathlib.Path(sys.argv[2])
ids = department_layout.department_ids()
n = 0
for dept in ids:
    p = root / dept
    if p.is_dir() and not p.is_symlink() and department_layout.is_department_container(p):
        n += 1
print(n)
PY
)
  printf '%s' "$n"
}

status_has() {
  local home="$1" word="$2"
  grep -q "	${word}	" "$home/.openclaw/departments-migration.status" 2>/dev/null
}

# --- one layout per case -------------------------------------------------
run_case() {
  local name="$1" setup="$2" homedir="${3:-}"
  local home="${homedir:-$TMP/$name/home}"
  mkdir -p "$home"
  local bin="$TMP/$name/bin"
  mk_fake_openclaw "$bin"
  local expect_two="${3:-}"

  (
    export HOME="$home"
    export PATH="$bin:$PATH"
    export OC_CONFIG="$home/.openclaw"
    export MASTER_FILES_DIR=""
    export ZERO_HUMAN_COMPANY_DIR=""
    export SKILLS_DIR="$ROOT"
    export OC_MIGRATE_HEALTH_CMD="sh $FAKE_HEALTH"
    export OC_MIGRATE_REINDEX_CMD="sh $FAKE_REINDEX"
    unset WORKFORCE_BUILD_STATE_FILE
    # shellcheck disable=SC1090
    . "$FUNCS"
    if [ "$expect_two" = "two" ]; then
      eval "$setup"
    else
      eval "$setup"
    fi
    oc_migrate_departments_to_ten >"$TMP/$name/out.log" 2>&1
  )

  if status_has "$home" "migrated"; then
    pass "$name: status word migrated"
  else
    fail "$name: no 'migrated' status (log follows)"
    sed 's/^/    /' "$TMP/$name/out.log" 2>/dev/null | head -20
  fi
}

# 1. <workspace>/departments
T1="$TMP/c1/home/.openclaw/workspace/departments"
mkdir -p "$TMP/c1/home"; mk_flat_tree "$T1"
run_case "workspace-departments" "true" "$TMP/c1/home"
[ "$(count_ten "$T1")" = "10" ] && pass "workspace-departments: ten real department folders" \
                                 || fail "workspace-departments: $(count_ten "$T1")/10 departments"

# 2. master-files under ~/Downloads
T2="$TMP/c2/home/Downloads/openclaw-master-files/zero-human-company/acme/departments"
mkdir -p "$TMP/c2/home"; mk_flat_tree "$T2"
run_case "downloads-master-files" "true" "$TMP/c2/home"
[ "$(count_ten "$T2")" = "10" ] && pass "downloads-master-files: ten real department folders" \
                                 || fail "downloads-master-files: $(count_ten "$T2")/10 departments"

# 3. $MASTER_FILES_DIR
T3="$TMP/c3/master/zero-human-company/acme/departments"
mkdir -p "$TMP/c3/home" "$TMP/c3/master"; mk_flat_tree "$T3"
run_case "master-files-dir" "export MASTER_FILES_DIR='$TMP/c3/master'" "$TMP/c3/home"
[ "$(count_ten "$T3")" = "10" ] && pass "master-files-dir: ten real department folders" \
                                 || fail "master-files-dir: $(count_ten "$T3")/10 departments"

# 4. $ZERO_HUMAN_COMPANY_DIR
T4="$TMP/c4/zhc/acme/departments"
mkdir -p "$TMP/c4/home"; mk_flat_tree "$T4"
run_case "zero-human-company-dir" "export ZERO_HUMAN_COMPANY_DIR='$TMP/c4/zhc/acme'" "$TMP/c4/home"
[ "$(count_ten "$T4")" = "10" ] && pass "zero-human-company-dir: ten real department folders" \
                                 || fail "zero-human-company-dir: $(count_ten "$T4")/10 departments"

# 5. legacy ~/clawd
T5="$TMP/c5/home/clawd/zero-human-company/acme/departments"
mkdir -p "$TMP/c5/home"; mk_flat_tree "$T5"
run_case "legacy-clawd" "true" "$TMP/c5/home"
[ "$(count_ten "$T5")" = "10" ] && pass "legacy-clawd: ten real department folders" \
                                 || fail "legacy-clawd: $(count_ten "$T5")/10 departments"

# 6. two company folders -> BOTH migrated
T6A="$TMP/c6/home/.openclaw/workspace/zero-human-company/acme/departments"
T6B="$TMP/c6/home/.openclaw/workspace/zero-human-company/beta/departments"
mkdir -p "$TMP/c6/home"; mk_flat_tree "$T6A"; mk_flat_tree "$T6B"
run_case "two-companies" "true" "$TMP/c6/home" two
[ "$(count_ten "$T6A")" = "10" ] && pass "two-companies: company A has ten departments" \
                                  || fail "two-companies: company A $(count_ten "$T6A")/10"
[ "$(count_ten "$T6B")" = "10" ] && pass "two-companies: company B has ten departments" \
                                  || fail "two-companies: company B $(count_ten "$T6B")/10"
if [ "$(grep -c '	migrated	' "$TMP/c6/home/.openclaw/departments-migration.status" 2>/dev/null || echo 0)" -ge 2 ]; then
  pass "two-companies: both trees reported migrated"
else
  fail "two-companies: expected two 'migrated' rows"
fi

# 7. empty HOME -> skipped-no-tree + the searched-places list
E7="$TMP/c7/home"; mkdir -p "$E7"
(
  export HOME="$E7" OC_CONFIG="$E7/.openclaw" MASTER_FILES_DIR="" ZERO_HUMAN_COMPANY_DIR=""
  export PATH="$TMP/c7/bin:$PATH"
  mk_fake_openclaw "$TMP/c7/bin"
  export SKILLS_DIR="$ROOT"
  export OC_MIGRATE_HEALTH_CMD="sh $FAKE_HEALTH"
  export OC_MIGRATE_REINDEX_CMD="sh $FAKE_REINDEX"
  . "$FUNCS"
  oc_migrate_departments_to_ten >"$TMP/c7/out.log" 2>&1
)
if status_has "$E7" "skipped-no-tree"; then pass "empty-home: skipped-no-tree"; else fail "empty-home: no skipped-no-tree"; fi
if grep -qi "searched" "$TMP/c7/out.log"; then pass "empty-home: searched-places list printed"; else fail "empty-home: no searched list"; fi

# 8. dangling-link assert
D8="$TMP/c8"; mkdir -p "$D8/skills/good" "$D8/target"
echo x > "$D8/target/file"
ln -s "$D8/target/file" "$D8/skills/good/link"
(
  export SKILLS_DIR="$D8/skills"
  . "$FUNCS"
  oc_assert_no_dangling_skill_links
) && pass "dangling-assert: clean tree passes" || fail "dangling-assert: clean tree failed"
ln -s "$D8/target/missing" "$D8/skills/good/broken"
(
  export SKILLS_DIR="$D8/skills"
  . "$FUNCS"
  oc_assert_no_dangling_skill_links
) && fail "dangling-assert: broken tree passed" || pass "dangling-assert: broken tree fails"

say ""
say "=============================================="
say "PASSED=$PASSED FAILED=$FAILED"
[ "$FAILED" -eq 0 ] && say "RESULT PASS" || say "RESULT FAIL"
[ "$FAILED" -eq 0 ] || exit 1
