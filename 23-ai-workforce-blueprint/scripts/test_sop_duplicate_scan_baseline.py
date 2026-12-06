#!/usr/bin/env python3
"""test_sop_duplicate_scan_baseline.py - _baseline record files are not SOP copies.

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_sop_duplicate_scan_baseline.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(HERE, "sop_duplicate_scan.py")
GROUPS = "23-ai-workforce-blueprint/department-groups"


def make(root, rel, data):
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def run(root):
    r = subprocess.run([sys.executable, "-B", SCAN, "--repo-root", root],
                       capture_output=True, text=True)
    return r.returncode, r.stdout


def main():
    fails = []
    with tempfile.TemporaryDirectory() as root:
        row = b"a,b,c\n1,2,3\n"
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f07.csv", row)
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f14.csv", row)
        rc, out = run(root)
        if rc != 0 or "RESULT PASS" not in out:
            fails.append("identical _baseline fragments must PASS: rc=%d %s" % (rc, out))
    with tempfile.TemporaryDirectory() as root:
        sop = b"# SOP\nsame bytes\n"
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f07.csv", b"x\n")
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f14.csv", b"x\n")
        make(root, GROUPS + "/sales/sops/SOP-A.md", sop)
        make(root, GROUPS + "/marketing/sops/SOP-A.md", sop)
        rc, out = run(root)
        if rc != 1 or "RESULT FAIL" not in out or "_baseline" in out.split("RESULT")[0].split("COPY", 1)[-1]:
            fails.append("identical real SOPs outside _baseline must FAIL: rc=%d %s" % (rc, out))
    for f in fails:
        print("FAIL", f)
    print("RESULT", "FAIL" if fails else "PASS", "(2 cases)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
