#!/usr/bin/env python3 -I
"""B19 check: fresh-install company branding must be REACHABLE before the
interview gate, not just present in run-full-install.sh.

Proves three things:
1. Reconciler behavior: fresh fixture (build-state companyName+slug, CC
   placeholder "Your Company", empty departments, no artifact) -> config
   becomes the real company name/slug even though departments unresolved.
2. Reachability (regression guard for QC defect 2): a call to
   cc_apply_company_branding sits in BLOCK A between a bind-database site
   and the interview-gate exit 0. A call only in BLOCK B (phase 6e1) fails:
   fresh installs exit at the gate before BLOCK B.
3. BLOCK A harness: extracts the cc_apply_company_branding function body
   from run-full-install.sh, stubs log/state_set, runs it against the
   fixture, and asserts the placeholder is replaced. This executes the
   actual shipped shell function, not a reimplementation.

Usage: check-b19-cc-branding.py <repo>
"""
import json, re, subprocess, sys, tempfile
from pathlib import Path

repo = Path(sys.argv[1])
reconciler = repo / "shared-utils/reconcile_command_center_runtime.py"
fails = []

# --- 1. reconciler behavior on fresh fixture ---
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    ws = root / "workspace"; cc = root / "command-center"
    ws.mkdir(parents=True); (cc / "config").mkdir(parents=True); (cc / "public").mkdir(parents=True)
    (ws / ".workforce-build-state.json").write_text(json.dumps(
        {"companyName": "Angela Tennison", "companySlug": "angela-tennison", "clientSlug": "angela-tennison"}))
    (cc / "config/company-config.json").write_text(json.dumps({"companyName": "Your Company", "industry": ""}))
    (cc / "config/departments.json").write_text("[]\n")
    (cc / "public/logo-config.json").write_text("{}\n")
    (root / "master").mkdir()
    r = subprocess.run([sys.executable, str(reconciler), "--workspace", str(ws),
                        "--master-files", str(root / "master"), "--command-center-dir", str(cc)],
                       capture_output=True, text=True)
    company = json.loads((cc / "config/company-config.json").read_text())
    print("reconciler rc=", r.returncode, (r.stdout + r.stderr).strip()[:300])
    if company.get("companyName") != "Angela Tennison":
        fails.append(f"companyName={company.get('companyName')!r} expected 'Angela Tennison' (B19 reproduced)")

# --- 2. reachability: BLOCK A call before interview-gate exit ---
src = (repo / "32-command-center-setup/scripts/run-full-install.sh").read_text()
lines = src.splitlines()

bind_lines = [i for i, l in enumerate(lines) if "cc_launch_stage bind-database" in l and not l.strip().startswith("#")]
block_a_calls = [
    i for i, l in enumerate(lines)
    if re.match(r"\s*cc_apply_company_branding\s*$", l) and "cc_apply_company_branding()" not in l
]
# interview-gate exit 0: the INTERVIEW_NOT_COMPLETE echoes followed by exit 0
gate_exit_lines = [
    i for i in range(len(lines) - 1)
    if "INTERVIEW_NOT_COMPLETE" in lines[i] and lines[i + 1].strip() == "exit 0"
]
first_gate_exit = min(gate_exit_lines) if gate_exit_lines else None
print(f"bind-database lines={[i + 1 for i in bind_lines]} branding-call lines={[i + 1 for i in block_a_calls]} gate-exit lines={[i + 1 for i in gate_exit_lines]}")

if not bind_lines:
    fails.append("no cc_launch_stage bind-database site found in run-full-install.sh")
if first_gate_exit is None:
    fails.append("no interview-gate INTERVIEW_NOT_COMPLETE/exit 0 pair found in run-full-install.sh")
if "cc_apply_company_branding()" not in src:
    fails.append("cc_apply_company_branding function definition missing in run-full-install.sh")
if "reconcile_command_center_runtime.py" not in src:
    fails.append("run-full-install.sh never invokes reconciler — fresh install (Step 15c) never writes company name to CC config")

reachable = bool(bind_lines and first_gate_exit is not None and any(
    max(bind_lines[:1]) < c < first_gate_exit for c in block_a_calls
))
# at least one BLOCK A call after a bind and before the gate; ideally after every bind
for b in bind_lines:
    if first_gate_exit is not None and not any(b < c < first_gate_exit for c in block_a_calls):
        fails.append(
            f"bind-database at line {b + 1} has no cc_apply_company_branding call before "
            f"interview-gate exit at line {first_gate_exit + 1} — branding unreachable when "
            f"interviewComplete != true (fresh install)"
        )
if not reachable and not fails:
    fails.append("no reachable BLOCK A branding call before interview gate")

# --- 3. BLOCK A harness: run the actual shipped function against fixture ---
m = re.search(r"^cc_apply_company_branding\(\) \{.*?^\}", src, re.M | re.S)
if not m:
    fails.append("cannot extract cc_apply_company_branding() body for harness")
else:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ws = root / "workspace"; cc = root / "command-center"
        ws.mkdir(parents=True); (cc / "config").mkdir(parents=True); (cc / "public").mkdir(parents=True)
        (ws / ".workforce-build-state.json").write_text(json.dumps(
            {"companyName": "Angela Tennison", "companySlug": "angela-tennison", "clientSlug": "angela-tennison"}))
        (cc / "config/company-config.json").write_text(json.dumps({"companyName": "Your Company", "industry": ""}))
        (cc / "config/departments.json").write_text("[]\n")
        (cc / "public/logo-config.json").write_text("{}\n")
        (root / "master").mkdir()
        shared = root / "shared-utils"
        shared.mkdir()
        # function resolves reconciler via $(dirname "$SKILL_DIR")/shared-utils/...
        # reconciler imports same-dir helpers (departments_payload etc.), so
        # link every shared-utils/*.py, not just the reconciler itself.
        skill_dir = root / "32-command-center-setup"
        (skill_dir).mkdir()
        for _src in (repo / "shared-utils").glob("*.py"):
            (_dst := shared / _src.name).write_bytes(_src.read_bytes())
        harness = root / "harness.sh"
        harness.write_text(
            "#!/usr/bin/env bash\nset -u\n"
            f'SKILL_DIR="{skill_dir}"\nOC_ROOT="{root}/no-oc"\n'
            f'STATE_FILE="{ws}/.workforce-build-state.json"\n'
            f'DASHBOARD_DIR="{cc}"\nLOG_FILE="{root}/install.log"\n'
            'log() { echo "LOG $*"; }\n'
            'state_set() { :; }\n'
            + m.group(0) + "\n"
            "cc_apply_company_branding\n"
        )
        import os as _os
        _env = dict(_os.environ, OPENCLAW_PLATFORM="mac")
        hr = subprocess.run(["bash", str(harness)], capture_output=True, text=True, env=_env)
        print("harness rc=", hr.returncode, (hr.stdout + hr.stderr).strip()[:500])
        if hr.returncode != 0:
            fails.append(f"BLOCK A harness function exited {hr.returncode}")
        company = json.loads((cc / "config/company-config.json").read_text())
        if company.get("companyName") != "Angela Tennison":
            fails.append(
                f"BLOCK A harness: companyName={company.get('companyName')!r} expected "
                f"'Angela Tennison' (shipped function did not apply identity)"
            )

for f in fails:
    print("FAIL:", f)
print("RESULT", "FAIL" if fails else "PASS")
sys.exit(1 if fails else 0)
