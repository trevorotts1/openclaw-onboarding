#!/usr/bin/env python3
"""test_pd_bank_023_pace.py -- PD-023: one speaking-pace default.

New shape (Presentation Dept spec R55): "Pace is "Normal" unless changed
(today's `speech_speed_preference` question, kept as a plan-screen line)."
The pace row lives in `pages/questions.json` (`speech_speed_preference`,
screen "plan", asked when the voice deliverable is ticked) with values
default/medium/fast. The old merged `audio_settings` shape
(standard/teaching/high-energy, the alias map in `question_sequence.py`,
and the blank-WPM note) was dropped with the bank; the driver records the
pace answer on the voice path and no WPM figure is derived for it.

The driver half drives the REAL driver CLI in order, exactly as the chat
door does.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
PRESENTATIONS = SCRIPTS.parent
PAGES_PATH = (PRESENTATIONS / "intake" / "interview-app" / "pages"
              / "questions.json")
DRIVER = SCRIPTS / "deck-intake-driver.py"

OVERRIDES = {
    "presentation_type": "from_scratch",
    "goal": "buy_offer",
    "deliverables": "script, voice",
    "topic": "Bees",
    "audience": "garden club",
    "source_kind": "start_fresh",
    "client_notes": "none",
    "offer_name": "Momentum",
    "final_price": "97",
    "offer_stack": "course",
    "proof": "wins",
    "run_mode": "standard",
    "time_to_result": "about 2 weeks",  # M8 selling deck with no stated time
}


def _pages() -> dict:
    return json.loads(PAGES_PATH.read_text(encoding="utf-8"))


def _pace_row() -> dict:
    return next(q for q in _pages()["questions"]
                if q["id"] == "speech_speed_preference")


def test_pages_asks_the_one_pace_vocabulary_on_the_plan_screen():
    pace = _pace_row()
    assert pace["allowed_values"] == ["default", "medium", "fast"], pace
    assert pace["value_labels"] == {
        "default": "Normal", "medium": "A little faster", "fast": "Fast"}
    assert pace["recommended"] == "default"
    assert pace["screen"] == "plan"
    assert pace["ask_if"] == {"question_id": "deliverables", "contains": "voice"}
    assert pace["key"] == "speech_speed_preference"


def _walk_voice_path(tmp_path, pace_word: str):
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    env = dict(os.environ,
               PRESENTATION_INTAKE_PROVENANCE="warn",
               PRESENTATION_RESOURCE_PROFILE_DIR=str(tmp_path / "cfg"),
               PRESENTATION_CAPACITY_CONFIG_DIR=str(tmp_path / "cfg"),
               PRESENTATION_PROVIDER_PROBES="0")
    (tmp_path / "cfg").mkdir(parents=True, exist_ok=True)

    def call(*args):
        return subprocess.run(
            [sys.executable, str(DRIVER), "--run-dir", str(run_dir), *args],
            capture_output=True, text=True, timeout=120, env=env)

    overrides = dict(OVERRIDES, speech_speed_preference=pace_word)
    for _ in range(80):
        proc = call("--next")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        q = json.loads(proc.stdout or "{}")
        if q.get("status") == "complete" or not q.get("question_id"):
            break
        qid = q["question_id"]
        if qid in overrides:
            answer = overrides[qid]
        elif q.get("allowed_values"):
            answer = str(q["allowed_values"][0])
        elif q.get("kind") == "integer":
            answer = "45"
        else:
            answer = "sample text"
        proc = call("--answer", qid, str(answer))
        assert proc.returncode == 0, f"{qid}={answer}: {proc.stdout}{proc.stderr}"
    proc = call("--complete")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return run_dir


@pytest.mark.parametrize("word", ["default", "medium", "fast"])
def test_driver_records_the_pace_answer_on_the_voice_path(tmp_path, word):
    run_dir = _walk_voice_path(tmp_path, word)
    ledger = json.loads(
        (run_dir / "working" / "interview" / "intake_ledger.json")
        .read_text(encoding="utf-8"))
    assert ledger["entries"]["speech_speed_preference"]["value"] == word
    intake = json.loads(
        (run_dir / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert intake["intake"]["speech_speed_preference"] == word
