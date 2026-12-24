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


INTERVIEW = (GROUPS + "/creative-media/23-ai-workforce-blueprint/templates/"
             "role-library/presentations/intake/interview-app")


def main():
    fails = []
    cases = 0
    cases += 1
    with tempfile.TemporaryDirectory() as root:
        row = b"a,b,c\n1,2,3\n"
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f07.csv", row)
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f14.csv", row)
        rc, out = run(root)
        if rc != 0 or "RESULT PASS" not in out:
            fails.append("identical _baseline fragments must PASS: rc=%d %s" % (rc, out))
    cases += 1
    with tempfile.TemporaryDirectory() as root:
        sop = b"# SOP\nsame bytes\n"
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f07.csv", b"x\n")
        make(root, GROUPS + "/_baseline/SOP-CHANGES.d/f14.csv", b"x\n")
        make(root, GROUPS + "/sales/sops/SOP-A.md", sop)
        make(root, GROUPS + "/marketing/sops/SOP-A.md", sop)
        rc, out = run(root)
        if rc != 1 or "RESULT FAIL" not in out or "_baseline" in out.split("RESULT")[0].split("COPY", 1)[-1]:
            fails.append("identical real SOPs outside _baseline must FAIL: rc=%d %s" % (rc, out))
    # Pinned interview-app lib.js pair: deployed copy beside worker source,
    # same shape as the tenant.js pair already in _EXACT_GROUPS.
    for label, placed, want in (
        ("exact lib.js pair must PASS",
         (INTERVIEW + "/deployed-r2/src/lib.js", INTERVIEW + "/worker/src/lib.js"), 0),
        ("different identical pair in same folders must FAIL",
         (INTERVIEW + "/deployed-r2/src/other.js", INTERVIEW + "/worker/src/other.js"), 1),
        ("lib.js basename elsewhere in pair must FAIL",
         (INTERVIEW + "/deployed-r2/src/lib.js", INTERVIEW + "/worker/src/other.js"), 1),
    ):
        cases += 1
        with tempfile.TemporaryDirectory() as root:
            for rel in placed:
                make(root, rel, b"same lib bytes\n")
            rc, out = run(root)
            if rc != want:
                fails.append("%s: rc=%d want=%d %s" % (label, rc, want, out))
    for f in fails:
        print("FAIL", f)
    print("RESULT", "FAIL" if fails else "PASS", "(%d cases)" % cases)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
