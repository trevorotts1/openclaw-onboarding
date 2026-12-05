#!/usr/bin/env python3
"""test_fleet_consolidation_receipt.py - F-02 exclusions + F-07 receipt truth.

The receipt must hash only build artifacts, using the SAME exclusion lists as
the completion proof (workforce_completion.py DEPT_RUNTIME_DIRS and
RUNTIME_FILE_NAMES), at the CANONICAL path (the leading department container
segment dropped under the F-02 rule). F-07 adds the real on-disk section and
requires an after receipt to be layout ten with zero dangling links.

Run: HOME=$(mktemp -d) python3 -I scripts/test_fleet_consolidation_receipt.py
Writes only inside a temporary folder.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECEIPT = HERE / "fleet-consolidation-receipt.sh"
S23 = HERE.parent / "23-ai-workforce-blueprint" / "scripts"

FAILS = []
CASES = 0

def check(name, cond):
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)

def script_lists():
    text = RECEIPT.read_text(encoding="utf-8")
    out = {}
    for key in ("EXCLUDE_DIRS", "EXCLUDE_FILES"):
        line = next((ln for ln in text.splitlines() if ln.strip().startswith(key + "=")), "")
        value = line.split("=", 1)[1].strip().strip('"')
        out[key] = set(value.split())
    return out

def main():
    if not RECEIPT.is_file():
        print("FAIL receipt missing: %s" % RECEIPT)
        return 1

    sys.path.insert(0, str(S23))
    import workforce_completion as wc  # noqa: E402

    lists = script_lists()
    check("receipt exclusion folders equal the completion proof",
          lists["EXCLUDE_DIRS"] == set(wc.DEPT_RUNTIME_DIRS))
    check("receipt exclusion files equal the completion proof",
          lists["EXCLUDE_FILES"] == set(wc.RUNTIME_FILE_NAMES))

    tmp = Path(tempfile.mkdtemp(prefix="fcr-test-"))
    try:
        # A ten-layout box: one real department container holding one specialty.
        root = tmp / "departments"
        container = root / "creative-media"
        dept = container / "video"
        (dept / "memory").mkdir(parents=True)
        (dept / "logs").mkdir()
        (dept / "sops").mkdir()
        (dept / "memory" / "note.md").write_text("runtime\n", encoding="utf-8")
        (dept / "logs" / "run.log").write_text("runtime\n", encoding="utf-8")
        (dept / "MEMORY.md").write_text("runtime\n", encoding="utf-8")
        (dept / "HEARTBEAT.md").write_text("runtime\n", encoding="utf-8")
        (dept / "keep.md").write_text("artifact\n", encoding="utf-8")
        (dept / "sops" / "SOP-1.md").write_text("artifact\n", encoding="utf-8")
        (container / ".department-container").write_text("", encoding="utf-8")
        (root / "my-own-team").mkdir()
        (root / "my-own-team" / "own.md").write_text("artifact\n", encoding="utf-8")

        env = dict(os.environ, FCR_WORKSPACE=str(tmp))
        # FX-07's compare also gates on the board (no duplicated specialty), so
        # give the fixture a groups source that satisfies it; otherwise two
        # identical receipts could never compare MATCH.
        groups = tmp / "department-groups.json"
        groups.write_text(json.dumps({"departments": [
            {"id": "dept-%d" % i, "specialties": ["spec-%d" % i]} for i in range(10)
        ]}), encoding="utf-8")
        env["FCR_GROUPS"] = str(groups)
        run = subprocess.run(["bash", str(RECEIPT)], env=env,
                             capture_output=True, text=True)
        out = run.stdout
        check("receipt exits 0 on a fixture workspace", run.returncode == 0)
        check("build artifacts are listed at the canonical path",
              "video/keep.md" in out and "video/sops/SOP-1.md" in out)
        check("the department container segment is not in the canonical path",
              "creative-media/video/keep.md" not in out)
        check("a custom top-level folder keeps its real path",
              "my-own-team/own.md" in out)
        check("runtime folders are excluded",
              "memory/note.md" not in out and "logs/run.log" not in out)
        check("agent memory/instruction files are excluded",
              "MEMORY.md" not in out and "HEARTBEAT.md" not in out)
        check("the container marker is layout metadata, not an artifact",
              ".department-container" not in out)
        check("all three artifacts are counted once", "count: 3" in out)
        check("the on-disk section reports the ten layout", "layout: ten" in out)
        check("the on-disk section reports zero dangling links", "dangling_links: 0" in out)
        check("departments_shown is counted from the box", "departments_shown: 1" in out)

        before = tmp / "before.txt"
        before.write_text(out, encoding="utf-8")
        after = tmp / "after.txt"
        (dept / "keep.md").write_text("artifact\n", encoding="utf-8")
        again = subprocess.run(["bash", str(RECEIPT)], env=env,
                               capture_output=True, text=True)
        after.write_text(again.stdout, encoding="utf-8")
        same = subprocess.run(["bash", str(RECEIPT), "--compare", str(before), str(after)],
                              capture_output=True, text=True)
        check("two receipts of unchanged bytes compare MATCH", same.returncode == 0)

        (dept / "keep.md").write_text("changed artifact\n", encoding="utf-8")
        third = subprocess.run(["bash", str(RECEIPT)], env=env,
                               capture_output=True, text=True)
        after.write_text(third.stdout, encoding="utf-8")
        diff = subprocess.run(["bash", str(RECEIPT), "--compare", str(before), str(after)],
                              capture_output=True, text=True)
        check("a changed artifact compares DIFFER", diff.returncode == 1)

        # F-07: one dangling old-path link fails the compare, even when every
        # artifact byte is unchanged.
        (root / "ghost").symlink_to("nowhere-at-all", target_is_directory=True)
        dangling = subprocess.run(["bash", str(RECEIPT)], env=env,
                                  capture_output=True, text=True)
        after.write_text(dangling.stdout, encoding="utf-8")
        bad_link = subprocess.run(["bash", str(RECEIPT), "--compare", str(before), str(after)],
                                  capture_output=True, text=True)
        check("a dangling old-path link fails compare", bad_link.returncode == 1)
        check("the dangling-link failure is named",
              "dangling old-path links" in bad_link.stderr)
        (root / "ghost").unlink()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print("FAIL %d of %d cases: %s" % (len(FAILS), CASES, FAILS))
        return 1
    print("PASS %d cases" % CASES)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
