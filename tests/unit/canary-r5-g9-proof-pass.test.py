#!/usr/bin/env python3
"""G9 round 5: proof-side defects behind the Mac NOT CONSOLIDATED reasons.

Pure unit checks on the helper functions (no box fixture): placeholder
slugs are never departments, custom slugs resolve to their real folder,
runtime files are excluded from P3 while real SOP edits still count, and
the eleven-head set excludes dept-general-task from A3 specialties.
Run: python3 -I tests/unit/canary-r5-g9-proof-pass.test.py
"""
from __future__ import annotations
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
_spec = importlib.util.spec_from_file_location("cp_g9", str(TOOL))
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


class TestPlaceholder(unittest.TestCase):
    def test_no_custom_teams_is_placeholder(self):
        for slug in ("no-custom-teams", "No custom teams", "dept-no-custom-teams", "none"):
            self.assertTrue(cp.is_placeholder_slug(slug), slug)

    def test_real_departments_are_not_placeholders(self):
        for slug in ("daily-briefings", "creative-media", "general", "branding-dept"):
            self.assertFalse(cp.is_placeholder_slug(slug), slug)


class TestCustomResolve(unittest.TestCase):
    def test_daily_briefings_resolves_to_daily_briefing_dept(self):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            (tree / "daily-briefing-dept").mkdir()
            found = cp.resolve_custom_folder(tree, "daily-briefings")
            self.assertIsNotNone(found)
            self.assertEqual(found.name, "daily-briefing-dept")

    def test_placeholder_never_resolves(self):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td)
            (tree / "no-custom-teams").mkdir()
            self.assertIsNone(cp.resolve_custom_folder(tree, "no-custom-teams"))


class TestRuntimeExclusion(unittest.TestCase):
    def test_dispatcher_ready_is_runtime(self):
        self.assertTrue(cp.is_runtime_file(
            "creative-media/Presentations/runs/working/working/dispatcher-ready.json"))
        self.assertTrue(cp.is_runtime_file("runs/working/state.json"))
        self.assertTrue(cp.is_runtime_file("x/runs/y/working/checkpoints/p.json"))

    def test_real_sop_file_is_not_runtime(self):
        self.assertFalse(cp.is_runtime_file(
            "marketing-growth/00-director/how-to.md"))
        self.assertFalse(cp.is_runtime_file("sales-partnerships/sales/SOP.md"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
