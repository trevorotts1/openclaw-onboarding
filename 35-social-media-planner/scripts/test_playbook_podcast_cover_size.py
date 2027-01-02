#!/usr/bin/env python3
"""Offline check that the playbook podcast cover advice meets the publisher minimum.

Run:
    python3 test_playbook_podcast_cover_size.py
    pytest test_playbook_podcast_cover_size.py
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLAYBOOK = HERE.parent / "references" / "playbook.md"
PUBLISH_SH = HERE.parent.parent / "58-podcast-production-engine" / "scripts" / "podbean_publish.sh"
WORKFLOW = HERE.parent.parent / "58-podcast-production-engine" / "config" / "n8n" / "podbean-publish.workflow.json"


class PodcastCoverSizeTest(unittest.TestCase):
    def setUp(self):
        self.text = PLAYBOOK.read_text(encoding="utf-8")

    def test_publisher_minimum_is_1500(self):
        probe = PUBLISH_SH.read_text(encoding="utf-8")
        match = re.search(r"PODCAST_MEDIA_MIN_SIDE:-(\d+)", probe)
        self.assertIsNotNone(match)
        self.assertGreaterEqual(int(match.group(1)), 1500)
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("const MIN_IMAGE_SIDE = 1500;", workflow)

    def test_playbook_advice_uses_1500_not_1400(self):
        self.assertNotIn("1400", self.text)
        self.assertIn("deliver it as a 1500 x 1500 JPEG", self.text)
        self.assertIn("1500x1500 minimum", self.text)
        self.assertIn("-resize 1500x1500", self.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
