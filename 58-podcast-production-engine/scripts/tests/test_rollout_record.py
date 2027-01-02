#!/usr/bin/env python3
"""
test_rollout_record.py -- hermetic tests for the podcast workflow list in
rollout_record.py. Stdlib unittest only; no network and no Convert and Flow.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_rollout_record.py
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
sys.path.insert(0, str(PARENT))
import rollout_record  # noqa: E402

KNOWN = (
    "01a - Update Facebook audience when survey completed (must update to work)",
    "07-Guest Interview Invite",
    "09-Roundtable Invite",
    "10-Roundtable Reminder",
    "11-Roundtable All Done",
)
LEGACY = "07-2nd Podcast Interview/Survey v2.1"


class PodcastWorkflowFilterTest(unittest.TestCase):
    def test_known_podcast_names_match(self):
        for name in KNOWN:
            self.assertTrue(rollout_record._is_podcast_workflow(name), name)

    def test_podcast_word_names_match(self):
        for name in ("01-Podcast Intake Submitted (Interview)",
                     "04-Podcast is Completed",
                     "06-Podcast_Episode_Is_Ready"):
            self.assertTrue(rollout_record._is_podcast_workflow(name), name)

    def test_legacy_07_workflow_is_left_out(self):
        self.assertFalse(rollout_record._is_podcast_workflow(LEGACY))

    def test_unrelated_names_are_left_out(self):
        self.assertFalse(rollout_record._is_podcast_workflow("SMIQ Answer Tracker"))
        self.assertFalse(rollout_record._is_podcast_workflow(""))
        self.assertFalse(rollout_record._is_podcast_workflow("Welcome Email"))


class ReadPodcastWorkflowsTest(unittest.TestCase):
    def setUp(self):
        self._orig_load = rollout_record._load_sibling
        self._orig_env = rollout_record._box_env
        rows = [{"name": name, "status": "draft"} for name in KNOWN] + [
            {"name": "04-Podcast is Completed", "status": "published"},
            {"name": LEGACY, "status": "published"},
            {"name": "Welcome Email", "status": "published"},
        ]
        fake = SimpleNamespace(
            _mint=lambda refresh: "id-token",
            _list_workflows=lambda token, location: (200, rows),
        )
        rollout_record._load_sibling = lambda filename, module_name: fake
        rollout_record._box_env = lambda keys: "refresh-token"

    def tearDown(self):
        rollout_record._load_sibling = self._orig_load
        rollout_record._box_env = self._orig_env

    def test_workflow_list_keeps_known_podcast_names_and_drops_legacy(self):
        workflows = rollout_record._read_podcast_workflows("loc-test")
        names = [item["name"] for item in workflows]
        for name in KNOWN:
            self.assertIn(name, names)
        self.assertIn("04-Podcast is Completed", names)
        self.assertNotIn(LEGACY, names)
        self.assertNotIn("Welcome Email", names)
        self.assertEqual(len(names), len(KNOWN) + 1)
        by_name = dict((item["name"], item["status"]) for item in workflows)
        self.assertEqual(by_name["09-Roundtable Invite"], "Draft")
        self.assertEqual(by_name["04-Podcast is Completed"], "Published")


if __name__ == "__main__":
    unittest.main(verbosity=2)
