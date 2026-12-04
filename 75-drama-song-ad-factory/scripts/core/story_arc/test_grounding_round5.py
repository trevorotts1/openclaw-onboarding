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
"""Round 5 repair: an unmarked bible with two family-labelled characters is ambiguous
(bare or described roles), person words and names the round 4 grounding missed, rows read
under every key, and a not_in_story that is not a boolean fails closed."""
import json
import sys
import tempfile
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from story_arc import story_arc as SARC  # noqa: E402

LYRICS = {"lines": [{"line_id": "L1", "text": "I am awake"}]}
MAE_ADA = {"characters": [{"name": "Mae", "role": "mother with dementia"},
                          {"name": "Ada", "role": "a devoted daughter caring for her mother"}]}


def _run(tmp, story, bible=None):
    run = Path(tmp) / "run"
    for d in ("creative", "control", "character"):
        (run / d).mkdir(parents=True)
    (run / "character" / "bible.json").write_text(json.dumps(
        bible if bible is not None else {"characters": [{"name": "Ada", "role": "lead"}]}))
    (run / "creative" / "lyrics.json").write_text(json.dumps(LYRICS))
    (run / "creative" / "story.json").write_text(json.dumps(story))
    return run


def _g(story, bible=None):
    with tempfile.TemporaryDirectory() as tmp:
        return SARC.grounding_for_run(str(_run(tmp, story, bible)))


def _beat(text, bid="seeing_it_too", **kw):
    return {"story_beats": [dict({"story_beat_id": bid, "text": text, "source_ref": "L1"}, **kw)]}


def test_an_unmarked_bible_with_described_family_roles_refuses_her_daughter():
    for bible in (MAE_ADA, {"characters": list(reversed(MAE_ADA["characters"]))}):
        g = _g(_beat("Her daughter watches her from the doorway"), bible)
        assert g["reason_code"] == "UNCAST_PERSON", g
    assert set(SARC._bible_cast(MAE_ADA)) == {"Mae", "Ada"}      # names are still cast


def test_a_marked_lead_keeps_a_described_cast_working():
    bible = {"characters": [dict(MAE_ADA["characters"][1], lead=True), MAE_ADA["characters"][0]]}
    assert _g(_beat("Ada watches Mae from the doorway"), bible)["outcome"] == "ok"
    assert _g(_beat("Her mother watches from the doorway"), bible)["outcome"] == "ok"


def test_one_family_labelled_character_is_not_ambiguous():
    bible = {"characters": [{"name": "Ada", "role": "a daughter caring for her mother"}]}
    assert not SARC._family_labelled({"name": "Ada", "role": "nurse"})
    assert SARC._bible_cast(bible) == ["Ada"]


def test_the_lead_called_by_her_own_relationship_stays_refused():
    # documented: fails closed, writers use the lead's name; granting it reopens the invented daughter
    bible = {"characters": [{"name": "Ada", "role": "lead"}, {"name": "Mae", "role": "mother"}]}
    g = _g(_beat("The daughter holds her mother's hand"), bible)
    assert g["reason_code"] == "UNCAST_PERSON"


def test_more_person_words_and_names_are_seen():
    for text in ("Her eldest watches from the doorway", "Her firstborn stands in the hall",
                 "Her goddaughter waits", "Kendra, her oldest, watches from the doorway",
                 "KENDRA WATCHES", "Watching from the doorway: Kendra."):
        assert SARC._named_people(text), text
        assert _g(_beat(text, source_ref="L1"))["reason_code"] == "UNCAST_PERSON", text
    assert not SARC._named_people("Silence, then rain")
    assert not SARC._named_people("Slowly, the light fades")


def test_a_row_id_under_id_and_rows_under_scenes_are_checked():
    row = {"id": "doubt", "text": "She hesitates"}
    assert _g({"story_beats": [row]})["reason_code"] == "UNSOURCED_BEAT"
    assert _g({"scenes": [{"story_beat_id": "humiliation", "text": "Her mother waits"}]}
              )["reason_code"] == "UNSOURCED_BEAT"
    assert _g({"story_beats": [{"story_beat_id": "humiliation",
                                "detail": {"line": "Her mother waits"}}]}
              )["reason_code"] == "UNSOURCED_BEAT"


def test_not_in_story_must_be_a_boolean():
    for bad in ("true", "yes", 1):
        g = _g({"story_beats": [{"story_beat_id": "doubt", "not_in_story": bad}]})
        assert g["outcome"] == "rejected" and any(
            e["error"] == "NOT_IN_STORY_INVALID" for e in g["errors"]), (bad, g)
    assert _g({"story_beats": [{"story_beat_id": "doubt", "not_in_story": True}]})["outcome"] == "ok"
    story = {"story_beats": [{"story_beat_id": "doubt", "not_in_story": "true", "source_ref": "L1"}]}
    assert SARC.grounding(story, ["Ada"], None, LYRICS)["errors"][0]["error"] == "NOT_IN_STORY_INVALID"


def test_a_name_set_off_by_a_comma_is_seen():
    assert SARC._named_people("Kendra, in the doorway") == {"kendra"}
    assert not SARC._named_people("However, the pills run out")


def test_the_story_writer_command_refuses_a_non_boolean_not_in_story():
    story = {"story_beats": [{"story_beat_id": "doubt", "not_in_story": "true"}]}
    errs = SARC.unsourced_sensitive_beats(story)
    assert [e["error"] for e in errs] == ["NOT_IN_STORY_INVALID"]
