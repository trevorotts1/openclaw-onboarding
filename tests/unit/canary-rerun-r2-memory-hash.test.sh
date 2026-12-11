#!/usr/bin/env bash
# R2: live-session daily-memory writes never fail a convert run with
# "memory hash changed" (rc=4); a head whose files fail is never registered
# without files; the C1 moved-files case still passes.
# Reuses the C1 fixture (test_canary_convert_finish) with an extended stub:
# STUB_APPEND_MEMORY appends to one daily log on every agents.delete call,
# STUB_BREAK_FILES makes CORE-05's writer unavailable for one head.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
SCRIPTS="$REPO/23-ai-workforce-blueprint/scripts"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/r2-memhash.XXXXXXXX")"
trap 'python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$WORK"' EXIT

fail=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1 :: $4"; fail=1; fi; }

# Extended stub: C1 stub plus daily-append and forced head-failure hooks.
python3 - "$SCRIPTS/test_canary_convert_finish.py" "$WORK/stub.py" <<'PY'
import sys
src = open(sys.argv[1]).read()
anchor = "        victim = os.environ.get(\"STUB_MUTATE_MEMORY\") or \"\"\n"
assert anchor in src
hook = anchor + (
    "        app = os.environ.get(\"STUB_APPEND_MEMORY\") or \"\"\n"
    "        if app:\n"
    "            with open(app, \"a\") as h:\n"
    "                h.write(\"live session append\\n\")\n")
src = src.replace(anchor, hook, 1)
open(sys.argv[2], "w").write(src)
print("hook-ok")
PY
test -f "$WORK/stub.py" || { echo "FAIL stub-build"; exit 1; }

# Head-failure lever: a core_agent_files.py that writes nothing. The converter
# imports it by sibling name, so break it per-box via a copy OUTSIDE the repo.
mkdir -p "$WORK/broken"
cp "$SCRIPTS/core-company-convert.py" "$WORK/broken/"
cp "$SCRIPTS/core_roster.py" "$WORK/broken/" 2>/dev/null || true
cp "$SCRIPTS/department_layout.py" "$WORK/broken/" 2>/dev/null || true
cp "$SCRIPTS/workforce_state.py" "$WORK/broken/" 2>/dev/null || true
printf 'def write_head_files(dept, workspace, name):\n    return []\n' > "$WORK/broken/core_agent_files.py"

run_case() { # $1=name $2=converter $3..=env assignments
  name="$1"; conv="$2"; shift 2
  root="$WORK/$name/.openclaw"
  mkdir -p "$WORK/$name"
  env -i PATH="$WORK/bin:$PATH" HOME="$WORK/$name" TMPDIR="${TMPDIR:-/tmp}" \
    STUB_BOX="$root" "$@" \
    python3 -I - "$root" "$conv" "$SCRIPTS/test_wfc_core09_convert.py" <<'PY' >"$WORK/$name.setup.log" 2>&1
import importlib.util, sys
from pathlib import Path
root, conv, fixture = sys.argv[1], sys.argv[2], sys.argv[3]
spec = importlib.util.spec_from_file_location("fix", fixture)
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
stub_dir = Path(root).parent / "bin"; stub_dir.mkdir(parents=True, exist_ok=True)
import os
os.environ["STUB_BOX"] = root
box = mod.build_tree(Path(root), stub_dir)
print(box)
PY
}

mkdir -p "$WORK/bin"
cp "$WORK/stub.py" "$WORK/bin/canary_stub_source.py"

# Cases run through the C1 harness classes directly (fresh trees).
python3 -I - "$SCRIPTS" "$WORK" <<'PY'
import importlib.machinery, importlib.util, json, os, sys
from pathlib import Path
scripts, work = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(scripts))
# Load extended C1 harness (stub carries the append hook).
spec = importlib.util.spec_from_file_location(
    "r2harness", work / "stub.py",
    loader=importlib.machinery.SourceFileLoader("r2harness", str(work / "stub.py")))
H = importlib.util.module_from_spec(spec); spec.loader.exec_module(H)
H.CONVERTER = scripts / "core-company-convert.py"

def base_env(case):
    case.setUpClass.__wrapped__ if False else None
    return None

out = {}
C = H.CanaryConvertFinish
C.setUpClass()
try:
    conv = C()
    # (a) live daily append mid-run -> consolidated, never rc=4 memory.
    root = C.fresh(conv, "r2live")
    daily = root / "workspace" / "departments" / "creative-media" / "graphics" / "memory" / "2026-12-10.md"
    daily.write_text("morning note\n")
    proc = C.run_conv(conv, root, {"STUB_APPEND_MEMORY": str(daily)})
    out["a_rc"] = proc.returncode
    out["a_consolidated"] = "STATUS=consolidated" in proc.stdout
    out["a_tail"] = (proc.stdout + proc.stderr)[-400:]
    # (b) moved-file overwrite still fails (C1 preserved).
    root2 = C.fresh(conv, "r2moved")
    dept = root2 / "workspace" / "departments" / "creative-media"
    (dept / ".department-container").unlink()
    victim = dept / "MEMORY.md"
    victim.write_text("# Creative Media\n<!-- CORE-05:BEGIN MEMORY -->\nstale index\n<!-- CORE-05:END MEMORY -->\n")
    proc2 = C.run_conv(conv, root2, {"STUB_MUTATE_MEMORY": str(victim)})
    out["b_rc"] = proc2.returncode
    out["b_failed"] = "STATUS=failed" in proc2.stdout and "memory hash changed" in (proc2.stdout + proc2.stderr)
    out["b_consolidated"] = "STATUS=consolidated" in proc2.stdout
    # (c) genuine specialty MEMORY.md change still fails (guard not gutted).
    root3 = C.fresh(conv, "r2real")
    victim3 = root3 / "workspace" / "departments" / "creative-media" / "graphics" / "MEMORY.md"
    proc3 = C.run_conv(conv, root3, {"STUB_MUTATE_MEMORY": str(victim3)})
    out["c_rc"] = proc3.returncode
    out["c_failed"] = "STATUS=failed" in proc3.stdout and "memory hash changed" in (proc3.stdout + proc3.stderr)
    # (d) forced CORE-05 failure: no head registered without head files.
    import shutil as _sh
    broken = work / "broken"
    _sh.copytree(scripts, broken, dirs_exist_ok=True,
                 ignore=_sh.ignore_patterns("__pycache__", "*.pyc"))
    (broken / "core_agent_files.py").write_text(
        "def write_head_files(dept, workspace, name):\n    return []\n")
    saved = H.CONVERTER
    H.CONVERTER = broken / "core-company-convert.py"
    try:
        root4 = C.fresh(conv, "r2nofiles")
        proc4 = C.run_conv(conv, root4, {})
        out["d_rc"] = proc4.returncode
        out["d_failed"] = ("STATUS=failed" in proc4.stdout) or ("STATUS=consolidated" not in proc4.stdout and proc4.returncode != 0)
        out["d_rc0"] = proc4.returncode == 0
        rec_path = root4 / "workspace" / ".core-company-convert.receipt.json"
        rec4 = json.loads(rec_path.read_text()) if rec_path.is_file() else {}
        out["d_added"] = len(rec4.get("added") or [])
        cfg4 = json.loads((root4 / "openclaw.json").read_text())
        live4 = set((cfg4.get("agents") or {}).get("entries") or {})
        out["d_leaked"] = sorted(i for i in (r.get("id") for r in (rec4.get("added") or [])) if i in live4)
        out["d_tail"] = (proc4.stdout + proc4.stderr)[-300:]
    finally:
        H.CONVERTER = saved
finally:
    C.tearDownClass()

Path(work, "results.json").write_text(json.dumps(out, indent=2))
for k, v in out.items():
    if k.endswith("_tail"):
        continue
    print(k, "=", v)
print(out.get("a_tail", ""))
PY
rc=$?
if [ $rc -ne 0 ]; then echo "FAIL harness-exit $rc"; exit 1; fi

python3 -I - "$WORK/results.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
bad = []
if r.get("a_rc") == 4 or not r.get("a_consolidated"):
    bad.append("a: live daily append must consolidate (rc=%s)" % r.get("a_rc"))
if not (r.get("b_rc") == 4 and r.get("b_failed") and not r.get("b_consolidated")):
    bad.append("b: moved-file overwrite must still fail rc=4")
if not (r.get("c_rc") == 4 and r.get("c_failed")):
    bad.append("c: genuine specialty memory change must still fail rc=4")
if r.get("d_added") != 0 or r.get("d_leaked") or r.get("d_rc") == 0:
    bad.append("d: failed head-files must leave no registration (added=%s leaked=%s failed=%s)" % (r.get("d_added"), r.get("d_leaked"), r.get("d_failed")))
for b in bad:
    print("FAIL " + b)
print("SELFTEST", "FAIL" if bad else "PASS")
sys.exit(1 if bad else 0)
PY
[ $? -eq 0 ] || exit 1
echo "head-failure case d asserted above"
exit $fail
