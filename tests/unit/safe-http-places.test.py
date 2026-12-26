#!/usr/bin/env python3
"""A key never follows a redirect: no NEW unlisted urlopen()/build_opener() call (FIX 12 guard).

Every call left outside tests is read and listed in shared-utils/safe_http_places.txt with why it
is allowed (NOT KEYED, ALREADY SAFE, NOT A CALL, KEYED, LEFT, ...). A new call that is not in the
list fails this guard until someone reads it; a stale list line fails too. The README's
def _safe_http() helper (the shared opener in short) is part of the protection and is not listed.
"""
import functools
import os
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PLACES = ROOT / "shared-utils" / "safe_http_places.txt"
CALL = re.compile(r"\burlopen\s*\(|\bbuild_opener\s*\(")
SAFE_DEF = re.compile(r"^(\s*)def _safe_http\(\):")
SKIP_DIRS = {".git", "node_modules", "__pycache__"}
REASONS = ("NOT KEYED", "ALREADY SAFE", "NOT A CALL", "NOT A LIVE SENDER", "KEYED, LEFT", "KEYED, PATCH ONLY", "UNDETERMINED, LEFT")


def entries():
    out = []
    for n, raw in enumerate(PLACES.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        parts = raw.split("\t")
        if len(parts) != 3 or not all(p.strip() for p in parts):
            raise AssertionError(f"safe_http_places.txt line {n}: want path<TAB>code<TAB>why")
        out.append(tuple(p.strip() for p in parts))
    return out


@functools.lru_cache(maxsize=None)
def scan():
    """Every urlopen()/build_opener() outside tests, except shared-utils/safe_http.py and the
    def _safe_http() helper blocks (the README snippet itself)."""
    found = set()
    for root, dirs, files in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            full = os.path.join(root, fn)
            if not fn.endswith((".py", ".sh")) or os.path.islink(full):
                continue
            rel = os.path.relpath(full, ROOT)
            if "/tests/" in "/" + rel or "test_" in rel or rel == "shared-utils/safe_http.py":
                continue
            lines = pathlib.Path(full).read_text(encoding="utf-8", errors="replace").splitlines()
            in_safe = [False] * len(lines)
            i = 0
            while i < len(lines):
                m = SAFE_DEF.match(lines[i])
                if m:
                    indent, j = len(m.group(1)), i + 1
                    while j < len(lines):
                        line = lines[j]
                        if line.strip() and not line.startswith(" " * max(indent + 1, 1)):
                            break
                        in_safe[j] = True
                        j += 1
                    i = j
                    continue
                i += 1
            for n, line in enumerate(lines):
                if CALL.search(line) and not in_safe[n] and not line.lstrip().startswith("#"):
                    found.add((rel, line.strip()))
    return found


class SafeHttpPlaces(unittest.TestCase):
    def test_no_new_unlisted_call(self):
        listed = {(p, c) for p, c, _ in entries()}
        new = sorted(scan() - listed)
        self.assertEqual(new, [], "a urlopen()/build_opener() call is not in shared-utils/safe_http_places.txt; "
                                 "read it and use the shared opener or list it with why")

    def test_no_stale_entry(self):
        found = set(scan())
        stale = sorted({(p, c) for p, c, _ in entries()} - found)
        self.assertEqual(stale, [], "stale line in shared-utils/safe_http_places.txt: the call moved or now uses "
                                    "the shared opener; remove it")

    def test_every_entry_names_a_reason(self):
        for path, code, why in entries():
            self.assertTrue(why.startswith(REASONS), f"{path}: reason must start with one of {REASONS}: {why!r}")
            self.assertTrue((ROOT / path).is_file(), f"listed path does not exist: {path}")


if __name__ == "__main__":
    unittest.main()
