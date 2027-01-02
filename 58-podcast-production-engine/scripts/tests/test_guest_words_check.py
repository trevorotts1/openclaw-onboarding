#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest_words_check rules tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline and text only: no database, no judge model, no
# network. Checks the conversation rules and answers-only evidence.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_words_check.py
# =============================================================================
"""Conversation rules and answers-only evidence for the guest words check."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_TARGET = _HERE.parent.parent / "guest_words_check.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("guest_words_check", str(_TARGET))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GWC = _load_module()


def _words(prefix, count):
    return " ".join([prefix] * count)


def _fair_roundtable():
    turns = []
    for guest_index, name in ((1, "Ann"), (2, "Ben")):
        for n in range(4):
            turns.append({"speaker": guest_index,
                          "text": "[steady] " + _words("answer", 30)})
        if guest_index == 1:
            for n in range(4):
                turns.append({"speaker": 0, "text": "[warm] " + _words("host", 20)})
    return {
        "cast": [
            {"index": 0, "name": "Host", "role": "host"},
            {"index": 1, "name": "Ann", "role": "guest"},
            {"index": 2, "name": "Ben", "role": "guest"},
        ],
        "turns": turns,
    }


class ConversationRulesTest(unittest.TestCase):
    def _violations(self, dialogue, product="roundtable"):
        guests, guest_turns, mapped, base = GWC._map_turns(dialogue)
        self.assertEqual(base, [])
        return GWC._conversation_violations(product, guests, guest_turns, mapped)

    def test_fair_roundtable_has_no_violations(self):
        self.assertEqual(self._violations(_fair_roundtable()), [])

    def test_roundtable_guest_needs_four_turns(self):
        dialogue = _fair_roundtable()
        # Ben keeps only one turn.
        ben_turns = [t for t in dialogue["turns"] if t["speaker"] == 2][:1]
        dialogue["turns"] = [t for t in dialogue["turns"]
                             if t["speaker"] != 2] + ben_turns
        rules = [v.get("rule") for v in self._violations(dialogue)]
        self.assertIn("roundtable_min_guest_turns", rules)

    def test_turn_over_about_45_seconds_is_a_violation(self):
        dialogue = _fair_roundtable()
        dialogue["turns"][0]["text"] = "[steady] " + _words("word", 121)
        rules = [v.get("rule") for v in self._violations(dialogue)]
        self.assertIn("turn_too_long", rules)

    def test_host_taking_too_much_time_is_a_violation(self):
        dialogue = _fair_roundtable()
        for turn in dialogue["turns"]:
            if turn["speaker"] == 0:
                turn["text"] = "[warm] " + _words("host", 90)
        rules = [v.get("rule") for v in self._violations(dialogue)]
        self.assertIn("host_share", rules)

    def test_duo_host_share_outside_card_target_is_a_violation(self):
        dialogue = {
            "cast": [{"index": 0, "name": "Host", "role": "host"},
                     {"index": 1, "name": "Guest", "role": "guest"}],
            "turns": [
                {"speaker": 0, "text": _words("host", 80)},
                {"speaker": 1, "text": _words("guest", 20)},
            ],
        }
        rules = [v.get("rule") for v in self._violations(dialogue, "duo")]
        self.assertIn("host_share", rules)


class AnswersOnlyTest(unittest.TestCase):
    def test_answers_file_keeps_only_answer_values_and_hint(self):
        data = {
            "invitation_id": "INV-123",
            "job_id": "JOB-9",
            "contact_id": "CONTACT-X",
            "question_set_version": 3,
            "pronunciation_hint": "Jane rhymes with rain",
            "answers": [{
                "question_id": "q1",
                "question": "What do you believe about this?",
                "answer": "I believe patience wins.",
                "saved_at": "2027-01-01T00:00:00Z",
            }],
            "updated_at": "2027-01-01T00:01:00Z",
        }
        text = "\n".join(GWC._answers_file_text(data))
        self.assertIn("I believe patience wins.", text)
        self.assertIn("Jane rhymes with rain", text)
        for metadata in ("INV-123", "JOB-9", "CONTACT-X",
                         "What do you believe about this?", "2027-01-01"):
            self.assertNotIn(metadata, text)

    def test_spoken_words_ignore_directions_and_word_tags(self):
        self.assertEqual(
            GWC._spoken_words("[warm and curious] Hello <soft>there</soft> friend"),
            3)


if __name__ == "__main__":
    unittest.main()
