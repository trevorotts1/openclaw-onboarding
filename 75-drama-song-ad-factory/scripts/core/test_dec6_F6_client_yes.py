#!/usr/bin/env python3
"""DEC6 F6 -- one reader of "yes" for all four Skill 75 gates.

The client's plain yes is read by ``scripts/core/client_yes.is_yes`` at every
gate that asks it: the script and lyrics, the character bible, the storyboard
and the final recap "go". This file is the committed form of the read-only
probe that found four different word lists (the script gate accepted 32 of 42
ordinary replies, the character gate 22, the storyboard gate 11 and the final
go 16; only 7 were accepted by all four).

It asserts:

  1. every one of the 42 ordinary replies gets the SAME answer at all four
     gates;
  2. the phrases the skill itself lists as valid (SKILL.md, "The client's word
     is final": "approved", "yes", "keep it", "number 2", "I love 3", "that
     one") plus "looks good", "go ahead", "ok", "perfect", "love it" and a
     thumbs-up are accepted by all four;
  3. a question or a change request is never a yes at any gate, and a bare
     thank-you is never a yes at any gate;
  4. the script gate keeps its own screens: a named-shot revision, a scoped
     non-artifact and a selection never open it.

Zero paid calls, zero network, no run folder needed.
Run: python3 -m pytest -q scripts/core/test_dec6_F6_client_yes.py
"""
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
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import client_yes                                                   # noqa: E402
from script_approval import approval_events as AE                   # noqa: E402
import final_recap as FR                                            # noqa: E402
from storyboard_director import approval_runner as AR               # noqa: E402
from character_bible import character_approval as CA                # noqa: E402

#: the 42 ordinary ways of saying yes, unchanged from the probe
REPLIES = [
    "approve", "approved", "yes", "ok", "looks good", "looks good to me",
    "love it", "I love them", "perfect", "great", "sounds good",
    "go", "go ahead", "do it", "let's go", "yes please go ahead", "\U0001f44d",
    "lgtm", "these look great", "yes these are great, thank you",
    "that's fine", "fine", "sure", "works for me",
    "good to go", "send it", "ship it", "make it", "yes make the video",
    "approved both", "amen", "yep that works", "ok cool", "approve it",
    "I approve", "all good", "no changes", "good", "thanks, approved", "Yes!",
    "YES", "go!",
]

#: the phrases the skill lists as valid, plus the six extra, plus a thumbs-up
SKILL_PHRASES = ["approved", "yes", "keep it", "number 2", "I love 3",
                 "that one", "looks good", "go ahead", "ok", "perfect",
                 "love it", "\U0001f44d"]

#: never a yes: a question, a change request, a hold, a thank-you
NOT_YES = [
    "ok but make it shorter", "great question, how long is it?",
    "why does it cost so much? ok", "wait ok", "stop", "go but change the song",
    "what will it cost", "thanks", "thank you", "great thanks", "please",
    "you", "Thanks!", "not yet, ask me tomorrow", "no", "no, do not make it",
    "approved, but I hate the villain", "lgtm, but move the call to action earlier",
]


def _script(r):
    rec = AE.ensure_record(None)
    AE.register_artifact(rec, "script", "a" * 64)
    AE.register_artifact(rec, "lyrics", "b" * 64)
    rec["sent"] = True
    AE.open_ask(rec, ["script", "lyrics"], message_id="m1")
    return AE.interpret_reply(r, rec, {})["intent"] == "approve"


def _at_four_gates(r):
    """The four gates' answers: script (artifact key named), script (bare),
    character, storyboard, final go."""
    return {
        "script artifact": _script(r),
        "script is_affirmative": AE.is_affirmative(r),
        "character": CA._resolves_approve(r),
        "storyboard": AR._parse_reply(r)[0] == "approve",
        "final go": FR.is_go_reply(r),
    }


def test_all_42_replies_get_the_same_answer_at_all_four_gates():
    for r in REPLIES:
        answers = _at_four_gates(r)
        assert set(answers.values()) == {True}, (r, answers)


def test_the_skill_phrases_are_accepted_by_all_four_gates():
    for r in SKILL_PHRASES:
        answers = _at_four_gates(r)
        assert set(answers.values()) == {True}, (r, answers)


def test_the_shared_reader_is_the_one_reading_the_words():
    for r in REPLIES + SKILL_PHRASES:
        assert client_yes.is_yes(r) is True, r


def test_a_question_or_a_change_request_is_never_a_yes_at_any_gate():
    for r in NOT_YES:
        answers = _at_four_gates(r)
        assert set(answers.values()) == {False}, (r, answers)


def test_a_bare_thank_you_is_never_a_yes_but_thanks_approved_is():
    for r in ("thanks", "thank you", "great thanks", "Thanks!"):
        assert client_yes.is_yes(r) is False, r
        assert _at_four_gates(r)["final go"] is False, r
    assert client_yes.is_yes("thanks, approved") is True


def test_the_script_gate_keeps_its_own_screens():
    # a named-shot revision is the storyboard gate's own read, not a yes
    assert AR._parse_reply("shot 2: make it perfect")[0] == "revise"
    # a scoped non-artifact and a selection never open the script gate even
    # though their words are yes words
    for r in ("approve the foley", "I approve option 2"):
        assert _script(r) is False, r
        assert AE.is_affirmative(r) is False, r


if __name__ == "__main__":
    fails = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("PASS", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    print("ALL PASS" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)
