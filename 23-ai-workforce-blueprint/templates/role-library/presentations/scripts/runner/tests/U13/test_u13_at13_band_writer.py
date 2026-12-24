"""U13-AT13: 100 assembled prompts, all inside the band; no prompt needed more than 2 writer calls."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import prompts_lane  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402

import build_deck as bd  # noqa: E402


def full_check(tmp_path, text, words, name):
    root = Path(tmp_path) / name
    working = root / "working"
    (working / "prompts").mkdir(parents=True, exist_ok=True)
    (working / "copy").mkdir(parents=True, exist_ok=True)
    (working / "prompts" / "slide-01.txt").write_text(text, encoding="utf-8")
    (working / "copy" / "slides.json").write_text(
        json.dumps({"slides": [{"slide": 1, "copy": list(words)}]}), encoding="utf-8")
    (working / "copy" / "intake.json").write_text(
        json.dumps({"deck_type": "webinar", "pitch_included": False}), encoding="utf-8")
    return bd.check_prompt_qc_deterministic(root)


def test_at13_100_prompts_inside_the_band_and_at_most_two_writer_calls(tmp_path):
    run_dir = H.write_run(tmp_path, "signature")
    band = H.warm_band_cache(run_dir)
    model = prompts_lane.chosen_model(run_dir)
    assert 0 < band["low"] <= band["target"] <= band["max"]
    writer = H.FakeSceneWriter("exact", modes={
        4: "short_first", 8: "short_first", 12: "long", 16: "long",
        20: "empty_first", 24: "short_first", 28: "long",
    })
    runner = Runner(run_dir, modules=[H.fake_deck_lane(), prompts_lane], writer=writer,
                    provider_limit=1000, safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    assert summary["units"] == 301 and summary["done"] == 301

    units = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
    prompt_units = {name: rec for name, rec in units.items() if name.startswith("prompt/")}
    assert len(prompt_units) == 100
    assert all(rec["state"] == "done" for rec in prompt_units.values())

    calls_per_slide = dict(writer.per_slide)
    assert len(calls_per_slide) == 100
    assert max(calls_per_slide.values()) <= 2
    assert min(calls_per_slide.values()) >= 1
    assert sum(1 for value in calls_per_slide.values() if value == 2) >= 4  # top-ups really happened
    assert sum(1 for value in calls_per_slide.values() if value == 1) >= 90
    assert len(writer.calls) <= 200

    for number in range(1, 101):
        text = (run_dir / "prompts" / ("slide-%03d.txt" % number)).read_text(encoding="utf-8")
        stripped = text.strip()
        assert bd._length_problems(text, model) == [], number
        verdict = bd.KPE.check(model, stripped)
        assert verdict["ok"] is True, (number, verdict.get("status"))
        assert band["low"] <= verdict["chars"] <= band["max"], (number, verdict["chars"])
        assert text.endswith("\n")
        assert not text.startswith("```")

    # The shared part is the same for every call, and every request pack is small (R11).
    shared = {call["shared"] for call in writer.calls}
    assert len(shared) == 1
    shared_text = next(iter(shared))
    assert "[ARCHETYPE" not in shared_text and "YOUR JOB:" in shared_text
    first_calls = {}
    for call in writer.calls:
        first_calls.setdefault(call["slide"], call)
    for number, call in first_calls.items():
        size = len(call["shared"]) + len(call["own"])
        assert size < 15000, (number, size)
    for call in writer.calls:
        assert len(call["shared"]) + len(call["own"]) < 15000, call["slide"]

    # A finished prompt passes the full word check on its own one file (no deficiencies at all).
    words = prompts_lane._on_slide_words(
        json.loads((run_dir / "copy" / "slide-004.json").read_text(encoding="utf-8")))
    verdict = full_check(tmp_path,
                         (run_dir / "prompts" / "slide-004.txt").read_text(encoding="utf-8"),
                         words, "full-people")
    assert verdict["slides"][1]["deficiencies"] == []
    assert verdict["pass"] is True
    words = prompts_lane._on_slide_words(
        json.loads((run_dir / "copy" / "slide-001.json").read_text(encoding="utf-8")))
    verdict = full_check(tmp_path,
                         (run_dir / "prompts" / "slide-001.txt").read_text(encoding="utf-8"),
                         words, "full-type")
    assert verdict["slides"][1]["deficiencies"] == []
    assert verdict["pass"] is True


def test_topup_asks_only_for_the_missing_amount_and_lands_in_band(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    band = H.warm_band_cache(run_dir)
    model = prompts_lane.chosen_model(run_dir)
    writer = H.FakeSceneWriter("short_first")
    unit = H.unit_named("prompt/slide-001", run_dir)
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 2
    first, second = writer.calls
    assert first["topup"] is False and second["topup"] is True

    parts = prompts_lane.fixed_parts(run_dir, 1)
    fixed_len = len(prompts_lane.assemble(parts, ""))
    assert first["want"] == band["target"] - fixed_len
    first_scene = "A brief opening beat in the room."
    measured_after_first = fixed_len + len(first_scene)
    assert second["want"] == band["target"] - measured_after_first
    assert "A brief opening beat in the room." in second["own"]

    text = (run_dir / "prompts" / "slide-001.txt").read_text(encoding="utf-8")
    verdict = bd.KPE.check(model, text.strip())
    assert verdict["ok"] is True
    assert band["low"] <= verdict["chars"] <= band["max"]


def test_long_scene_is_trimmed_at_a_sentence_end(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    band = H.warm_band_cache(run_dir)
    model = prompts_lane.chosen_model(run_dir)
    writer = H.FakeSceneWriter("long")
    unit = H.unit_named("prompt/slide-002", run_dir)
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 1 and writer.calls[0]["topup"] is False
    text = (run_dir / "prompts" / "slide-002.txt").read_text(encoding="utf-8")
    verdict = bd.KPE.check(model, text.strip())
    assert verdict["ok"] is True
    assert band["low"] <= verdict["chars"] <= band["max"]
    before_negative = text.split("\n\nDO-NOT BLOCK")[0]
    scene = before_negative.split("SCENE PARAGRAPH (written by the writer):\n\n")[1].strip()
    assert scene.endswith(".")
    assert scene[-2] not in " ,;:-"
    assert len(scene) < 30000


def test_empty_first_scene_then_topup_lands_in_band(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    band = H.warm_band_cache(run_dir)
    model = prompts_lane.chosen_model(run_dir)
    writer = H.FakeSceneWriter("empty_first")
    unit = H.unit_named("prompt/slide-003", run_dir)
    result = H.run_unit(unit, run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(writer.calls) == 2
    assert writer.calls[0]["topup"] is False and writer.calls[1]["topup"] is True
    text = (run_dir / "prompts" / "slide-003.txt").read_text(encoding="utf-8")
    verdict = bd.KPE.check(model, text.strip())
    assert verdict["ok"] is True
    assert band["low"] <= verdict["chars"] <= band["max"]


def test_prompt_units_hold_a_writer_request_under_the_hard_input_line(tmp_path):
    """R11: first-call packs sit in the small-pack range; no request passes 15,000 characters in."""
    run_dir = H.write_run(tmp_path, "selling")
    H.warm_band_cache(run_dir)
    for number in (1, 4, 10, 20, 33, 40):
        writer = H.FakeSceneWriter("exact")
        result = H.run_unit(H.unit_named("prompt/slide-%03d" % number, run_dir), run_dir, writer)
        assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
        call = writer.calls[0]
        size = len(call["shared"]) + len(call["own"])
        assert 8000 <= size <= 12000, (number, size)
        assert "SLIDE %d OF 40" % number in call["own"]
        before = prompts_lane._neighbour_line(
            json.loads((run_dir / "plan" / "outline.json").read_text()), number - 1)
        after = prompts_lane._neighbour_line(
            json.loads((run_dir / "plan" / "outline.json").read_text()), number + 1)
        assert before in call["own"] and after in call["own"]
