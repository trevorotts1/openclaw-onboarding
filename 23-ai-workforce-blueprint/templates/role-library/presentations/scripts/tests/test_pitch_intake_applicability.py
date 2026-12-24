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


def _walk_to_complete(run_dir: Path, overrides: dict | None = None,
                      probe_blank_for: tuple = ()) -> None:
    """PD-913: --complete refuses an interview the turn gate has not finished,
    so a fixture that wants a finished intake answers the gate's own pending
    turns first. SETUP ONLY -- it reuses the live gate (--next) and makes no
    claim about the product; the test's own assertions decide pass/fail.
    Each turn is answered with the bank's own first allowed value, unless
    `overrides` names the turn's answer. A turn in `probe_blank_for` is first
    answered blank and that refusal is asserted before its override lands."""
    overrides = overrides or {}
    probed: set = set()
    for _ in range(120):
        q = json.loads(_call(run_dir, "--next").stdout or "{}")
        if q.get("status") == "complete":
            return
        qid = q.get("question_id")
        if not qid:
            return
        vals = q.get("allowed_values") or []
        if qid in probe_blank_for and qid not in probed:
            probed.add(qid)
            rejected = _answer(run_dir, qid, "")
            assert rejected.returncode != 0, (qid, rejected.stdout + rejected.stderr)
            assert qid not in _ledger(run_dir)["entries"], qid
        if qid in overrides:
            answer = overrides[qid]
        elif qid == "pitch_included" and "no" in vals:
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
    # Live order (pages/questions.json): goal just_learn derives
    # needs_offer "no", so no offer/timing row is asked and a blank
    # named_methodology is allowed instead of an invented name.
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "presentation_type", "from_scratch").returncode == 0
    assert _answer(run_dir, "topic", "OpenClaw operations").returncode == 0
    assert _answer(run_dir, "audience", "Service business owners").returncode == 0
    assert _answer(run_dir, "goal", "just_learn").returncode == 0
    entries = _ledger(run_dir)["entries"]
    assert entries["needs_offer"]["value"] == "no"
    assert entries["needs_offer"]["source"] == "derived"
    assert "pitch_included" not in entries

    _walk_to_complete(run_dir, overrides={
        "transformation_promise": "A clear overview",
        "named_methodology": "",
    })
    entries = _ledger(run_dir)["entries"]
    assert not entries["named_methodology"]["value"]
    assert "time_to_result" not in entries
    assert entries["topic"]["value"] == "OpenClaw operations"
    assert entries["transformation_promise"]["value"] == "A clear overview"

    complete = subprocess.run(
        [sys.executable, str(DRIVER), "--run-dir", str(run_dir), "--complete"],
        capture_output=True, text=True, timeout=30, env=ENV)
    assert complete.returncode == 0, complete.stderr
    intake = json.loads((run_dir / "working" / "copy" / "intake.json").read_text())
    brief = intake.get("deck_brief") or {}
    assert not brief.get("NAMED_METHODOLOGY"), intake
    assert not brief.get("TIME_TO_RESULT"), intake
    assert "named_methodology" not in intake
    assert "time_to_result" not in intake
    assert brief.get("AUDIENCE") == "Service business owners", intake
    assert brief.get("TRANSFORMATION_PROMISE") == "A clear overview", intake


def test_commercial_selection_keeps_method_and_timing_requirements(tmp_path):
    # Live order: goal buy_offer derives needs_offer "yes". The chat door
    # refuses a blank at time_to_result (order 15.2, today's engine, no time
    # stated in offer_stack) and at named_methodology (order 38); the stated
    # values then land in the ledger verbatim.
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "presentation_type", "from_scratch").returncode == 0
    assert _answer(run_dir, "topic", "A guide to steady bookings").returncode == 0
    assert _answer(run_dir, "audience", "New business owners").returncode == 0
    assert _answer(run_dir, "goal", "buy_offer").returncode == 0
    assert _ledger(run_dir)["entries"]["needs_offer"]["value"] == "yes"

    _walk_to_complete(run_dir, overrides={
        "transformation_promise": "Better",
        "time_to_result": "8 weeks",
        "named_methodology": "Three Steps",
    }, probe_blank_for=("time_to_result", "named_methodology"))
    entries = _ledger(run_dir)["entries"]
    assert entries["needs_offer"]["value"] == "yes"
    assert "pitch_included" not in entries
    assert entries["named_methodology"]["value"] == "Three Steps"
    assert entries["time_to_result"]["value"] == "8 weeks"


def test_signature_cannot_select_pitchless_and_phrase_alone_does_not_skip(tmp_path):
    # pitch_included is never a question: signature derives needs_offer "yes"
    # by construction, and words alone invent no pitch row for anyone else.
    run_dir = tmp_path / "run"
    assert _answer(run_dir, "presentation_type", "signature").returncode == 0
    rejected = _answer(run_dir, "pitch_included", "false")
    assert rejected.returncode != 0
    assert "pitch_included" not in _ledger(run_dir)["entries"]

    assert _answer(run_dir, "topic", "My signature talk").returncode == 0
    assert _answer(run_dir, "audience", "New business owners").returncode == 0
    assert _answer(run_dir, "goal", "just_learn").returncode == 0
    entries = _ledger(run_dir)["entries"]
    assert entries["needs_offer"]["value"] == "yes"
    assert entries["needs_offer"]["source"] == "derived"
    assert "pitch_included" not in entries

    _walk_to_complete(run_dir, overrides={"named_methodology": "Signature Method"})
    entries = _ledger(run_dir)["entries"]
    assert entries["needs_offer"]["value"] == "yes"
    assert "pitch_included" not in entries
    assert entries["offer_name"]["value"]

    phrase_only = tmp_path / "phrase-only"
    assert _answer(phrase_only, "presentation_type", "from_scratch").returncode == 0
    assert _answer(phrase_only, "topic", "Teach the department without a pitch").returncode == 0
    assert _answer(phrase_only, "audience", "Department staff").returncode == 0
    assert _answer(phrase_only, "goal", "just_learn").returncode == 0
    phrase_entries = _ledger(phrase_only)["entries"]
    assert "pitch_included" not in phrase_entries
    assert phrase_entries["needs_offer"]["value"] == "no"
