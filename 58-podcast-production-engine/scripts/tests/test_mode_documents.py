#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: mode documents agree with the cards
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: reads the skill documents and config/bands.json
# and checks they agree on Roundtable length, the host admission and when a
# finding may be called verified.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_mode_documents.py
# =============================================================================
"""Mode and sizing documents agree with the cards and config/bands.json."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

_SKILL = Path(__file__).resolve().parent.parent.parent


def _read(relative):
    return (_SKILL / relative).read_text(encoding="utf-8")


class ModeDocumentAgreementTest(unittest.TestCase):
    def test_sizing_document_names_the_product_length_bands(self):
        doc = _read("modules/blueprint-sizing.md")
        bands = json.loads((_SKILL / "config" / "bands.json").read_text(
            encoding="utf-8"))["length_bands_by_product"]
        self.assertEqual(bands["duo"], {"min_minutes": 10, "max_minutes": 15})
        self.assertIn("Duo: 10 to 15 minutes", doc)
        self.assertIn("Roundtable: 15 to 20 minutes with 2 to 4 guests", doc)
        self.assertIn("20 to 30 minutes with 5 to 8 guests", doc)
        roundtable = _read("modes/roundtable.md")
        self.assertIn("15 to 20 minutes", roundtable)
        self.assertIn("20 to 30 minutes", roundtable)

    def test_roundtable_admission_is_the_hosts_own(self):
        roundtable = _read("modes/roundtable.md")
        sizing = _read("modules/blueprint-sizing.md")
        self.assertIn("host's own", roundtable)
        self.assertIn("never a guest's", roundtable)
        self.assertIn("Podcast Roundtable: the admission is the host's own", sizing)

    def test_verified_finding_needs_a_research_tool(self):
        counter = " ".join(_read("style-engines/counter-intuitive.md").split())
        sizing = " ".join(_read("modules/blueprint-sizing.md").split())
        self.assertIn("may be called verified only when a web research tool produced it",
                      counter)
        self.assertIn("respondent-supplied finding", counter)
        self.assertIn("no-research-tool exception", sizing)


if __name__ == "__main__":
    unittest.main()
