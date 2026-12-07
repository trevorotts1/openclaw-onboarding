#!/usr/bin/env python3
"""DEC6 F8 (gate A2): the client is never asked which AI setup to use.

On a box with no saved model pair the card walk asks one fewer question, the
registry's recommended pair applies silently, and the recap shows the line.

Run: python3 -m pytest -q test_dec6_F8_ai_setup_not_asked.py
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
import contextlib
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from choice_card.intake_card import intake_card as IC  # noqa: E402
from choice_card.intake_card import ai_models as AM    # noqa: E402

ASK = "Which AI setup should work on your video?"

#: One reply per ASKED screen of the purpose-flow card, in ask order. The OFFER
#: reply carries the web address, so the address screen is never asked -- the
#: same shape a real client reply has (S75-006 step 2).
REPLIES = ["1", "My course, https://example.com/course", "Women 35-55",
           "Tasha, a 40-year-old braider, in a denim apron",
           "1", "recommended", "1", "1", "1", "$25"]


def _empty_box():
    """A client folder with no saved AI setup: a fresh fixture box."""
    return os.path.join(tempfile.mkdtemp(prefix="dec6-f8-"), "client")


def _walk(client_dir):
    """Every message the client sees while walking the purpose-flow card.

    The purpose-flow card is the one a NEW run is asked with; it is shaped
    from the answers so far, which is why each turn re-shapes the list."""
    replies = REPLIES
    return [IC.conversation(replies[:i], purpose_flow=True,
                            client_dir=client_dir)["message"]
            for i in range(len(replies) + 1)]


def test_no_saved_pair_never_asks_the_ai_setup_question():
    box = _empty_box()
    assert IC._ai_setup_remembered(box) is None, "fixture box must have no saved pair"
    assert AM.remembered_setup(box) is None
    asked = [m for m in _walk(box) if ASK in m]
    assert asked == [], asked


def test_one_fewer_question_than_the_same_walk_with_the_screen_restored():
    """The count proof: the AI setup screen is off the ask list, and only it."""
    box = _empty_box()
    with_screen = IC._shaped(IC.QUESTIONS, [], box)
    restored = [dict(q, defaulted=False) if q["id"] == "models" else q
                for q in with_screen]
    assert len(IC.askable(restored)) == len(IC.askable(with_screen)) + 1


def test_the_recap_carries_the_line_with_the_registry_pair():
    box = _empty_box()
    recap = IC.conversation(REPLIES, purpose_flow=True,
                            client_dir=box)["message"]
    assert "AI setup: " in recap, recap
    rec = AM.recommended()
    assert ("AI setup: %s builds, %s checks" %
            (IC._plain_label(rec["build"]), IC._plain_label(rec["check"]))) in recap, recap


def test_the_silent_default_records_the_pair_the_run_will_bind():
    """Nothing for the client to answer: the default IS a real, checked pair."""
    box = _empty_box()
    st = IC.conversation(REPLIES, purpose_flow=True, client_dir=box)
    qs = IC._shaped(IC.QUESTIONS, st["answers"], box)
    rec_qs, rec_ans = IC._record_lists(st["answers"], qs, box, {})
    row = dict(zip((q["id"] for q in rec_qs), rec_ans))["models"]
    assert row.get("value") == AM.recommended(), row
    assert AM.check_result(row["value"]["build"], row["value"]["check"])["ok"]


def test_a_saved_pair_still_wins_and_is_still_never_asked():
    box = _empty_box()
    os.makedirs(box, exist_ok=True)
    saved = AM.recommended()
    AM.remember_setup(box, saved)
    assert IC._ai_setup_remembered(box) == saved
    assert [m for m in _walk(box) if ASK in m] == []
    recap = IC.conversation(REPLIES, purpose_flow=True,
                            client_dir=box)["message"]
    assert "AI setup: " in recap, recap


def test_the_frozen_legacy_card_keeps_every_screen_it_was_asked_with():
    """A resumed run is replayed as it was; F8 never migrates it."""
    assert "models" in [q["id"] for q in IC.LEGACY_QUESTIONS]
    assert not any(q["id"] == "models" and q.get("defaulted")
                   for q in IC.LEGACY_QUESTIONS)
