"""keyframes.still_writer + picture_lock + the Agnes Image band (Trevor 2026-12-01).

No network, no spend: the writer seam is a deterministic fake that answers with
the bound model's identity, the way ``openrouter_call`` does.

Run: python3 -m pytest -q scripts/core/keyframes/test_still_writer.py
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
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from agnes_plan import agnes_plan as AP  # noqa: E402
from choice_card.intake_card import ai_models as AM  # noqa: E402
from keyframes import picture_lock as LK  # noqa: E402
from keyframes import still_writer as SW  # noqa: E402
from prompt_templates import prompt_builder as PB  # noqa: E402
from style_defaults import look_lock as LL  # noqa: E402

BUILD, CHECK = "openrouter/xiaomi/mimo-v2.6-pro", "openrouter/z-ai/glm-5.3"
BLUEPRINT = {"story_beats": [
    {"story_beat_id": "SB-01", "start_s": 0, "end_s": 10,
     "development": "Ada wakes in the armchair beside the clock.",
     "change": "a life on someone else's timetable", "intended_emotion": "quiet sympathy"},
    {"story_beat_id": "SB-02", "start_s": 10, "end_s": 20,
     "development": "Ada counts the pill row at the counter.",
     "change": "the count is short", "intended_emotion": "dread"}]}
BIBLE = {"schema": "test", "revision": 1, "characters": [{
    "id": "ada", "name": "Ada", "role": "lead", "age_band": "50",
    "skin_tone_complexion": "deep brown skin", "hair": "short grey curls",
    "wardrobe_rules": "grey cardigan over a black t-shirt", "accessories": "reading glasses",
    "expression_range": "exhausted, composed", "prohibited_drift": ["glasses removed"]}]}
PLACE = {"location_id": "loc_kitchen_001", "name": "Kitchen", "function": "the pill count",
         "interior": True, "reality": "fiction", "access": "Ada and her mother",
         "entrances": ["hall doorway"], "geography": "north counter, centre table",
         "era": {"period": "1990s"}, "social_rules": [{"rule": "the row is sorted once"}],
         "lighting": {"source": "ceiling bulb", "direction": "down"},
         "layout": {"features": ["north counter", "centre table"]},
         "continuity_boundaries": {"must_persist": ["the pill row"]}}
WORLD = {"kind": "episode_world", "revision": 2, "locations": [PLACE],
         "era": {"period": "1990s"}, "light": {"doctrine": "warm bulb against blue dawn"},
         "palette": ["amber"], "texture": ["blister foil"], "never_list": ["no extra people"],
         "continuity": {"must_persist": ["the pill row"]},
         "cast_refs": [{"character_id": "ada", "identity_revision": 1}], "scenes": []}

_OBJECTS = ("blister strip", "kettle", "phone", "clock", "cardigan cuff", "counter edge",
            "table corner", "bulb", "window frame", "pharmacy bag", "chair back", "mug")


def _part_text(sid, n=60):
    """Distinct sentences (each fact new), standing in for a writer's answer."""
    return " ".join("Fact %d of %s: the %s sits %d centimetres from her %s hand."
                    % (i, sid, _OBJECTS[i % len(_OBJECTS)], 3 + 7 * i,
                       "left" if i % 2 else "right") for i in range(n))


def fake_call(part=_part_text, location="loc_kitchen_001", model=BUILD.split("/", 1)[1]):
    def call(request, admission):
        assert admission["binding"]["model_id"] in (BUILD, CHECK)
        body = json.loads(request["messages"][0]["content"].split("RECORDS (JSON):\n", 1)[1])
        stills = [{"still_id": s["still_id"], "location_id": location, "time_of_day": "pre-dawn",
                   "set_pieces_in_view": ["north counter", "centre table"],
                   "crowd_state": "empty",
                   "brief": {"framing": "medium", "angle": "eye", "camera_move": "static",
                             "lens_mm": 50, "f_number": 2.0, "emotion": "intimate",
                             "content_mode": "music", "lighting": "low-key",
                             "eyeline": "center"},
                   "picture_part": part(s["still_id"]), "sources": ["beat"]}
                  for s in body["STILLS"]]
        return {"raw_text": json.dumps({"stills": stills}), "response_model": model,
                "resolved_provider_model": model, "response_id": "gen-1", "provider": "test"}
    return call


def fake_check(passing=True, problems=(), model=CHECK.split("/", 1)[1]):
    """The CHECK binding's answer: the verdict JSON, with the bound model's identity."""
    def call(request, admission):
        assert admission["binding"]["model_id"] == CHECK
        verdict = {"pass": passing, "problems": list(problems)}
        return {"raw_text": json.dumps(verdict), "response_model": model,
                "resolved_provider_model": model, "response_id": "chk-1", "provider": "test"}
    return call


def make_run(tmp, world=WORLD, world_rel="world/bible.json"):
    run = Path(tmp) / "run"
    for d in ("creative", "control", "character", "world", "storyboard"):
        (run / d).mkdir(parents=True, exist_ok=True)
    (run / "creative" / "blueprint.json").write_text(json.dumps(BLUEPRINT))
    LL.write_lock(str(run), LL.build_lock("lifelike-3d", "test", "2026-12-01T00:00:00Z"))
    (run / "character" / "bible.json").write_text(json.dumps(BIBLE))
    (run / "character" / "approval.json").write_text(
        json.dumps({"status": "approved", "bible_revision": 1}))
    (run / world_rel).write_text(json.dumps(world))
    assert AM.bind_roles(str(run), BUILD, CHECK, runtime="openclaw")["ok"]
    return run


def test_agnes_band_comes_from_skill_63_models_json():
    lo, target, hi, src = PB.agnes_image_band()
    path = src.split("#")[0]
    from agnes_dispatch import agnes_dispatch as AD
    row = [m for m in json.loads(Path(path).read_text())
           if m["canonical_model_id"] == AD.IMAGE_MODEL][0]
    assert (lo, target, hi) == (row["house_prompt_min_chars"], row["house_prompt_target_chars"],
                                row["house_prompt_max_chars"])
    # the KIE / GPT-Image band is unchanged
    assert PB._band()[:2] == (19000, 20000)


def test_writers_fan_out_one_per_clip_and_record_build_attempts():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        path, doc = SW.write(run, 20, fake_call(), "still-writer-1")
        assert doc["writers"] == 2 and doc["prompts"] == 4
        ids = {a["attempt_id"] for a in AM.load_bindings(str(run))["attempts"]}
        assert ids == {"still-writer-1-clip-1", "still-writer-1-clip-2"}
        assert all(r["lock_sha256"] == doc["lock_sha256"] for r in doc["receipts"])


def test_still_files_land_in_the_agnes_house_band_from_real_blocks():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 20, fake_call(), "still-writer-1")
        lo, _, hi, _ = PB.agnes_image_band()
        SW.check(run, fake_check(), "still-check-1", 20)
        for seg in (1, 2):
            out = AP.write_still_files(run, seg, delivered_s=20)
            for role in ("start", "end"):
                text = Path(out[role]["prompt"]).read_text()
                assert lo <= len(text) <= hi
                assert "Place geography: north counter, centre table." in text
                assert "Ada (approved character ada" in text
                assert "no glasses removed" in text and "no extra people" in text
                req = json.loads(Path(out[role]["request"]).read_text())
                assert req["prompt_stamp"]["band"]["provider"] == PB.AGNES_IMAGE


def test_unapproved_cast_in_the_world_refuses():
    world = dict(WORLD, cast_refs=[{"character_id": "char_nia_001", "identity_revision": 3}])
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world=world)
        with pytest.raises(LK.LockError) as e:
            LK.build_picture_lock(run)
        assert e.value.code == "WORLD_CAST_NOT_APPROVED"


def test_padded_or_misplaced_parts_refuse():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        pad = lambda sid: "The kitchen is still and quiet tonight. " * 80  # noqa: E731
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, fake_call(part=pad), "still-writer-pad")
        assert e.value.code == PB.PICTURE_PROMPT_PADDED
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, fake_call(location="loc_nowhere"), "still-writer-loc")
        assert e.value.code == "STILL_PLACE_UNKNOWN"


def test_still_files_without_writer_parts_refuse_by_name():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "STILL_PARTS_MISSING"


def test_world_bible_path_canonical_then_legacy():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world_rel="world/world-bible.json")
        world, rel, _ = LK.read_world(run)
        assert rel == os.path.join("world", "world-bible.json") and world["revision"] == 2
        (run / "world" / "bible.json").write_text(json.dumps(dict(WORLD, revision=3)))
        world, rel, _ = LK.read_world(run)
        assert rel == LK.WORLD_BIBLE_RELPATH and world["revision"] == 3


# --- Trevor 2026-12-01 Opus QC fixes ---------------------------------------
from keyframes import picture_prompt as PP  # noqa: E402
from keyframes import still_text as ST  # noqa: E402

TWO_PLACES = dict(WORLD, locations=[
    PLACE, dict(PLACE, location_id="loc_pharmacy_001", name="Pharmacy lot",
                geography="the car, the window",
                layout={"features": ["the car with the engine off", "the pharmacy window"]})],
    scenes=[{"scene_id": "SC-01", "location_id": "loc_kitchen_001", "action": "Ada wakes"},
            {"scene_id": "SC-02", "location_id": "loc_pharmacy_001", "action": "Ada waits"}])
TWO_BEATS = {"story_beats": [
    {"story_beat_id": "SB-01", "start_s": 0, "end_s": 13,
     "development": "Ada wakes in the armchair", "change": "a life on a timetable",
     "intended_emotion": "sympathy"},
    {"story_beat_id": "SB-02", "start_s": 13, "end_s": 30,
     "development": "Ada waits at the window", "change": "the weight", "intended_emotion": "dread"}]}


def test_the_place_block_is_one_short_description_for_this_frame():
    place = dict(PLACE, size="4 m by 5 m", social_rules=[{"rule": "x", "consequence": "y"}],
                 layout={"features": ["the clock beside her reading 5:40", "north counter",
                                      "the dashboard on the counter"],
                         "boundaries": "the doorway only", "sightlines": "from the door"})
    block = PP.place_block(place, "empty", "pre-dawn", in_view=["the clock beside her", "north counter"])
    assert "The place is Kitchen." in block and "Place geography: north counter, centre table." in block
    assert "In view: the clock beside her, north counter." in block
    assert "The clock's face shows no readable time." in block
    assert "Time of day: pre-dawn." in block and PP.EMPTY_ROOM_LINE in block
    for gone in ("5:40", "dashboard", "Place era", "Place social rules", "Place lighting",
                 "Place continuity", "Place function", "Place layout", "Place access"):
        assert gone not in block, gone
    assert ".." not in block and ".," not in block


def test_the_look_block_says_the_palette_once_and_the_bans_once():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world=dict(WORLD, never_list=[
            "no glasses removed, no glamour makeup and no hair colour drift", "no extra people"]))
        bible = json.loads((run / "character" / "bible.json").read_text())
        bible["characters"][0]["prohibited_drift"] = ["glasses removed", "glamour makeup"]
        (run / "character" / "bible.json").write_text(json.dumps(bible))
        lock, _ = LK.build_picture_lock(run)
        assert lock["blocks"]["look"].lower().count("palette:") == 1
        neg = lock["blocks"]["negatives"].lower()
        assert neg.count("glasses removed") == 1 and neg.count("glamour makeup") == 1
        assert "first-frame words" not in neg and "no extra people" in neg


def test_a_still_part_that_invites_text_is_found_and_the_writer_redoes_it():
    brand = ["Example Brand Co"]
    for bad in ("the clock reading 5:40", "she says \"I am your daughter\"",
                "she opens Example Brand Co", "a sign over the door", "the words on the screen",
                "a logo on the cup", "a caption below"):
        assert ST.invitations(bad, brand), bad
    for good in ("In the 9:16 frame she looks at the glowing phone screen, content not readable",
                 "her mother's pills laid out in a row", "a sign of strain at her eyes"):
        assert not ST.invitations(good, brand), good
    calls = []

    def part(sid):
        calls.append(sid)
        return (_part_text(sid) + ' She says "I am here".') if len(calls) <= 2 else _part_text(sid)
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 10, fake_call(part=part), "still-writer-1")
        ids = {a["attempt_id"] for a in AM.load_bindings(str(run))["attempts"]}
        assert ids == {"still-writer-1-clip-1", "still-writer-1-clip-1-redo2"}
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 10, fake_call(part=lambda sid: _part_text(sid) + " It reads 5:40."),
                     "still-writer-1")
        assert e.value.code == "STILL_TEXT_INVITATION"


def test_still_prompts_refuse_text_invitations_in_a_part_by_name():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 20, fake_call(), "still-writer-1")
        parts = json.loads((run / "storyboard" / "still-parts.json").read_text())["parts"]
        parts["seg-1-start"]["picture_part"] += " The clock reads 5:40."
        lock, world = LK.build_picture_lock(run)
        with pytest.raises(AP.PlanError) as e:
            AP.still_prompts(AP.segments(20)[0], BLUEPRINT, lock, world=world, parts=parts,
                             provider=PB.AGNES_IMAGE)
        assert e.value.code == "STILL_TEXT_INVITATION"


def test_both_frames_of_a_clip_use_the_segments_dominant_place():
    segs = AP.segments(30)
    # clip 2 (10-20 s): SB-01 holds 3 s in the kitchen, SB-02 holds 7 s at the pharmacy
    assert AP.dominant_place(segs[1], TWO_BEATS, TWO_PLACES)[0] == "loc_pharmacy_001"
    plan = AP.still_plan(segs[1], TWO_BEATS, TWO_PLACES)
    assert plan["start"]["location_id"] == plan["end"]["location_id"] == "loc_pharmacy_001"
    # frames sit inside the dominant place's seconds, so the beat is the one that happens there
    assert plan["start"]["t_s"] == 13.0 and plan["start"]["story_beat_id"] == "SB-02"
    assert plan["end"]["t_s"] == 19.5
    plan1 = AP.still_plan(segs[0], TWO_BEATS, TWO_PLACES)      # 0-10 s: all kitchen
    assert plan1["start"]["location_id"] == plan1["end"]["location_id"] == "loc_kitchen_001"
    assert plan1["start"]["t_s"] == 0.0 and plan1["end"]["t_s"] == 9.5
    # clip 1 of 0-13 s beat: the change of place is at the clip boundary (13 s -> inside clip 2)
    assert "location_id" not in AP.still_plan(segs[1], TWO_BEATS)["start"]


def test_a_writer_that_changes_place_inside_a_clip_is_refused():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world=TWO_PLACES)
        (run / "creative" / "blueprint.json").write_text(json.dumps(TWO_BEATS))
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, fake_call(location="loc_kitchen_001"), "still-writer-1")
        assert e.value.code == "STILL_WRITER_PARTIAL" and "STILL_PLACE_MISMATCH" in str(e.value)
        # clip 2 is at the pharmacy; clip 1 is saved
        # and the plan check in still_prompts refuses two places in one clip
        parts = {"seg-2-start": {"location_id": "loc_kitchen_001"},
                 "seg-2-end": {"location_id": "loc_pharmacy_001"}}
        lock, world = LK.build_picture_lock(run)
        with pytest.raises(AP.PlanError) as e:
            AP.still_prompts(AP.segments(20)[1], TWO_BEATS, lock, world=world, parts=parts,
                             provider=PB.AGNES_IMAGE)
        assert e.value.code == "STILL_PLACE_CHANGES_IN_CLIP"


def test_a_set_piece_not_in_the_place_or_the_beat_is_refused():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        bad = fake_call()

        def call(request, admission):
            r = bad(request, admission)
            d = json.loads(r["raw_text"])
            for s in d["stills"]:
                s["set_pieces_in_view"] = ["the dashboard on the counter"]
            return dict(r, raw_text=json.dumps(d))
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 10, call, "still-writer-1")
        assert e.value.code == "STILL_SET_PIECE_UNKNOWN"


def test_the_dashboard_is_allowed_when_the_beats_own_scene_uses_it():
    place = dict(PLACE, layout={"features": ["north counter", "the dashboard on the counter"]})
    world = dict(WORLD, locations=[place], scenes=[
        {"scene_id": "SC-01", "location_id": "loc_kitchen_001", "action": "Ada wakes",
         "uses": ["the dashboard on the counter"]}])

    def call(request, admission):
        r = fake_call()(request, admission)
        d = json.loads(r["raw_text"])
        for st in d["stills"]:
            st["set_pieces_in_view"] = ["the dashboard on the counter"]
        return dict(r, raw_text=json.dumps(d))
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world=world)
        path, doc = SW.write(run, 10, call, "still-writer-1")          # SB-01 / SC-01
        assert doc["prompts"] == 2
    with tempfile.TemporaryDirectory() as tmp:          # without that scene use the beat does not show it
        run = make_run(tmp, world=dict(world, scenes=[]))
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 10, call, "still-writer-1")
        assert e.value.code == "STILL_SET_PIECE_NOT_IN_BEAT"


def test_still_files_refuse_a_clip_whose_glm_check_failed_or_is_missing():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 20, fake_call(), "still-writer-1")
        with pytest.raises(AP.PlanError) as e:                 # no check at all
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "STILL_CHECK_NOT_PASSED" and "missing" in str(e.value)
        SW.check(run, fake_check(False, [{"still_id": "seg-2-end", "problem": "invented prop"}]),
                 "still-check-1", 20)
        assert AP.write_still_files(run, 1, delivered_s=20)    # clip 1 is cleared
        with pytest.raises(AP.PlanError) as e:                 # clip 2 failed
            AP.write_still_files(run, 2, delivered_s=20)
        assert e.value.code == "STILL_CHECK_NOT_PASSED" and "invented prop" in str(e.value)
        SW.check(run, fake_check(False), "still-check-2", 20)  # a fail with no detail fails all
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "STILL_CHECK_NOT_PASSED"
        SW.check(run, fake_check(True), "still-check-3", 20)
        assert AP.write_still_files(run, 2, delivered_s=20)
        SW.write(run, 20, fake_call(), "still-writer-2")      # the parts change after the check
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 2, delivered_s=20)
        assert e.value.code == "STILL_CHECK_NOT_PASSED"


def test_joins_have_no_double_periods_or_period_commas():
    assert ST.tidy("the timetable.. Intended emotion: x., then") == "the timetable. Intended emotion: x. then"
    assert ST.tidy("a, ., b") == "a, b" or ".," not in ST.tidy("a, ., b")
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 20, fake_call(), "still-writer-1")
        SW.check(run, fake_check(), "still-check-1", 20)
        out = AP.write_still_files(run, 1, delivered_s=20)
        for role in ("start", "end"):
            text = Path(out[role]["prompt"]).read_text()
            assert ".." not in text and ".," not in text


def test_the_picture_lock_carries_no_place_and_only_what_a_still_may_show():
    world = dict(WORLD, era={"period": "1990s", "time_of_day": "from 5:40 pre-dawn to daylight",
                             "time_jumps": [{"from_location_id": "a", "depart_minutes_from_start": 15}],
                             "span_minutes": 240},
                 continuity={"must_persist": ["the clock reads 5:40 at the start",
                                              "Ada Care is only ever shown whole, and 'Start free'",
                                              "her mother is written as 'her mother'"],
                             "exceptions": ["the end card carries the product name"]},
                 never_list=["no named pill - only 'her mother's pills laid out in a row'",
                             "no new or changed writing", "no mirrored objects or lettering",
                             "no short grey curls changing"])
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp, world=world)
        (run / "brief.json").write_text(json.dumps({"offer": "Ada Care"}))
        lock, _ = LK.build_picture_lock(run)
        # no place and no world-wide content anywhere in the lock
        assert "place" not in lock["blocks"]
        whole = " ".join(lock["blocks"].values())
        for gone in ("5:40", "time jumps", "span minutes", "Ada Care", "Start free", "end card",
                     "pre-dawn", "World era", "World light", "World continuity", "written as",
                     "kitchen"):
            assert gone not in whole, gone
        neg = lock["blocks"]["negatives"]
        assert "only her mother's pills laid out in a row" in neg and "in a row'" not in neg
        assert "writing" not in neg and "lettering" not in neg      # words are the Text Rules'
        assert "curls changing" not in neg                          # Identity already says the hair
        # every block but the Text Rules block is free of any text invitation
        for k, v in lock["blocks"].items():
            if k != "text_rules":
                assert not ST.invitations(v, ["Ada Care"]), k


def test_each_fact_is_said_once_across_the_lock():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        bible = json.loads((run / "character" / "bible.json").read_text())
        c = bible["characters"][0]
        c["distinguishing_features"] = "reading glasses; small silver studs"
        c["accessories"] = ["reading glasses", "small silver studs"]
        c["prohibited_drift"] = ["glasses removed", "small silver studs removed"]
        (run / "character" / "bible.json").write_text(json.dumps(bible))
        lock, _ = LK.build_picture_lock(run)
        text = " ".join(lock["blocks"].values()).lower()
        assert text.count("small silver stud") == 1
        assert text.count("reading glasses") == 1
        assert "Distinguishing" not in lock["blocks"]["identity"]
        look = lock["blocks"]["look"]
        assert not look.rstrip().endswith("groomed hair.")          # the restating closer is gone
        assert ST.dedupe_sentences_union(look) == look


def test_an_outdoor_place_says_no_other_people_are_in_view_not_the_room_is_empty():
    from keyframes import picture_prompt as PP
    street = dict(PLACE, location_id="loc_street", name="the street", interior=False,
                  geography="a stretch of street", layout={"features": ["the car"]})
    block = PP.place_block(street, "empty", "early morning", in_view=["the car"])
    assert "No other people are in view." in block and "room" not in block
    assert PP.EMPTY_ROOM_LINE in PP.place_block(PLACE, "empty", "early morning")


def test_a_lighting_word_that_ends_in_light_gets_no_second_light():
    assert "daylight light" not in ST.fix_light_join("medium eye, moderate depth of field, daylight light, tense")
    assert ST.fix_light_join("low-key light, x") == "low-key light, x"
    from keyframes import picture_prompt as PP
    place = dict(PLACE, clock={"early morning": "daylight"})
    assert "daylight light" not in PP.place_block(place, "empty", "early morning")


def test_a_set_piece_the_part_shows_must_be_listed_in_view():
    from keyframes import picture_prompt as PP
    place = dict(PLACE, layout={"features": [
        "the armchair where Ada fell asleep", "the monitor on the side table",
        "her mother's pills laid out in a row", "the water glass", "the counter"]})
    assert PP.unlisted_set_pieces(place, ["the counter"],
                                  "She stands at the counter, one hand on the armchair arm.") \
        == ["the armchair where Ada fell asleep"]
    assert PP.unlisted_set_pieces(place, ["the armchair where Ada fell asleep", "the counter"],
                                  "She stands at the counter, one hand on the armchair arm.") == []
    # reading glasses are not the water glass
    assert PP.unlisted_set_pieces(place, ["the counter"], "Her reading glasses catch the light at the counter.") == []
    with pytest.raises(PP.PromptError) as e:
        PP.build_picture_prompt({"shot_id": "s", "picture_part": "Ada beside the armchair.",
                                 "location_id": "loc_kitchen_001", "crowd_state": "empty",
                                 "time_of_day": "early morning",
                                 "set_pieces_in_view": ["the counter"]}, world=dict(WORLD, locations=[place]))
    assert e.value.code == "STILL_SET_PIECE_UNLISTED"


def test_a_glowing_screen_is_the_dashboard_and_screen_left_is_not():
    from keyframes import picture_prompt as PP
    place = dict(PLACE, layout={"features": ["the counter", "the dashboard on the counter"]})
    assert PP.unlisted_set_pieces(place, ["the counter"],
                                  "A glowing screen rests on the counter.") == ["the dashboard on the counter"]
    assert PP.unlisted_set_pieces(place, ["the counter"],
                                  "She turns toward screen-left, the on-screen light off, her mother at screen left.") == []


def test_a_listed_dashboard_is_not_taken_for_the_counter():
    from keyframes import picture_prompt as PP
    place = dict(PLACE, layout={"features": ["the counter", "the dashboard on the counter"]})
    assert PP.feature_match(place, "the dashboard on the counter") == "the dashboard on the counter"
    assert PP.feature_match(place, "the counter") == "the counter"
    assert PP.unlisted_set_pieces(place, ["the counter", "the dashboard on the counter"],
                                  "She leans on the counter; the dashboard on the counter glows.") == []


def test_the_writer_must_list_the_set_pieces_it_shows_and_is_asked_again_when_it_does_not():
    calls = []

    def part(sid):
        calls.append(sid)
        return _part_text(sid, 40) + " Her hand rests on the centre table."

    def call(request, admission):
        body = json.loads(request["messages"][0]["content"].split("RECORDS (JSON):\n", 1)[1])
        out = json.loads(fake_call(part=part)(request, admission)["raw_text"])
        for st in out["stills"]:
            st["set_pieces_in_view"] = (["north counter", "centre table"]
                                        if "REFUSED" in request["messages"][0]["content"]
                                        else ["north counter"])
        return {"raw_text": json.dumps(out), "response_model": BUILD.split("/", 1)[1],
                "resolved_provider_model": BUILD.split("/", 1)[1], "response_id": "g", "provider": "t"}
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        path, doc = SW.write(run, 10, call, "still-writer-1")
        assert doc["parts"]["seg-1-start"]["set_pieces_in_view"] == ["north counter", "centre table"]
        assert doc["parts"]["seg-1-start"]["attempt_id"].endswith("-redo2")
        # an empty list is refused too
        def empty(request, admission):
            out = json.loads(fake_call()(request, admission)["raw_text"])
            for st in out["stills"]:
                st["set_pieces_in_view"] = []
            r = fake_call()(request, admission)
            r["raw_text"] = json.dumps(out)
            return r
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 10, empty, "still-writer-2")
        assert e.value.code == "STILL_SET_PIECE_MISSING"


def test_a_refused_clip_does_not_throw_the_other_clips_away():
    def call(request, admission):
        out = json.loads(fake_call()(request, admission)["raw_text"])
        if "clip 2" in request["messages"][0]["content"] or any(
                st["still_id"].startswith("seg-2-") for st in out["stills"]):
            for st in out["stills"]:
                st["set_pieces_in_view"] = ["no such piece"]
        r = fake_call()(request, admission)
        r["raw_text"] = json.dumps(out)
        return r
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 20, call, "still-writer-1")
        assert e.value.code == "STILL_WRITER_PARTIAL" and "[2]" in str(e.value)
        saved = json.loads((run / "storyboard" / "still-parts.json").read_text())
        assert sorted(saved["parts"]) == ["seg-1-end", "seg-1-start"]
        path, doc = SW.write(run, 20, fake_call(), "still-writer-2", only_clips=[2])
        assert doc["prompts"] == 4 and doc["writers"] == 2
        assert doc["parts"]["seg-1-start"]["attempt_id"] == "still-writer-1-clip-1"
        assert doc["parts"]["seg-2-end"]["attempt_id"] == "still-writer-2-clip-2"


def test_a_part_that_leaves_the_prompt_under_the_floor_is_written_again_never_padded():
    seen = []

    def call(request, admission):
        text = request["messages"][0]["content"]
        seen.append("outside the Agnes band" in text)
        n = 60 if seen[-1] else 4
        return fake_call(part=lambda sid: _part_text(sid, n))(request, admission)
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        path, doc = SW.write(run, 10, call, "still-writer-1")
        assert seen == [False, True]
        assert doc["parts"]["seg-1-start"]["attempt_id"] == "still-writer-1-clip-1-redo2"


def test_a_part_may_not_say_the_wardrobe_blocks_own_words_again():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        lock, world = LK.build_picture_lock(run)
        assert "grey cardigan over a black t-shirt" in lock["owned_phrases"]
        pks, _, _ = SW.packets(run, 10)
        still = pks[0]["stills"][0]
        part = json.loads(fake_call()({"messages": [{"content": "x RECORDS (JSON):\n" + json.dumps(
            {"STILLS": [still]})}]}, {"binding": {"model_id": BUILD}})["raw_text"])["stills"][0]
        SW.validate_part(part, still, world, lock)          # clean part passes
        part["picture_part"] += " She wears a grey cardigan over a black t-shirt."
        with pytest.raises(SW.WriterError) as e:
            SW.validate_part(part, still, world, lock)
        assert e.value.code == "STILL_PART_RESTATES_LOCK"


def test_the_whole_assembled_prompt_is_checked_for_text_invitations():
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        bible = json.loads((run / "character" / "bible.json").read_text())
        bible["characters"][0]["hair"] = "short grey curls, always written as grey"
        (run / "character" / "bible.json").write_text(json.dumps(bible))
        with pytest.raises(LK.LockError) as e:
            LK.build_picture_lock(run)
        assert e.value.code == "STILL_TEXT_INVITATION"


def test_redo_failed_rewrites_only_the_failed_clips_with_the_checks_words():
    seen = []

    def spy(request, admission):
        seen.append(request["messages"][0]["content"])
        return fake_call()(request, admission)
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        SW.write(run, 20, fake_call(), "still-writer-1")
        before = json.loads((run / "storyboard" / "still-parts.json").read_text())
        SW.check(run, fake_check(False, [{"still_id": "seg-2-end", "problem": "her, not their"}]),
                 "still-check-1", 20)
        SW.write(run, 20, spy, "still-writer-2", redo_failed=True)
        assert len(seen) == 1 and "her, not their" in seen[0]
        after = json.loads((run / "storyboard" / "still-parts.json").read_text())
        assert after["parts"]["seg-1-start"] == before["parts"]["seg-1-start"]
        assert after["parts"]["seg-2-end"]["attempt_id"] == "still-writer-2-clip-2"
        assert after["writers"] == 2 and after["prompts"] == 4
        assert [r["writer_id"] for r in after["receipts"]] == ["clip-1", "clip-2"]
        SW.check(run, fake_check(), "still-check-2", 20)
        assert AP.write_still_files(run, 2, delivered_s=20)
        with pytest.raises(SW.WriterError) as e:          # nothing failed any more
            SW.write(run, 20, spy, "still-writer-3", redo_failed=True)
        assert e.value.code == "STILL_REDO_NOTHING"


def test_one_clip_repeats_no_sentence_between_its_start_and_end_part():
    shared = "The window light lies low and sideways across the armchair and the counter today."
    with tempfile.TemporaryDirectory() as tmp:
        run = make_run(tmp)
        with pytest.raises(SW.WriterError) as e:
            SW.write(run, 10, fake_call(part=lambda sid: shared + " " + _part_text(sid, 50)),
                     "still-writer-1")
        assert e.value.code == "STILL_PART_REPEATED"


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
