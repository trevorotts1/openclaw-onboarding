"""U17: the VSL page defaults to yes when the person is selling (R33), and reads the video lane's files."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
import vsl_builder as vb  # noqa: E402

VALID_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42\x00\x00\x00\x08free"


def test_vsl_page_defaults_to_yes_when_the_person_is_selling():
    assert vb.resolve_vsl_gate({"goal": "buy_offer"})["decision"] == "build"
    assert vb.resolve_vsl_gate({"goal": "Buy my offer"})["decision"] == "build"
    assert vb.resolve_vsl_gate({"intake": {"goal": "buy_offer"}})["decision"] == "build"
    assert vb.resolve_vsl_gate({"deck_brief": {"CTA_ACTION": "Buy my offer"}})["decision"] == "build"
    assert vb.resolve_vsl_gate({"goal": "buy_offer", "pre_presentation_capture": {}})["decision"] == "build"


def test_vsl_page_still_defers_when_the_person_is_not_selling():
    for goal in ("book_call", "sign_up", "just_learn", "something_else"):
        assert vb.resolve_vsl_gate({"goal": goal})["decision"] == "defer", goal
    assert vb.resolve_vsl_gate({})["decision"] == "defer"


def test_explicit_answers_and_the_waiver_discipline_are_unchanged():
    assert vb.resolve_vsl_gate({"goal": "book_call", "WANT_VSL_PAGE": "yes"})["decision"] == "build"
    waived = vb.resolve_vsl_gate({"goal": "buy_offer", "WANT_VSL_PAGE": "no",
                                  "VSL_PAGE_DECLINED_REASON": "No gated video page for us."})
    assert waived["decision"] == "waived"
    assert waived["quote"] == "No gated video page for us."
    fail = vb.resolve_vsl_gate({"goal": "buy_offer", "WANT_VSL_PAGE": "no"})
    assert fail["decision"] == "fail_closed" and vb.AF_WAIVER_MISSING in fail["detail"]
    assert vb.resolve_vsl_gate({"goal": "buy_offer", "WANT_VSL_PAGE": "maybe"})["decision"] == "fail_closed"


def test_vsl_builder_reads_the_video_lanes_delivery_files(tmp_path):
    run_dir = tmp_path / "run"
    delivery = run_dir / "delivery"
    delivery.mkdir(parents=True)
    video = delivery / "deck-WEBINAR.mp4"
    video.write_bytes(VALID_MP4)
    (run_dir / "clips").mkdir()
    (run_dir / "clips" / "video-timing.json").write_text(json.dumps({
        "total_audio_sec": 1200.0,
        "timing": [{"slide": 1, "audio_start": 0.0}, {"slide": 2, "audio_start": 330.0}],
    }), encoding="utf-8")
    (delivery / "video-upload.json").write_text(json.dumps({
        "lane": "video", "deck_slug": "run-1",
        "ghl_url": "https://media.example.test/v.webm", "ghl_media_id": "media-7",
        "files": [{"what": "Video", "file": "delivery/deck-WEBINAR.mp4", "bytes": len(VALID_MP4)}],
        "sent": [], "notes": [],
    }), encoding="utf-8")

    assert vb.resolve_video_artifact(run_dir, "run-1") == video
    assert vb.verify_video_dependency(run_dir, "run-1") == video
    assert vb.resolve_gate_timestamp(run_dir)["seconds"] == 330.0
    url, warn = vb.resolve_video_ghl_url(run_dir, "run-1")
    assert url == "https://media.example.test/v.webm" and warn is None
    url, warn = vb.resolve_video_ghl_url(run_dir, "some-other-deck")
    assert warn is not None


def test_vsl_builder_keeps_the_old_engine_paths_as_fallback(tmp_path):
    run_dir = tmp_path / "run"
    old = run_dir / "working" / "delivery" / "acme-q1-WEBINAR.mp4"
    old.parent.mkdir(parents=True)
    old.write_bytes(VALID_MP4)
    checkpoints = run_dir / "working" / "checkpoints"
    checkpoints.mkdir(parents=True)
    (checkpoints / "webinar_timing.json").write_text(json.dumps({
        "total_audio_sec": 1200.0,
        "timing": [{"slide": 1, "audio_start": 300.0}],
    }), encoding="utf-8")
    (checkpoints / "media_library.json").write_text(json.dumps({
        "webinar_mp4": {"ghl_url": "https://media.example.test/old.mp4", "deck_slug": "acme-q1"},
    }), encoding="utf-8")

    assert vb.resolve_video_artifact(run_dir, "acme-q1") == old
    assert vb.resolve_gate_timestamp(run_dir)["seconds"] == 300.0
    url, warn = vb.resolve_video_ghl_url(run_dir, "acme-q1")
    assert url == "https://media.example.test/old.mp4" and warn is None
