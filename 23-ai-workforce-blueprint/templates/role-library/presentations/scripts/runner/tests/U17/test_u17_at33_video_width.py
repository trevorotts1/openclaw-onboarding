"""U17-AT33: every clip runs at once up to the machine's cores and safe width, and the join waits for the last clip."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

import harness as H  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.runner import Runner  # noqa: E402


def fake_cores(monkeypatch, count):
    monkeypatch.setattr(H.video.hardware_budget, "cached_snapshot", lambda: {"cores": count})


def run_video(run_dir, guard):
    runner = Runner(run_dir, modules=[H.video], writer=None, provider_limit=500,
                    safe_width=guard, money=0.0, tick_seconds=0.01, idle_seconds=0.01,
                    warn=lambda line: None)
    return runner.run()


def indexes(lines, event, prefix):
    return [i for i, line in enumerate(lines)
            if line["event"] == event and str(line.get("unit", "")).startswith(prefix)]


def test_at33_wide_machine_all_30_clips_in_flight_together_and_join_waits(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=30)
    H.seed_prereqs(run_dir, 30)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch, audio_duration=2.0,
                                 final_duration=60.0, clip_sleep=1.0)
    fake_cores(monkeypatch, 32)
    guard = H.Guard(capacity=1000)

    summary = run_video(run_dir, guard)
    assert summary["state"] == "done", summary
    assert summary["units"] == 32 and summary["done"] == 32

    lines = H.read_ledger(run_dir)
    started = indexes(lines, "started", "clip/")
    done = indexes(lines, "done", "clip/")
    assert len(started) == 30 and len(done) == 30
    assert max(started) < min(done), "all 30 clip units must be started before any clip finishes"

    events = fake.events()
    assert sum(1 for e in events if e.get("event") == "clip_start") == 30
    assert H.clip_max_active(events) == 30, "all 30 FFmpeg clips must run at the same moment"

    join_started = indexes(lines, "started", "join/")
    join_done = indexes(lines, "done", "join/")
    assert len(join_started) == 1 and len(join_done) == 1
    assert join_started[0] > max(done), "the join must not start before the last clip lands"
    assert join_started[0] > done[-1]
    join_events = [e for e in events if e.get("event") in ("join_start", "clip_end")]
    assert next(e for e in join_events if e["event"] == "join_start")["t"] >= \
        max(e["t"] for e in join_events if e["event"] == "clip_end")

    assert (run_dir / "clips" / "slide-001.mp4").is_file()
    assert (run_dir / "clips" / "slide-030.mp4").is_file()
    assert (run_dir / "delivery" / "deck-WEBINAR.mp4").stat().st_size > 0
    assert (run_dir / "delivery" / "video-upload.json").is_file()
    assert (run_dir / "clips" / "video-timing.json").is_file()
    assert H.read_units(run_dir)["clip/slide-030"]["state"] == "done"
    assert H.read_units(run_dir)["join/deck"]["state"] == "done"
    assert H.read_units(run_dir)["upload/video"]["state"] == "done"

    # every clip and the join ran as heavy jobs through the safe-width permits (U39)
    assert guard.permit_checks and all(kind == "clip" for kind, _ in guard.permit_checks)
    assert guard.permit_starts and all(kind == "clip" for kind, _ in guard.permit_starts)
    assert len(guard.permit_starts) >= 30 and len(guard.permit_ends) == len(guard.permit_starts)


def test_at33_fake_8_core_machine_never_runs_more_than_6_clips(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=30)
    H.seed_prereqs(run_dir, 30)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch, audio_duration=2.0,
                                 final_duration=60.0, clip_sleep=0.25)
    fake_cores(monkeypatch, 8)
    guard = H.Guard(capacity=1000)

    summary = run_video(run_dir, guard)
    assert summary["state"] == "done", summary
    events = fake.events()
    assert sum(1 for e in events if e.get("event") == "clip_start") == 30
    most = H.clip_max_active(events)
    assert most <= 6, "an 8-core machine must never run more than 6 clips at once"
    assert most == 6, "all 6 clip places should be used"


def test_at33_fake_2_core_machine_runs_exactly_one_clip(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=30)
    H.seed_prereqs(run_dir, 30)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch, audio_duration=2.0,
                                 final_duration=60.0, clip_sleep=0.0)
    fake_cores(monkeypatch, 2)
    guard = H.Guard(capacity=1000)

    summary = run_video(run_dir, guard)
    assert summary["state"] == "done", summary
    events = fake.events()
    assert sum(1 for e in events if e.get("event") == "clip_start") == 30
    assert H.clip_max_active(events) == 1, "a 2-core machine must run exactly 1 clip at once"


def test_at33_the_safe_width_also_holds_the_clips_back(tmp_path, monkeypatch):
    """R47: the clips are limited by the smaller of the cores and the computer's safe width."""
    run_dir = H.make_run(tmp_path, count=30)
    H.seed_prereqs(run_dir, 30)
    fake = H.install_fake_ffmpeg(tmp_path, monkeypatch, audio_duration=2.0,
                                 final_duration=60.0, clip_sleep=0.15)
    fake_cores(monkeypatch, 32)
    guard = H.Guard(capacity=4)

    summary = run_video(run_dir, guard)
    assert summary["state"] == "done", summary
    events = fake.events()
    assert sum(1 for e in events if e.get("event") == "clip_start") == 30
    assert H.clip_max_active(events) <= 4


def test_at33_the_lane_declares_the_contract_names_and_the_core_fan_out(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, count=30)
    assert H.video.units(run_dir, ["deck"]) == []
    assert H.video.units(run_dir, []) == []
    units = H.video.units(run_dir, ["video"])
    assert [u.name for u in units[:30]] == ["clip/slide-%03d" % n for n in range(1, 31)]
    clips = units[:30]
    for number, unit in enumerate(clips, start=1):
        assert (unit.lane, unit.kind, unit.makes) == (
            "video", "local", "clips/slide-%03d.mp4" % number)
        assert unit.needs == ("picture/slide-%03d" % number,
                              "picture_check/slide-%03d" % number,
                              "script/slide-%03d" % number,
                              "voice/slide-%03d" % number)
        assert unit.heavy == "clip" and callable(unit.at_once)
    join = units[30]
    assert (join.name, join.lane, join.kind, join.makes, join.heavy) == (
        "join/deck", "video", "local", "delivery/deck-WEBINAR.mp4", "clip")
    assert join.needs == tuple(u.name for u in clips) + tuple("voice/slide-%03d" % n for n in range(1, 31))
    upload = units[31]
    assert (upload.name, upload.lane, upload.kind, upload.makes, upload.needs) == (
        "upload/video", "video", "local", "delivery/video-upload.json", ("join/deck",))

    bars = unit_api.bars({u.name: {"state": "done"} for u in clips})
    assert bars == [{"label": "Video", "done": 30, "total": 30}]

    for cores, expected in ((32, 30), (8, 6), (3, 1), (2, 1), (1, 1)):
        fake_cores(monkeypatch, cores)
        assert H.video.clip_slots() == expected, cores
    monkeypatch.setattr(H.video.hardware_budget, "cached_snapshot", lambda: {})
    monkeypatch.setattr(H.video.os, "cpu_count", lambda: 5)
    assert H.video.clip_slots() == 3
