#!/usr/bin/env python3
"""test_generate_how_to_use_docs.py - R-04 writer/checker agreement (SHOULD FIX 2).

The writer added a "Part of the X department" line; --check compared against
the renderer output without it, so writing one guide turned --check red. Both
paths now build the document through _expected_text().

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_generate_how_to_use_docs.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate_how_to_use_docs as g  # noqa: E402

FAILS = []
CASES = 0


def check(name, cond):
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def main():
    g.htu.render_how_to_use = lambda dept, meta_table=None: "# How to Use %s\n\nbody\n" % dept
    g.htu._dept_metadata = lambda: {}
    g._department_line = lambda dept: "Part of the Test department"
    g.STATIC_SEED_DEPTS = set()

    tmp = Path(tempfile.mkdtemp(prefix="htu-check-"))
    try:
        lib = tmp / "role-library"
        (lib / "marketing").mkdir(parents=True)
        g.ROLE_LIBRARY = str(lib)

        path, written = g._write_one("marketing", {})
        check("writer emits the department label",
              "Part of the Test department" in written)
        check("checker expects the same bytes the writer emits",
              g._expected_text("marketing", {}) == written)
        check("--check is green right after a write", g.main(["--check"]) == 0)

        # --check still accepts a legacy unlabeled render (R-04), so the stale
        # failure mode is text that matches neither the labelled document nor
        # that legacy render.
        Path(path).write_text("# How to Use marketing\n\nstale body\n", encoding="utf-8")
        check("--check stays red for stale text", g.main(["--check"]) == 1)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILS:
        print("FAIL %d of %d cases: %s" % (len(FAILS), CASES, FAILS))
        return 1
    print("PASS %d cases" % CASES)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
