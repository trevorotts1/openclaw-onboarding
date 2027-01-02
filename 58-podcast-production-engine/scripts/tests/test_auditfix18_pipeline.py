#!/usr/bin/env python3
"""Hermetic regression tests for the audit fix 18 step-driver behaviours.

Every test runs offline against a throwaway podcast_state database. The driver
is imported in-process for pure emitters and called through its CLI for the
state-reading commands; no live service, account, box or audio is touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1]
_STATE = _SCRIPTS / "podcast_state.py"
_DRIVER = _SCRIPTS / "podcast_step_driver.py"
sys.path.insert(0, str(_SCRIPTS))

import podcast_step_driver as d  # noqa: E402


def _run(script, db, *parts, env=None, ok=True):
    command = [sys.executable, str(script), "--db-path", str(db), "--json", *map(str, parts)]
    result = subprocess.run(command, text=True, capture_output=True,
                            env=env, check=False)
    if ok and result.returncode:
        raise AssertionError("command failed (%s): %s" % (result.returncode,
                                                          result.stderr or result.stdout))
    return result


def _state(db, *parts, env=None, ok=True):
    return _run(_STATE, db, *parts, env=env, ok=ok)


def _driver(db, *parts, env=None, ok=True):
    return _run(_DRIVER, db, *parts, env=env, ok=ok)


def _create(tmp_path, *, product="basic", mode="interview_style_podcast",
            style="vulnerable", payload=None):
    db = tmp_path / "jobs.db"
    payload_file = tmp_path / "payload.json"
    payload_file.write_text(json.dumps(payload or {"preset": "interview"}),
                            encoding="utf-8")
    out = json.loads(_state(
        db, "create", "--client-id", "client-test", "--location-id", "loc-test",
        "--contact-id", "contact-test", "--mode", mode, "--style", style,
        "--payload-file", str(payload_file), "--product", product,
    ).stdout)
    return db, out["job_id"]


def _speaker(db, job, index, *, role="guest", state="ready", contact=None):
    out = json.loads(_state(
        db, "speaker", "add", "--job-id", job,
        "--contact-id", contact or ("guest-%d" % index),
        "--speaker-index", str(index), "--role", role,
        "--display-name", "Guest %d" % index, "--sample-state", state,
    ).stdout)
    return out["speaker_id"]


# --- (1) a Duo or Roundtable episode never renders with one voice -----------

def test_duo_without_guest_speakers_gates_instead_of_emitting_a_step(tmp_path):
    db, job = _create(tmp_path, product="duo")
    work = json.loads(_driver(db, "next", "--job-id", job).stdout)
    assert work["gate"] == "waiting_voice"
    assert work["step"] is None
    assert work["command"] is None
    assert "guest" in work["note"] and "one voice" in work["note"]
    row = json.loads(_state(db, "get", "--job-id", job).stdout)
    assert row["gate"] == "waiting_voice"


def test_duo_renders_multi_voice_once_the_included_guest_is_ready(tmp_path):
    db, job = _create(tmp_path, product="duo")
    _speaker(db, job, 1, state="ready", contact="guest-1")
    work = json.loads(_driver(db, "next", "--job-id", job).stdout)
    assert work["step"] == 2
    row = json.loads(_state(db, "get", "--job-id", job).stdout)
    _state(db, "advance", "--job-id", job, "--to", "researching")
    _state(db, "advance", "--job-id", job, "--to", "writing")
    _state(db, "advance", "--job-id", job, "--to", "in_qc")
    row = dict(row, status="producing_audio")
    assert d._required_cast_size("duo") == 2
    cmd = d._emit_step_command(11, job, row, {}, {}, cast_size=d._cast_size(
        d._podcast_state(), str(db), job, row))
    assert "generate_podcast_audio_multi.sh" in cmd


def test_roundtable_below_minimum_guests_sets_waiting_voice_with_reason(tmp_path):
    db, job = _create(tmp_path, product="roundtable")
    _speaker(db, job, 1, state="ready", contact="guest-1")
    work = json.loads(_driver(db, "next", "--job-id", job).stdout)
    assert work["gate"] == "waiting_voice"
    assert work["step"] is None
    assert "roundtable" in work["note"] and "included guest" in work["note"]


def test_step_eleven_refuses_single_voice_render_for_guest_products(tmp_path):
    row = {"mode": "interview_style_podcast", "product": "duo",
           "episode_title": "T", "style": "vulnerable"}
    with pytest.raises(d.StepDriverError) as excinfo:
        d._emit_step_command(11, "pj_1", row, {}, {}, cast_size=1)
    text = str(excinfo.value)
    assert "one voice" in text and "no paid audio" in text


def test_basic_job_still_uses_the_single_voice_renderer(tmp_path):
    row = {"mode": "personal_podcast_style", "episode_title": "T",
           "style": "vulnerable"}
    cmd = d._emit_step_command(11, "pj_1", row, {}, {}, cast_size=1)
    assert "generate_podcast_audio.sh" in cmd
    assert "generate_podcast_audio_multi.sh" not in cmd


# --- (3) not in good standing stops the job before any spend ---------------

def _next(args_ns, capsys):
    rc = d.cmd_next(args_ns)
    return rc, json.loads(capsys.readouterr().out)


def test_not_in_good_standing_blocks_the_job_before_step_two(tmp_path, monkeypatch, capsys):
    import argparse
    db, job = _create(tmp_path)
    monkeypatch.setattr(d, "_standing_check", lambda row, payload: {
        "verdict": "not_in_good_standing", "detail": "not_in_good_standing"})
    rc, out = _next(argparse.Namespace(job_id=job, db_path=str(db), json=True), capsys)
    assert rc == d.EXIT_REFUSED
    assert out["standing"] == "not_in_good_standing"
    assert out["step"] is None and out["command"] is None
    assert "you are not in good standing" in out["note"]
    row = json.loads(_state(db, "get", "--job-id", job).stdout)
    assert row["status"] == "blocked_standing"


def test_good_standing_lets_step_two_run(tmp_path, monkeypatch, capsys):
    import argparse
    db, job = _create(tmp_path)
    monkeypatch.setattr(d, "_standing_check", lambda row, payload: {
        "verdict": "good_standing", "detail": ""})
    rc, out = _next(argparse.Namespace(job_id=job, db_path=str(db), json=True), capsys)
    assert rc == d.EXIT_OK and out["step"] == 2


def test_unreachable_standing_check_is_fail_open_and_noted(tmp_path, monkeypatch, capsys):
    import argparse
    db, job = _create(tmp_path)
    monkeypatch.setattr(d, "_standing_check", lambda row, payload: {
        "verdict": "unreachable", "detail": "no endpoint configured"})
    rc, out = _next(argparse.Namespace(job_id=job, db_path=str(db), json=True), capsys)
    assert rc == d.EXIT_OK and out["step"] == 2
    assert "unreachable (fail-open)" in out["standing_check"]
