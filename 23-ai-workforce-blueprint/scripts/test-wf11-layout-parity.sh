#!/usr/bin/env bash
# test-wf11-layout-parity.sh — WF-11 (Fable plan, SUP-1796414607).
#
# Every WF-11 script must give the SAME verdict on an old-layout fixture
# (departments/<specialty>/) and on a migrated fixture
# (departments/<department>/<specialty>/ plus a link at the old path). Both
# fixtures carry identical content; only the layout differs.
#
# Compared per script: its verdict (exit code and the verdict lines it prints).
# Absolute fixture paths and timestamps are normalized so they cannot mask or
# manufacture a difference. `ponytail:` the comparison is verdict-level, not
# byte-level — a script may print the raw top-level folder count as decoration.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILL_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$SKILL_DIR/.." && pwd)"

TMP="$(mktemp -d "${TMPDIR:-/tmp}/wf11-parity.XXXXXX")" || exit 1
if [ "${KEEP:-0}" = "1" ]; then trap - EXIT; echo "fixtures kept at $TMP"; else trap 'rm -rf "$TMP"' EXIT; fi
TMP="$(cd "$TMP" && pwd -P)"

PASS=0; FAIL=0
ok()  { echo "  PASS: $*"; PASS=$((PASS+1)); }
bad() { echo "  FAIL: $*" >&2; FAIL=$((FAIL+1)); }

# ── paired fixtures: identical content, two layouts ──────────────────────────
python3 - "$TMP" "$REPO_ROOT" <<'PY' || exit 1
import importlib.util, json, shutil, sys
from pathlib import Path

base, repo = Path(sys.argv[1]), Path(sys.argv[2])
scripts = repo / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(scripts))
import department_groups as dg  # noqa: E402

spec = importlib.util.spec_from_file_location("df", scripts / "department-floor.py")
df = importlib.util.module_from_spec(spec); spec.loader.exec_module(df)
nm = df.load_naming_map()
specs = list(df.mandatory_ids(nm)) + list(df.universal_primary_vertical_departments(nm))
# One vertical-specific specialty so the guard's enumeration is load-bearing.
specs.append("devops")

SOP = "## SOP\n" + ("DO NOT GUESS. Follow the documented procedure.\n" * 300)
HOWTO = "# how to\n" + ("Do the work documented here.\n" * 200)
GP = ("<!-- workforce-persona-provenance: persona-slug=growth-strategist "
      "content_sha=sha256:abc content_version=1.0.0 source=persona-library -->\n")

def fill(d: Path):
    role = d / "00-director"; role.mkdir(parents=True)
    (role / "how-to.md").write_text(HOWTO)
    (role / "01-sop.md").write_text(SOP)
    (role / "IDENTITY.md").write_text("identity\n")
    (d / "IDENTITY.md").write_text("identity\n")
    (d / "SOUL.md").write_text("soul\n")
    (d / "governing-personas.md").write_text(GP)
    da = d / "devils-advocate"; da.mkdir()
    (da / "SOP.md").write_text(SOP)

known = set(json.loads(dg.OUTPUT.read_text())["departments"].keys())

def build(company: Path, migrated: bool):
    if company.exists(): shutil.rmtree(company)
    depts = company / "departments"; depts.mkdir(parents=True)
    for s in specs:
        dep = dg.department_of(s)
        if migrated and dep in known:
            real = depts / dep / s
            real.mkdir(parents=True)
            fill(real)
            (depts / s).symlink_to(Path(dep) / s)
        else:
            real = depts / s
            real.mkdir(parents=True)
            fill(real)
    (company / "departments.json").write_text(json.dumps(
        [{"id": s, "slug": s, "status": "kept"} for s in specs]))

for layout in ("old", "new"):
    build(base / layout, layout == "new")

# HOMEs: the same tree both ways, plus the state each reader resolves
for layout in ("old", "new"):
    home = base / ("home-" + layout)
    oc = home / ".openclaw"; ws = oc / "workspace"; ws.mkdir(parents=True)
    (oc / "openclaw.json").write_text("{}")
    (ws / ".workforce-build-state.json").write_text(json.dumps({
        "interviewComplete": True,
        "workspaceRoot": str(base / layout),
        "companyRoot": str(base / layout),
        "departments": [{"id": s, "status": "done"} for s in specs],
    }))
    clawd = home / "clawd" / "zero-human-company" / "acme"
    clawd.mkdir(parents=True)
    shutil.copytree(base / layout / "departments", clawd / "departments", symlinks=True)
    shutil.copy(base / layout / "departments.json", clawd / "departments.json")
print("fixtures ok")
PY

ESC=$'\033'
norm() {  # normalize fixture paths, ANSI color and timestamps
  sed -E -e "s#${TMP}/home-old#<H>#g" -e "s#${TMP}/home-new#<H>#g" \
         -e "s#${TMP}/old#<C>#g" -e "s#${TMP}/new#<C>#g" \
         -e "s#${TMP}#<TMP>#g" \
         -e "s#${ESC}\\[[0-9;]*m##g" \
         -e "s/[0-9]+ depts >= floor [0-9]+/N depts >= floor F/" \
         -e "s/^Date:.*/Date: X/" \
         -e "s/LOCAL-[0-9T:+.]+/LOCAL-T/" \
         -e 's/("ranAt"[[:space:]]*:[[:space:]]*")[^"]*"/\1<T>"/g' \
         -e 's/^([[:space:]]*Ran at:).*/\1 <T>/' \
         -e 's/[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(Z|[+-][0-9]{2}:?[0-9]{2})?/<T>/g'
}

same() {  # same <label> <old-rc> <new-rc> <old-file> <new-file>
  local label="$1" orc="$2" nrc="$3" of="$4" nf="$5"
  if [ "$orc" != "$nrc" ]; then
    bad "$label: exit $orc vs $nrc"; return
  fi
  if diff -q <(norm < "$of") <(norm < "$nf") >/dev/null; then
    ok "$label: identical verdict (rc=$orc)"
  else
    bad "$label: verdict differs (rc=$orc both); first diff:"
    diff <(norm < "$of") <(norm < "$nf") | head -6 >&2
  fi
}

run_home() {  # run_home <home> <outfile> <cmd...>
  local home="$1" out="$2"; shift 2
  env -i HOME="$home" PATH="$PATH" ZHE_RECEIPTS_DIR="$TMP/receipts" \
    WORKFORCE_BUILD_STATE_FILE="$home/.openclaw/workspace/.workforce-build-state.json" \
    "$@" > "$out" 2>&1
  echo $?
}

mkdir -p "$TMP/receipts"

echo "=== 1/11 verify-wiring.sh ==="
orc=$(run_home "$TMP/home-old" "$TMP/vw-old" bash "$SCRIPT_DIR/verify-wiring.sh")
nrc=$(run_home "$TMP/home-new" "$TMP/vw-new" bash "$SCRIPT_DIR/verify-wiring.sh")
same "verify-wiring" "$orc" "$nrc" "$TMP/vw-old" "$TMP/vw-new"

echo "=== 2/11 verify-zhc-standard.sh ==="
orc=$(run_home "$TMP/home-old" "$TMP/zh-old" bash "$SCRIPT_DIR/verify-zhc-standard.sh")
nrc=$(run_home "$TMP/home-new" "$TMP/zh-new" bash "$SCRIPT_DIR/verify-zhc-standard.sh")
grep -E '^RESULT:|^  - \[' "$TMP/zh-old" | norm > "$TMP/zh-old.v"
grep -E '^RESULT:|^  - \[' "$TMP/zh-new" | norm > "$TMP/zh-new.v"
same "verify-zhc-standard" "$orc" "$nrc" "$TMP/zh-old.v" "$TMP/zh-new.v"

echo "=== 3/11 verify-library-gate.sh ==="
orc=$(run_home "$TMP/home-old" "$TMP/lg-old" bash "$SCRIPT_DIR/verify-library-gate.sh")
nrc=$(run_home "$TMP/home-new" "$TMP/lg-new" bash "$SCRIPT_DIR/verify-library-gate.sh")
grep -E 'roleLibraryStatus|^\[verify-library-gate\] gaps:' "$TMP/lg-old" | norm > "$TMP/lg-old.v"
grep -E 'roleLibraryStatus|^\[verify-library-gate\] gaps:' "$TMP/lg-new" | norm > "$TMP/lg-new.v"
same "verify-library-gate" "$orc" "$nrc" "$TMP/lg-old.v" "$TMP/lg-new.v"

echo "=== 4/11 qc-interview-completion.py ==="
printf '# answers\nQ1: a\nA1: b\n' > "$TMP/answers.md"
orc=$(run_home "$TMP/home-old" "$TMP/ic-old" python3 "$SCRIPT_DIR/qc-interview-completion.py" \
  --transcript "$TMP/answers.md" --state "$TMP/home-old/.openclaw/workspace/.workforce-build-state.json" \
  --format json --no-context-map)
nrc=$(run_home "$TMP/home-new" "$TMP/ic-new" python3 "$SCRIPT_DIR/qc-interview-completion.py" \
  --transcript "$TMP/answers.md" --state "$TMP/home-new/.openclaw/workspace/.workforce-build-state.json" \
  --format json --no-context-map)
same "qc-interview-completion" "$orc" "$nrc" "$TMP/ic-old" "$TMP/ic-new"

echo "=== 5/11 prove-board-join.py ==="
python3 - "$TMP" <<'PY'
import json, sqlite3, sys
from pathlib import Path
base = Path(sys.argv[1])
specs = [e["slug"] for e in json.loads((base / "old/departments.json").read_text())]
db = base / "board.db"
if db.exists(): db.unlink()
c = sqlite3.connect(db)
c.execute("CREATE TABLE workspaces (slug TEXT, name TEXT, company_id TEXT)")
c.executemany("INSERT INTO workspaces VALUES (?,?,?)", [(s, s, "acme") for s in specs])
c.commit(); c.close()
PY
mkdir -p "$TMP/empty-home"
orc=$(run_home "$TMP/empty-home" "$TMP/bj-old" python3 "$SCRIPT_DIR/prove-board-join.py" \
  --company-dir "$TMP/old" --departments-dir "$TMP/old/departments" \
  --db "$TMP/board.db" --company-slug acme --json)
nrc=$(run_home "$TMP/empty-home" "$TMP/bj-new" python3 "$SCRIPT_DIR/prove-board-join.py" \
  --company-dir "$TMP/new" --departments-dir "$TMP/new/departments" \
  --db "$TMP/board.db" --company-slug acme --json)
same "prove-board-join" "$orc" "$nrc" "$TMP/bj-old" "$TMP/bj-new"

echo "=== 6/11 prove-zhe.py ==="
mkdir -p "$TMP/rz-old" "$TMP/rz-new"
orc=$(env -i HOME="$TMP/home-old" PATH="$PATH" ZHE_RECEIPTS_DIR="$TMP/rz-old" \
  python3 "$SCRIPT_DIR/prove-zhe.py" --local "$TMP/home-old/.openclaw" >/dev/null 2>&1; echo $?)
nrc=$(env -i HOME="$TMP/home-new" PATH="$PATH" ZHE_RECEIPTS_DIR="$TMP/rz-new" \
  python3 "$SCRIPT_DIR/prove-zhe.py" --local "$TMP/home-new/.openclaw" >/dev/null 2>&1; echo $?)
pz=$(python3 - "$TMP" <<'PY'
import glob, json, sys
base = sys.argv[1]
def norm(o):
    if isinstance(o, dict): return {k: norm(v) for k, v in o.items()
                                   if k not in ("generated_at", "receipt_path", "ts")}
    if isinstance(o, list): return [norm(x) for x in o]
    if isinstance(o, str):
        return (o.replace(base + "/home-old", "<H>")
                 .replace(base + "/home-new", "<H>")
                 .replace(base + "/old", "<C>")
                 .replace(base + "/new", "<C>")
                 .replace(base, "<TMP>"))
    return o
a = json.load(open(sorted(glob.glob(base + "/rz-old/*.json"))[-1]))
b = json.load(open(sorted(glob.glob(base + "/rz-new/*.json"))[-1]))
print("1" if norm(a) == norm(b) else "0")
PY
)
[ "$pz" = "1" ] && [ "$orc" = "$nrc" ] && ok "prove-zhe: identical checks (rc=$orc)" || bad "prove-zhe: differs (rc $orc vs $nrc)"

echo "=== 7/11 _qc_summary.py ==="
# Pure formatter of an existing QC report: identical input must give identical
# output, and it must not read the departments tree at all.
cat > "$TMP/qc.json" <<'JSON'
{"status":"PARTIAL","company_root":"x","depts_passing":1,"depts_partial":1,"depts_failing":0,
 "departments":[{"dept_id":"marketing","status":"PARTIAL","role_folders":1,"expected_roles":2,
 "library_pct":50,"identity_pct":100}],"legacy_tree_present":null}
JSON
o1=$(python3 "$SCRIPT_DIR/_qc_summary.py" "$TMP/qc.json")
o2=$(python3 "$SCRIPT_DIR/_qc_summary.py" "$TMP/qc.json")
[ "$o1" = "$o2" ] && printf '%s' "$o1" | grep -q 'OpenClaw QC: PARTIAL' \
  && ok "_qc_summary: layout-independent (reads no tree)" || bad "_qc_summary: output changed"

echo "=== 8/11 detect-stale-artifacts.py ==="
for layout in old new; do
  ws="$TMP/ws-$layout"; mkdir -p "$ws"
  rm -rf "$ws/departments"; cp -R "$TMP/$layout/departments" "$ws/departments"
done
orc=$(run_home "$TMP/empty-home" "$TMP/ds-old" python3 "$SCRIPT_DIR/detect-stale-artifacts.py" \
  --workspace "$TMP/ws-old" --json)
nrc=$(run_home "$TMP/empty-home" "$TMP/ds-new" python3 "$SCRIPT_DIR/detect-stale-artifacts.py" \
  --workspace "$TMP/ws-new" --json)
python3 - "$TMP" <<'PY'
import collections, json, sys
base = sys.argv[1]
a = json.load(open(base + "/ds-old")); b = json.load(open(base + "/ds-new"))
def sig(d):
    return collections.Counter((i.get("status"), i.get("kind")) for i in d["items"])
ok = a["summary"] == b["summary"] and sig(a) == sig(b) and \
     {i.get("key") for i in a["items"]} == {i.get("key") for i in b["items"]}
print("EQUAL" if ok else "DIFF")
sys.exit(0 if ok else 1)
PY
[ $? -eq 0 ] && [ "$orc" = "$nrc" ] && ok "detect-stale-artifacts: identical items (rc=$orc)" || bad "detect-stale-artifacts: differs (rc $orc vs $nrc)"

echo "=== 9/11 vertical-derivation-guard.py ==="
orc=$(python3 "$SCRIPT_DIR/vertical-derivation-guard.py" --departments-dir "$TMP/old/departments" --json > "$TMP/vd-old" 2>/dev/null; echo $?)
nrc=$(python3 "$SCRIPT_DIR/vertical-derivation-guard.py" --departments-dir "$TMP/new/departments" --json > "$TMP/vd-new" 2>/dev/null; echo $?)
same "vertical-derivation-guard" "$orc" "$nrc" "$TMP/vd-old" "$TMP/vd-new"

echo "=== 10/11 qc-assert-workspace-departments-built.sh ==="
orc=$(env -i HOME="$TMP/empty-home" PATH="$PATH" \
  bash "$REPO_ROOT/scripts/qc-assert-workspace-departments-built.sh" \
  "--departments-dir=$TMP/old/departments" > "$TMP/qa-old" 2>&1; echo $?)
nrc=$(env -i HOME="$TMP/empty-home" PATH="$PATH" \
  bash "$REPO_ROOT/scripts/qc-assert-workspace-departments-built.sh" \
  "--departments-dir=$TMP/new/departments" > "$TMP/qa-new" 2>&1; echo $?)
grep -E '^(FULL=|ALL REQUIRED)' "$TMP/qa-old" > "$TMP/qa-old.v"
grep -E '^(FULL=|ALL REQUIRED)' "$TMP/qa-new" > "$TMP/qa-new.v"
same "qc-assert-workspace-departments-built" "$orc" "$nrc" "$TMP/qa-old.v" "$TMP/qa-new.v"

echo "=== 11/11 qc-system-integrity.sh ==="
orc=$(run_home "$TMP/home-old" "$TMP/si-old" bash "$REPO_ROOT/scripts/qc-system-integrity.sh")
nrc=$(run_home "$TMP/home-new" "$TMP/si-new" bash "$REPO_ROOT/scripts/qc-system-integrity.sh")
# CHECK 2 is the workforce/department block; the rest of the box is not under test.
awk '/── CHECK 2/,/── CHECK 3/' "$TMP/si-old" | norm > "$TMP/si-old.v"
awk '/── CHECK 2/,/── CHECK 3/' "$TMP/si-new" | norm > "$TMP/si-new.v"
same "qc-system-integrity" "$orc" "$nrc" "$TMP/si-old.v" "$TMP/si-new.v"

echo "============================================"
echo "test-wf11-layout-parity: PASS=$PASS FAIL=$FAIL"
echo "============================================"
[ "$FAIL" -eq 0 ]
