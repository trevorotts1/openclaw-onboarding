"""Round 4: grounding is not opt-in, and the cast is the people the bible names (not every
word of its text). No network, no key."""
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
"""Round 6 repair: family words outside the first list (mum, momma, step-, grand-, name and
description labels) still make an unmarked two-family bible ambiguous; more person words;
story_beats keyed by beat id are read."""
import json
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from story_arc import story_arc as SARC  # noqa: E402

LYRICS = {"lines": [{"line_id": "L1", "text": "I am awake"}]}


def _g(story, bible=None):
    with tempfile.TemporaryDirectory() as tmp:
        run = Path(tmp) / "run"
        for d in ("creative", "control", "character"):
            (run / d).mkdir(parents=True)
        (run / "character" / "bible.json").write_text(json.dumps(
            bible if bible is not None else {"characters": [{"name": "Ada", "role": "lead"}]}))
        (run / "creative" / "lyrics.json").write_text(json.dumps(LYRICS))
        (run / "creative" / "story.json").write_text(json.dumps(story))
        return SARC.grounding_for_run(str(run))


def _beat(text, bid="seeing_it_too", **kw):
    return {"story_beats": [dict({"story_beat_id": bid, "text": text, "source_ref": "L1"}, **kw)]}


def _pair(a, b, key="role"):
    return {"characters": [{"name": "Mae", key: a}, {"name": "Ada", key: b}]}


def test_family_words_outside_the_first_list_are_still_ambiguous():
    cases = [
        (("mum with dementia", "daughter caring for her mum"), "Her daughter watches her"),
        (("mum", "a devoted daughter caring for her mother"), "Her daughter watches her"),
        (("momma", "a devoted daughter caring for her mother"), "Her daughter watches her"),
        (("her ma", "a devoted daughter caring for her mother"), "Her daughter watches her"),
        (("mommy with dementia", "a devoted daughter caring for her mother"), "Her daughter watches her"),
        (("stepmother with dementia", "a devoted stepdaughter caring for her"),
         "Her stepdaughter watches her from the doorway"),
        (("mother with dementia", "a devoted stepdaughter"), "Her stepdaughter watches her"),
        (("grandmother with dementia", "a devoted grandchild"), "Her grandchild watches her"),
        (("greatgrandmother with dementia", "a devoted greatgranddaughter"),
         "Her daughter watches her"),
    ]
    for (a, b), text in cases:
        for bible in (_pair(a, b), _pair(b, a)):
            g = _g(_beat(text), bible)
            assert g["reason_code"] == "UNCAST_PERSON", (a, b, g)


def test_a_family_label_only_in_the_name_or_the_description_is_ambiguous():
    named = {"characters": [{"name": "Mama Mae"},
                            {"name": "Ada", "role": "a devoted daughter caring for her mother"}]}
    assert _g(_beat("Her daughter watches her"), named)["reason_code"] == "UNCAST_PERSON"
    described = {"characters": [{"name": "Mae", "description": "Mother with dementia"},
                                {"name": "Ada", "role": "a devoted daughter"}]}
    assert _g(_beat("Her daughter watches her"), described)["reason_code"] == "UNCAST_PERSON"
    grand = {"characters": [{"name": "Grandma Mae"},
                            {"name": "Ada", "role": "a devoted granddaughter"}]}
    assert _g(_beat("Her granddaughter watches her"), grand)["reason_code"] == "UNCAST_PERSON"


def test_a_marked_lead_still_works_with_the_new_words():
    bible = {"characters": [{"name": "Ada", "role": "lead", "lead": True},
                            {"name": "Mae", "role": "mum with dementia"}]}
    assert _g(_beat("Her mum watches from the doorway"), bible)["outcome"] == "ok"


def test_one_nonfamily_character_is_not_ambiguous():
    assert not SARC._family_labelled({"name": "Ada", "role": "nurse"})
    assert SARC._family_labelled({"name": "Ada", "role": "step-daughter"})


def test_more_person_words_need_a_source():
    for text in ("Her mum watches from the doorway", "Her mommy watches", "Daddy waits",
                 "Granny waits", "Nana waits", "The grandkids watch from the doorway",
                 "The little one watches"):
        g = _g({"story_beats": [{"story_beat_id": "humiliation", "text": text}]})
        assert g["reason_code"] == "UNSOURCED_BEAT", (text, g)


def test_story_beats_keyed_by_beat_id_are_read():
    g = _g({"story_beats": {"seeing_it_too": {"text": "Her daughter watches"}}})
    assert g["reason_code"] == "UNSOURCED_BEAT", g
    g = _g({"story_beats": {"humiliation": "Her mum watches from the doorway"}})
    assert g["reason_code"] == "UNSOURCED_BEAT", g
    ok = _g({"story_beats": {"doubt": {"not_in_story": True}}})
    assert ok["outcome"] == "ok", ok


def test_step_god_grand_great_prefixed_family_words_are_family():
    for w in ("greatgrandmother", "stepcousin", "godsister", "grandnephew"):
        assert SARC._family_labelled({"name": "Ada", "role": w}), w
    assert not SARC._family_labelled({"name": "Ada", "role": "greatest fan"})
