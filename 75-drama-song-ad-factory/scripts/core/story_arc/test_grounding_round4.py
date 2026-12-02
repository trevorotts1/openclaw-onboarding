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
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from story_arc import story_arc as SARC  # noqa: E402

LYRICS = {"lines": [{"line_id": "L1", "text": "I am awake"}]}
DESC = "a devoted daughter caring for her mother"


def _run(tmp, rows, bible=None, constraints=False):
    run = Path(tmp) / "run"
    for d in ("creative", "control", "character"):
        (run / d).mkdir(parents=True)
    (run / "character" / "bible.json").write_text(json.dumps(
        bible if bible is not None else {"characters": [
            {"name": "Ada", "role": "lead"}, {"name": "her mother", "role": "mother"}]}))
    (run / "creative" / "lyrics.json").write_text(json.dumps(LYRICS))
    (run / "creative" / "story.json").write_text(json.dumps({"story_beats": rows}))
    if constraints:
        (run / "control" / "client-constraints.json").write_text("{}")
    return run


def _g(run):
    return SARC.grounding_for_run(str(run))


def test_a_person_beat_with_no_source_ref_is_refused_without_a_constraints_file():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp, [{"story_beat_id": "humiliation", "text": "Her mother waits"}])
        g = _g(run)
        assert g["reason_code"] == "UNSOURCED_BEAT" and g["errors"][0]["beat"] == "humiliation"


def test_doubt_seeing_it_too_and_failed_solutions_need_a_source_or_not_in_story():
    for bid in ("doubt", "seeing_it_too", "failed_solutions"):
        with tempfile.TemporaryDirectory() as tmp:
            run = _run(tmp, [{"story_beat_id": bid, "text": "She hesitates"}])
            assert _g(run)["reason_code"] == "UNSOURCED_BEAT", bid
        with tempfile.TemporaryDirectory() as tmp:
            run = _run(tmp, [{"story_beat_id": bid, "not_in_story": True}])
            assert _g(run)["outcome"] == "ok", bid


def test_a_plain_beat_with_no_source_ref_still_passes_on_an_older_story():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp, [{"story_beat_id": "ordinary_world", "text": "She counts the pills"}])
        assert _g(run)["outcome"] == "ok"


def test_the_story_writer_command_refuses_an_unsourced_person_beat():
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "story.json"
        base = SARC.load_fixture("valid.json")
        base["story_beats"] = [{"story_beat_id": "doubt", "text": "Her daughter watches"}]
        f.write_text(json.dumps(base))
        out = io.StringIO()
        with redirect_stdout(out):
            rc = SARC.main(["--story", str(f)])
        doc = json.loads(out.getvalue())
        assert rc != 0 and doc["outcome"] == "rejected"
        assert "UNSOURCED_BEAT" in {e["error"] for e in doc["errors"]}
        base["story_beats"] = [{"story_beat_id": "doubt", "not_in_story": True}]
        f.write_text(json.dumps(base))
        out = io.StringIO()
        with redirect_stdout(out):
            SARC.main(["--story", str(f)])
        assert "UNSOURCED_BEAT" not in {e["error"] for e in json.loads(out.getvalue())["errors"]}


def test_a_description_of_the_lead_does_not_license_a_separate_daughter():
    bible = {"characters": [{"name": "Ada", "role": DESC},
                            {"name": "her mother", "role": "mother"}]}
    row = {"story_beat_id": "seeing_it_too", "text": "Her daughter watches her from the doorway",
           "source_ref": "L1"}
    for constraints in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            run = _run(tmp, [row], bible=bible, constraints=constraints)
            g = _g(run)
            assert g["reason_code"] == "UNCAST_PERSON", constraints


def test_a_lead_whose_role_is_a_label_does_not_license_a_second_person_either():
    bible = {"characters": [{"name": "Ada", "role": "lead", "relationship": "daughter"},
                            {"name": "her mother", "role": "mother"}]}
    row = {"story_beat_id": "seeing_it_too", "text": "Her daughter watches", "source_ref": "L1"}
    with tempfile.TemporaryDirectory() as tmp:
        assert _g(_run(tmp, [row], bible=bible))["reason_code"] == "UNCAST_PERSON"


def test_people_the_bible_names_are_cast_by_their_identity_fields():
    bible = {"characters": [{"name": "Ada", "role": DESC, "lead": True},
                            {"name": "Mae", "role": "mother"},
                            {"name": "Jo", "relationship": "other caregiver"}]}
    assert set(SARC._bible_cast(bible)) == {"Ada", "Mae", "mother", "Jo", "other caregiver"}
    row = {"story_beat_id": "seeing_it_too", "text": "Her mother and the other caregiver watch",
           "source_ref": "L1"}
    with tempfile.TemporaryDirectory() as tmp:
        assert _g(_run(tmp, [row], bible=bible))["outcome"] == "ok"


def test_a_separate_daughter_in_the_bible_is_cast():
    bible = {"characters": [{"name": "Ada", "role": "lead"},
                            {"name": "Zoe", "role": "daughter"}]}
    row = {"story_beat_id": "seeing_it_too", "text": "Her daughter watches", "source_ref": "L1"}
    with tempfile.TemporaryDirectory() as tmp:
        assert _g(_run(tmp, [row], bible=bible))["outcome"] == "ok"


def test_an_identity_field_gives_its_leading_label_never_the_tail_of_a_description():
    assert SARC._label_phrase(DESC) == "devoted daughter"
    assert SARC._label_phrase("caring for her mother") == "caring"
    assert SARC._label_phrase("very devoted loving gentle daughter") is None
    for text, want in (("mother", "mother"), ("other caregiver", "other caregiver"),
                       ("Ada's mother", "Ada's mother"), ("Her mother", "mother"),
                       ("mother with dementia", "mother"),
                       ("Her mother, living with dementia", "mother")):
        assert SARC._label_phrase(text) == want, text
    bible = {"characters": [{"name": "Ada", "role": "caring for her mother"},
                            {"name": "Bo", "relationship": "very devoted loving gentle daughter"}]}
    assert SARC._bible_cast(bible) == ["Ada", "Bo"]


# --- repair round 1: the live story's rows are {"beat", "line"} ---
LIVE_ROWS = [
    {"beat": "humiliation", "line": "Her mother asks who she is"},
    {"beat": "mentor", "line": "Another caregiver tells her she is not alone"},
    {"beat": "doubt", "line": "She wonders if she can go on"},
]


def test_live_row_shape_line_key_is_read_without_a_constraints_file():
    with tempfile.TemporaryDirectory() as tmp:
        g = _g(_run(tmp, [dict(r) for r in LIVE_ROWS]))
        refused = {e["beat"] for e in g["errors"] if e["error"] == "UNSOURCED_BEAT"}
        assert refused == {"humiliation", "mentor", "doubt"}, g
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "story.json"
        base = SARC.load_fixture("valid.json")
        base["story_beats"] = [dict(r) for r in LIVE_ROWS]
        f.write_text(json.dumps(base))
        out = io.StringIO()
        with redirect_stdout(out):
            rc = SARC.main(["--story", str(f)])
        refused = {e.get("beat") for e in json.loads(out.getvalue())["errors"]
                   if e["error"] == "UNSOURCED_BEAT"}
        assert rc != 0 and {"humiliation", "mentor"} <= refused


def test_live_row_shape_line_key_is_checked_for_uncast_people_once_sourced():
    bible = {"characters": [{"name": "Ada", "role": "a daughter caring for her aging mother"},
                            {"name": "Mae", "role": "mother"}]}
    rows = [{"beat": "seeing_it_too", "line": "Her daughter watches her from the doorway",
             "source_ref": "L1"}]
    for constraints in (True, False):
        with tempfile.TemporaryDirectory() as tmp:
            g = _g(_run(tmp, [dict(r) for r in rows], bible=bible, constraints=constraints))
            assert g["reason_code"] == "UNCAST_PERSON", (constraints, g)


def test_an_unmarked_lead_labelled_daughter_does_not_license_a_second_daughter():
    row = {"story_beat_id": "seeing_it_too", "text": "Her daughter watches her from the doorway",
           "source_ref": "L1"}
    for bible in ({"characters": [{"name": "Example Lead", "role": "daughter"},
                                  {"name": "Mae", "role": "mother"}]},
                  {"characters": [{"name": "Daughter"}, {"name": "Mae", "role": "mother"}]}):
        with tempfile.TemporaryDirectory() as tmp:
            g = _g(_run(tmp, [dict(row)], bible=bible, constraints=True))
            assert g["reason_code"] == "UNCAST_PERSON", (bible, g)


# --- repair round 2: a person is seen by any noun or name, and the lead is found in every shape ---
def _ref(text, bid="seeing_it_too", **kw):
    return dict({"story_beat_id": bid, "text": text, "source_ref": "L1"}, **kw)


def test_any_person_noun_or_name_in_an_unsourced_beat_is_refused_without_constraints():
    for text in ("Her daughters watch from the doorway", "Kendra watches from the doorway",
                 "Her little girl watches from the doorway", "The neighbors whisper",
                 "She hugs Kendra", "Kendra's mother waits", "Then Kendra and Ada leave",
                 "Her two sons stand by the door", "The children laugh", "A woman nods"):
        with tempfile.TemporaryDirectory() as tmp:
            g = _g(_run(tmp, [{"story_beat_id": "humiliation", "text": text}]))
            assert g["reason_code"] == "UNSOURCED_BEAT", text


def test_a_sourced_beat_naming_a_person_the_cast_lacks_is_uncast():
    for text in ("Her daughters watch from the doorway", "Kendra watches from the doorway",
                 "Her little girl watches from the doorway", "She hugs Kendra"):
        for constraints in (True, False):
            with tempfile.TemporaryDirectory() as tmp:
                g = _g(_run(tmp, [_ref(text)], constraints=constraints))
                assert g["reason_code"] == "UNCAST_PERSON", (text, constraints, g)


def test_a_sourced_beat_with_the_cast_and_no_stranger_passes():
    for text in ("Her mother asks who she is", "Ada watches the light fade",
                 "Silence falls over the kitchen", "She opens the Example Brand app",
                 "Morning comes and Ada counts the pills", "Ada's hands shake"):
        with tempfile.TemporaryDirectory() as tmp:
            g = _g(_run(tmp, [_ref(text)], constraints=True))
            assert g["outcome"] == "ok", (text, g)


def test_a_mother_described_with_a_condition_is_still_the_cast_mother():
    for role in ("mother with dementia", "Her mother, living with dementia"):
        bible = {"characters": [{"name": "Ada", "role": "lead"}, {"name": "Mae", "role": role}]}
        with tempfile.TemporaryDirectory() as tmp:
            g = _g(_run(tmp, [_ref("Her mother asks who she is")], bible=bible, constraints=True))
            assert g["outcome"] == "ok", (role, g)
    bible = {"characters": [{"name": "Ada", "role": "lead"},
                            {"name": "Mae", "relationships": ["mother of Ada"]}]}
    with tempfile.TemporaryDirectory() as tmp:
        assert _g(_run(tmp, [_ref("Her mother waits")], bible=bible, constraints=True))["outcome"] == "ok"


def _uncast(bible, script=None):
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp, [_ref("Her daughter watches her from the doorway")], bible=bible,
                   constraints=True)
        if script is not None:
            (run / "creative" / "script.json").write_text(json.dumps(script))
        return _g(run)["reason_code"]


def test_the_lead_is_found_in_every_bible_shape_and_licenses_no_second_person():
    # a dict-keyed bible: the key 'lead' marks the lead, the mother listed first
    assert _uncast({"characters": {"mother": {"name": "Mae", "role": "mother"},
                                   "lead": {"name": "Ada", "role": "daughter"}}}) == "UNCAST_PERSON"
    # a list bible with no marker and the mother first: the lead is unknown, no role is granted
    assert _uncast({"characters": [{"name": "Mae", "role": "mother"},
                                   {"name": "Ada", "role": "daughter"}]}) == "UNCAST_PERSON"
    # a marked lead whose name field carries the relationship
    assert _uncast({"characters": [{"name": "Ada (the daughter)", "lead": True},
                                   {"name": "Mae", "role": "mother"}]}) == "UNCAST_PERSON"
    assert _uncast({"characters": [{"name": "Ada the daughter", "lead": True},
                                   {"name": "Mae", "role": "mother"}]}) == "UNCAST_PERSON"


def test_a_lead_with_a_multi_word_relationship_label_licenses_no_second_person():
    for rel in ("devoted daughter", "Mae's daughter", "loving only daughter"):
        bible = {"characters": [{"name": "Ada", "role": "lead", "relationship": rel},
                                {"name": "Mae", "role": "mother"}]}
        assert _uncast(bible) == "UNCAST_PERSON", rel


def test_a_script_cast_object_with_a_description_adds_only_its_name():
    bible = {"characters": [{"name": "Ada", "role": "lead"}, {"name": "Mae", "role": "mother"}]}
    script = {"cast": [{"name": "Ada", "description": "a devoted daughter caring for her mother"},
                       {"name": "Mae", "role": "a devoted daughter caring for her mother"}]}
    assert _uncast(bible, script) == "UNCAST_PERSON"
    assert SARC._script_cast(script) == ["Ada", "Mae"]


def test_plural_and_irregular_person_forms_are_seen():
    for text, want in (("Two babies cry", {"baby"}), ("The ladies wait", {"lady"}),
                       ("Her children laugh", {"child"}), ("Women and men wait", {"woman", "man"}),
                       ("Her wives watch", {"wife"}), ("The people stare", {"people"})):
        assert want <= SARC._named_people(text), text


def test_the_key_lead_marks_the_lead_when_the_mother_is_listed_first():
    bible = {"characters": {"mother": {"name": "Mae", "role": "mother"},
                            "lead": {"name": "Ada"}}}
    with tempfile.TemporaryDirectory() as tmp:
        g = _g(_run(tmp, [_ref("Her mother asks who she is")], bible=bible, constraints=True))
        assert g["outcome"] == "ok", g


def test_a_script_cast_lead_object_keeps_only_the_non_relationship_words_of_its_name():
    assert SARC._script_cast({"cast": [{"name": "Ada the daughter", "lead": True}]}) == ["Ada"]


def test_the_relationships_field_and_possessive_labels_are_cast_words():
    bible = {"characters": [{"name": "Ada", "role": "lead"},
                            {"name": "Mae", "relationships": ["mother of Ada"]}]}
    assert "mother" in SARC._bible_cast(bible)
    have = SARC._cast_words(["Ada's mother"], None)
    assert {"ada", "mother"} <= have


def test_an_identity_label_stops_at_a_bracket_comma_or_dash():
    assert SARC._label_phrase("Ada (the daughter)") == "Ada"
    assert SARC._label_phrase("Zoe - the neighbor") == "Zoe"
    assert SARC._label_phrase("Zoe, the neighbor") == "Zoe"
