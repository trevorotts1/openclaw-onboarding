#!/usr/bin/env python3
"""test_sop_catalogs.py - R-03 catalogs are buildable from the repository alone.

Proves the catalog rows come from repository files (no control/SOP-MAP.csv),
that the entry total equals the committed catalogs' own baseline total (read
from their headers, never a literal), that rendering is stable, and that the
committed catalogs match. When a project folder's SOP-MAP.csv is
visible three levels above the repo root, it also checks identity for one for
one; the map is never required.

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_sop_catalogs.py
"""
from __future__ import annotations

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import sop_catalogs as sc  # noqa: E402

COUNT_RE = re.compile(r"^(\d+) SOP entries\.$", re.M)

FAILS = []
CASES = 0


def committed_entry_count():
    """The total the committed catalogs state in their own headers.

    The count grows whenever a new SOP lands, so it is derived from the ten
    committed files (the repository's own baseline) instead of a literal.
    """
    total = 0
    catalogs = 0
    for department in sorted(os.listdir(sc.OUT_ROOT)):
        path = os.path.join(sc.OUT_ROOT, department, "SOP-CATALOG.md")
        if not os.path.isfile(path):
            continue
        catalogs += 1
        with open(path, encoding="utf-8") as handle:
            total += sum(int(n) for n in COUNT_RE.findall(handle.read()))
    if catalogs != 10:
        raise SystemExit("test_sop_catalogs: expected 10 committed catalogs, found %d"
                         % catalogs)
    return total


def check(name, cond):
    global CASES
    CASES += 1
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILS.append(name)


def main():
    rows = sc.derive_rows()
    expected = committed_entry_count()
    check("derived rows are the committed catalog total (%d)" % expected,
          len(rows) == expected)
    check("every derived row has a key, specialty and home department",
          all(r["key"].startswith("onboarding:") and r["specialty"] and r["home_department"]
              for r in rows))

    files, total = sc.render(rows)
    check("one catalog per department", len(files) == 10)
    check("rendered total equals the derived rows", total == len(rows))
    counted = sum(int(n) for content in files.values() for n in COUNT_RE.findall(content))
    check("catalog entry counts sum to %d" % expected, counted == expected)

    files_again, _ = sc.render(sc.derive_rows())
    check("a second render is byte-identical", files == files_again)
    check("--check exits 0 against the committed catalogs", sc.main(["--check"]) == 0)

    map_path = os.path.join(os.path.dirname(os.path.dirname(sc.REPO_ROOT)),
                            "control", "SOP-MAP.csv")
    if os.path.isfile(map_path):
        check("derived rows match the external SOP-MAP onboarding rows",
              sc.verify_map(map_path, rows) == 0)
    else:
        print("SKIP external SOP-MAP.csv not present (not required)")

    if FAILS:
        print("FAIL %d of %d cases: %s" % (len(FAILS), CASES, FAILS))
        return 1
    print("PASS %d cases" % CASES)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
