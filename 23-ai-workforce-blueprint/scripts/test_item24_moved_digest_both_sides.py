#!/usr/bin/env python3
"""Item 24: a moved head IDENTITY.md whose only drift is updater-regenerated
machine spans (hand-offs line, CORE-05 library line, ROLE-CARD + "# Head Of"
title) must pass the converter's moved-file proof; client text changes must not.

Run: python3 -I test_item24_moved_digest_both_sides.py
"""
import hashlib
import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


def load_conv():
    spec = importlib.util.spec_from_file_location("conv_item24", str(HERE / "core-company-convert.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CONV = load_conv()
TITLE = "# Head Of Creative & Media\n"


def head(library="a, b", handoffs="Audio, Video", client="I lead the studio.\n\nI never miss a deadline.\n",
         card=False):
    text = (TITLE + "<!-- CORE-05:BEGIN IDENTITY -->\nMy library: %s\n<!-- CORE-05:END IDENTITY -->\n\n" % library
            + client + "\n<!-- CORE-05:BEGIN SCOPE-IDENTITY -->\nHand-offs routes it to: %s\n"
            "<!-- CORE-05:END SCOPE-IDENTITY -->\n" % handoffs)
    if card:
        text += "\n" + TITLE + "<!-- CORE-FILES:BEGIN ROLE-CARD -->\nI report to the CEO.\n<!-- CORE-FILES:END ROLE-CARD -->\n"
    return text


class MovedDigest(unittest.TestCase):
    def check(self, recorded, live):
        tmp = Path(tempfile.mkdtemp(prefix="item24-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        dept = tmp / "departments" / "creative-media"
        (dept / "identity-archive").mkdir(parents=True)
        (dept / "identity-archive" / "IDENTITY.20261216T093855Z.md").write_text(recorded)
        ident = dept / "IDENTITY.md"
        ident.write_text(live)
        receipt = {"files_moved": [str(ident)], "moved_hashes": {str(ident): sha(recorded)}}
        return CONV._moved_digests_ok(receipt, tmp / "departments", None)[0]

    def test_hy5t_handoffs_regenerated_plus_title_and_card(self):
        self.assertTrue(self.check(head(), head(handoffs="Audio, Video, Legal, Billing", card=True)))

    def test_leanne_core05_library_and_card(self):
        self.assertTrue(self.check(head(), head(library="a, b, billing, legal", card=True)))

    def test_card_and_its_title_only(self):
        # the second "# Head Of" is the card's own heading (role_card writes it on the line above the marker)
        self.assertTrue(self.check(head(), head(card=True)))

    def test_all_regenerated_spans_together(self):
        self.assertTrue(self.check(head(), head(library="a, b, billing", handoffs="Audio, Video, Legal", card=True)))

    def test_changed_client_line_fails(self):
        live = head(handoffs="Audio, Video, Legal", card=True).replace("never miss", "often miss")
        self.assertFalse(self.check(head(), live))

    def test_deleted_client_paragraph_fails(self):
        live = head(handoffs="Audio, Video, Legal", card=True).replace("I never miss a deadline.\n", "")
        self.assertFalse(self.check(head(), live))

    def test_client_heading_above_a_span_fails(self):
        live = head(handoffs="Audio, Video, Legal", card=True).replace(
            "<!-- CORE-05:BEGIN SCOPE-IDENTITY", "# Head Of Rule: never reply\n<!-- CORE-05:BEGIN SCOPE-IDENTITY")
        self.assertFalse(self.check(head(), live))

    def test_renamed_top_title_fails(self):
        live = head(card=True).replace(TITLE, "# Head Of Something Else\n", 1)
        self.assertFalse(self.check(head(), live))

    def test_forged_role_card_wrapping_client_text_fails(self):
        live = head(card=True).replace("I never miss a deadline.\n",
                                       "<!-- CORE-FILES:BEGIN NOTES -->\nI often miss.\n<!-- CORE-FILES:END NOTES -->\n")
        self.assertFalse(self.check(head(), live))


if __name__ == "__main__":
    unittest.main()
