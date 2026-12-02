#!/usr/bin/env python3
"""agnes_plan tests (BUILD-PLAN W1-agnes-core-U4).

Run: python3 -m pytest -q scripts/core/agnes_plan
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
sys.path.insert(0, os.path.dirname(HERE))

import agnes_plan as AP  # noqa: E402


def _refuses(fn, *args):
    """The code fn() refused with, or an AssertionError if it did not refuse."""
    try:
        fn(*args)
    except AP.PlanError as exc:
        return exc.code
    raise AssertionError("%r did not refuse %r" % (fn.__name__, (args,)))


# --- segments: fixed 10-second windows over the delivered length (SPEC A5.1)
def test_segment_counts():
    for d, n in ((28, 3), (88, 9), (58, 6), (298, 30), (30, 3), (10, 1), (1, 1)):
        segs = AP.segments(d)
        assert len(segs) == n, (d, len(segs), n)
        assert [s["index"] for s in segs] == list(range(1, n + 1))
        assert segs[0]["start_s"] == 0
        assert segs[-1]["end_s"] == d
        assert segs[-1]["start_s"] == (n - 1) * AP.SEGMENT_S
        for i in range(n - 1):
            assert segs[i]["end_s"] == segs[i + 1]["start_s"], segs
        assert all(s["end_s"] - s["start_s"] <= AP.SEGMENT_S for s in segs)
        assert all(s["end_s"] - s["start_s"] > 0 for s in segs)


def test_segment_counts_match_the_spec_examples():
    # SPEC A5.1: 90 s chosen -> D = 88 -> 9 clips; 30 -> 3; 60 -> 6; 5 min -> 30.
    assert len(AP.segments(88)) == 9
    assert len(AP.segments(28)) == 3
    assert len(AP.segments(58)) == 6
    assert len(AP.segments(298)) == 30


def test_length_cap_refuses_past_five_minutes():
    for d in (418, 300, 299):
        assert _refuses(AP.segments, d) == "AGNES_LENGTH_CAP", d
    for bad in (0, -5, "298", None, True):
        assert _refuses(AP.segments, bad) == "AGNES_PLAN_INPUT", bad


# --- lip-sync cutaways land on the segment that covers them (SPEC A5.1)
def test_cutaway_maps_onto_its_segment():
    segs = AP.segments(88)
    rows = AP.lipsync_cutaways(segs, [{"start_s": 23.0, "duration_s": 4.5}])
    assert rows == [{"start_s": 23.0, "end_s": 27.5, "segment_index": 3}], rows


def test_cutaway_edges_and_order():
    segs = AP.segments(88)
    rows = AP.lipsync_cutaways(segs, [
        {"start_s": 0.0, "end_s": 3.0},
        {"start_s": 19.999, "duration_s": 4.5},
        {"start_s": 20.0, "end_s": 24.5},
        {"start_s": 87.5, "duration_s": 0.5},
    ])
    assert [r["segment_index"] for r in rows] == [1, 2, 3, 9], rows
    assert abs(rows[1]["end_s"] - 24.499) < 1e-9, rows[1]


def test_cutaway_refuses_what_it_cannot_map():
    segs = AP.segments(88)
    assert _refuses(AP.lipsync_cutaways, [], [{"start_s": 0, "end_s": 1}])
    assert _refuses(AP.lipsync_cutaways, segs, [{"start_s": 120.0, "duration_s": 1}])
    assert _refuses(AP.lipsync_cutaways, segs, [{"duration_s": 1}])
    assert _refuses(AP.lipsync_cutaways, segs, [{"start_s": 5.0, "end_s": 1.0}])


# --- quota need (SPEC A5.2/A5.3)
def test_need_one_shape_and_both_shapes():
    segs = AP.segments(298)
    one = AP.need(segs, ["cartoon"])
    assert one == {"video_seconds": 300, "images": 60,
                   "allowance_seconds": 450}, one
    both = AP.need(segs, ["drawn", "real"])
    assert both["video_seconds"] == 600 and both["images"] == 120, both
    assert both["allowance_seconds"] == 900, both


def test_need_for_a_90_second_card_is_90_seconds():
    # U7 prints "Agnes video time: about N of your 500 seconds today" from this.
    assert AP.need(AP.segments(88), ["cartoon"])["video_seconds"] == 90
    assert AP.need(AP.segments(88), ["cartoon"])["allowance_seconds"] == 135
    # A bare clip count is accepted too.
    assert AP.need(9, ["cartoon"])["video_seconds"] == 90


def test_need_counts_two_images_per_clip():
    # Trevor 2026-12-01: a start AND an end picture for every clip.
    assert AP.FRAMES_PER_CLIP == 2
    assert AP.need(AP.segments(88), ["cartoon"])["images"] == 18   # 9 clips
    assert AP.need(AP.segments(100), ["cartoon"])["images"] == 20  # 10 clips
    assert AP.need(10, ["cartoon"])["images"] == 20
    assert AP.need(10, ["a", "b"])["images"] == 40
    # a start-only model is priced at one picture per clip, on request
    assert AP.need(10, ["cartoon"], frames_per_clip=1)["images"] == 10


# --- the segment prompt (trial A structure)
FIXTURE = {
    "story_beats": [
        {"story_beat_id": "BASELINE", "start_s": 0.0, "end_s": 5.0,
         "development": "she opens the laptop and starts the same old routine",
         "change": "she settles into the tired routine that never works",
         "intended_emotion": "weary recognition"},
        {"story_beat_id": "PAIN_BUILD", "start_s": 5.0, "end_s": 10.0,
         "development": "the routine fails again in front of her",
         "change": "she pushes back from the desk, hands flat on it",
         "intended_emotion": "rising frustration"},
    ],
}
BIBLES = {
    "character": "Maya, 34, curly dark hair, yellow jacket over a white tee, "
                 "jeans, white sneakers; open, tired, determined.",
    "style": "2D hand-painted cartoon, bold outline, flat warm palette of "
             "mustard, teal and cream, soft painterly shading.",
}


def test_video_prompt_carries_ten_per_second_rows_and_the_no_text_block():
    segs = AP.segments(30)
    prompt, count = AP.video_prompt(segs[0], FIXTURE, BIBLES)
    assert count == len(prompt) and count > 0
    rows = [ln for ln in prompt.splitlines() if ln.startswith("second ")]
    assert len(rows) == 10, len(rows)
    assert AP.NO_TEXT_BLOCK in prompt
    for channel in AP.CHANNELS:
        assert "%s:" % channel in rows[0], channel
    # the second-by-second direction comes from the blueprint's own beats
    assert "[BASELINE]" in rows[0] and "[BASELINE]" in rows[4]
    assert "[PAIN_BUILD]" in rows[5] and "[PAIN_BUILD]" in rows[9]
    assert "she pushes back from the desk" in rows[5]
    assert "rising frustration" in prompt
    for heading in ("CHARACTER BIBLE", "STYLE BIBLE", "FRAMING", "SETTING",
                    "PHYSICS", "CONTINUITY", "TEXT BAN", "PALETTE",
                    "EXPRESSION LIBRARY", "SELF-CHECK BEFORE FINISHING"):
        assert heading in prompt, heading


def test_video_prompt_trims_the_last_segment_rows():
    segs = AP.segments(28)
    prompt, _ = AP.video_prompt(segs[2], FIXTURE, BIBLES)
    rows = [ln for ln in prompt.splitlines() if ln.startswith("second ")]
    assert len(rows) == 8, len(rows)   # 20-28 s


def test_video_prompt_refuses_what_it_cannot_build():
    segs = AP.segments(30)
    assert _refuses(AP.video_prompt, segs[0], {"story_beats": []}, BIBLES)
    assert _refuses(AP.video_prompt, segs[0], FIXTURE, {"character": "x"})
    assert _refuses(AP.video_prompt, segs[0], FIXTURE, "not a bible")
    assert _refuses(AP.video_prompt, {"start_s": 0.0}, FIXTURE, BIBLES)


# --- the lip-sync close-up (SPEC A7)
def test_closeup_prompt_has_the_no_teeth_rule():
    p = AP.closeup_prompt("A tired mother in her thirties, curly brown hair")
    assert "no teeth" in p
    assert AP.NO_TEXT_BLOCK in p
    assert "front-facing" in p and "three-quarter" in p
    assert "never profile" in p
    assert "no shadow across the mouth" in p
    assert "nothing over the mouth" in p
    assert p.startswith("A tired mother in her thirties, curly brown hair")
    assert _refuses(AP.closeup_prompt, "   ")
    assert _refuses(AP.closeup_prompt, None)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("agnes_plan self-check: all passed")


def test_video_prompt_names_last_frame():
    prompt, _ = AP.video_prompt(AP.segments(30)[0], FIXTURE, BIBLES)
    assert "last_frame is the approved END still" in prompt
    assert "first_frame is the approved START still" in prompt
    assert "lands on last_frame exactly" in prompt
    assert "the last frame matches last_frame" in prompt


def test_still_plan_has_a_start_and_an_end_picture():
    seg = AP.segments(30)[0]
    plan = AP.still_plan(seg, FIXTURE)
    assert set(plan) == {"start", "end"}
    assert plan["start"]["story_beat_id"] == "BASELINE"
    assert plan["end"]["story_beat_id"] == "PAIN_BUILD"
    assert plan["end"]["t_s"] == 9.5
    assert plan["start"]["action"] != plan["end"]["action"]


def test_still_prompts_start_and_end_in_band():
    import json
    seg = AP.segments(30)[0]
    big = "The kitchen light is warm and low, and the room is quiet. " * 320
    lock = {"version": 1, "blocks": {"look": big, "identity": BIBLES["character"]}}
    out = AP.still_prompts(seg, FIXTURE, lock)
    man = json.load(open(os.path.join(
        HERE, "..", "..", "..", "references", "prompt-templates",
        "manifest.json")))["frame_roles"]
    assert set(out) == {"start", "end"}
    for role in ("start", "end"):
        assert 19000 <= out[role]["chars"] <= 20000, out[role]["chars"]
        assert man[role] in out[role]["prompt"]
        assert out[role]["stamp"]["frame_role"] == role
    assert out["start"]["prompt"] != out["end"]["prompt"]
    # a thin lock refuses by name and is never padded
    try:
        AP.still_prompts(seg, FIXTURE, {"blocks": {"look": "x"}})
    except Exception as exc:
        assert getattr(exc, "code", "") == "PICTURE_PROMPT_BELOW_FLOOR"
    else:
        raise AssertionError("a thin prompt was not refused")


# --- Trevor 2026-12-01: both frames of one clip use ONE place --------------
WORLD_2 = {"scenes": [
    {"scene_id": "SC-01", "location_id": "kitchen", "action": "she wakes in the armchair"},
    {"scene_id": "SC-02", "location_id": "pharmacy", "action": "she waits at the window"}]}
BLUEPRINT_2 = {"story_beats": [
    {"story_beat_id": "SB-01", "start_s": 0.0, "end_s": 23.0, "development": "she wakes",
     "change": "tired", "intended_emotion": "weary"},
    {"story_beat_id": "SB-02", "start_s": 23.0, "end_s": 40.0, "development": "she waits",
     "change": "frozen", "intended_emotion": "numb"}]}


def test_still_plan_puts_both_frames_in_the_dominant_place():
    segs = AP.segments(40)
    # clip 3 (20-30 s): 3 s in the kitchen, 7 s at the pharmacy -> the pharmacy
    plan = AP.still_plan(segs[2], BLUEPRINT_2, WORLD_2)
    assert plan["start"]["location_id"] == plan["end"]["location_id"] == "pharmacy"
    assert (plan["start"]["t_s"], plan["end"]["t_s"]) == (23.0, 29.5)
    assert plan["start"]["story_beat_id"] == plan["end"]["story_beat_id"] == "SB-02"
    # clips wholly inside a place keep their own first second and a step before the end
    plan = AP.still_plan(segs[0], BLUEPRINT_2, WORLD_2)
    assert (plan["start"]["t_s"], plan["end"]["t_s"]) == (0.0, 9.5)
    assert plan["end"]["location_id"] == "kitchen"
    # no world: the plan is what it always was
    assert "location_id" not in AP.still_plan(segs[2], BLUEPRINT_2)["start"]


def test_dominant_place_tie_goes_to_the_earlier_place():
    segs = AP.segments(40)
    tie = {"story_beats": [dict(BLUEPRINT_2["story_beats"][0], end_s=25.0),
                           dict(BLUEPRINT_2["story_beats"][1], start_s=25.0)]}
    assert AP.dominant_place(segs[2], tie, WORLD_2)[0] == "kitchen"
