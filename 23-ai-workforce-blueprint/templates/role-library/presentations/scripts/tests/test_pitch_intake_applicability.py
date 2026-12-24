"""Driver-level applicability: explicit informational selection is typed."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DRIVER = HERE.parent / "deck-intake-driver.py"

# PD-004c: these cases prove pitch applicability, not provenance.
ENV = {**os.environ, "PRESENTATION_INTAKE_PROVENANCE": "warn"}


def _answer(run_dir: Path, qid: str, text: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(DRIVER), "--run-dir", str(run_dir),
         "--answer", qid, text], capture_output=True, text=True, timeout=30,
        env=ENV)


def _ledger(run_dir: Path) -> dict:
    return json.loads((run_dir / "working" / "interview" / "intake_ledger.json").read_text())


def _call(run_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(DRIVER), "--run-dir", str(run_dir), *args],
        capture_output=True, text=True, timeout=180)


def _walk_to_complete(run_dir: Path) -> None:
    """PD-913: --complete refuses an interview the turn gate has not finished,
    so a fixture that wants a finished intake answers the gate's own pending
    turns first. SETUP ONLY -- it reuses the live gate (--next) and makes no
    claim about the product; the test's own assertions decide pass/fail.
    Each turn is answered with the bank's own first allowed value."""
    for _ in range(120):
        q = json.loads(_call(run_dir, "--next").stdout or "{}")
        if q.get("status") == "complete":
            return
        qid = q.get("question_id")
        if not qid:
            return
        vals = q.get("allowed_values") or []
        if qid == "pitch_included" and "no" in vals:
            # SETUP: an informational deck. The commercial turns are then not
            # asked at all, so a fixture about some OTHER behaviour does not
            # have to supply commercial values it never asserts on.
            answer = "no"
        elif qid == "time_to_result":
            answer = "about 2 weeks"  # M8: a timeless fallback is refused
        elif qid in ("workhorse_model", "reasoning_model", "qc_model",
                     "deepseek_variant", "openrouter_model", "provider_plan",
                     "thinking_mode", "ollama_plan"):
            answer = ""       # the client's wired provider is not probed here
        elif vals:
            answer = vals[0]
        elif q.get("kind") == "integer":
            answer = "20"
        else:
            answer = "Client supplied " + qid
        _call(run_dir, "--answer", qid, answer)


def test_explicit_informational_selection_skips_method_and_timing_without_fake_values(tmp_path):
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "deck_type_source", "presentation_type: from_scratch; pitch_included: false").returncode == 0
    assert _answer(run_dir, "grounding_and_method", "OpenClaw operations").returncode == 0
    assert _answer(run_dir, "promise_objection_timing", "A clear overview").returncode == 0
    entries = _ledger(run_dir)["entries"]
    assert entries["pitch_included"]["value"] is False
    assert entries["named_methodology"]["skipped"] is True
    assert entries["time_to_result"]["skipped"] is True

    _walk_to_complete(run_dir)
    complete = subprocess.run(
        [sys.executable, str(DRIVER), "--run-dir", str(run_dir), "--complete"],
        capture_output=True, text=True, timeout=30, env=ENV)
    assert complete.returncode == 0, complete.stderr
    intake = json.loads((run_dir / "working" / "copy" / "intake.json").read_text())
    assert intake["pitch_included"] is False
    assert "named_methodology" not in intake
    assert "time_to_result" not in intake
    assert intake["grounded_content"] == "OpenClaw operations"
    assert intake["transformation_promise"] == "A clear overview"


def test_commercial_selection_keeps_method_and_timing_requirements(tmp_path):
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "deck_type_source", "presentation_type: from_scratch; pitch_included: true").returncode == 0
    assert _answer(run_dir, "grounding_and_method", "grounded_content: Guide; named_methodology: Three Steps").returncode == 0
    assert _answer(run_dir, "promise_objection_timing", "transformation_promise: Better; primary_objection: Time; time_to_result: 8 weeks").returncode == 0
    entries = _ledger(run_dir)["entries"]
    assert entries["pitch_included"]["value"] is True
    assert entries["named_methodology"]["value"] == "Three Steps"
    assert entries["time_to_result"]["value"] == "8 weeks"


def test_signature_cannot_select_pitchless_and_phrase_alone_does_not_skip(tmp_path):
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "presentation_type", "signature").returncode == 0
    rejected = _answer(run_dir, "pitch_included", "false")
    assert rejected.returncode != 0
    assert "require pitch_included:true" in rejected.stdout

    phrase_only = tmp_path / "phrase-only"
    assert _answer(phrase_only, "presentation_type", "from_scratch").returncode == 0
    assert _answer(phrase_only, "goal_cta_feeling", "Teach the department without a pitch").returncode == 0
    assert "pitch_included" not in _ledger(phrase_only)["entries"]
