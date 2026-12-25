"""U16-AT57: the Voice line on the plan screen; a fake Fish Audio allows 5 at once, never more than
5 voice calls are in flight, a 429 never fails a slide, and a 30-slide voice lane ends done."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

from harness import (APP, SCRIPTS, BulkWriter, FakeFish, FakeWriters, Room, StrongWriter,  # noqa: E402
                     fishless_env, make_run, read_ledger, seed_outline_done, speech,
                     voice_pipeline_lane)
from runner.runner import Runner  # noqa: E402
from runner.writer_client import load_providers  # noqa: E402

PROVIDERS = SCRIPTS / "presentation_job" / "providers.yaml"


def questions_by_id():
    data = json.loads((APP / "pages" / "questions.json").read_text(encoding="utf-8"))
    return {q["id"]: q for q in data["questions"]}


# ---- the Voice line on the plan screen -----------------------------------------------------------

def test_at57_a_run_with_video_chosen_shows_the_voice_line_on_the_plan_screen(tmp_path, monkeypatch):
    monkeypatch.delenv("FISH_AUDIO_VOICE_ID", raising=False)
    run_dir = make_run(tmp_path, count=30, asked=["deck", "video"],
                       intake={"title": "The Quiet Habit", "deliverables": ["script", "voice", "video"],
                               "speech_speed_preference": "default"})
    line = speech.voice_line(run_dir, ["deck", "video"])
    assert line is not None
    assert line["label"] == "Voice"
    assert line["value"] == "A studio voice"
    assert line["samples"] == 3
    assert line["pace"] == "Normal"
    assert line["text"] == "Voice: A studio voice   pace: Normal"

    monkeypatch.setenv("FISH_AUDIO_VOICE_ID", "own-voice-1")
    own = speech.voice_line(run_dir, ["deck", "video"])
    assert own["value"] == "My own voice" and own["samples"] == 0
    assert "My own voice" in own["text"] and "pace: Normal" in own["text"]

    # No voice recording and no video: no Voice line.
    plain_run = make_run(tmp_path / "plain", count=10, asked=["deck"],
                         intake={"deliverables": ["script", "workbook"]})
    assert speech.voice_line(plain_run, ["deck"]) is None
    # The ticks in intake alone carry the line too ("video" ticks "voice" in the question file).
    assert speech.voice_line(plain_run, [], ) is None
    ticked = make_run(tmp_path / "ticked", count=10, asked=["deck"],
                      intake={"deliverables": ["video"]})
    assert speech.voice_line(ticked, ["deck"])["value"] == "My own voice"

    # The plan screen question set (U22) shows that same Voice line on the plan screen when video
    # is picked: video ticks voice, and the voice question is a plan-screen question.
    qs = questions_by_id()
    assert qs["deliverables"]["ticks_too"]["video"] == "voice"
    assert qs["voice"]["screen"] == "plan" and qs["voice"]["label"] == "Voice"
    assert qs["voice"]["ask_if"] == {"question_id": "deliverables", "contains": "voice"}
    assert qs["voice"]["value_labels"]["studio"] == "A studio voice"
    assert qs["voice"]["value_labels"]["own"] == "My own voice"
    assert qs["speech_speed_preference"]["screen"] == "plan"
    assert qs["speech_speed_preference"]["value_labels"]["default"] == "Normal"


def test_at57_the_voice_pick_reads_the_voice_and_pace_from_the_run(tmp_path, monkeypatch):
    monkeypatch.delenv("FISH_AUDIO_VOICE_ID", raising=False)
    run_dir = make_run(tmp_path, count=10, intake={
        "voice": "studio", "studio_voice_id": "studio-sample-2", "speech_speed_preference": "medium"})
    pick = speech.pick_voice(run_dir)
    assert pick["mode"] == "studio" and pick["label"] == "A studio voice"
    assert pick["reference_id"] == "studio-sample-2"
    assert pick["pace"] == "medium" and pick["pace_label"] == "A little faster"
    assert pick["prosody_speed"] == 1.3 and pick["samples"] == 3

    env = {"FISH_AUDIO_VOICE_ID": "own-voice-9"}
    pick = speech.pick_voice(run_dir, environ=env)  # intake picked studio: stays studio
    assert pick["mode"] == "studio" and pick["reference_id"] == "studio-sample-2"

    other = make_run(tmp_path / "own", count=10, intake={"speech_speed_preference": "fast"})
    pick = speech.pick_voice(other, environ=env)
    assert pick["mode"] == "own" and pick["label"] == "My own voice"
    assert pick["reference_id"] == "own-voice-9" and pick["samples"] == 0
    assert pick["pace"] == "fast" and pick["prosody_speed"] == 1.33

    forced_own = make_run(tmp_path / "forced", count=10, intake={"voice": "own"})
    pick = speech.pick_voice(forced_own, environ={})  # no own voice on the box: studio voice
    assert pick["mode"] == "studio" and pick["label"] == "A studio voice"

    odd = make_run(tmp_path / "odd", count=10, intake={"speech_speed_preference": "warp"})
    assert speech.pick_voice(odd, environ={})["pace_label"] == "Normal"


# ---- Fish limits from providers.yaml --------------------------------------------------------------

def test_at57_providers_fish_block_starts_at_five_and_ramps(tmp_path):
    providers = load_providers(PROVIDERS)
    fish = providers["fish"]
    assert fish["max_inflight"] == 5
    assert fish["ceiling_inflight"] == 50
    assert fish["ramp_clean_answers"] == 50
    assert fish["brake_cut"] == 0.5
    assert fish["grow_back"] == 1.10
    assert fish["grow_every_clean_answers"] == 20
    assert fish["request_timeout_seconds"] > 0
    assert fish["price_per_million_bytes"] > 0
    assert str(fish["base_url"]).startswith("https://")
    # The writer keys and numbers U8 set stay intact.
    writer = providers["writer"]
    assert writer["start_width"] == 100 and writer["standard_cap"] == 100
    assert writer["output_room_tokens"] == 64000 and writer["ramp_clean_answers"] == 50
    assert providers["deepseek"]["max_inflight"] >= 2500
    assert providers["kie"]["burst"] == 20

    gate = speech._FishGate(speech._fish_config())
    assert gate.limit() == 5
    for _ in range(49):
        gate.clean()
    assert gate.limit() == 5
    gate.clean()
    assert gate.limit() == 10
    for _ in range(50):
        gate.clean()
    assert gate.limit() == 20
    for _ in range(150):
        gate.clean()
    assert gate.limit() == 50, "the ramp never passes the highest published plan cap"

    braking = speech._FishGate(speech._fish_config())
    for _ in range(50):
        braking.clean()
    assert braking.limit() == 10
    assert braking.brake() == 5.0
    assert braking.limit() == 5
    for _ in range(19):
        braking.clean()
    assert braking.limit() == 5
    braking.clean()
    assert braking.limit() == 6, "10 percent growth every 20 clean answers after a 429"
    for _ in range(80):
        braking.clean()
    assert braking.limit() == 10 and braking._braking is False

    # A limit changed in providers.yaml is what the lane reads: nothing is typed in speech.py.
    import yaml
    changed = load_providers(PROVIDERS)
    changed["fish"]["max_inflight"] = 7
    changed["fish"]["ceiling_inflight"] = 14
    tmp = Path(tmp_path) / "providers.yaml"
    tmp.write_text(yaml.safe_dump(changed, sort_keys=False), encoding="utf-8")
    old = speech.PROVIDERS_PATH
    try:
        speech.PROVIDERS_PATH = tmp
        assert speech._FishGate(speech._fish_config()).limit() == 7
    finally:
        speech.PROVIDERS_PATH = old


# ---- the 30-slide voice lane against a fake Fish Audio -------------------------------------------

def run_voice_lane(run_dir, **runner_kwargs):
    seed_outline_done(run_dir)
    writers = FakeWriters(bulk=BulkWriter(), strong=StrongWriter(changes=[]))
    runner = Runner(run_dir, modules=[voice_pipeline_lane()], writers=writers,
                    provider_limit=None, safe_width=Room(200), money=0.0,
                    tick_seconds=0.01, idle_seconds=0.01, warn=lambda line: None, **runner_kwargs)
    return runner.run()


def test_at57_with_fake_fish_allowing_five_never_more_than_five_voice_calls_and_30_slides_done(
        tmp_path, monkeypatch):
    fake = FakeFish(allow=5, delay=0.08).start()
    try:
        fishless_env(monkeypatch, base_url=fake.url, key="fake-fish-key-not-real",
                     voice="own-voice-1")
        run_dir = make_run(tmp_path, count=30, asked=["speech"], intake={
            "voice": "studio", "studio_voice_id": "studio-voice-1",
            "speech_speed_preference": "default", "deliverables": ["script", "voice"]})
        summary = run_voice_lane(run_dir)

        assert summary["state"] == "done"
        assert fake.max_active <= 5, "never more than 5 voice calls in flight"
        assert fake.max_active == 5, "the lane does use the Fish width of 5"
        assert fake.refused == []
        assert len(fake.calls) == 30
        assert all(call["path"] == "/v1/tts" and call["auth"] for call in fake.calls)
        expected_model = speech._fish_model()
        assert all(call["model"] == expected_model for call in fake.calls)
        assert all(call["body"]["reference_id"] == "studio-voice-1" for call in fake.calls)
        assert all(call["body"]["format"] == "mp3" for call in fake.calls)
        assert all(call["body"]["prosody"]["speed"] == 1.25 for call in fake.calls)
        assert all("[" in call["body"]["text"] for call in fake.calls), "Fish tags reach the voice"

        audio = sorted((run_dir / "audio").glob("slide-*.mp3"))
        assert len(audio) == 30 and all(f.stat().st_size > 0 for f in audio)
        assert (run_dir / "speech" / "presenters-speech-tagged.md").is_file()
        assert (run_dir / "speech" / "presenters-speech.md").is_file()
        units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
        assert sum(1 for name, rec in units.items() if name.startswith("voice/") and rec["state"] == "done") == 30
        assert sum(1 for name, rec in units.items() if name.startswith("script/") and rec["state"] == "done") == 30
        assert units["stitch/speech"]["state"] == "done" and units["tag/speech"]["state"] == "done"
        lines = read_ledger(run_dir)
        assert not [line for line in lines if line["event"] == "failed"]
        assert sum(1 for line in lines if line["event"] == "done" and line["unit"].startswith("voice/")) == 30
        assert json.loads((run_dir / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"
    finally:
        fake.close()


@pytest.mark.parametrize("mode", ["over_limit", "busy_first"])
def test_at57_a_429_never_fails_a_slide(tmp_path, monkeypatch, mode):
    if mode == "over_limit":
        fake = FakeFish(allow=4, delay=0.05, hold_until_over=True).start()  # the lane offers 5; the fifth gets a 429
    else:
        fake = FakeFish(allow=5, busy_first=4, delay=0.02).start()
    try:
        fishless_env(monkeypatch, base_url=fake.url, key="fake-fish-key-not-real",
                     voice="own-voice-1")
        run_dir = make_run(tmp_path, count=30, asked=["speech"], intake={
            "voice": "studio", "studio_voice_id": "studio-voice-1",
            "speech_speed_preference": "default", "deliverables": ["script", "voice"]})
        summary = run_voice_lane(run_dir)

        assert summary["state"] == "done"
        assert summary["units"] == 62 and summary["done"] == 62  # 30 script + stitch + tag + 30 voice
        assert fake.refused, "the fake Fish answered 429 at least once"
        assert fake.max_active <= 5
        units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
        assert sum(1 for name, rec in units.items() if name.startswith("voice/") and rec["state"] == "done") == 30
        lines = read_ledger(run_dir)
        assert not [line for line in lines if line["event"] == "failed"], "a 429 never fails a slide"
        slow = [line for line in lines if line["event"] == "provider_slow_down"]
        assert slow, "the 429 is recorded as a slow-down, not a failure"
        assert all(line["provider"] == "fish" and line.get("tag") for line in slow)
        submitted = {line["tag"]: line["unit"] for line in lines if line["event"] == "submitting"}
        assert all(submitted.get(line["tag"]) == line["unit"] for line in slow)
        assert sum(1 for line in lines if line["event"] == "done" and line["unit"].startswith("voice/")) == 30
        assert len(list((run_dir / "audio").glob("slide-*.mp3"))) == 30
        assert json.loads((run_dir / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"
    finally:
        fake.close()
