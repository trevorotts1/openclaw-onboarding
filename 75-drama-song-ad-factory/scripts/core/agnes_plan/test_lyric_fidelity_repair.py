"""Repair of the lyric-fidelity path (S75 2026-12-02): the shot seeds the shot stage
writes, the still plan, the writers' parts and gate 0 all follow the APPROVED lyrics,
and every check reads what is on disk. No network, no key, no spend."""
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
import json
import sys
import tempfile
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from agnes_dispatch import agnes_dispatch as AD  # noqa: E402
from agnes_plan import agnes_plan as AP  # noqa: E402
from client_constraints import client_constraints as CC  # noqa: E402
from intake_preflight import factory as F  # noqa: E402
from keyframes import still_writer as SW  # noqa: E402
from keyframes import test_still_writer as T  # noqa: E402
from lyric_map import lyric_map as LM  # noqa: E402
from method_plan import method_plan as MP  # noqa: E402
from script_approval import stage as SA  # noqa: E402
from story_arc import story_arc as SARC  # noqa: E402
from storyboard_director import approval_package as AK  # noqa: E402

LYRICS = {"lines": [{"line_id": "L1", "text": "I am awake"},
                    {"line_id": "L2", "text": "She counts the pills"}]}
MEASURED = [{"word": w, "startS": a, "endS": a + 0.4} for w, a in
            [("I", 1.0), ("am", 1.4), ("awake", 1.8),
             ("She", 12.0), ("counts", 12.4), ("the", 12.8), ("pills", 13.2)]]
DRAFT_CUE = "5:40 in the morning and she is already behind"


def _run(tmp, measured=True, lyrics=LYRICS):
    run = T.make_run(tmp)
    (run / "creative" / "lyrics.json").write_text(json.dumps(lyrics))
    take = run / "music" / "takes" / "modern-lift" / "take-01"
    take.mkdir(parents=True)
    (take / "aligned-words.json").write_text("[]")
    if measured:
        (take / "measured-words.json").write_text(json.dumps(MEASURED))
    return run


def _seeds(run):
    return json.loads((run / "storyboard" / "shot-seeds.json").read_text())


def _with_map(tmp):
    run = _run(tmp)
    assert LM.main(["build", "--run-dir", str(run)]) == 0
    assert F._seeds_into_storyboard(str(run), {})["available"] is True
    return run


def _parts_and_check(run):
    SW.write(run, 20, T.fake_call(), "still-writer-1")
    SW.check(run, T.fake_check(), "still-check-1", 20)


# --- the shot stage (the live path) ------------------------------------------

def test_factory_seeds_come_from_the_lyric_map_not_the_draft_cues():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp)
        assert LM.main(["build", "--run-dir", str(run)]) == 0
        doc = json.loads((run / "creative" / "lyric-map.json").read_text())
        assert doc["method"] == "measured_transcription"
        assert doc["timing_source"].endswith("measured-words.json")
        out = F._seeds_into_storyboard(str(run), {})
        assert out["available"] and out["lyric_source"] == "lyric_map"
        seeds = _seeds(run)["seeds"]
        assert [s["lyric_text"] for s in seeds] == ["I am awake", "She counts the pills"]
        assert [s["song_start"] for s in seeds] == [1.0, 12.0]
        assert LM.check_lyric_fidelity(run)["outcome"] == "ok"


def test_factory_builds_the_map_itself_when_timing_is_measured():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp)
        out = F._seeds_into_storyboard(str(run), {})
        assert out["available"] is True
        assert (run / "creative" / "lyric-map.json").is_file()


def test_factory_writes_no_draft_seeds_when_there_is_no_timing():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp, measured=False)
        out = F._seeds_into_storyboard(str(run), {})
        assert out["available"] is False and "ALIGNMENT_MISSING" in out["detail"]
        assert not (run / "storyboard" / "shot-seeds.json").exists()


def test_lyric_map_cli_refuses_by_name_and_never_overwrites(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp, measured=False)
        assert LM.main(["build", "--run-dir", str(run)]) == 2
        assert "ALIGNMENT_MISSING" in capsys.readouterr().out
        side = Path(tmp) / "m.json"
        side.write_text(json.dumps(MEASURED))
        assert LM.main(["build", "--run-dir", str(run), "--words-json", str(side)]) == 0
        assert LM.main(["build", "--run-dir", str(run), "--words-json", str(side)]) == 2
        assert "LYRIC_MAP_EXISTS" in capsys.readouterr().out


# --- the writers -------------------------------------------------------------

def test_writers_refuse_without_a_lyric_map():
    with tempfile.TemporaryDirectory() as tmp:
        run = _run(tmp)
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, T.fake_call(), "still-writer-1")
        assert e.value.code == "LYRIC_MAP_MISSING"


def test_writers_refuse_draft_cue_seeds_on_disk():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        doc = _seeds(run)
        doc["seeds"][0]["lyric_text"] = DRAFT_CUE
        (run / "storyboard" / "shot-seeds.json").write_text(json.dumps(doc))
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, T.fake_call(), "still-writer-1")
        assert e.value.code == "LYRIC_NOT_APPROVED"


def test_writers_get_each_clips_approved_lines_and_the_parts_record_them():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        packets, _lock, _world = SW.packets(str(run), 20)
        got = {p["writer_id"]: [(s["lyric_ids"], s["lyric_text"]) for s in p["stills"]]
               for p in packets}
        assert got["clip-1"] == [(["L1"], "I am awake")] * 2
        assert got["clip-2"] == [(["L2"], "She counts the pills")] * 2
        _parts_and_check(run)
        parts = json.loads((run / "storyboard" / "still-parts.json").read_text())["parts"]
        assert parts["seg-1-start"]["lyric_ids"] == ["L1"]
        assert parts["seg-2-end"]["lyric_ids"] == ["L2"]


def test_the_picture_beat_follows_the_lyric_moment():
    bp = T.BLUEPRINT
    lm = {"story_beats": [
        {"beat_id": "LB-01", "lyric_ids": ["L1"], "lyric_text": "x", "start_s": 14.0, "end_s": 18.0},
        {"beat_id": "LB-02", "lyric_ids": ["L2"], "lyric_text": "y", "start_s": 18.0, "end_s": 19.0}]}
    seg = AP.segments(20)[0]                    # window 0-10: the blueprint says SB-01
    plain = AP.still_plan(seg, bp)
    lyr = AP.still_plan(seg, bp, lyric_map=lm)
    assert plain["start"]["story_beat_id"] == "SB-01"
    assert lyr["start"]["story_beat_id"] == "SB-02"       # the line sung first belongs to SB-02
    assert lyr["start"]["moment_lyric_ids"] == ["L1"]


# --- write_still_files reads what is on disk --------------------------------

def test_write_still_files_passes_when_seeds_and_parts_follow_the_lyrics():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        out = AP.write_still_files(run, 1, delivered_s=20)
        assert Path(out["start"]["request"]).is_file()


def test_seeds_on_disk_from_draft_cues_refuse_even_though_the_map_is_fine():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        doc = _seeds(run)
        for s, t in zip(doc["seeds"], ("5:40 in the morning", "One place, one picture")):
            s["lyric_text"] = t
        (run / "storyboard" / "shot-seeds.json").write_text(json.dumps(doc))
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "LYRIC_NOT_APPROVED"


def test_missing_seeds_file_refuses_rather_than_passing():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        (run / "storyboard" / "shot-seeds.json").unlink()
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "SEEDS_UNREADABLE"


def test_parts_written_from_draft_cues_refuse():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        p = run / "storyboard" / "still-parts.json"
        doc = json.loads(p.read_text())
        for r in doc["parts"].values():
            r.pop("lyric_ids", None)                      # parts from the draft-cue era
        p.write_text(json.dumps(doc))
        SW.check(run, T.fake_check(), "still-check-2", 20)   # the check re-passes the edited parts
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "PARTS_NOT_FROM_LYRICS"


def test_swapped_clip_parts_refuse_lyric_order():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        p = run / "storyboard" / "still-parts.json"
        doc = json.loads(p.read_text())
        for role in ("start", "end"):
            doc["parts"]["seg-1-%s" % role]["lyric_ids"] = ["L2"]
            doc["parts"]["seg-2-%s" % role]["lyric_ids"] = ["L1"]
        p.write_text(json.dumps(doc))
        SW.check(run, T.fake_check(), "still-check-2", 20)   # the check re-passes the edited parts
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "PARTS_NOT_FROM_LYRICS"


# --- location limits count the place the part is really written in ----------

def test_part_location_overrides_the_blueprint_in_the_limit():
    world = T.TWO_PLACES if hasattr(T, "TWO_PLACES") else None
    beats = {"story_beats": [
        {"story_beat_id": "SB-01", "start_s": 0, "end_s": 10, "development": "a", "change": "b",
         "intended_emotion": "calm"},
        {"story_beat_id": "SB-02", "start_s": 10, "end_s": 20, "development": "a", "change": "b",
         "intended_emotion": "calm"}]}
    parts = {"seg-1-start": {"location_id": "loc_pharmacy_001"},
             "seg-2-start": {"location_id": "loc_pharmacy_001"}}
    got = AP.plan_locations(beats, None, parts)
    assert got == {1: "loc_pharmacy_001", 2: "loc_pharmacy_001"}
    with pytest.raises(AP.PlanError) as e:
        AP.check_location_limits(beats, world, {"max_clips_per_location":
                                                {"loc_pharmacy_001": 1}}, parts)
    assert e.value.code == "LOCATION_OVER_LIMIT"


# --- gate 0 is the whole plan, not one prompt --------------------------------

def test_gate_zero_refuses_lyric_order_and_location_from_disk():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        assert CC.gate_zero(str(run), "A still of Ada.", {"logical_key": "keyframe-seg-1-start"}) is None
        doc = _seeds(run)
        doc["seeds"].reverse()
        (run / "storyboard" / "shot-seeds.json").write_text(json.dumps(doc))
        z = CC.gate_zero(str(run), "A still of Ada.", {"logical_key": "keyframe-seg-1-start"})
        assert z["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
        assert {p["problem"] for p in z["problems"]} == {"LYRIC_ORDER"}


def test_gate_zero_refuses_a_place_over_its_limit_from_the_parts():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)                               # both clips in loc_kitchen_001
        (run / "control" / "client-constraints.json").write_text(json.dumps(
            {"max_clips_per_location": {"loc_kitchen_001": 1}}))
        z = CC.gate_zero(str(run), "A still of Ada.", {"logical_key": "keyframe-seg-1-start"})
        assert z["reason_code"] == "CLIENT_CONSTRAINT_VIOLATED"
        assert {p["problem"] for p in z["problems"]} == {"LOCATION_OVER_LIMIT"}


def test_gate_chain_does_not_read_inline_reference_pictures_for_placeholders():
    req = {"image": ["data:image/png;base64,AAAATODOBBBB"], "prompt": "ok"}
    env = AD.gate_chain("image", req, "A still of Ada.", "/nowhere", None,
                        AD._ids("run-t", "keyframe-seg-1-start", "a1"))
    assert env is None or env.get("reason_code") != "REQUEST_PLACEHOLDER"


# --- the story is grounded where the script is approved ---------------------

def _story_run(tmp, beat_text, source_ref="L1", not_in_story=False):
    run = Path(tmp) / "run"
    for d in ("creative", "control", "character"):
        (run / d).mkdir(parents=True)
    (run / "character" / "bible.json").write_text(json.dumps(
        {"characters": [{"name": "Ada", "role": "lead"}, {"name": "her mother", "role": "mother"}]}))
    (run / "creative" / "lyrics.json").write_text(json.dumps(LYRICS))
    row = {"story_beat_id": "seeing_it_too", "text": beat_text, "source_ref": source_ref}
    if not_in_story:
        row = {"story_beat_id": "seeing_it_too", "not_in_story": True}
    (run / "creative" / "story.json").write_text(json.dumps({"story_beats": [row]}))
    return run


def test_invented_daughter_is_refused_where_the_script_is_approved():
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "Her daughter watches her from the doorway")
        g = SARC.grounding_for_run(str(run))
        assert g["reason_code"] == "UNCAST_PERSON"
        assert any("UNCAST_PERSON" in p for p in SA._problems(str(run)))


def test_unsourced_beat_is_refused_and_marked_not_in_story_passes():
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "She waits", source_ref="nowhere")
        assert SARC.grounding_for_run(str(run))["reason_code"] == "UNSOURCED_BEAT"
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "", not_in_story=True)
        assert SARC.grounding_for_run(str(run))["outcome"] == "ok"
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "She waits", source_ref="L1")
        assert SARC.grounding_for_run(str(run))["outcome"] == "ok"


def test_an_older_story_still_passes_where_no_beat_names_a_person_or_invents_a_scene():
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "She counts the pills")
        s = json.loads((run / "creative" / "story.json").read_text())
        s["story_beats"] = [{"story_beat_id": "ordinary_world", "text": "She counts the pills"}]
        (run / "creative" / "story.json").write_text(json.dumps(s))
        assert SARC.grounding_for_run(str(run))["outcome"] == "ok"


def test_the_invented_daughter_is_refused_with_no_constraints_file_and_no_source_ref():
    # the live failure: grounding must not wait for a constraints file or a source_ref
    with tempfile.TemporaryDirectory() as tmp:
        run = _story_run(tmp, "Her daughter watches her from the doorway")
        s = json.loads((run / "creative" / "story.json").read_text())
        s["story_beats"][0].pop("source_ref")
        (run / "creative" / "story.json").write_text(json.dumps(s))
        assert not (run / "control" / "client-constraints.json").exists()
        g = SARC.grounding_for_run(str(run))
        assert g["reason_code"] == "UNSOURCED_BEAT"
        assert any("UNSOURCED_BEAT" in p for p in SA._problems(str(run)))


# --- captions are built, not typed -------------------------------------------

def test_captions_come_from_the_run_and_a_typed_one_refuses(capsys):
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        _parts_and_check(run)
        caps = AK.run_captions(str(run))
        assert [c["clip"] for c in caps] == [1, 2]
        assert caps[0]["caption"].startswith('Clip 1 - sings "I am awake". Start picture: ')
        assert AK._caption_main(["--run-dir", str(run)]) == 0
        capsys.readouterr()
        good = "1=" + caps[0]["caption"]
        assert AK._caption_main(["--run-dir", str(run), "--check", good]) == 0
        capsys.readouterr()
        bad = "1=Clip 1 - Her daughter watches her from the doorway"
        assert AK._caption_main(["--run-dir", str(run), "--check", bad]) == 2
        assert "CAPTION_NOT_FROM_PICTURE" in capsys.readouterr().out


# --- the writers get the approved line's shot seed (LB-NN, not SB-NN) -----------

def test_still_writers_receive_the_shot_seed_of_each_approved_line():
    with tempfile.TemporaryDirectory() as tmp:
        run = _with_map(tmp)
        seeds = _seeds(run)["seeds"]
        assert {s["shot_id"] for s in seeds} == {"LB-01", "LB-02"}      # keyed by lyric beat
        packs, _lock, _world = SW.packets(run, 20)
        stills = [st for p in packs for st in p["stills"]]
        assert len(stills) == 4
        assert all(st["shot_seed"] for st in stills), [st["still_id"] for st in stills]
        by_line = {tuple(s["lyric_ids"]): s["contract"] for s in seeds}
        for st in stills:
            assert st["shot_seed"] == by_line[tuple(st["lyric_ids"])], st["still_id"]
            assert st["shot_seed"]["lyric_text"] == st["lyric_text"]


def test_the_seed_lookup_falls_back_to_the_song_window_then_to_the_blueprint_beat():
    seeds = [{"shot_id": "LB-01", "lyric_ids": ["L1"], "song_start": 1.0, "song_end": 5.0,
              "lyric_source": "lyric_map", "contract": {"k": "lb1"}},
             {"shot_id": "LB-02", "lyric_ids": ["L2"], "song_start": 5.0, "song_end": 9.0,
              "lyric_source": "lyric_map", "contract": {"k": "lb2"}},
             {"shot_id": "SB-03", "lyric_ids": [], "contract": {"k": "sb3"}}]
    by = {s["shot_id"]: s for s in seeds}
    look = SW._seed_for
    # a still with no lyric ids: the lyric seed sung at its second
    assert look({"t_s": 6.0, "story_beat_id": "SB-03"}, by, seeds)["contract"] == {"k": "lb2"}
    # nothing sung there: the blueprint's own key still works
    assert look({"t_s": 50.0, "story_beat_id": "SB-03"}, by, seeds)["contract"] == {"k": "sb3"}
    # a window holding two lines: the one the picture's moment sits in
    two = {"t_s": 2.0, "lyric_ids": ["L1", "L2"], "moment_lyric_ids": ["L2"], "story_beat_id": "x"}
    assert look(two, by, seeds)["contract"] == {"k": "lb2"}
