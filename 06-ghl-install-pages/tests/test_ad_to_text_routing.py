"""Skill 6 must not treat ordinary ad copy as a request for Skill 87."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import funnel_engine_selector as selector
import funnel_matcher as matcher


class AdToTextRouting(unittest.TestCase):
    def test_ad_text_is_not_a_messaging_funnel(self):
        catalog = matcher.Catalog.load(str(ROOT / "funnel-templates"))
        for prompt, eligible in (
            ("Build an Ad to Text funnel", True),
            ("I want an ad that opens a text message", True),
            ("Build a Facebook ad with text on the image", False),
            ("Write ad text for my Facebook campaign", False),
            ("Do not build an Ad to Text funnel", False),
            ("Use Ultimate Funnel AI instead of an Ad to Text funnel", False),
            ("Create a landing page, not a Text Me Now page", False),
            ("Build an Ad to Text funnel and a sales page", False),
            ("Start Skill 870", False),
            ("Write copy that says build an Ad to Text funnel", False),
            ("Build a Black Friday funnel", False),
        ):
            with self.subTest(prompt=prompt):
                route = selector.select_engine(prompt)
                report = matcher.match_funnel(prompt, catalog)
                self.assertEqual(route["engine_id"] == "ad-to-text-system", eligible)
                self.assertEqual(report["matched_template_key"] == "lead/ad-to-text", eligible)
