#!/usr/bin/env bash
# hotfix-h12-qc-completeness.test.sh — HOTFIX-H12 (Mac qc-completeness STATUS FAIL exit 3 after clean updater run).
#
# Before (live Mac qc-completeness-20261211-221636.json, updater pin a8634ec pre-A4):
#   17 FAIL rows = 11 identity-archive fragments + Presentations x3 stubs +
#   graphics x1 stub + Fleet-Operations-and-Rescue x1 stub + OpenClaw-Maintenance x1 stub.
#   A4 (PR 4409, 6791b65) already in main excludes those by structure.
# Post-A4 residue on the whitelisted snapshot mac-20261211T225849Z:
#   exit 3 from floor only — "missing required specialties: general/general-task"
#   even though operations-delivery/general-task is present at its canonical
#   physical home (department_groups.PHYSICAL_HOME). Live Mac floor is MET only
#   because a flat legacy general-task copy also exists at top level.
#
# Fix (department-floor.py only): a required specialty present at its
# PHYSICAL_HOME container satisfies its owning department. Absence everywhere
# still FAILs (rc=3). Genuine thin dept in qc-completeness still FAILs.
set -uo pipefail
TESTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$TESTS_DIR/../.." && pwd)"
QC="$REPO_ROOT/23-ai-workforce-blueprint/scripts/qc-completeness.sh"
FLOOR="$REPO_ROOT/23-ai-workforce-blueprint/scripts/department-floor.py"
[ -f "$QC" ] || { echo "missing $QC" >&2; exit 1; }
[ -f "$FLOOR" ] || { echo "missing $FLOOR" >&2; exit 1; }
bash -n "$QC" || exit 1
TMP="$(mktemp -d "${TMPDIR:-/tmp}/hotfix-h12-qc.XXXXXX")"; trap 'rm -rf "$TMP"' EXIT
TMP="$(cd "$TMP" && pwd -P)"
PASS=0; FAIL=0
ok() { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*" >&2; FAIL=$((FAIL+1)); }

# S1: floor accepts general-task at physical home (operations-delivery/general-task),
#     rejects it when absent everywhere.
echo "=== S1: floor PHYSICAL_HOME general-task ==="
python3 - "$FLOOR" "$TMP" <<'PY' && ok "general-task at operations-delivery satisfies general; absent still rc=3" || bad "S1 floor physical-home check failed"
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("df", sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
tmp = Path(sys.argv[2])
# Minimal ten-layout tree: copy the snapshot shape at small scale is not enough
# (floor needs all mandatory). Instead build full floor from the live naming map
# via the module's own ids, nested under physical homes.
import json
nm = m.load_naming_map()
mand = m.mandatory_ids(nm)
univ = m.universal_primary_vertical_departments(nm)
floor_ids = list(dict.fromkeys(mand + univ))
groups = m.load_department_groups()
reqs = dict()
for dep, specs, compat in m.department_requirements(nm, groups):
    for s in specs:
        reqs.setdefault(s, dep)
sys.path.insert(0, str(Path(sys.argv[1]).parent))
import department_groups as dg
def build(root, omit=None):
    root.mkdir(parents=True, exist_ok=True)
    # ten containers
    for dep in groups:
        (root / dep).mkdir(parents=True, exist_ok=True)
    for s in floor_ids:
        if s == omit:
            continue
        phys = dg.PHYSICAL_HOME.get(s, reqs.get(s) or dg.department_of(s))
        if phys == "custom":
            phys = "general"
        d = root / phys / s
        d.mkdir(parents=True, exist_ok=True)
        (d / "00-role").mkdir(exist_ok=True)
    return root
present_root = build(tmp / "present" / "departments")
v = m.evaluate_floor(departments_dir=present_root)
assert v["floor_met"] and v["rc"] == 0, v
assert "general/general-task" not in v["missing_specialties"], v["missing_specialties"]
absent_root = build(tmp / "absent" / "departments", omit="general-task")
v2 = m.evaluate_floor(departments_dir=absent_root)
assert not v2["floor_met"] and v2["rc"] == 3, v2
assert "general/general-task" in v2["missing_specialties"] or "general-task" in v2["missing_mandatory"], v2
print("floor present rc=0, absent rc=3 missing_specialties=", v2["missing_specialties"])
PY

# S2: qc genuine incomplete dept still FAILs exit 3 (never weakened).
echo "=== S2: genuine incomplete still FAIL exit 3 ==="
H2="$TMP/s2"; mkdir -p "$H2/.openclaw/workspace/departments/graphics/00-chief"
echo thin > "$H2/.openclaw/workspace/departments/graphics/00-chief/how-to.md"
echo identity > "$H2/.openclaw/workspace/departments/graphics/00-chief/IDENTITY.md"
HOME="$H2" QC_SKIP_PRESENTATION_DEPS=1 bash "$QC" --quiet > "$TMP/s2.log" 2>&1; RC2=$?
[ "$RC2" -eq 3 ] && ok "genuine thin graphics exit 3" || bad "S2 rc=$RC2 expected 3"

# S3: clean-shape qc fixture exits 0. All 30 floor specialties present at
# physical homes, each with canonical roles library-filled + IDENTITY +
# governing-personas + substantive SOPs (embedded Section-9 model).
echo "=== S3: clean-shape exit 0 ==="
python3 - "$REPO_ROOT" "$TMP" <<'PY' && ok "clean-shape qc exit 0" || bad "S3 clean-shape failed"
import json, os, subprocess, sys, glob
from pathlib import Path
repo = Path(sys.argv[1]); tmp = Path(sys.argv[2])
sys.path.insert(0, str(repo / "23-ai-workforce-blueprint/scripts"))
import department_groups as dg
import importlib.util
spec = importlib.util.spec_from_file_location("df", str(repo / "23-ai-workforce-blueprint/scripts/department-floor.py"))
fm = importlib.util.module_from_spec(spec); spec.loader.exec_module(fm)
idx = json.load(open(repo / "23-ai-workforce-blueprint/templates/role-library/_index.json"))
nm = fm.load_naming_map()
floor_ids = list(dict.fromkeys(fm.mandatory_ids(nm) + fm.universal_primary_vertical_departments(nm)))
reqs = {}
for dep, specs, compat in fm.department_requirements(nm, fm.load_department_groups()):
    for s in specs:
        reqs.setdefault(s, dep)
home = tmp / "clean"
depts = home / ".openclaw/workspace/departments"
depts.mkdir(parents=True)
for dep in fm.load_department_groups():
    (depts / dep).mkdir(parents=True, exist_ok=True)
marker = "<!-- Filled from role-library v28.0.1 -->\n"
section9 = "\n## 9. SOPs\n### SOP 9.1: Do the work\n**When to run:** daily\n**Frequency:** daily\n**Inputs:** brief\n**Steps:** do it\n**Outputs:** result\n**Hand-to:** next role\n**Failure mode:** escalate\n"
for s in floor_ids:
    phys = dg.PHYSICAL_HOME.get(s, reqs.get(s) or dg.department_of(s))
    if phys == "custom":
        phys = "general"
    d = depts / phys / s
    d.mkdir(parents=True, exist_ok=True)
    roles = (idx.get("departments", {}).get(s, {}) or {}).get("roles") or ["director"]
    for r in roles:
        rd = d / r
        rd.mkdir(parents=True, exist_ok=True)
        body = marker + ("x" * 4000) + section9
        (rd / "how-to.md").write_text(body)
        (rd / "IDENTITY.md").write_text("identity\n")
    (d / "governing-personas.md").write_text("gp\n")
# fragments that A4 must exclude (identity-archive + duplicate stub) ride along
frag = depts / "creative-media/identity-archive"
frag.mkdir(parents=True, exist_ok=True); (frag / "PRESERVED.x.md").write_text("p\n")
stub = depts / "leadership-planning/Presentations/sops"
stub.mkdir(parents=True, exist_ok=True); (stub / "a.md").write_text("stub\n")
# presentations floor id is lowercase 'presentations'; real home is creative-media/Presentations in Mac shape.
# Our loop created creative-media/presentations (lowercase). Rename to Mac casing if needed for duplicate logic:
# duplicate stub basename must match real basename exactly; lower both by also creating the stub as 'presentations'.
os.rename(depts / "creative-media/presentations", depts / "creative-media/Presentations")
stub2 = depts / "leadership-planning/presentations/sops"
stub2.mkdir(parents=True, exist_ok=True); (stub2 / "a.md").write_text("stub\n")
env = dict(os.environ, HOME=str(home), QC_SKIP_PRESENTATION_DEPS="1")
r = subprocess.run(["bash", str(repo / "23-ai-workforce-blueprint/scripts/qc-completeness.sh"), "--quiet"], env=env, capture_output=True, text=True)
js = sorted(glob.glob(str(home / ".openclaw/logs/qc-completeness-*.json")))[-1]
d = json.load(open(js))
print("clean rc=", r.returncode, "status=", d["status"], "failing=", d["depts_failing"], "floor=", d["departmentFloor"]["floorMet"])
for x in d["departments"]:
    if x["status"] != "PASS":
        print(" NONPASS", x["dept_id"], x["status"], "roles=", x["role_folders"], "exp=", x["expected_roles"], "lib%=", x["library_pct"], "id%=", x["identity_pct"], "below=", x.get("roles_below_min_sops"), "custom=", x.get("custom_shape"))
assert r.returncode == 0, (r.returncode, d["status"], d["depts_failing"])
assert d["status"] == "PASS"
assert d["depts_failing"] == 0
PY

echo "passed=$PASS failed=$FAIL"
[ "$FAIL" -eq 0 ] || exit 1
echo "ALL PASS"
