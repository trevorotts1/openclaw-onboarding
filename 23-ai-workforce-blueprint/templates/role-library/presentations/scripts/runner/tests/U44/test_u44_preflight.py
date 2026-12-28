"""U44: start-up tool check (spec R54, AT56). Fake probes and fake lanes only; no network, no paid call."""
from __future__ import annotations

import json
import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import preflight  # noqa: E402
from runner import runner as runner_module  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import LANES, Unit  # noqa: E402

# What R54 says each chosen deliverable needs (FFmpeg, voice key, Skill 50, Skill 72, Skills 71/79/82,
# a picture-reading model, a Convert and Flow token).
R54_TOOLS = {
    "plan": (),
    "deck": ("picture_reader",),
    "speech": ("fish_audio_key",),
    "video": ("ffmpeg", "fish_audio_key"),
    "sales_page": ("picture_reader", "convert_flow_token"),
    "checkout_page": ("picture_reader", "convert_flow_token"),
    "vsl_page": ("picture_reader", "convert_flow_token"),
    "workbook": ("picture_reader",),
    "infographic": ("picture_reader",),
    "emails": ("skill_50",),
    "motion": ("skill_72",),
    "bundle": (),
}
BAD_IN_WORDS = ("AF-", "P4-", ".py", "/", "\\", "http", "{", "}", "402", "429",
                "ffmpeg", "fish_audio_key", "picture_reader", "convert_flow_token", "skill_5", "skill_7")


def make_run(tmp_path, asked=("deck", "video"), **extra):
    path = tmp_path / "run"
    RunFolder.create(path, run="run-1", title="My talk", asked=list(asked), **extra)
    return path


def decision_lines(run_dir):
    path = Path(run_dir) / "decisions.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def ledger_lines(run_dir):
    path = Path(run_dir) / "ledger.jsonl"
    return read_lines(path) if path.exists() else []


def wait_for(check, timeout=10.0, every=0.01):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(every)


class Room:
    """A pretend computer with room for plenty of units."""

    def room(self, in_flight):
        return 20

    def heavy_fits(self, kind, in_flight):
        return True


def deck_lane():
    def write(given):
        return given.save('{"text": "hello"}')

    return types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: [
        Unit("copy/slide-001", "deck", "local", "copy/slide-001.json", write)] if "deck" in asked else [])


def clip_lane():
    def make(given):
        return given.save(b"clip")

    return types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: [
        Unit("clip/slide-001", "video", "local", "clips/slide-001.mp4", make)] if "video" in asked else [])


# ---- U44-AT56 ------------------------------------------------------------------------------------------

def test_u44_at56_ffmpeg_missing_opens_before_build_it_rest_done_video_starts_when_back(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path, asked=["deck", "video"], models={"picture_reader": "fake-reader"})
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))  # FFmpeg is hidden from this test box
    monkeypatch.setenv("FISH_AUDIO_API_KEY", "present")
    monkeypatch.setenv("OC_SKILLS_DIR", str(tmp_path / "skills"))

    # Plan screen, before BUILD IT: video is chosen, FFmpeg is hidden on this test box.
    report = preflight.check(run_dir, units={"video": ["clip/slide-001"]})
    assert report.build_it_live is False
    assert [(m.lane, m.tool) for m in report.missing] == [("video", "ffmpeg")]
    assert report.blocked_lanes == ("video",)
    opens = decision_lines(run_dir)
    assert len(opens) == 1 and opens[0]["id"] == "missing_tool" and opens[0]["state"] == "open"
    assert opens[0]["unit"] == "video" and opens[0]["recommended"] == "A"
    assert opens[0]["blocks"] == ["clip/slide-001"]
    assert [c["label"] for c in opens[0]["choices"]] == ["Build everything else", "Set it up now"]
    question = opens[0]["question"]
    assert [line.split(":", 1)[0] for line in question.splitlines()] == [
        "What happened", "What to do", "Back on track", "Next step"]
    assert question.splitlines()[-1].startswith("Next step:")
    assert not any(bad in question for bad in BAD_IN_WORDS)
    # Nothing has started: the question is open before BUILD IT is live.
    assert ledger_lines(run_dir) == []

    # The person takes the recommended answer: build everything else.
    Decisions(run_dir).answer("missing_tool", "video", "A", answered_from="terminal")
    after = preflight.check(run_dir, units={"video": ["clip/slide-001"]})
    assert after.build_it_live is True
    assert after.blocked_lanes == ("video",)
    assert len(decision_lines(run_dir)) == 2  # the open line and the answer line; no second question

    # Start the runner with the video lane gated on FFmpeg. FFmpeg is still hidden.
    monkeypatch.setattr(runner_module, "LANE_RETRY_SECONDS", 0.05)
    gated_video = preflight.gated(clip_lane(), "video")
    runner = runner_module.Runner(run_dir, modules=[deck_lane(), gated_video], money=0.0,
                                  safe_width=Room(), tick_seconds=0.01, idle_seconds=0.01,
                                  warn=lambda line: None)
    result, errors = {}, []

    def run():
        try:
            result.update(runner.run())
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    wait_for(lambda: any(l["event"] == "done" and l.get("unit") == "copy/slide-001"
                         for l in ledger_lines(run_dir)))
    wait_for(lambda: json.loads((run_dir / "RUN.json").read_text())["state"] == "working")
    wait_for(lambda: json.loads((run_dir / "units.json").read_text())["units"].get("copy/slide-001", {}).get("state") == "done")
    # The rest of the run reached done; the video lane did not start while FFmpeg was missing.
    assert not any(l.get("unit") == "clip/slide-001" for l in ledger_lines(run_dir))
    units = json.loads((run_dir / "units.json").read_text())["units"]
    assert units["copy/slide-001"]["state"] == "done"
    assert "clip/slide-001" not in units

    # FFmpeg is back. The video lane starts by itself and the run finishes.
    ffmpeg = bin_dir / "ffmpeg"
    ffmpeg.write_text("#!/bin/sh\n", encoding="utf-8")
    ffmpeg.chmod(0o755)
    wait_for(lambda: not thread.is_alive())
    thread.join(timeout=5)
    assert not errors, errors
    assert result.get("state") == "done"
    lines = ledger_lines(run_dir)
    deck_done = next(i for i, l in enumerate(lines) if l["event"] == "done" and l.get("unit") == "copy/slide-001")
    clip_started = next(i for i, l in enumerate(lines) if l["event"] == "started" and l.get("unit") == "clip/slide-001")
    assert deck_done < clip_started
    assert [l["event"] for l in lines if l.get("unit") == "clip/slide-001"] == ["ready", "started", "done"]
    assert (run_dir / "clips/slide-001.mp4").read_bytes() == b"clip"
    assert json.loads((run_dir / "RUN.json").read_text())["state"] == "done"
    assert json.loads((run_dir / "units.json").read_text())["units"]["clip/slide-001"]["state"] == "done"


# ---- only what the ticked deliverables need -------------------------------------------------------------

def test_the_requirements_cover_every_lane_and_only_what_r54_says():
    assert set(preflight.LANE_REQUIREMENTS) == set(LANES)
    assert preflight.LANE_REQUIREMENTS == R54_TOOLS
    for lane in LANES:
        assert preflight.needed_tools((lane,))[lane] == R54_TOOLS[lane]


def test_unticked_deliverables_never_ask_about_their_tools(tmp_path):
    run_dir = make_run(tmp_path, asked=["deck"])
    asked_tools = []

    def probe(tool):
        asked_tools.append(tool)
        return tool != "ffmpeg"  # FFmpeg is hidden, but video was not ticked

    report = preflight.check(run_dir, probe=probe)
    assert report.build_it_live is True and report.missing == ()
    assert set(asked_tools) == {"picture_reader"}
    assert decision_lines(run_dir) == []

    run_dir2 = make_run(tmp_path / "second", asked=["deck", "video"])
    asked_tools.clear()
    report2 = preflight.check(run_dir2, probe=probe)
    assert [(m.lane, m.tool) for m in report2.missing] == [("video", "ffmpeg")]
    assert set(asked_tools) == {"picture_reader", "ffmpeg", "fish_audio_key"}
    assert not any(tool in ("skill_50", "skill_72", "convert_flow_token") for tool in asked_tools)


def test_every_missing_tool_question_is_plain_three_parts_and_ends_with_a_next_step(tmp_path):
    idx = 0
    for lane, tools in R54_TOOLS.items():
        if not tools:
            continue
        idx += 1
        run_dir = make_run(tmp_path / f"run-{idx}", asked=[lane])
        report = preflight.check(run_dir, probe=lambda tool: False)
        assert [(m.lane, m.tool) for m in report.missing] == [(lane, tool) for tool in tools]
        assert report.build_it_live is False
        question = decision_lines(run_dir)[0]["question"]
        lines = question.splitlines()
        assert [line.split(":", 1)[0] for line in lines] == [
            "What happened", "What to do", "Back on track", "Next step"]
        assert lines[-1].startswith("Next step:") and lines[-1].endswith(".")
        assert not any(bad in question for bad in BAD_IN_WORDS)
        assert all(len(line) < 220 for line in lines)


def test_signature_pages_ask_for_their_three_helpers_and_simple_pages_do_not(tmp_path):
    simple = preflight.needed_tools(("sales_page",), signature_pages=False)["sales_page"]
    signature = preflight.needed_tools(("sales_page", "deck"), signature_pages=True)["sales_page"]
    assert simple == ("picture_reader", "convert_flow_token")
    assert signature == ("picture_reader", "convert_flow_token", "skill_71", "skill_79", "skill_82")
    assert preflight.needed_tools(("deck",), signature_pages=True)["deck"] == ("picture_reader",)

    run_dir = make_run(tmp_path, asked=["sales_page"])
    with RunFolder(run_dir) as folder:
        folder.update(pages="signature")
    report = preflight.check(run_dir, probe=lambda tool: tool != "skill_79")
    assert [(m.lane, m.tool) for m in report.missing] == [("sales_page", "skill_79")]
    question = decision_lines(run_dir)[0]["question"]
    assert "the order form helper" in question


# ---- question shape, one open, the timer, probe failures ------------------------------------------------

def test_second_check_while_the_question_is_open_opens_nothing_new(tmp_path):
    run_dir = make_run(tmp_path, asked=["video"])
    probe = lambda tool: tool != "ffmpeg"
    first = preflight.check(run_dir, probe=probe, units={"video": ["clip/slide-001"]})
    second = preflight.check(run_dir, probe=probe, units={"video": ["clip/slide-001"]})
    assert first.build_it_live is False and second.build_it_live is False
    assert len(first.opened) == 1 and second.opened == ()
    assert len(decision_lines(run_dir)) == 1
    record = decision_lines(run_dir)[0]
    assert record["id"] == "missing_tool" and record["unit"] == "video"
    assert record["person_only"] is False and record["allow_typed_answer"] is True
    assert record["choices"][0] == {"key": "A", "label": "Build everything else", "recommended": True}
    assert record["choices"][1] == {"key": "B", "label": "Set it up now"}


def test_timer_picks_build_everything_else_at_fifteen_minutes_and_build_it_lights(tmp_path):
    base = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
    run_dir = make_run(tmp_path, asked=["video"])
    probe = lambda tool: tool != "ffmpeg"
    report = preflight.check(run_dir, probe=probe, now=base)
    assert report.build_it_live is False
    book = Decisions(run_dir, clock=lambda: base)
    assert book.tick(now=base + timedelta(minutes=14, seconds=59)) == []
    assert preflight.check(run_dir, probe=probe, now=base + timedelta(minutes=14, seconds=59)).build_it_live is False
    events = book.tick(now=base + timedelta(minutes=15))
    assert [(e["event"], e["id"], e["answer"]) for e in events] == [("picked_for_you", "missing_tool", "A")]
    assert preflight.check(run_dir, probe=probe, now=base + timedelta(minutes=15)).build_it_live is True
    states = [(d["state"], d["answer"]) for d in decision_lines(run_dir)]
    assert states == [("open", None), ("picked_for_you", "A")]


def test_a_probe_that_raises_counts_as_missing_not_as_present(tmp_path):
    run_dir = make_run(tmp_path, asked=["deck", "video"])

    def broken(tool):
        raise OSError("cannot read the box")

    report = preflight.check(run_dir, probe=broken)
    assert report.build_it_live is False
    assert [(m.lane, m.tool) for m in report.missing] == [
        ("deck", "picture_reader"), ("video", "ffmpeg"), ("video", "fish_audio_key")]
    assert [d["unit"] for d in decision_lines(run_dir)] == ["deck", "video"]


# ---- default probe: hiding and finding the tools --------------------------------------------------------

def test_default_probe_hides_and_finds_ffmpeg_keys_skills_and_picture_reader(tmp_path):
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir()
    assert preflight.default_probe("ffmpeg", environ={"PATH": str(empty_bin)}) is False
    fake = empty_bin / "ffmpeg"
    fake.write_text("#!/bin/sh\n", encoding="utf-8")
    fake.chmod(0o755)
    assert preflight.default_probe("ffmpeg", environ={"PATH": str(empty_bin)}) is True

    assert preflight.default_probe("fish_audio_key", environ={}) is False
    assert preflight.default_probe("fish_audio_key", environ={"FISH_AUDIO_API_KEY": "present"}) is True
    assert preflight.default_probe("convert_flow_token", environ={}) is False
    assert preflight.default_probe("convert_flow_token", environ={"GHL_API_KEY": "present"}) is True

    skills = tmp_path / "skills"
    (skills / "50-email-engine").mkdir(parents=True)
    (skills / "82-signature-thank-you").mkdir(parents=True)
    env = {"OC_SKILLS_DIR": str(skills), "HOME": str(tmp_path / "home")}
    assert preflight.default_probe("skill_50", environ=env) is True
    assert preflight.default_probe("skill_82", environ=env) is True
    assert preflight.default_probe("skill_72", environ=env) is False

    with_model = make_run(tmp_path / "with-model", asked=["deck"], models={"picture_reader": "fake-reader"})
    without_model = make_run(tmp_path / "without-model", asked=["deck"], models={})
    assert preflight.default_probe("picture_reader", with_model, environ={}) is True
    assert preflight.default_probe("picture_reader", without_model, environ={}) is False


# ---- the lane wrapper -----------------------------------------------------------------------------------

def test_gated_lane_forwards_after_and_only_holds_its_own_ticked_lane(tmp_path):
    module = types.SimpleNamespace(AFTER=("plan/outline",), units=lambda run_dir, asked: ["unit"] if "video" in asked else [])
    wrapper = preflight.gated(module, "video", probe=lambda tool: False)
    assert wrapper.AFTER == ("plan/outline",)
    assert wrapper.units(tmp_path, ["deck"]) == []  # video not ticked: the gate asks nothing
    with pytest.raises(preflight.ToolMissing) as missing:
        wrapper.units(tmp_path, ["deck", "video"])
    assert missing.value.lane == "video" and missing.value.tool == "ffmpeg"
    back = preflight.gated(module, "video", probe=lambda tool: True)
    assert back.units(tmp_path, ["deck", "video"]) == ["unit"]

# ---- the picture_reader producer: a finished interview records the reader in RUN.json ---------------

def test_a_run_from_a_finished_interview_records_the_picture_reader_so_preflight_finds_it(tmp_path):
    from runner.run_folder import ensure_run_from_interview

    root = tmp_path / "interview-run"
    (root / "working" / "interview").mkdir(parents=True)
    (root / "working" / "copy").mkdir(parents=True)
    (root / "plan").mkdir()
    (root / "plan" / "cost.json").write_text(json.dumps({"guess": 1.0, "usd_per_credit": 0.005}))
    (root / "working" / "interview" / "intake_ledger.json").write_text(
        json.dumps({"status": "complete", "complete": True}))
    (root / "working" / "interview" / "intake_transcript.json").write_text(
        json.dumps({"format": "sp-intake-transcript-v1", "driver_signature": "sig"}))
    (root / "working" / "copy" / "intake.json").write_text(json.dumps({
        "interview_confirmed": True, "deck_type": "presentation",
        "answers": {"picture_model": "sunburst", "deliverables": []}}))

    ensure_run_from_interview(root)
    run = json.loads((root / "RUN.json").read_text())
    assert run["models"].get("picture_reader") == "checker"
    assert preflight.default_probe("picture_reader", root, environ={}) is True
    report = preflight.check(root, probe=lambda tool: tool == "picture_reader")
    assert [m for m in report.missing if m.tool == "picture_reader"] == []
