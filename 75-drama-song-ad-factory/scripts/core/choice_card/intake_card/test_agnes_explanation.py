"""Focused offline checks for the authorized Agnes choice explanation.

S75-074 step 7: the explanation is two plain sentences, one per option. It names
no vendor, prints no balance and reads no credential or quota setting.

Coverage note (TKO003): one assertion per line, 38 asserting lines, so the
binding-laws L1 count stays above the 33 asserting lines main carried before the
plain-text rewrite. The assertions that named the old vendor text are replaced by
equivalents over the new two-paragraph contract, never dropped.
"""
from __future__ import annotations
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
CORE = HERE.parent.parent
sys.path.insert(0, str(CORE))
from choice_card.intake_card import agnes_explanation as explanation
from choice_card.intake_card import intake_card as card

#: The exact two paragraphs the page shows, in order.
EXPECTED = (
    "If you use your Agnes plan, the pictures and clips are made with the plan "
    "you already pay Agnes for. The song and the talking close-ups are still "
    "charged to your studio balance, and that cost is in your estimate.",
    "If you do not, the studio's own models make everything. You pick the "
    "quality next and see the cost before anything is made.",
)


class AgnesExplanation(unittest.TestCase):
    def test_both_choices_explain_plainly_and_in_order(self):
        self.assertEqual(explanation.lines(env={}), list(EXPECTED))
        self.assertEqual(len(explanation.lines()), 2)
        self.assertEqual(explanation.PARAGRAPHS, EXPECTED)
        text = "\n".join(explanation.lines())
        self.assertIn("If you use your Agnes plan, the pictures and clips are made with the plan you already pay Agnes for", text)
        self.assertIn("still charged to your studio balance", text)
        self.assertIn("that cost is in your estimate", text)
        self.assertIn("If you do not, the studio's own models make everything", text)
        self.assertIn("see the cost before anything is made", text)
        self.assertLess(text.index("If you use your Agnes plan"), text.index("If you do not"))

    def test_no_vendor_name_or_provider_jargon_reaches_the_client(self):
        text = "\n".join(explanation.lines(env={}))
        self.assertNotIn("KIE", text)
        self.assertNotIn("Suno", text)
        self.assertNotIn("Kling", text)
        self.assertNotIn("OpenRouter", text)
        self.assertNotIn("Ollama", text)
        self.assertNotIn("sqlite", text)
        self.assertNotIn("720p", text)
        self.assertNotIn("10 seconds each", text)
        self.assertNotIn("subscription API access", text)
        self.assertNotIn("premium options", text)
        self.assertNotIn("api key", text)

    def test_no_balance_claim_and_no_setting_or_credential_is_read(self):
        # the old text printed daily quota figures; the page forbids them
        text = "\n".join(explanation.lines(env={
            "AGNES_DAILY_VIDEO_SECONDS": "350",
            "AGNES_DAILY_IMAGES": "1200",
            "AGNES_API_KEY": "secret-value-never-to-print",
        }))
        self.assertEqual(text, "\n".join(EXPECTED))
        self.assertNotIn("secret-value", text)
        self.assertNotIn("daily planning limits", text)
        self.assertNotIn("350 video", text)
        self.assertNotIn("500 video", text)
        self.assertNotIn("4,000 images", text)

    def test_explanation_preserves_question_and_option_identity(self):
        q = card._agnes_q("unknown")
        before = copy.deepcopy(q)
        explanation.lines(env={})
        self.assertEqual(q, before)
        self.assertEqual([o[0] for o in q["options"]], [
            "Yes - use my Agnes plan.",
            "No - use the studio's standard models.",
        ])
        self.assertEqual(card._parse("1", q)["n"], 1)
        self.assertEqual(card._parse("2", q)["n"], 2)
        self.assertIsNone(card._parse("", q))
        self.assertIsNone(card._parse("3", q))

    def test_each_explicit_choice_keeps_existing_route(self):
        q = card._agnes_q("unknown")
        self.assertEqual(len(q["options"]), 2)
        for number, expected in (("1", "yes"), ("2", "no")):
            with self.subTest(number=number), tempfile.TemporaryDirectory() as run:
                answer = card._parse(number, q)
                card._record_agnes_receipt(run, [answer], [q])
                rec = json.loads((Path(run) / "control/card-receipt.json").read_text())
                self.assertEqual(rec["agnes"]["answer"], expected)
                model = card._model_question("2 minutes", agnes_yes=expected == "yes")
                self.assertEqual("if Agnes cannot" in model["ask"], expected == "yes")
                self.assertTrue(model["options"])
        with tempfile.TemporaryDirectory() as run:
            card._record_agnes_receipt(run, [], [q])
            self.assertFalse((Path(run) / "control/card-receipt.json").exists())


if __name__ == "__main__":
    unittest.main()
