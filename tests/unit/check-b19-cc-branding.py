#!/usr/bin/env python3 -I
"""B19 check: fresh install, identity known, no departments.json yet.
Reconciler must apply company name; currently raises DEPARTMENTS UNRESOLVED first.
Also: run-full-install.sh must invoke reconciler (fresh path) — static assert.
Usage: check-b19.py <repo>
"""
import json, subprocess, sys, tempfile
from pathlib import Path

repo = Path(sys.argv[1])
reconciler = repo / "shared-utils/reconcile_command_center_runtime.py"
fails = []

with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    ws = root / "workspace"; cc = root / "command-center"
    (ws).mkdir(parents=True); (cc / "config").mkdir(parents=True); (cc / "public").mkdir(parents=True)
    # Build-state as initialize() leaves it on fresh install: companyName present.
    (ws / ".workforce-build-state.json").write_text(json.dumps(
        {"companyName": "Angela Tennison", "companySlug": "angela-tennison", "clientSlug": "angela-tennison"}))
    # CC ships placeholder + empty departments.
    (cc / "config/company-config.json").write_text(json.dumps({"companyName": "Your Company", "industry": ""}))
    (cc / "config/departments.json").write_text("[]\n")
    (cc / "public/logo-config.json").write_text("{}\n")
    (root / "master").mkdir()
    r = subprocess.run([sys.executable, str(reconciler), "--workspace", str(ws),
                        "--master-files", str(root / "master"), "--command-center-dir", str(cc)],
                       capture_output=True, text=True)
    company = json.loads((cc / "config/company-config.json").read_text())
    print("rc=", r.returncode, (r.stdout + r.stderr).strip()[:300])
    if company.get("companyName") != "Angela Tennison":
        fails.append(f"companyName={company.get('companyName')!r} expected 'Angela Tennison' (B19 reproduced)")

src = (repo / "32-command-center-setup/scripts/run-full-install.sh").read_text()
if "reconcile_command_center_runtime.py" not in src:
    fails.append("run-full-install.sh never invokes reconciler — fresh install (Step 15c) never writes company name to CC config")

for f in fails:
    print("FAIL:", f)
print("RESULT", "FAIL" if fails else "PASS")
sys.exit(1 if fails else 0)
