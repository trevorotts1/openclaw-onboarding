#!/usr/bin/env python3
"""Hermetic tests for product and cast length bands in Tier 1 and the driver."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
_QC = _SCRIPTS / "qc-tier1-mechanical.py"
_STATE = _SCRIPTS / "podcast_state.py"
_DRIVER = _SCRIPTS / "podcast_step_driver.py"
sys.path.insert(0, str(_SCRIPTS))

import podcast_step_driver as d  # noqa: E402


def _words(count):
    return " ".join(["story"] * count)


def _run(script, *parts):
    return subprocess.run([sys.executable, str(script), *map(str, parts)],
                          text=True, capture_output=True, check=False)


def _roundtable_deliverable(tmp_path, words, cast_size):
    path = tmp_path / "deliverable.json"
    path.write_text(json.dumps({
        "script": _words(words), "style": "vulnerable", "mode": "interview",
        "product": "roundtable", "cast_size": cast_size,
    }), encoding="utf-8")
    return path


def test_right_sized_roundtable_script_passes_the_shared_band(tmp_path):
    path = _roundtable_deliverable(tmp_path, 2400, 5)
    result = _run(_QC, path, "--json")
    report = json.loads(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert report["pass"] is True
    assert report["target_words"] == [2100, 2800]


def test_roundtable_script_below_its_band_still_fails(tmp_path):
    path = _roundtable_deliverable(tmp_path, 2400, 6)  # 5 guests: band 2800 to 4200
    result = _run(_QC, path, "--json")
    report = json.loads(result.stdout)
    assert result.returncode == 2
    assert report["pass"] is False
    assert any(f["check"] == 8 for f in report["failures"])


def test_dialogue_turns_take_the_roundtable_band(tmp_path):
    turns = [{"speaker": i % 5, "text": "[soft] " + _words(480)}
             for i in range(5)]
    path = tmp_path / "dialogue.json"
    path.write_text(json.dumps({
        "cast": [{"index": i, "name": "Speaker %d" % i,
                  "role": "host" if i == 0 else "guest"} for i in range(5)],
        "turns": turns, "style": "vulnerable", "mode": "interview",
        "product": "roundtable",
    }), encoding="utf-8")
    result = _run(_QC, path, "--json")
    report = json.loads(result.stdout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert report["target_words"] == [2100, 2800]


def test_driver_step_nine_passes_the_shared_product_band():
    row = {"mode": "interview_style_podcast", "style": "vulnerable",
           "product": "roundtable", "episode_title": "T"}
    command = d._emit_step_command(9, "pj_1", row, {}, {}, cast_size=5)
    assert "--product roundtable" in command
    assert "--cast-size 5" in command
    assert "--target-min 2100 --target-max 2800" in command


def _job(db, product, guests):
    payload = db.parent / "payload.json"
    payload.write_text(json.dumps({"preset": "interview"}), encoding="utf-8")
    created = subprocess.run(
        [sys.executable, str(_STATE), "--db-path", str(db), "--json",
         "create", "--client-id", "client-test", "--location-id", "loc-test",
         "--contact-id", "contact-test", "--mode", "interview_style_podcast",
         "--style", "vulnerable", "--payload-file", str(payload),
         "--product", product],
        text=True, capture_output=True, check=True)
    job = json.loads(created.stdout)["job_id"]
    for index in range(1, guests + 1):
        subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(db), "--json",
             "speaker", "add", "--job-id", job,
             "--contact-id", "guest-%d" % index, "--speaker-index", str(index),
             "--role", "guest", "--display-name", "Guest %d" % index,
             "--sample-state", "ready"],
            text=True, capture_output=True, check=True)
    return job


def test_record_content_step_four_accepts_a_roundtable_runtime(tmp_path):
    db = tmp_path / "jobs.db"
    job = _job(db, "roundtable", 2)
    checkpoint = d._checkpoint(job, 4)
    subprocess.run(
        [sys.executable, str(_STATE), "--db-path", str(db), "--json", "receipt",
         "begin", "--job-id", job, "--step", "4", "--action",
         checkpoint["action"], "--idempotency-key", checkpoint["idempotency_key"]],
        text=True, capture_output=True, check=True)
    result_file = tmp_path / "step-4.json"
    result_file.write_text(json.dumps({
        "model": "fake-content",
        "text": json.dumps({"runtime_minutes": 18, "target_word_count": 2520,
                            "rationale": "roundtable band"}),
    }), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(_DRIVER), "--db-path", str(db), "--json",
         "record-content", "--job-id", job, "--step", "4", "--file", str(result_file)],
        text=True, capture_output=True, check=False)
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout)["derived"]["runtime_minutes"] == 18


def test_record_content_step_four_refuses_a_runtime_outside_the_product_band(tmp_path):
    db = tmp_path / "jobs.db"
    job = _job(db, "duo", 1)
    checkpoint = d._checkpoint(job, 4)
    subprocess.run(
        [sys.executable, str(_STATE), "--db-path", str(db), "--json", "receipt",
         "begin", "--job-id", job, "--step", "4", "--action",
         checkpoint["action"], "--idempotency-key", checkpoint["idempotency_key"]],
        text=True, capture_output=True, check=True)
    result_file = tmp_path / "step-4.json"
    result_file.write_text(json.dumps({
        "model": "fake-content",
        "text": json.dumps({"runtime_minutes": 18, "target_word_count": 2520,
                            "rationale": "too long for duo"}),
    }), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(_DRIVER), "--db-path", str(db), "--json",
         "record-content", "--job-id", job, "--step", "4", "--file", str(result_file)],
        text=True, capture_output=True, check=False)
    assert result.returncode != 0
    assert "duo" in (result.stderr or "")
