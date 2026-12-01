"""Trevor 2026-12-01: every Agnes clip has a START and an END picture.

10 clips = 20 pictures; a 90 s ad = 9 clips = 18 pictures. `next` hands out two
keyframe jobs per segment, holds a clip back until both pictures and links
exist, and writes the request with first_frame AND last_frame.

Run: python3 -m pytest -q scripts/core/intake_preflight/test_agnes_two_pictures.py
"""
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from test_factory_method_agnes import (  # noqa: E402
    make_run, next_env, seed_agnes_pictures, method)


def test_keyframes_stage_hands_out_two_jobs_per_clip():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "image-keyframes", agnes="yes", method=method(),
                       progress={"clips_total": 6, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        proc, doc = next_env(run)
        agnes = doc["data"]["agnes"]
        jobs = agnes["keyframe_jobs"]
        assert proc.returncode == 0, doc
        assert agnes["frames_per_clip"] == 2 and agnes["images_total"] == 12
        assert len(jobs) == 12
        assert [(j["segment"], j["role"]) for j in jobs[:4]] == [
            (1, "start"), (1, "end"), (2, "start"), (2, "end")]
        assert all("{SEGMENT}" not in j["command"] and "{ROLE}" not in j["command"]
                   for j in jobs)
        assert "keyframe-seg-1-end" in jobs[1]["command"]


def test_a_clip_with_no_end_picture_is_held_back_by_name():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                       storyboard="approved",
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        for end in (run / "generation" / "segments").glob("segment-*/keyframe-seg-*-end.png"):
            end.unlink()
        proc, doc = next_env(run)
        assert doc["outcome"] == "waiting", doc
        assert doc["reason_code"] == "agnes-end-still-missing", doc


def test_a_picture_with_no_web_link_is_held_back_by_name():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                       storyboard="approved",
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        (run / "control" / "agnes-frame-urls.json").write_text("{}")
        proc, doc = next_env(run)
        assert doc["reason_code"] == "AGNES_FRAME_URL_MISSING", doc


def test_the_segment_request_carries_first_frame_and_last_frame():
    with tempfile.TemporaryDirectory(prefix="agnes-two-pics-") as tmp:
        run = make_run(Path(tmp), "video-generation", agnes="yes", method=method(),
                       storyboard="approved",
                       progress={"clips_total": 3, "clips_done": 0, "in_flight": 0,
                                 "waiting_reason": None})
        proc, doc = next_env(run)
        assert doc["outcome"] == "ok", doc
        jobs = doc["data"]["agnes"]["segment_jobs"]
        assert [j["segment"] for j in jobs] == [1, 2, 3]
        req = json.loads(Path(jobs[1]["request"]).read_text())
        assert req["first_frame"].endswith("seg-2-start.png")
        assert req["last_frame"].endswith("seg-2-end.png")
        assert req["frame_bindings"]["first_frame"]["role"] == "start"
        assert req["frame_bindings"]["last_frame"]["role"] == "end"
        assert len(req["frame_bindings"]["last_frame"]["sha256"]) == 64
