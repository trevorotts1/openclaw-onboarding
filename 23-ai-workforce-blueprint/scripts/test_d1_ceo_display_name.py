#!/usr/bin/env python3
"""D1/D2: CEO department + head display is exactly "CEO / Master Orchestrator".

No "Head Of" prefix for the CEO (Trevor correction). No two roster agents
share a display name (D2 gate in core_roster.roster). Other departments
keep "Head Of <label>" (control).
"""
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core_roster  # noqa: E402

CEO_NAME = "CEO / Master Orchestrator"


class TestCeoDisplayNameD1(unittest.TestCase):
    def test_ceo_name_exact_no_head_of(self):
        self.assertEqual(core_roster.ceo_display_name(None), CEO_NAME)
        self.assertEqual(core_roster.ceo_display_name(""), CEO_NAME)
        self.assertNotIn("Head Of", core_roster.ceo_display_name(None))
        self.assertEqual(core_roster.ceo_display_name("Ava"),
                         CEO_NAME + " - Ava")

    def test_other_department_head_unchanged_control(self):
        self.assertEqual(core_roster.head_display_name("Marketing & Growth"),
                         "Head Of Marketing & Growth")
        self.assertEqual(core_roster.head_display_name("Leadership & Planning"),
                         "Head Of Leadership & Planning")

    def test_naming_map_ceo_department_exact(self):
        table = json.loads(
            (HERE.parent / "department-naming-map.json").read_text(encoding="utf-8"))
        entry = table["mandatory"]["master-orchestrator"]
        self.assertEqual(entry["display_name"], CEO_NAME)
        self.assertEqual(entry["director_title"], CEO_NAME)

    def test_roster_ceo_and_uniqueness(self):
        out = core_roster.roster(
            {"company": {}},
            config={"agents": {"list": [{"id": "main", "name": "Main"}]}},
            jobs=[])
        self.assertEqual(out["ceo"]["name"], CEO_NAME)
        names = [out["ceo"]["name"]] + [h["name"] for h in out["heads"]] \
            + [h["name"] for h in out["custom_heads"]]
        self.assertEqual(len(names), len({n.lower() for n in names}),
                         "duplicate roster display names: %r" % names)
        self.assertEqual(names.count(CEO_NAME), 1)

    def test_duplicate_display_name_raises_d2(self):
        # Client-set collision: two heads forced to one name must fail loud.
        cfg = {"agents": {"list": [
            {"id": "main"},
            {"id": "dept-leadership-planning", "name": "Shared Client Name"},
            {"id": "dept-marketing-growth", "name": "Shared Client Name"},
        ]}}
        with self.assertRaises(ValueError) as ctx:
            core_roster.roster({"company": {}}, config=cfg, jobs=[])
        self.assertIn("duplicate", str(ctx.exception).lower())

    def test_ceo_shipped_default_recognised_for_rerun(self):
        self.assertTrue(core_roster.is_shipped_default_name(CEO_NAME, "main"))
        self.assertTrue(core_roster.is_shipped_default_name(CEO_NAME + " - Ava", "main"))
        self.assertFalse(core_roster.is_shipped_default_name("Trevor's CEO", "main"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
