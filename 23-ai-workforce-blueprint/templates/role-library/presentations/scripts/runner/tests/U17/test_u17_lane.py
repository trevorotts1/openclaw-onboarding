"""U17: the video lane's clip, join, delivery record and done rule, with fake FFmpeg."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import unit_api  # noqa: E402


def clip_inputs(run_dir, number):
    return {
        "picture/slide-%03d" % number: run_dir / "renders" / ("slide-%03d.png" % number),
        "picture_check/slide-%03d" % number: run_dir / "checks" / ("picture-slide-%03d.json" % number),
        "script/slide-%03d" % number: run_dir / "speech" / ("slide-%03d.txt" % number),
        "voice/slide-%03d" % number: run_dir / "audio" / ("slide-%03d.mp3" % number),
    }


def join_inputs(run_dir, numbers):
    out = {}
    for number in numbers:
        out["clip/slide-%03d" % number] = run_dir / "clips" / ("slide-%03d.mp4" % number)
        out["voice/slide-%03d" % number] = run_dir / "audio" / ("slide-%03d.mp3" % number)
    return out


def part_leftovers(folder):
    return [p.name for p in Path(folder).glob(".part-*")]


# --- clip/slide-NNN -----------------------------------------------------------------------------

def test_clip_unit_makes_one_clip_with_ffmpeg(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=2)
    H.seed_prereqs(run_dir, 2)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch,
                                 durations={"slide-002.mp3": 4.5}, audio_duration=2.0)
    unit = H.unit_named(run_dir, "clip/slide-002")
    result, _lines = H.run_unit(unit, run_dir, inputs=clip_inputs(run_dir, 2))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    clip = run_dir / "clips" / "slide-002.mp4"
    assert clip.is_file() and clip.stat().st_size > 0
    events = fake.events()
    assert [e["event"] for e in events] == ["clip_start", "clip_end"]
    assert events[0]["slide"] == "002"
    assert part_leftovers(run_dir / "clips") == []


def test_clip_uses_the_voice_length_for_its_duration(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=1)
    H.seed_prereqs(run_dir, 1)
    # clip render receives -t <voice length>; the fake program records its arguments.
    seen = {}

    def program(argv):
        args = [str(a) for a in argv]
        seen["argv"] = args
        if "ffprobe" in Path(args[0]).name:
            return type("R", (), {"returncode": 0, "stdout": "7.5\n", "stderr": ""})()
        Path(args[-1]).write_bytes(H.MP4)
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    unit = H.unit_named(run_dir, "clip/slide-001")
    result, _lines = H.run_unit(unit, run_dir, inputs=clip_inputs(run_dir, 1), run_program=program)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert "-t" in seen["argv"] and seen["argv"][seen["argv"].index("-t") + 1] == "7.500"
    assert "zoompan" in seen["argv"][seen["argv"].index("-vf") + 1]


def test_clip_failure_is_plain_and_leaves_no_part(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=2)
    H.seed_prereqs(run_dir, 2)
    H.install_fake_ffmpeg(tmp_path, monkeypatch, clip_fail_slide="001")
    unit = H.unit_named(run_dir, "clip/slide-001")
    result, _lines = H.run_unit(unit, run_dir, inputs=clip_inputs(run_dir, 1))
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert "slide 1" in result.reason
    assert not (run_dir / "clips" / "slide-001.mp4").exists()
    assert part_leftovers(run_dir / "clips") == []


def test_clip_missing_input_fails_plainly(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=1)
    H.seed_prereqs(run_dir, 1)
    H.install_fake_ffmpeg(tmp_path, monkeypatch)
    (run_dir / "audio" / "slide-001.mp3").unlink()
    unit = H.unit_named(run_dir, "clip/slide-001")
    result, _lines = H.run_unit(unit, run_dir, inputs=clip_inputs(run_dir, 1))
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert not (run_dir / "clips" / "slide-001.mp4").exists()


# --- join/deck ----------------------------------------------------------------------------------

def prepared_for_join(tmp_path, monkeypatch, **state):
    run_dir = H.make_run(tmp_path, count=2)
    H.seed_prereqs(run_dir, 2)
    (run_dir / "clips").mkdir(parents=True, exist_ok=True)
    for number in (1, 2):
        (run_dir / "clips" / ("slide-%03d.mp4" % number)).write_bytes(H.MP4)
    options = {"durations": {"slide-001.mp3": 3.5, "slide-002.mp3": 2.5}, "final_duration": 6.0}
    options.update(state)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch, **options)
    return run_dir, fake


def test_join_makes_the_video_timing_track_and_delivery_file(tmp_path, monkeypatch):
    run_dir, fake = prepared_for_join(tmp_path, monkeypatch)
    unit = H.unit_named(run_dir, "join/deck")
    result, _lines = H.run_unit(unit, run_dir, inputs=join_inputs(run_dir, (1, 2)))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    video = run_dir / "delivery" / "deck-WEBINAR.mp4"
    assert video.is_file() and video.stat().st_size > 0
    timing = json.loads((run_dir / "clips" / "video-timing.json").read_text(encoding="utf-8"))
    assert timing["n_slides"] == 2 and timing["total_audio_sec"] == 6.0
    assert timing["deck_slug"] == "run-1"
    assert [t["slide"] for t in timing["timing"]] == [1, 2]
    assert [t["audio_start"] for t in timing["timing"]] == [0.0, 3.5]
    assert [t["duration"] for t in timing["timing"]] == [3.5, 2.5]
    assert [e["event"] for e in fake.events() if e["event"].startswith("join")] == ["join_start", "join_end"]
    assert part_leftovers(run_dir / "delivery") == []
    assert H.video.verify(run_dir, ["video"]) == []
    assert H.video.verify(run_dir, ["deck"]) == []


def test_join_fails_plainly_when_ffmpeg_fails(tmp_path, monkeypatch):
    run_dir, _fake = prepared_for_join(tmp_path, monkeypatch, join_fail=True)
    unit = H.unit_named(run_dir, "join/deck")
    result, _lines = H.run_unit(unit, run_dir, inputs=join_inputs(run_dir, (1, 2)))
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert not (run_dir / "delivery" / "deck-WEBINAR.mp4").exists()
    assert part_leftovers(run_dir / "delivery") == []


@pytest.mark.parametrize("state, word", [
    ({"final_duration": 3.0}, "length"),
    ({"final_width": 1280}, "shape"),
    ({"has_audio": False}, "sound"),
    ({"probe_fail": True}, "read"),
    ({"decode_fail": True}, "play"),
])
def test_join_checks_the_output_against_the_done_rule(tmp_path, monkeypatch, state, word):
    run_dir, _fake = prepared_for_join(tmp_path, monkeypatch, **state)
    unit = H.unit_named(run_dir, "join/deck")
    result, _lines = H.run_unit(unit, run_dir, inputs=join_inputs(run_dir, (1, 2)))
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert word in result.reason.lower(), result.reason
    assert not (run_dir / "delivery" / "deck-WEBINAR.mp4").exists()
    assert part_leftovers(run_dir / "delivery") == []


# --- R53 done rule: verify ----------------------------------------------------------------------

def test_verify_video_done_rule(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=2)
    good = {"has_video": True, "has_audio": True, "duration": 6.0,
            "width": 1920, "height": 1080, "size_bytes": 64}
    monkeypatch.setattr(H.video, "probe_video", lambda path: dict(good))
    monkeypatch.setattr(H.video, "decode_problem", lambda path: None)

    # missing video
    problems = H.video.verify(run_dir, ["video"])
    assert len(problems) == 1 and problems[0]["lane"] == "video"
    assert problems[0]["unit"] == "join/deck" and "missing" in problems[0]["reason"]

    video = run_dir / "delivery" / "deck-WEBINAR.mp4"
    video.write_bytes(H.MP4)
    assert H.video.verify(run_dir, ["video"])[0]["reason"] == "the video's voice length is not recorded"

    (run_dir / "clips").mkdir(parents=True, exist_ok=True)
    (run_dir / "clips" / "video-timing.json").write_text(
        json.dumps({"total_audio_sec": 6.0, "timing": []}), encoding="utf-8")
    assert H.video.verify(run_dir, ["video"]) == []

    monkeypatch.setattr(H.video, "decode_problem", lambda path: "the video does not play")
    assert H.video.verify(run_dir, ["video"])[0]["reason"] == "the video does not play"
    monkeypatch.setattr(H.video, "decode_problem", lambda path: None)

    monkeypatch.setattr(H.video, "probe_video", lambda path: dict(good, duration=12.0))
    assert "length" in H.video.verify(run_dir, ["video"])[0]["reason"]
    monkeypatch.setattr(H.video, "probe_video", lambda path: dict(good, width=1280))
    assert "shape" in H.video.verify(run_dir, ["video"])[0]["reason"]
    monkeypatch.setattr(H.video, "probe_video", lambda path: dict(good, has_audio=False))
    assert "sound" in H.video.verify(run_dir, ["video"])[0]["reason"]
    monkeypatch.setattr(H.video, "probe_video", lambda path: dict(good))


# --- upload/video: 02 R52 delivery record -------------------------------------------------------

def prepared_video(tmp_path):
    run_dir = H.make_run(tmp_path, count=1)
    video = run_dir / "delivery" / "deck-WEBINAR.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(H.MP4)
    return run_dir, video


def test_upload_records_the_delivery_receipt_when_no_media_library_is_connected(tmp_path, monkeypatch):
    run_dir, video = prepared_video(tmp_path)
    monkeypatch.setattr(H.video, "_media_connected", lambda: False)
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    text = (run_dir / "delivery" / "video-upload.json").read_text(encoding="utf-8")
    receipt = json.loads(text)
    assert receipt["lane"] == "video"
    assert receipt["files"] == [{"what": "Video", "file": "delivery/deck-WEBINAR.mp4",
                                "bytes": len(H.MP4)}]
    assert receipt["sent"] == []
    assert receipt["notes"] and all(isinstance(note, str) and note.strip() for note in receipt["notes"])
    assert "delivery folder" in receipt["notes"][0]
    assert str(run_dir) not in text


def test_upload_sends_to_the_media_library_when_connected(tmp_path, monkeypatch):
    run_dir, video = prepared_video(tmp_path)
    calls = []

    def fake_upload(path, root, slug):
        calls.append((Path(path), Path(root), slug))
        return {"ghl_media_id": "media-7", "ghl_url": "https://media.example.test/v.mp4"}

    monkeypatch.setattr(H.video, "_media_connected", lambda: True)
    monkeypatch.setattr(H.video.bwv, "upload_webinar", fake_upload)
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    receipt = json.loads((run_dir / "delivery" / "video-upload.json").read_text(encoding="utf-8"))
    assert calls == [(video, run_dir, "run-1")]
    assert len(receipt["sent"]) == 1
    sent = receipt["sent"][0]
    assert sent["to"] == "media_library" and sent["id"] == "media-7" and sent["t"]
    assert receipt["ghl_url"] == "https://media.example.test/v.mp4"
    assert receipt["deck_slug"] == "run-1"


def test_upload_reuses_a_video_already_in_the_library_after_a_lost_answer(tmp_path, monkeypatch):
    """The upload landed but its answer was lost: the next try finds it in the library and sends nothing again."""
    run_dir, video = prepared_video(tmp_path)
    calls = []

    def lost(path, root, slug):
        calls.append(Path(path))
        raise RuntimeError("the upload answer was lost on its way back")

    import ghl_media
    listing = {"http": 200, "data": [{"name": "run-1-WEBINAR.mp4", "fileId": "media-7",
                                       "url": "https://media.example.test/v.mp4", "size": len(H.MP4)}]}
    monkeypatch.setattr(H.video, "_media_connected", lambda: True)
    monkeypatch.setattr(H.video.bwv, "upload_webinar", lost)
    monkeypatch.setattr(ghl_media, "resolve_location_id", lambda: "place-1")
    monkeypatch.setattr(ghl_media, "resolve_location_pit", lambda: "a pretend token")
    monkeypatch.setattr(ghl_media, "list_media", lambda *args, **kwargs: listing)
    unit = H.unit_named(run_dir, "upload/video")
    first, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(first, unit_api.Failed) and len(calls) == 1
    assert not (run_dir / "delivery" / "video-upload.json").exists()
    again, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(again, unit_api.Done), getattr(again, "reason", again)
    assert len(calls) == 1, "the same video was not uploaded a second time"
    receipt = json.loads((run_dir / "delivery" / "video-upload.json").read_text(encoding="utf-8"))
    assert receipt["ghl_url"] == "https://media.example.test/v.mp4"
    assert receipt["ghl_media_id"] == "media-7"
    assert receipt["sent"][0]["to"] == "media_library" and receipt["sent"][0]["id"] == "media-7"


def test_upload_does_not_reuse_a_library_copy_of_another_size(tmp_path, monkeypatch):
    """A different video with the same library name is uploaded, not taken for this one."""
    run_dir, video = prepared_video(tmp_path)
    calls = []

    def fake_upload(path, root, slug):
        calls.append(Path(path))
        return {"ghl_media_id": "media-8", "ghl_url": "https://media.example.test/v8.mp4"}

    import ghl_media
    listing = {"http": 200, "data": [{"name": "run-1-WEBINAR.mp4", "fileId": "media-7",
                                       "url": "https://media.example.test/v.mp4", "size": len(H.MP4) + 99}]}
    monkeypatch.setattr(H.video, "_media_connected", lambda: True)
    monkeypatch.setattr(H.video.bwv, "upload_webinar", fake_upload)
    monkeypatch.setattr(ghl_media, "resolve_location_id", lambda: "place-1")
    monkeypatch.setattr(ghl_media, "resolve_location_pit", lambda: "a pretend token")
    monkeypatch.setattr(ghl_media, "list_media", lambda *args, **kwargs: listing)
    (run_dir / "delivery" / ".video-upload-intent.json").write_text(
        json.dumps({"name": "run-1-WEBINAR.mp4", "sha": H.video._sha256_of(video)}), encoding="utf-8")
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(calls) == 1
    receipt = json.loads((run_dir / "delivery" / "video-upload.json").read_text(encoding="utf-8"))
    assert receipt["ghl_media_id"] == "media-8"


def test_upload_failure_is_plain_and_retryable(tmp_path, monkeypatch):
    run_dir, video = prepared_video(tmp_path)

    def broken(path, root, slug):
        raise RuntimeError("boom /secret/computer/path key=not-real")

    monkeypatch.setattr(H.video, "_media_connected", lambda: True)
    monkeypatch.setattr(H.video.bwv, "upload_webinar", broken)
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert "media library" in result.reason.lower()
    assert "boom" not in result.reason and "secret" not in result.reason
    assert not (run_dir / "delivery" / "video-upload.json").exists()


def test_upload_without_a_confirmed_link_fails_plainly(tmp_path, monkeypatch):
    run_dir, video = prepared_video(tmp_path)
    monkeypatch.setattr(H.video, "_media_connected", lambda: True)
    monkeypatch.setattr(H.video.bwv, "upload_webinar", lambda path, root, slug: {"ghl_media_id": "x"})
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": video})
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)
    assert "confirm" in result.reason.lower()


def test_upload_missing_video_fails_plainly(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=1)
    H.install_fake_ffmpeg(tmp_path, monkeypatch)
    unit = H.unit_named(run_dir, "upload/video")
    result, _lines = H.run_unit(unit, run_dir, inputs={"join/deck": run_dir / "delivery" / "deck-WEBINAR.mp4"})
    assert isinstance(result, unit_api.Failed)
    H.plain(result.reason)


# --- the run's slug and a plain-words / R61 source check ---------------------------------------

def test_deck_slug_matches_the_pages_lane_reading(tmp_path):
    run_dir = H.make_run(tmp_path, count=1, asked=("video",))
    assert H.video._deck_slug(run_dir) == "run-1"
    intake = json.loads((run_dir / "plan" / "intake.json").read_text(encoding="utf-8"))
    intake["deck_slug"] = "My Deck!"
    (run_dir / "plan" / "intake.json").write_text(json.dumps(intake), encoding="utf-8")
    assert H.video._deck_slug(run_dir) == "my-deck"


def test_video_lane_source_has_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner" / "lanes" / "video.py").read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "opus-chain", "nano-banana", "gpt-image", "sunburst",
                  "flare", "happywan", "2,500", "64,000", "standard_cap", "/volumes/", "/users/",
                  "blackceo", "trevor"):
        assert token not in low, token
    assert not re.search(r"\$\d", source)
