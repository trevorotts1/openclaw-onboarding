#!/usr/bin/env python3
"""DEC6 F8 (gate A2): the client is never asked which AI setup to use.

On a box with no saved model pair the card walk asks one fewer question, and
the AI setup appears on the recap as a default line that carries the pair the
registry recommends.

Run: python3 -m pytest -q test_dec6_F8_ai_setup_not_asked.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from choice_card.intake_card import intake_card as IC  # noqa: E402


def test_card_walk_never_asks_the_ai_setup_question():
    asks = [IC.conversation(IC.example_replies()[:i]).get("message", "")
            for i in range(len(IC.example_replies()) + 1)]
    assert not [m for m in asks if "Which AI setup should work on your video?" in m]
