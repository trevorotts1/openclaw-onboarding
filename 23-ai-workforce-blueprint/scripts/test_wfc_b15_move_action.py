#!/usr/bin/env python3
"""test_wfc_b15_move_action.py - the department move is not a loss (status B15).

Trevor's December 8 order overruled the December 3 plan's three exclusions
("no SOP moved", "no re-embedding", "no agent removed"; status row B15). The
zero-loss gate still carried one of them in code: `sop_zero_loss.py` failed the
build on any SOP-MAP `action` other than `keep`, so the first release could not
physically move a procedure without calling it a loss. This test proves:

  m1 a `move` row is accepted (and the moved file is still found at its
     path_after with every section, so nothing is lost by allowing it);
  m2 a `delete` row is still refused (the word list did not become "anything");
  m3 a `rename` row is still refused;
  m4 the committed baseline (all `keep`) still passes, so the gate was not
     loosened into a blanket pass.

Each case runs the real gate on this checkout with one doctored copy of the
baseline map, so no gate logic is re-implemented here.

Drive-only (spec Part 0A): TMPDIR must be set and must be on the portable
drive; a run with TMPDIR unset or elsewhere refuses immediately when running
on the operator Mac (CI uses the runner's own temp folder).

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_b15_move_action.py
"""
from __future__ import annotations

import csv
import gzip
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
GATE = os.path.join(HERE, "sop_zero_loss.py")
BASELINE = os.path.join(HERE, "..", "department-groups", "_baseline")
DRIVE_PREFIX = "/" + "Volumes" + "/" + "mac mini m4" + "/"
IS_MAC_OPERATOR = sys.platform == "darwin"

FAILS = []


def check(name, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, (": " + detail) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def open_baseline(path):
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", newline="")
    return open(path, "r", encoding="utf-8", newline="")


def baseline_file(name):
    plain = os.path.join(BASELINE, name)
    if os.path.isfile(plain):
        return plain
    return plain + ".gz"


def read_map():
    with open_baseline(baseline_file("SOP-MAP.csv")) as fh:
        reader = csv.DictReader(fh)
        return reader.fieldnames, list(reader)


def write_map(folder, fieldnames, rows):
    path = os.path.join(folder, "SOP-MAP.csv")
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def run_gate(folder):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, "-B", GATE, "--repo-root", ROOT, "--baseline", folder],
        capture_output=True, text=True, env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def action_lines(output):
    return [line for line in output.splitlines() if line.startswith("LOSS ACTION")]


def main():
    if IS_MAC_OPERATOR:
        tmpdir = os.environ.get("TMPDIR") or ""
        if not tmpdir:
            print("FAIL: TMPDIR is not set; spec Part 0A requires the lane tmp folder")
            return 2
        if not os.path.abspath(tmpdir).startswith(DRIVE_PREFIX):
            print("FAIL: TMPDIR %r is not on the portable drive (Part 0A)" % tmpdir)
            return 2
    scratch = tempfile.mkdtemp(prefix="wfc-b15-move-")
    try:
        for name in ("SOP-INVENTORY-BEFORE.jsonl", "SOP-CHANGES.csv"):
            # Keep the .gz suffix: resolve_baseline looks for plain first, then
            # .gz, and open_baseline decompresses by suffix. Copying gzip bytes
            # under a plain name would hand the gate unparsable text.
            plain = os.path.join(BASELINE, name)
            src = plain if os.path.isfile(plain) else plain + ".gz"
            shutil.copy2(src, os.path.join(scratch, os.path.basename(src)))
        fieldnames, rows = read_map()

        # A physically moved row is the exact case B15 is about: path_before
        # differs from path_after, so a `move` word is truthful.
        moved = [i for i, r in enumerate(rows)
                 if (r.get("path_before") or "").strip() != (r.get("path_after") or "").strip()]
        check("baseline carries physically moved rows", bool(moved),
              "no row has path_before != path_after")

        def with_action(action, row_index):
            copy_rows = [dict(r) for r in rows]
            if row_index is not None:
                copy_rows[row_index]["action"] = action
            write_map(scratch, fieldnames, copy_rows)

        # m1: move accepted.
        with_action("move", moved[0])
        rc, out = run_gate(scratch)
        check("m1 a move row is accepted", rc == 0 and not action_lines(out),
              "rc=%d %s" % (rc, action_lines(out)[:2]))

        # m2: delete still refused.
        with_action("delete", moved[0])
        rc, out = run_gate(scratch)
        check("m2 a delete row is still refused", rc == 1 and action_lines(out),
              "rc=%d (expected 1 with a LOSS ACTION line)" % rc)

        # m3: rename still refused.
        with_action("rename", moved[0])
        rc, out = run_gate(scratch)
        check("m3 a rename row is still refused", rc == 1 and action_lines(out),
              "rc=%d (expected 1 with a LOSS ACTION line)" % rc)

        # m4: the committed baseline still passes.
        write_map(scratch, fieldnames, rows)
        rc, out = run_gate(scratch)
        check("m4 the committed baseline still passes", rc == 0,
              "rc=%d" % rc)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    print("cases=%d fails=%d" % (4, len(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
