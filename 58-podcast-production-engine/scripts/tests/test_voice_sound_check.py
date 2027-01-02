#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: voice_sound_check spoken permission
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline and text only: no audio, ffmpeg, transcriber
# or network. Every part of the guest statement must be spoken, not a subset.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_voice_sound_check.py
# =============================================================================
"""The spoken permission check requires every part of the statement."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_TARGET = _HERE.parent.parent / "voice_sound_check.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("voice_sound_check", str(_TARGET))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


VSC = _load_module()

STATEMENT = ("I'm Jane. I'm 18 or older. I give Fixture Show permission to use "
             "my recording to generate my voice for up to seven episodes of "
             "this show.")


class SpokenPermissionTest(unittest.TestCase):
    def test_full_statement_passes(self):
        self.assertIsNone(VSC.text_problem(STATEMENT, "Jane", "Fixture Show"))

    def test_digit_form_of_seven_passes(self):
        text = STATEMENT.replace("seven", "7")
        self.assertIsNone(VSC.text_problem(text, "Jane", "Fixture Show"))

    def test_missing_generate_my_voice_fails(self):
        text = STATEMENT.replace("to generate my voice ", "")
        problem = VSC.text_problem(text, "Jane", "Fixture Show")
        self.assertIsNotNone(problem)
        self.assertIn("generate my voice", problem[0])

    def test_missing_seven_episode_scope_fails(self):
        text = STATEMENT.replace("for up to seven episodes of this show",
                                 "for this show")
        problem = VSC.text_problem(text, "Jane", "Fixture Show")
        self.assertIsNotNone(problem)
        self.assertIn("up to seven episodes", problem[0])

    def test_missing_use_my_recording_fails(self):
        text = STATEMENT.replace("to use my recording to generate my voice",
                                 "to generate my voice")
        problem = VSC.text_problem(text, "Jane", "Fixture Show")
        self.assertIsNotNone(problem)
        self.assertIn("use my recording", problem[0])

    def test_missing_of_this_show_fails(self):
        text = STATEMENT.replace(" of this show", "")
        problem = VSC.text_problem(text, "Jane", "Fixture Show")
        self.assertIsNotNone(problem)
        self.assertIn("of this show", problem[0])

    def test_partial_permission_without_scope_fails(self):
        text = "I'm Jane. I'm 18 or older. I give Fixture Show permission."
        self.assertIsNotNone(VSC.text_problem(text, "Jane", "Fixture Show"))


if __name__ == "__main__":
    unittest.main()
