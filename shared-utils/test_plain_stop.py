#!/usr/bin/env python3
"""PLAIN_STOP_MESSAGE_V1 tests: the format, the checker, the Skill 57 table and _emit.

Fails on origin/main (no plain_stop module, no client-message table, _emit prints the
raw failure sentence). Passes after E9.

  HOME=$(mktemp -d) python3 -I -m unittest shared-utils/test_plain_stop.py
"""
import contextlib
import importlib.util
import io
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import plain_stop  # noqa: E402

TABLE = ROOT / "57-social-media-in-a-box" / "references" / "client-messages.md"


def _gate():
    path = ROOT / "57-social-media-in-a-box" / "scripts" / "preflight_gate.py"
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("preflight_gate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestChecker(unittest.TestCase):
    def test_good_message_passes(self):
        text = plain_stop.format_stop("Your picture credit is low.",
                                      "Pictures need credit.", "Reply Add credit for a link.")
        self.assertEqual(plain_stop.check(text), [])

    def test_long_sentence_fails(self):
        text = plain_stop.format_stop("This one sentence is far too long for a client to read "
                                      "out loud in one go here and now.", "It matters.",
                                      "Reply Go.")
        self.assertTrue(any("words" in p for p in plain_stop.check(text)))

    def test_grade_fails(self):
        text = plain_stop.format_stop("The configuration implementation demonstrated "
                                      "unanticipated complications.", "It matters.",
                                      "Reply Go.")
        self.assertTrue(any("grade" in p for p in plain_stop.check(text)))

    def test_code_path_web_command_fail(self):
        for bad in ("AF-SM-PREFLIGHT-CREDITS stopped it.", "See tools/x.py for it.",
                    "Open https://example.com now.", "Just run python3 go.py now."):
            text = plain_stop.format_stop(bad, "It matters.", "Reply Go.")
            self.assertTrue(plain_stop.check(text), bad)

    def test_banned_words_fail(self):
        for word in plain_stop.BANNED_WORDS:
            text = plain_stop.format_stop("The %s stopped it." % word, "It matters.",
                                          "Reply Go.")
            self.assertTrue(plain_stop.check(text), word)

    def test_must_end_with_a_doable(self):
        self.assertTrue(plain_stop.check("Here is what happened: It broke.\n"
                                         "Why it matters: It does."))
        nothing = plain_stop.format_stop("It broke.", "It does.", nothing_needed=True)
        self.assertTrue(nothing.endswith(plain_stop.NOTHING))
        self.assertEqual(plain_stop.check(nothing), [])


class TestClientTable(unittest.TestCase):
    def setUp(self):
        self.table = plain_stop.load_table(str(TABLE))

    def test_every_row_passes_the_checker(self):
        self.assertTrue(self.table)
        for code, row in self.table.items():
            message = plain_stop.message_for(code, self.table)
            self.assertEqual(plain_stop.check(message), [], code)

    def test_codes_a_client_can_act_on_have_a_reply(self):
        for code in ("AF-SM-PREFLIGHT-CREDITS", "AF-SM-PREFLIGHT-BALANCE",
                     "AF-SM-PREFLIGHT-TOKEN", "AF-SM-CRED-CONFLICT",
                     "AF-SM-PREFLIGHT-CONFIG", "AF-SM-DISCOVERY-DRIFT",
                     "AF-SM-PUBLISH-RESULT"):
            message = plain_stop.message_for(code, self.table)
            self.assertIn(plain_stop.BEST, message, code)

    def test_agent_fixes_it_rows_ask_nothing(self):
        for code in ("AF-SM-CAPTION-BAND", "AF-SM-CONTRACT-SCHEMA", "AF-SM-DOUBLE-POST"):
            self.assertEqual(self.table[code]["class"], "agent")
            message = plain_stop.message_for(code, self.table)
            self.assertTrue(message.endswith(plain_stop.NOTHING), code)

    def test_unknown_code_falls_back_to_family_row(self):
        message = plain_stop.message_for("AF-SM-NEVER-SEEN", self.table)
        self.assertTrue(message.endswith(plain_stop.NOTHING))
        self.assertEqual(plain_stop.check(message), [])


class TestEmit(unittest.TestCase):
    def test_readiness_failure_prints_four_part_text_not_raw_sentence(self):
        gate = _gate()
        raw = "Kie.ai credits 10 below the required balance 260 (planned asset estimate x 1.3)"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            gate._emit("cfg.json", [(gate.AF_CREDITS, raw)], False)
        out = buf.getvalue()
        self.assertIn("Here is what happened:", out)
        self.assertIn("Why it matters:", out)
        self.assertIn(plain_stop.BEST, out)
        # The raw sentence survives only on the agent's own line, never as client text.
        self.assertEqual(out.count(raw), 1)
        client_part = out.split("agent:", 1)[1].split("\n", 1)[1]
        self.assertNotIn(raw, client_part)

    def test_json_mode_is_unchanged(self):
        gate = _gate()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            gate._emit("cfg.json", [(gate.AF_CREDITS, "raw detail")], True)
        self.assertIn('"code": "AF-SM-PREFLIGHT-CREDITS"', buf.getvalue())


if __name__ == "__main__":
    unittest.main()
