#!/usr/bin/env bash
# WF-12 (Fable plan, SUP-1796414607): the update/install and Command Center setup
# readers must give the SAME answer on the old layout (departments/<specialty>/)
# and the new ten-department layout (departments/<department>/<specialty>/ with
# the old path left as a relative link). Fail-first: a legacy inline walker is
# run on the migrated fixture and must disagree, proving this fixture catches a
# reader that was not routed through department_layout.
#
# Hermetic: every path is under a mktemp fixture; no real ~/.openclaw is read.
set -u
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fail=0
ok(){ echo "PASS $1"; }
bad(){ echo "FAIL $1"; fail=1; }

PY=python3
MH="$REPO/23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py"
LAYOUT="$REPO/23-ai-workforce-blueprint/scripts/department_layout.py"

# ---- fixture: one company, old layout ---------------------------------------
build_old() {
  local home="$1" co="$1/clawd/zero-human-company/acme"
  mkdir -p "$co/departments/marketing/00-lead" \
           "$co/departments/marketing/analyst" \
           "$co/departments/sales/00-lead" \
           "$co/departments/graphics/00-lead"
  local d
  for d in marketing sales graphics; do
    printf '{"kpis":[{"id":"k1","target":10,"actual":9,"rolls_up_to":"mrr"}]}\n' \
      > "$co/departments/$d/department-config.json"
  done
  echo "# Marketing" > "$co/departments/marketing/SOUL.md"
  printf 'how-to\n' > "$co/departments/marketing/00-lead/how-to.md"
  printf 'how-to\n' > "$co/departments/marketing/analyst/how-to.md"
  printf 'how-to\n' > "$co/departments/sales/00-lead/how-to.md"
  printf 'how-to\n' > "$co/departments/graphics/00-lead/how-to.md"
  printf '{"name":"Acme","kpis":[{"id":"mrr","label":"MRR","target":100,"actual":80}]}\n' \
    > "$co/company-config.json"
  printf '{"companyRoot":"%s","companyName":"Acme"}\n' "$co" > "$home/state.json"
}

OLD_HOME="$T/old"; NEW_HOME="$T/new"
build_old "$OLD_HOME"
mkdir -p "$NEW_HOME/clawd/zero-human-company"
cp -R "$OLD_HOME/clawd/zero-human-company/acme" "$NEW_HOME/clawd/zero-human-company/acme"
NEW_CO="$NEW_HOME/clawd/zero-human-company/acme"
printf '{"companyRoot":"%s","companyName":"Acme"}\n' "$NEW_CO" > "$NEW_HOME/state.json"
OLD_CO="$OLD_HOME/clawd/zero-human-company/acme"

# ---- migrate the new fixture -------------------------------------------------
$PY "$MH" --apply --departments "$NEW_CO/departments" --receipt "$T/receipt" \
  --reindex-cmd true --embedding-health-cmd true >/dev/null 2>&1
rc=$?
[ "$rc" -eq 0 ] && ok "migration applied to the fixture (rc=0)" || bad "migration apply rc=$rc"
$PY "$MH" --check --departments "$NEW_CO/departments" >/dev/null 2>&1
[ "$?" -eq 0 ] && ok "check mode is clean on the migrated tree" || bad "check mode still reports moves on the migrated tree"
nlinks="$(find "$NEW_CO/departments" -maxdepth 1 -type l | wc -l | tr -d ' ')"
[ "$nlinks" -eq 3 ] && ok "all three old paths are relative links" || bad "expected 3 old-path links, saw $nlinks"
for d in marketing sales graphics; do
  [ -L "$NEW_CO/departments/$d" ] && [ -e "$NEW_CO/departments/$d" ] \
    && ok "old path opens after migrate: $d" || bad "old path broken after migrate: $d"
done

# ---- 1. department_layout: same (department, specialty) pairs ----------------
pairs() { $PY "$LAYOUT" --json "$1" 2>/dev/null | $PY -c 'import json,sys;print("\n".join(sorted("{}\t{}".format(r["department"],r["specialty"]) for r in json.load(sys.stdin))))'; }
old_pairs="$(pairs "$OLD_CO/departments")"
new_pairs="$(pairs "$NEW_CO/departments")"
[ -n "$old_pairs" ] && ok "layout reader sees the old fixture ($(printf '%s\n' "$old_pairs" | wc -l | tr -d ' ') rows)" || bad "layout reader saw no old-layout rows (vacuous)"
[ "$old_pairs" = "$new_pairs" ] && ok "layout reader gives identical department/specialty pairs in both layouts" || bad "layout pairs differ: OLD=[$old_pairs] NEW=[$new_pairs]"

# ---- 2. closeout_facts: identical departments + roleTotal -------------------
$PY "$REPO/37-zhc-closeout/scripts/closeout_facts.py" "$OLD_HOME/state.json" > "$T/o-closeout.json"
$PY "$REPO/37-zhc-closeout/scripts/closeout_facts.py" "$NEW_HOME/state.json" > "$T/n-closeout.json"
$PY - "$T/o-closeout.json" "$T/n-closeout.json" <<'PY'
import json,sys
a=json.load(open(sys.argv[1])); b=json.load(open(sys.argv[2]))
assert a["departments"]==b["departments"], (a["departments"],b["departments"])
assert a["roleTotal"]==b["roleTotal"]
assert a["roleTotal"]==4, a["roleTotal"]
print("PASS closeout_facts: identical departments and roleTotal=4 in both layouts")
PY
[ "$?" -eq 0 ] || bad "closeout_facts differs between layouts"

# ---- 3. generate-kpi-rollup: identical rollup -------------------------------
HOME="$OLD_HOME" $PY "$REPO/32-command-center-setup/scripts/generate-kpi-rollup.py" --print > "$T/o-kpi.json" 2>/dev/null
HOME="$NEW_HOME" $PY "$REPO/32-command-center-setup/scripts/generate-kpi-rollup.py" --print > "$T/n-kpi.json" 2>/dev/null
$PY - "$T/o-kpi.json" "$T/n-kpi.json" <<'PY'
import json,sys
a=json.load(open(sys.argv[1])); b=json.load(open(sys.argv[2]))
a.pop("generated",None); b.pop("generated",None)
a.pop("slug",None); b.pop("slug",None)
assert a==b, (a,b)
assert {d["dept"] for d in a["department_grades"]}=={"marketing","sales","graphics"}, a["department_grades"]
print("PASS generate-kpi-rollup: identical rollup for both layouts")
PY
[ "$?" -eq 0 ] || bad "generate-kpi-rollup differs between layouts"

# ---- 4. sync-md-content-to-db: same walker keys -----------------------------
walkkeys() {
  $PY - "$REPO" "$1" <<'PY'
import importlib.util,sys
from pathlib import Path
repo,dept=sys.argv[1],sys.argv[2]
spec=importlib.util.spec_from_file_location("smd", repo+"/32-command-center-setup/scripts/sync-md-content-to-db.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
for key,_ in m.walk_role_folders(Path(dept)): print(key)
PY
}
walkkeys "$OLD_CO/departments" > "$T/o-walk.txt"
walkkeys "$NEW_CO/departments" > "$T/n-walk.txt"
diff -u "$T/o-walk.txt" "$T/n-walk.txt" >/dev/null \
  && ok "sync-md walker yields identical keys in both layouts ($(wc -l < "$T/o-walk.txt" | tr -d ' ') rows)" \
  || bad "sync-md walker differs between layouts"

# ---- 5. seed-workspaces: same scanned department ids ------------------------
scanids() { HOME="$1" $PY - "$REPO" <<'PY'
import importlib.util,sys
repo=sys.argv[1]
spec=importlib.util.spec_from_file_location("sw", repo+"/32-command-center-setup/scripts/seed-workspaces.py")
m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
print("\n".join(sorted(x["id"] for x in m.scan_skill23_workspaces()[0])))
PY
}
scanids "$OLD_HOME" > "$T/o-seed.txt"
scanids "$NEW_HOME" > "$T/n-seed.txt"
diff -u "$T/o-seed.txt" "$T/n-seed.txt" >/dev/null \
  && [ -s "$T/o-seed.txt" ] \
  && ok "seed-workspaces scan yields identical ids in both layouts ($(wc -l < "$T/o-seed.txt" | tr -d ' ') ids)" \
  || bad "seed-workspaces scan differs between layouts or is empty"

# ---- 6. fail-first: the legacy inline walk is WRONG on the new layout -------
legacy_ids() { # the exact pre-WF-12 algorithm
  $PY - "$1" <<'PY'
import os,sys
base=sys.argv[1]
for slug in sorted(os.listdir(base)):
    d=os.path.join(base,slug)
    if os.path.isdir(d): print(slug)
PY
}
legacy_ids "$NEW_CO/departments" > "$T/legacy.txt"
if [ "$(cat "$T/legacy.txt")" = "$(cat "$T/o-seed.txt")" ]; then
  bad "negative control failed: the legacy walk already matches on the new layout"
else
  ok "negative control: the legacy folder walk reads department folders instead of specialties on the new layout"
fi

# ---- 7. updater calls the migration: check first, apply only in the roll ----
grep -q 'oc_migrate_departments_to_ten()' "$REPO/update-skills.sh" && ok "update-skills.sh defines the migration step" || bad "migration function missing from update-skills.sh"
grep -q -- '--check --departments' "$REPO/update-skills.sh" && ok "update-skills.sh runs migrate in CHECK mode" || bad "check-mode call missing"
grep -q -- '--apply --departments' "$REPO/update-skills.sh" && ok "update-skills.sh applies inside the roll" || bad "apply call missing"
awk '/^main\(\) \{/{m=1} m&&/^  oc_migrate_departments_to_ten$/{print "found"; exit}' "$REPO/update-skills.sh" | grep -q found \
  && ok "the migration is called inside main() (the roll step)" \
  || bad "the migration is not called inside main()"
bash -n "$REPO/update-skills.sh" && ok "update-skills.sh parses" || bad "update-skills.sh has a syntax error"

# ---- 8. every changed reader imports the one helper ------------------------
for f in \
  32-command-center-setup/scripts/generate-kpi-rollup.py \
  32-command-center-setup/scripts/repair-board-company.py \
  32-command-center-setup/scripts/seed-workspaces.py \
  32-command-center-setup/scripts/sync-md-content-to-db.py \
  37-zhc-closeout/scripts/closeout_facts.py; do
  grep -q 'import department_layout' "$REPO/$f" && ok "reads both layouts: $f" || bad "missing department_layout import: $f"
done

# ---- 9. listed files that walk no departments folder still compile ----------
for f in \
  32-command-center-setup/scripts/guard-department-runtime-parity.py \
  32-command-center-setup/scripts/register-routing-dept.py \
  shared-utils/decision-engine.py \
  shared-utils/decision_engine/policies/__init__.py \
  shared-utils/reconcile_command_center_runtime.py \
  23-ai-workforce-blueprint/scripts/department_layout.py \
  23-ai-workforce-blueprint/scripts/migrate-departments-to-ten.py; do
  $PY -m py_compile "$REPO/$f" 2>/dev/null && ok "compiles: $f" || bad "does not compile: $f"
done

echo
[ "$fail" -eq 0 ] && { echo "ALL PASS"; exit 0; } || { echo "FAILURES"; exit 1; }
