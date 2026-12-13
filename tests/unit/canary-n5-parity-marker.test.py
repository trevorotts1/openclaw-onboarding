#!/usr/bin/env python3
"""N5: stale registry-parity refusal marker must not block Docker proof forever.

Real failure (MONIQUE-OPUS-FIX B1): marker written Dec 11 for lost id
dept-graphics; that id is receipt-retired (intended consolidation), box is
consolidated live==expected. Nothing clears marker, so every later run skips
Docker recreate proof. Fix: archive marker as stale (MOVE to
.retired/<name>.stale-archived-<stamp>, never delete) when every lost id is
receipt-retired OR (consolidated emitted + live==expected). Unparseable /
unexplained lost ids: marker stands, fail-closed.

Scenarios (temp fixtures only):
 (a) lost=[receipt-retired id] -> archived, proof proceeds (converter rc path)
 (b) lost=[live id] -> marker stands, proof skipped
 (c) lost mixed retired+live -> stands
 (d) malformed marker -> stands + warn
 (e) no marker -> unchanged
 (f) updater helper: delegates to converter CLI --archive-stale-parity-marker,
     true only when marker gone / no marker; false when stands.
 (g) updater G4 site: archives then falls through instead of deferring.

Run: python3 -I test_n5_parity_marker.py <repo_root>
"""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

REPO = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]
UPDATER = REPO / "update-skills.sh"
CONVERTER = REPO / "23-ai-workforce-blueprint/scripts/core-company-convert.py"
PASS = FAIL = 0
def ok(msg):
    global PASS; PASS += 1; print(f"  ok {msg}")
def bad(msg):
    global FAIL; FAIL += 1; print(f"  FAIL {msg}")

WORK = Path(tempfile.mkdtemp(prefix="n5-parity-"))
print(f"work={WORK}")

def make_box(tag, live_ids, lost_ids, retired_rows, marker_text=None, completed=True, phase_marker=True):
    root = WORK / tag
    (root / "workspace").mkdir(parents=True, exist_ok=True)
    (root / "agents").mkdir(parents=True, exist_ok=True)
    cfg = {"agents": {"entries": {i: {"id": i} for i in live_ids}}}
    (root / "openclaw.json").write_text(json.dumps(cfg))
    state = {}
    if phase_marker:
        state = {"rosterModel": "core-v1", "coreCompanyPhase": "retired"}
    (root / "workspace/.workforce-build-state.json").write_text(json.dumps(state))
    receipt = {"completed": completed, "phase": "convert", "retired": retired_rows, "added": []}
    (root / "workspace/.core-company-convert.receipt.json").write_text(json.dumps(receipt))
    if lost_ids is not None or marker_text is not None:
        if marker_text is None:
            marker_text = (
                "refused_at=2026-12-11T15:55:00\nphase=post\nbox=test\n"
                "config=%s\nreason=REGRESSION\n"
                "detail=pre ids=[%s]  post ids=[%s]\n" % (
                    root / "openclaw.json",
                    ",".join(live_ids + lost_ids),
                    ",".join(live_ids)))
        (root / ".openclaw-registry-parity-refused").write_text(marker_text)
    return root

def retired_row(i):
    return {"id": i, "done": True, "entry": {"id": i}, "head": "dept-general-task"}

def run_conv(root, *extra):
    env = dict(os.environ); env["OPENCLAW_ROOT"] = str(root)
    # prevent converter walking to /data; --root explicit anyway
    r = subprocess.run([sys.executable, "-I", str(CONVERTER), "--root", str(root),
                        "--archive-stale-parity-marker", *extra],
                       capture_output=True, text=True, env=env, timeout=120)
    return r

def marker(root): return root / ".openclaw-registry-parity-refused"
def archived(root):
    d = root / ".retired"
    return sorted(d.glob(".openclaw-registry-parity-refused.stale-archived-*")) if d.is_dir() else []

LIVE = ["main", "dept-general-task", "dept-sales"]
# (a) Monique shape: lost dept-graphics is receipt-retired
root = make_box("a", LIVE, ["dept-graphics"], [retired_row("dept-graphics")])
r = run_conv(root)
print("[a]", r.stdout.strip().splitlines()[-3:] if r.stdout else "", r.stderr[-500:])
if not marker(root).exists() and len(archived(root)) == 1 and "stale-archived" in r.stdout \
   and archived(root)[0].read_text().count("dept-graphics") >= 1:
    ok("(a) retired lost id: marker archived to .retired/*.stale-archived-*, content preserved, logged")
else:
    bad(f"(a) expected archived+logged; marker_exists={marker(root).exists()} archived={archived(root)} out={r.stdout!r} err={r.stderr!r}")

# (b) lost id is live-expected (not retired, not in live cfg as written? use id absent from retired, present as expected concept: lost=dept-support not retired)
root = make_box("b", LIVE, ["dept-support"], [retired_row("dept-graphics")])
r = run_conv(root)
if marker(root).exists() and not archived(root):
    ok("(b) live/unexplained lost id: marker stands, nothing archived")
else:
    bad(f"(b) expected stand; archived={archived(root)} out={r.stdout!r}")

# (c) mixed retired + live
root = make_box("c", LIVE, ["dept-graphics", "dept-support"], [retired_row("dept-graphics")])
r = run_conv(root)
if marker(root).exists() and not archived(root):
    ok("(c) mixed retired+live lost ids: marker stands (fail-closed)")
else:
    bad(f"(c) expected stand; archived={archived(root)} out={r.stdout!r}")

# (d) malformed marker: no parseable lost ids
root = make_box("d", LIVE, None, [retired_row("dept-graphics")],
               marker_text="garbage no ids here\nrefused_at=whenever\n")
r = run_conv(root)
if marker(root).exists() and not archived(root) and ("warn" in (r.stdout + r.stderr).lower() or "malformed" in (r.stdout + r.stderr).lower() or "unparseable" in (r.stdout + r.stderr).lower()):
    ok("(d) malformed marker: stands + loud warn")
else:
    bad(f"(d) expected stand+warn; exists={marker(root).exists()} out={r.stdout!r} err={r.stderr!r}")

# (e) no marker: unchanged, rc 0, no .retired created with marker
root = make_box("e", LIVE, None, [retired_row("dept-graphics")])
r = run_conv(root)
if r.returncode == 0 and not marker(root).exists() and not archived(root):
    ok("(e) no marker: unchanged, rc0")
else:
    bad(f"(e) rc={r.returncode} out={r.stdout!r} err={r.stderr!r}")

# (f) updater helper delegates; extract verbatim and run
upd = UPDATER.read_text()
m = re.search(r"^_oc_parity_refused_marker\(\) \{.*?^\}(?=\n\n# )", upd, re.S | re.M)
if not m:
    bad("(f) _oc_parity_refused_marker not found verbatim")
else:
    inc = WORK / "updater.inc"; inc.write_text(m.group(0) + "\n")
    # helper must reference converter CLI flag (delegation, no shell receipt re-parse)
    body = m.group(0)
    # (f1) retired-lost box -> helper returns true (proof may proceed), marker archived
    root = make_box("f1", LIVE, ["dept-graphics"], [retired_row("dept-graphics")])
    script = WORK / "run_f1.sh"
    script.write_text('#!/usr/bin/env bash\nset -uo pipefail\n'
                      f'source "{inc}"\n'
                      f'_oc_parity_refused_marker "{root}/openclaw.json" && echo BLOCKED || echo PROCEED\n')
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "OPENCLAW_ROOT": str(root), "SKILLS_DIR": str(REPO), "EXTRACTED_DIR": "", "ONBOARDING_DIR": ""})
    if "PROCEED" in r.stdout and not marker(root).exists() and archived(root):
        ok("(f1) updater helper: stale marker archived via converter, returns proceed")
    else:
        bad(f"(f1) out={r.stdout!r} err={r.stderr!r} exists={marker(root).exists()}")
    # (f2) live-lost box -> BLOCKED, marker stands
    root = make_box("f2", LIVE, ["dept-support"], [retired_row("dept-graphics")])
    script.write_text('#!/usr/bin/env bash\nset -uo pipefail\n'
                      f'source "{inc}"\n'
                      f'_oc_parity_refused_marker "{root}/openclaw.json" && echo BLOCKED || echo PROCEED\n')
    r = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=120,
                       env={**os.environ, "OPENCLAW_ROOT": str(root), "SKILLS_DIR": str(REPO), "EXTRACTED_DIR": "", "ONBOARDING_DIR": ""})
    if "BLOCKED" in r.stdout and marker(root).exists():
        ok("(f2) updater helper: explained-only archiving; live lost id blocks proof")
    else:
        bad(f"(f2) out={r.stdout!r} err={r.stderr!r}")

# (g) G4 site shape: stale archive runs before skip; skip only if marker still present
g4 = re.search(r"Docker recreate/restart proof SKIPPED.*?_gw_defer_restart[^\n]*\n", upd, re.S)
if not g4:
    bad("(g) G4 skip site not found")
else:
    seg = g4.group(0)
    # stale-archive call must precede the SKIPPED echo in the G4 block
    helper_body = re.search(r"^_oc_parity_refused_marker\(\) \{.*?^\}(?=\n\n# )", upd, re.S | re.M).group(0)
    window = upd[max(0, g4.start()-800):g4.start()+len(seg)]
    if "--archive-stale-parity-marker" in helper_body and "_oc_parity_refused_marker \"$OC_JSON\"" in window:
        ok("(g) G4 site calls stale-archive before honoring marker")
    else:
        bad("(g) G4 block lacks stale-archive call before skip")

print(f"\nRESULT: {PASS} passed, {FAIL} failed  (work kept: {WORK})")
sys.exit(1 if FAIL else 0)
