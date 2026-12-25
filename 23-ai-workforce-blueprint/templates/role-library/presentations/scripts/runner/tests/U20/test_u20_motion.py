"""U20-AT55 (motion row): one clip per chosen slide; plays.

The chosen slides come from the Skill 72 election and slot rules (presentation_job/motion.py).
A clip that exists but does not play fails the rule: the lane is not done and the unit is rebuilt.
"""
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner.lanes import extras  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402

SKILL72 = H.REPO / "72-motion-video-plus"


def test_motion_slides_pick_slide_one_and_a_section_divider(tmp_path):
    run_dir = H.make_run(tmp_path)
    assert extras.motion_slides(run_dir) == [1, 3]


def test_motion_slides_skip_an_excluded_section_divider(tmp_path):
    run_dir = H.make_run(tmp_path)
    outline = json.loads((run_dir / "plan" / "outline.json").read_text(encoding="utf-8"))
    outline["slides"][2]["tags"] = ["PHASE-LABEL", "HOOK"]  # the story divider is a dedicated hook
    (run_dir / "plan" / "outline.json").write_text(json.dumps(outline), encoding="utf-8")
    # Slide 3 is barred by the Skill 72 exclusion rule, so the next section divider (slide 4) fills slot B.
    assert extras.motion_slides(run_dir) == [1, 4]


def test_motion_slides_follow_an_explicit_choice_and_the_cap(tmp_path):
    run_dir = H.make_run(tmp_path, extra_run={"motion_slides": [8, 99, 1, 2, 3]})
    assert extras.motion_slides(run_dir) == [8, 1]


def test_motion_units_are_named_clips_over_the_chosen_slides(tmp_path):
    run_dir = H.make_run(tmp_path)
    units = extras.units(run_dir, ["motion"])
    assert [u.name for u in units] == ["motion/slide-001", "motion/slide-003"]
    assert [u.makes for u in units] == ["extras/motion-slide-001.mp4", "extras/motion-slide-003.mp4"]
    assert all(u.lane == "motion" and u.kind == "local" and u.heavy == "clip" for u in units)
    assert all(u.needs == ("plan/outline",) for u in units)


def test_the_skill72_job_package_for_a_slide_validates(tmp_path):
    run_dir = H.make_run(tmp_path)
    slide = json.loads((run_dir / "plan" / "outline.json").read_text(encoding="utf-8"))["slides"][0]
    package = extras._write_motion_package(tmp_path / "pkg", run_dir, 1, slide)
    result = subprocess.run(
        [sys.executable, "-I", str(SKILL72 / "scripts" / "motion_contracts.py"), "validate", str(package)],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads((package / "manifest.json").read_text(encoding="utf-8"))["mode"] == "powerpoint_graphic"


def fake_motion_program(calls):
    """Validate for real; fake the render and pack outputs a real box would produce."""
    def program(argv):
        if any(str(a).endswith("motion_contracts.py") for a in argv):
            return subprocess.run([str(a) for a in argv], capture_output=True, text=True)
        if any(str(a).endswith("build_standalone.py") for a in argv):
            stage = Path(argv[argv.index("--stage") + 1])
            final = stage / "job" / "renders" / "final.mp4"
            final.parent.mkdir(parents=True, exist_ok=True)
            final.write_bytes(b"\x00\x00\x00\x18ftypmp42 fake clip bytes")
            return subprocess.CompletedProcess(argv, 0, "ok", "")
        if any(str(a).endswith("powerpoint_package.py") for a in argv):
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 1, "", "unexpected program")
    return program


def test_a_clip_that_does_not_play_is_rebuilt_until_it_plays(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path, asked=("motion",))
    lock = threading.Lock()
    probes = {"count": 0}

    def probe(path):
        with lock:
            probes["count"] += 1
            number = probes["count"]
        if number == 1:
            return False, "the clip does not decode cleanly"
        return True, "ok"

    monkeypatch.setattr(extras, "probe_clip", probe)
    monkeypatch.setattr(extras, "_run", lambda given, argv: fake_motion_program({})(argv))
    runner = Runner(run_dir, modules=[H.plan_module(), extras], writer=None, provider_limit=20,
                    safe_width=H.FakeRoom(), money=MoneyGuard(50.0))
    summary = runner.run()
    assert summary["state"] == "done", summary
    lines = read_lines(run_dir / "ledger.jsonl")
    failed = [l for l in lines if l["event"] == "failed"]
    assert failed and failed[0]["unit"] in ("motion/slide-001", "motion/slide-003")
    assert "does not play" in failed[0]["reason"]
    retried = failed[0]["unit"]
    started = [l for l in lines if l["event"] == "started" and l["unit"] == retried]
    assert len(started) == 2, "the clip unit was rebuilt"
    assert probes["count"] >= 3, "the failed clip was checked again after the rebuild"
    assert (run_dir / "extras" / "motion-slide-001.mp4").is_file()
    assert (run_dir / "extras" / "motion-slide-003.mp4").is_file()
    assert extras.verify(run_dir, ["motion"]) == []


def test_bundle_step_catches_a_clip_that_exists_but_does_not_play(tmp_path, monkeypatch):
    run_dir = H.make_run(tmp_path)
    (run_dir / "extras" / "motion-slide-001.mp4").write_bytes(b"not a video")
    monkeypatch.setattr(extras, "probe_clip", lambda path: (False, "the clip could not be read"))
    problems = extras.verify(run_dir, ["motion"])
    by_unit = {p["unit"]: p["reason"] for p in problems}
    assert by_unit.get("motion/slide-001") == "its moving picture does not play"
    assert by_unit.get("motion/slide-003") == "its moving picture is missing"


def test_probe_clip_fails_closed_when_the_video_tool_is_absent(monkeypatch):
    monkeypatch.setattr(extras.shutil, "which", lambda name: None)
    ok, detail = extras.probe_clip("whatever.mp4")
    assert ok is False and "video tool" in detail
