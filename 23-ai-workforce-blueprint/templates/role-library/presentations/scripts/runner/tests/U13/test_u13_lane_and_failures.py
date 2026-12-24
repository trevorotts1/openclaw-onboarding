"""U13: the lane contract, the copy-only words rule, band reads, word check wiring and plain failures."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from harness import prompts_lane  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.runner import discover_lanes  # noqa: E402

import build_deck as bd  # noqa: E402


def plain(reason):
    """A reason a person reads: plain words, no codes, no paths, ends on a next step."""
    assert reason.strip().endswith(".")
    assert not re.search(r"AF-[A-Z]", reason), reason
    assert "/" not in reason and "\\" not in reason, reason
    assert not re.search(r"https?://", reason), reason
    assert "try" in reason.lower() or "fix" in reason.lower(), reason


def edit_json(path, change):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    change(doc)
    Path(path).write_text(json.dumps(doc), encoding="utf-8")


# The lane contract.

def test_prompt_lane_declares_contract_units_and_follows_asked(tmp_path):
    run_dir = H.write_run(tmp_path, "signature")
    assert tuple(getattr(prompts_lane, "AFTER", ())) == ("plan/outline",)
    units = prompts_lane.units(run_dir, ["deck"])
    assert len(units) == 100
    assert [u.name for u in units[:2]] == ["prompt/slide-001", "prompt/slide-002"]
    assert [u.name for u in units[-1:]] == ["prompt/slide-100"]
    for unit in units:
        tag = unit.name.split("slide-")[1]
        assert unit.lane == "deck" and unit.kind == "bulk"
        assert unit.makes == "prompts/slide-%s.txt" % tag
        assert unit.needs == ("plan/outline", "copy/slide-%s" % tag, "copy_check/slide-%s" % tag)
    again = prompts_lane.units(run_dir, ["deck"])
    assert [(u.name, u.makes, u.needs) for u in again] == [(u.name, u.makes, u.needs) for u in units]
    assert prompts_lane.units(run_dir, []) == []
    assert prompts_lane.units(run_dir, ["speech", "workbook"]) == []

    # A fresh-from-file lane module through the real discovery path.
    folder = tmp_path / "lanes"
    folder.mkdir()
    shutil.copy(SCRIPTS / "runner/lanes/prompts.py", folder / "prompts.py")
    modules = discover_lanes(folder)
    assert len(modules) == 1
    loaded = modules[0].units(run_dir, ["deck"])
    assert [u.name for u in loaded] == [u.name for u in units]


def test_units_raise_while_the_plan_outline_is_not_ready(tmp_path):
    run_dir = H.write_run(tmp_path, "simple", write_outline=False)
    with pytest.raises(RuntimeError):
        prompts_lane.units(run_dir, ["deck"])


# Failure paths: plain words, no paid call before the inputs are sound.

def test_missing_copy_words_fails_plainly_and_never_uses_the_scene_paragraph(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    copy_path = run_dir / "copy" / "slide-001.json"
    copy_path.write_text(json.dumps({"slide": 1, "feeling": "vision",
                                     "title": "Metadata title only"}), encoding="utf-8")
    writer = H.FakeSceneWriter("fixed",
                               fixed_text="The headline should never come from here. Open boldly now.")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "words" in result.reason.lower()
    assert writer.calls == []
    assert not (run_dir / "prompts" / "slide-001.txt").exists()


def test_empty_copy_file_fails_the_same_way(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    (run_dir / "copy" / "slide-002.json").write_text("{}", encoding="utf-8")
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-002", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert writer.calls == []


def test_people_slide_with_no_cast_entry_fails_plainly_before_a_writer_call(tmp_path):
    run_dir = H.write_run(tmp_path, "signature")
    edit_json(run_dir / "copy" / "slide-004.json", lambda d: d.update({"people": True}))
    edit_json(run_dir / "plan" / "cast.json", lambda d: d["slides"].pop("4", None))
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-004", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "picture" in result.reason.lower()
    assert writer.calls == []
    assert not (run_dir / "prompts" / "slide-004.txt").exists()


def test_no_writer_fails_plainly(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, None)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert not (run_dir / "prompts" / "slide-001.txt").exists()


def test_scene_short_twice_fails_plainly_with_two_writer_calls(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    writer = H.FakeSceneWriter("short_always")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "short" in result.reason.lower()
    assert len(writer.calls) == 2
    assert not (run_dir / "prompts" / "slide-001.txt").exists()


def test_real_word_check_failure_fails_the_unit_plainly(tmp_path):
    """A copy file that smuggles a forbidden demographic default trips the real build_deck gate."""
    run_dir = H.write_run(tmp_path, "simple")
    bad = json.loads((run_dir / "copy" / "slide-001.json").read_text(encoding="utf-8"))
    bad["copy"] = ["Use the default demographic mix now", "Slide 1: one steady idea for busy people."]
    (run_dir / "copy" / "slide-001.json").write_text(json.dumps(bad), encoding="utf-8")
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Failed)
    plain(result.reason)
    assert "word check" in result.reason.lower()
    assert "AF-R3" in result.detail
    assert not (run_dir / "prompts" / "slide-001.txt").exists()


# The word check is called on ONE file only.

def test_word_check_is_called_on_one_file_per_prompt(tmp_path, monkeypatch):
    run_dir = H.write_run(tmp_path, "simple")
    H.warm_band_cache(run_dir)
    seen = []
    original = bd.check_prompt_qc_deterministic

    def spy(path, slides_path=None):
        verdict = original(path, slides_path)
        seen.append((Path(path).name, verdict.get("n_slides")))
        return verdict

    monkeypatch.setattr(bd, "check_prompt_qc_deterministic", spy)
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-003", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    assert len(seen) == 1
    assert seen[0][1] == 1
    assert seen[0][0].startswith(".wordcheck-003-")
    assert list((run_dir / "prompts").glob(".wordcheck-*")) == []


# Band and model are read at run time.

def test_band_comes_from_the_shared_enforcer_and_the_chosen_model(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    default_model = prompts_lane.chosen_model(run_dir)
    assert default_model == bd.MODEL_T2I
    band = prompts_lane.band_for(default_model)
    verdict = bd.KPE.check(default_model, "")
    assert band["max"] == verdict["max"]
    assert band["low"] == verdict["hard_floor"]
    assert band["target"] == verdict["target_min"]

    (run_dir / "plan" / "picture_model.json").write_text(
        json.dumps({"model": "nano-banana-3"}), encoding="utf-8")
    assert prompts_lane.chosen_model(run_dir) == "nano-banana-3"
    other = prompts_lane.band_for("nano-banana-3")
    assert other["max"] == bd.KPE.check("nano-banana-3", "")["max"]
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    text = (run_dir / "prompts" / "slide-001.txt").read_text(encoding="utf-8")
    chars = bd.KPE.check("nano-banana-3", text.strip())["chars"]
    assert other["low"] <= chars <= other["max"]


def test_band_read_resolves_once_when_many_units_start_together(monkeypatch):
    """A hundred prompt units starting at once must not each start the enforcer subprocess."""
    from concurrent.futures import ThreadPoolExecutor

    model_id = "gpt-image-2-6/flare-text-to-image"
    prompts_lane._BAND_CACHE.pop(model_id, None)
    calls = []
    original = bd.KPE.check

    def spy(model, text, *args, **kwargs):
        calls.append(model)
        return original(model, text, *args, **kwargs)

    monkeypatch.setattr(bd.KPE, "check", spy)
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(prompts_lane.band_for, model_id) for _ in range(16)]
        bands = [future.result() for future in futures]
    assert calls.count(model_id) == 1
    assert len({tuple(sorted(band.items())) for band in bands}) == 1
    assert all(band["max"] and band["low"] <= band["target"] <= band["max"] for band in bands)


# Determinism and self-containedness.

def test_same_inputs_make_the_same_file_and_the_style_override_is_pasted(tmp_path):
    def build(folder):
        run_dir = H.write_run(folder, "selling")
        writer = H.FakeSceneWriter("exact")
        result = H.run_unit(H.unit_named("prompt/slide-010", run_dir), run_dir, writer)
        assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
        return (run_dir / "prompts" / "slide-010.txt").read_bytes()

    first = build(tmp_path / "a")
    second = build(tmp_path / "b")
    assert first == second
    text = first.decode("utf-8")
    assert "[ARCHETYPE" in text
    assert "Inter" in text and "#0A2540" in text and "#F2B134" in text
    assert "#C4A44D" not in text  # the deck's own palette replaced the default


def test_on_slide_words_reader_accepts_the_common_copy_shapes():
    as_list = prompts_lane._on_slide_words(["First Line", "Second Line"])
    as_copy = prompts_lane._on_slide_words({"copy": ["First Line", "Second Line", "First Line"]})
    as_fields = prompts_lane._on_slide_words({"headline": "Big Headline", "subhead": "Small Sub",
                                              "bullets": ["One", "Two"]})
    as_words = prompts_lane._on_slide_words({"on_slide_words": ["A B C"]})
    assert as_list == ["First Line", "Second Line"]
    assert as_copy == ["First Line", "Second Line"]
    assert as_fields == ["Big Headline", "Small Sub", "One", "Two"]
    assert as_words == ["A B C"]
    assert prompts_lane._on_slide_words({"title": "Only metadata"}) == []


def test_the_scene_paragraph_never_adds_on_slide_words(tmp_path):
    run_dir = H.write_run(tmp_path, "simple")
    H.warm_band_cache(run_dir)
    parts = prompts_lane.fixed_parts(run_dir, 1)
    words = parts["words"]
    writer = H.FakeSceneWriter("exact")
    result = H.run_unit(H.unit_named("prompt/slide-001", run_dir), run_dir, writer)
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    text = (run_dir / "prompts" / "slide-001.txt").read_text(encoding="utf-8")
    words_block = text.split("ON-SLIDE WORDS")[1].split("SCENE PARAGRAPH")[0]
    for word in words:
        assert word in words_block
    scene = text.split("SCENE PARAGRAPH (written by the writer):\n\n")[1].split("\n\nDO-NOT BLOCK")[0]
    assert len(scene) > 1000


# Q8 / Q11 / Q12: nothing typed into the runner's source.

def test_prompt_source_carries_no_model_id_limit_price_or_operator_path():
    source = (SCRIPTS / "runner/lanes/prompts.py").read_text(encoding="utf-8")
    low = source.lower()
    for token in ("deepseek", "openrouter", "opus-chain", "nano-banana", "gpt-image", "happywan",
                  "sunburst", "flare", "2,500", "64,000", "/volumes/", "/users/", "trevor",
                  "blackceo"):
        assert token not in low, token
    for token in ("20,000", "32,000", "16,000", "19,000", "64,000", "2500", "20000", "16000"):
        assert token not in source, token
    assert not re.search(r"\$\d", source)
