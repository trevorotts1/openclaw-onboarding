"""Storyboard fidelity (S75 2026-12-02): constraints, heritage, reference image, places,
lyric order, expression rules. No network, no key, no spend."""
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
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from agnes_plan import agnes_plan as AP  # noqa: E402
from client_constraints import client_constraints as CC  # noqa: E402
from keyframes import picture_lock as LK  # noqa: E402
from keyframes import still_writer as SW  # noqa: E402
from keyframes import test_still_writer as T  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(range(64))


def _ready(tmp, bible=None, constraints=None, lyrics=None, brief=None, approval=None):
    run = T.make_run(tmp)
    if bible is not None:
        (run / "character" / "bible.json").write_text(json.dumps(bible))
    if approval is not None:
        (run / "character" / "approval.json").write_text(json.dumps(approval))
    if constraints is not None:
        (run / "control" / "client-constraints.json").write_text(json.dumps(constraints))
    if brief is not None:
        (run / "brief.json").write_text(json.dumps(brief))
    if lyrics is not None:
        (run / "creative" / "lyrics.json").write_text(json.dumps(lyrics))
    return run


def _bible(**over):
    c = dict(T.BIBLE["characters"][0], **over)
    return dict(T.BIBLE, characters=[c])


def _write(run, seg=1):
    SW.write(run, 20, T.fake_call(), "still-writer-1")
    SW.check(run, T.fake_check(), "still-check-1", 20)
    return AP.write_still_files(run, seg, delivered_s=20)


def _req(out, role="start"):
    return json.loads(Path(out[role]["request"]).read_text())


def test_approved_reference_is_sent_as_data_uri_in_every_request():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(approved_reference_asset_ids=["ada-portrait-01"]))
        ref = run / "character" / "reference"
        ref.mkdir()
        (ref / "ada-portrait-01.jpg").write_bytes(JPEG)
        out = _write(run)
        for role in ("start", "end"):
            img = _req(out, role)["image"]
            assert isinstance(img, list) and len(img) == 1
            assert img[0].startswith("data:image/jpeg;base64,")
            assert base64.b64decode(img[0].split(",", 1)[1]) == JPEG


def test_run_without_an_approved_reference_has_no_image_key():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp)
        assert "image" not in _req(_write(run))


def test_missing_or_not_a_picture_reference_refuses_and_writes_nothing():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(approved_reference_asset_ids=["ghost"]))
        with pytest.raises(AP.PlanError) as e:
            _write(run)
        assert e.value.code == "REFERENCE_ASSET_MISSING"
        assert not (run / "generation").exists()
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(approved_reference_asset_ids=["bad"]))
        (run / "character" / "reference").mkdir()
        (run / "character" / "reference" / "bad.jpg").write_bytes(b"not a picture")
        with pytest.raises(AP.PlanError) as e:
            _write(run)
        assert e.value.code == "REFERENCE_NOT_AN_IMAGE"


def test_heritage_leads_the_identity_block_in_every_prompt():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(age_band="50-year-old",
                                       heritage_ethnicity="African American woman"))
        lock, _w = LK.build_picture_lock(run)
        assert lock["blocks"]["identity"].startswith(
            "Ada is a 50-year-old African American woman.")
        out = _write(run)
        for role in ("start", "end"):
            assert "Ada is a 50-year-old African American woman." in \
                Path(out[role]["prompt"]).read_text()


def test_bible_with_no_heritage_answer_passes_unchanged():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp)
        lock, _w = LK.build_picture_lock(run)
        assert lock["blocks"]["identity"].startswith("Ada (approved character ada")
        assert "heritage" not in lock["blocks"]["identity"].lower()


def test_intake_heritage_missing_from_the_bible_refuses():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, brief={"character_name": "Ada",
                                 "character_ethnicity": "African American woman"})
        with pytest.raises(LK.LockError) as e:
            LK.build_picture_lock(run)
        assert e.value.code == "IDENTITY_HERITAGE_DROPPED"
    with tempfile.TemporaryDirectory() as tmp:          # approval record holds it, bible differs
        run = _ready(tmp, bible=_bible(heritage_ethnicity="Hispanic woman"),
                     approval={"status": "approved", "bible_revision": 1,
                               "heritage_ethnicity": {"ada": "African American woman"}})
        with pytest.raises(LK.LockError) as e:
            LK.build_picture_lock(run)
        assert e.value.code == "IDENTITY_HERITAGE_DROPPED"
    with tempfile.TemporaryDirectory() as tmp:          # present word for word: passes
        run = _ready(tmp, bible=_bible(heritage_ethnicity="African American woman"),
                     brief={"character_name": "Ada",
                            "character_ethnicity": "African American woman"})
        assert LK.build_picture_lock(run)


def test_hair_line_never_says_photo_and_a_banned_word_outside_the_look_refuses():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(
            hair="style and length from the approved reference photo"))
        out = _write(run)
        text = Path(out["start"]["prompt"]).read_text().lower()
        assert "photo" not in text.replace("photoreal", "")
        assert "approved face reference" in text
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(hair="short grey curls like her photo"))
        lock, _w = LK.build_picture_lock(run)
        assert "photo" not in lock["blocks"]["identity"].lower()
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, bible=_bible(distinguishing_features="a photographic memory"))
        SW.write(run, 20, T.fake_call(), "still-writer-1")
        SW.check(run, T.fake_check(), "still-check-1", 20)
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "CLIENT_CONSTRAINT_VIOLATED" and "LOOK_BANNED_WORD" in str(e.value)
        assert not (run / "generation").exists()


def test_expression_rules_go_in_the_expression_block_and_bans_on_the_avoid_line():
    rules = ["lips together whenever Ada is in frame, no large smile"]
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, constraints={"expression_rules": rules,
                                       "required_identity_phrases": ["lips together"]})
        lock, _w = LK.build_picture_lock(run)
        assert "lips together whenever Ada is in frame" in lock["blocks"]["expression"]
        assert "smile" not in lock["blocks"]["expression"]
        assert "no large smile" in lock["blocks"]["negatives"]
        out = _write(run)
        assert "lips together whenever Ada is in frame" in Path(out["end"]["prompt"]).read_text()


def test_a_forbidden_word_in_a_prompt_refuses_before_any_file_is_written():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, constraints={"forbidden_people": ["daughter"],
                                       "forbidden_terms": ["doorway"]},
                     bible=_bible(distinguishing_features="her daughter in the doorway"))
        SW.write(run, 20, T.fake_call(), "still-writer-1")
        SW.check(run, T.fake_check(), "still-check-1", 20)
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "CLIENT_CONSTRAINT_VIOLATED"
        assert not (run / "generation").exists()


def test_a_green_screen_clip_gets_the_screen_block_and_a_plate_key():
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, constraints={"screens": {"1/start": "phone"}})
        out = _write(run)
        assert CC.SCREEN_BLOCK in Path(out["start"]["prompt"]).read_text()
        assert CC.SCREEN_BLOCK not in Path(out["end"]["prompt"]).read_text()
        assert _req(out, "start")["logical_key"] == "plate-seg-1-start"
        assert _req(out, "end")["logical_key"] == "keyframe-seg-1-end"


def test_lyric_plan_must_follow_the_approved_lyrics():
    lyr = {"lines": [{"line_id": "L1", "text": "I am awake"}]}
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp)
        SW.write(run, 20, T.fake_call(), "still-writer-1")      # parts exist before the lyrics
        SW.check(run, T.fake_check(), "still-check-1", 20)
        (run / "creative" / "lyrics.json").write_text(json.dumps(lyr))
        with pytest.raises(AP.PlanError) as e:
            AP.write_still_files(run, 1, delivered_s=20)
        assert e.value.code == "LYRIC_MAP_MISSING"
    with tempfile.TemporaryDirectory() as tmp:
        run = _ready(tmp, lyrics=lyr)
        with pytest.raises(SW.WriterError) as e:                # the writers need the map too
            SW.write(run, 20, T.fake_call(), "still-writer-1")
        assert e.value.code == "LYRIC_MAP_MISSING"


# --- a place may be used only as often as the client allows ----------------

def test_blueprint_with_two_pharmacy_beats_and_max_one_refuses():
    segs = AP.segments(30)
    world = T.TWO_PLACES
    beats = {"story_beats": [
        {"story_beat_id": "SB-01", "start_s": 0, "end_s": 10, "development": "Ada wakes",
         "change": "x", "intended_emotion": "calm"},
        {"story_beat_id": "SB-02", "start_s": 10, "end_s": 20, "development": "Ada waits at the window",
         "change": "y", "intended_emotion": "dread"},
        {"story_beat_id": "SB-03", "start_s": 20, "end_s": 30, "development": "Ada waits at the window",
         "change": "z", "intended_emotion": "dread"}]}
    world = dict(world, scenes=[
        {"scene_id": "SC-01", "location_id": "loc_kitchen_001", "action": "Ada wakes"},
        {"scene_id": "SC-02", "location_id": "loc_pharmacy_001", "action": "Ada waits at the window"},
        {"scene_id": "SC-03", "location_id": "loc_pharmacy_001", "action": "Ada waits at the window"}])
    assert AP.plan_locations(beats, world) == {1: "loc_kitchen_001", 2: "loc_pharmacy_001",
                                               3: "loc_pharmacy_001"}
    AP.still_plan(segs[1], beats, world, constraints={"max_clips_per_location":
                                                      {"loc_pharmacy_001": 2}})
    with pytest.raises(AP.PlanError) as e:
        AP.still_plan(segs[1], beats, world,
                      constraints={"max_clips_per_location": {"loc_pharmacy_001": 1}})
    assert e.value.code == "LOCATION_OVER_LIMIT"


def test_plan_keeps_clip_order_equal_to_lyric_order():
    from lyric_map import lyric_map as LM
    m = {"story_beats": [{"beat_id": "LB-%02d" % i, "lyric_ids": ["L%d" % i], "lyric_text": "t%d" % i,
                          "start_s": 10.0 * (i - 1) + 1, "end_s": 10.0 * (i - 1) + 5}
                         for i in range(1, 10)]}
    got = [AP.lyrics_in_window(s, m)["lyric_ids"] for s in AP.segments(90)]
    assert got == [["L%d" % i] for i in range(1, 10)]
