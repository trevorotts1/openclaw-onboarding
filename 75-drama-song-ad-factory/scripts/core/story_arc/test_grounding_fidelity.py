"""story_arc.grounding: a beat says only what the client's material says. No network, no key."""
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
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from story_arc import story_arc as SA  # noqa: E402

CAST = ["lead", "mother", "other caregiver"]
SCRIPT = [{"id": "S1", "text": "the lead sits with her mother"},
          {"id": "S2", "text": "another caregiver speaks"}]
LYRICS = {"lines": [{"line_id": "v1a", "text": "I lay her pills in a row"}]}
MESSAGES = [{"id": "M1", "text": "I am your daughter"}]


def _row(beat, text, ref="S1", **kw):
    return dict({"story_beat_id": beat, "text": text, "source_ref": ref}, **kw)


def _story(rows):
    return {"story_beats": rows}


def test_daughter_beat_refuses_uncast_person():
    s = _story([_row("seeing_it_too", "Her daughter watches her from the doorway")])
    r = SA.grounding(s, CAST, SCRIPT, LYRICS, MESSAGES)
    assert r["outcome"] == "rejected" and r["reason_code"] == "UNCAST_PERSON"


def test_client_saying_i_am_your_daughter_does_not_cast_a_daughter():
    s = _story([_row("seeing_it_too", "The daughter watches", ref="M1")])
    assert SA.grounding(s, CAST, SCRIPT, LYRICS, MESSAGES)["reason_code"] == "UNCAST_PERSON"


def test_message_that_introduces_a_person_casts_them():
    msgs = [{"id": "M9", "text": "add my daughter", "cast": ["daughter"]}]
    s = _story([_row("seeing_it_too", "Her daughter watches", ref="M9")])
    assert SA.grounding(s, CAST, SCRIPT, LYRICS, msgs)["outcome"] == "ok"


def test_doubt_beat_without_source_refuses_unsourced():
    s = _story([_row("doubt", "It won't work, she thinks", ref=None)])
    r = SA.grounding(s, CAST, SCRIPT, LYRICS)
    assert r["reason_code"] == "UNSOURCED_BEAT"
    s2 = _story([_row("doubt", "It won't work, she thinks", ref="NOPE")])
    assert SA.grounding(s2, CAST, SCRIPT, LYRICS)["reason_code"] == "UNSOURCED_BEAT"


def test_source_can_be_script_line_lyric_id_or_message():
    for ref in ("S2", "v1a", "M1"):
        s = _story([_row("mentor", "another caregiver speaks", ref=ref)])
        assert SA.grounding(s, CAST, SCRIPT, LYRICS, MESSAGES)["outcome"] == "ok"


def _twelve(skip=()):
    beats = [b for b in SA.BEATS if b not in skip]
    return {"story_id": "demo", "beats": beats, "product_reveal": 8,
            "story_beats": [_row(b, "the lead and her mother") for b in beats]
            + [{"story_beat_id": b, "not_in_story": True} for b in skip]}


def test_beat_marked_not_in_story_passes_and_product_beat_stays_late():
    s = _twelve(skip=("seeing_it_too", "doubt"))
    assert SA.grounding(s, CAST, SCRIPT, LYRICS)["outcome"] == "ok"
    r = SA.validate_story(s)
    assert r["outcome"] == "ok", r
    early = copy.deepcopy(s)
    early["product_reveal"] = 5
    assert SA.validate_story(early)["reason_code"] == "reveal-early"


def test_required_beat_cannot_be_skipped():
    s = _twelve()
    s["beats"].remove("mentor")
    s["story_beats"].append({"story_beat_id": "mentor", "not_in_story": True})
    assert SA.validate_story(s)["outcome"] == "rejected"
    g = SA.grounding(s, CAST, SCRIPT, LYRICS)
    assert g["reason_code"] == "NOT_IN_STORY_NOT_ALLOWED"


def test_unmarked_missing_optional_beat_still_refused():
    s = _twelve()
    s["beats"].remove("doubt")
    assert SA.validate_story(s)["outcome"] == "rejected"
