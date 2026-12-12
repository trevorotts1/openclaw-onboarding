#!/usr/bin/env python3
"""HOTFIX H11: shipped head IDENTITY files fit the 1,200 bootstrap limit.

The Mac stack was CORE-05 identity + core_files role card: marketing-growth
1232, operations-delivery 1306. Fix: core_agent_files._library_line caps the
inline names at LIBRARY_INLINE_LIMIT; overflow names stay whole in the head's
MEMORY.md index (same library() list). Every other head renders unchanged.

Prove line::

    python3 -I tests/unit/final-h11-head-trim.test.py
"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(SCRIPTS / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


files = _load("h11_core05", "core_agent_files.py")
core_files = _load("h11_core_files", "core_files.py")
TABLE = files.department_table()["departments"]


def stacked(dept, dept_dir=None):
    name = "Head Of " + dept["label"]
    card = core_files.role_card("head", dept, name)
    return core_files.put_section(
        files.render_identity(name, dept, dept_dir=dept_dir), card)


class TestHeadTrim(unittest.TestCase):
    def test_two_long_heads_fit_stacked(self):
        for dept_id, before in (("marketing-growth", 1232),
                                ("operations-delivery", 1306)):
            dept = TABLE[dept_id]
            text = stacked(dept)
            self.assertLessEqual(len(text), 1200, dept_id)
            self.assertLess(len(text), before, dept_id)

    def test_all_heads_fit_stacked(self):
        for dept in TABLE.values():
            self.assertLessEqual(len(stacked(dept)), 1200, dept["id"])

    def test_overflow_names_live_in_memory_index(self):
        for dept_id in ("marketing-growth", "operations-delivery"):
            dept = TABLE[dept_id]
            line = [ln for ln in files.render_identity(
                "Head Of " + dept["label"], dept).splitlines()
                if ln.startswith("My library:")][0]
            self.assertIn("more in MEMORY.md.", line)
            memory = files.render_memory_index(dept, REPO / "no-such-dept-dir")
            for name in files.library(dept):
                if name not in line:
                    self.assertIn("- %s/MEMORY.md" % name, memory)

    def test_short_heads_unchanged_shape(self):
        dept = TABLE["finance-legal"]
        line = [ln for ln in files.render_identity(
            "Head Of Finance & Legal", dept).splitlines()
            if ln.startswith("My library:")][0]
        self.assertNotIn("more in MEMORY.md", line)
        self.assertIn("billing-finance, legal, accounting.", line)


if __name__ == "__main__":
    unittest.main(verbosity=2)
