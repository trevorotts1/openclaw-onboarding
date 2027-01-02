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


# --- (4) a step moves on only when its quality verdict passed --------------

def _ten_scores(value):
    return {key: value for key in d._QC_RUBRIC_DIMENSIONS}


def _judge_file(tmp_path, payload, name="judge.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"model": "fake-judge",
                                "text": json.dumps(payload)}), encoding="utf-8")
    return path


def _mech_file(tmp_path, payload, name="mech.json"):
    path = tmp_path / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_verdict_requires_judge_pass_true_and_all_ten_dimensions():
    mech = {"pass": True, "failures": [], "true_spoken_word_count": 1400,
            "target_words": [980, 2100]}
    good = d._build_qc_verdict(mech, {"text": json.dumps({
        "pass": True, "rubric": _ten_scores(9), "issues": []})})
    assert d._qc_verdict_passed(good) is True
    # judge says pass but one dimension is missing: not a pass.
    short = dict(_ten_scores(9))
    short.pop("delivery_craft")
    missing = d._build_qc_verdict(mech, {"text": json.dumps({
        "pass": True, "rubric": short, "issues": []})})
    assert d._qc_verdict_passed(missing) is False
    assert any(f["dimension"] == "delivery_craft"
               for f in missing["rubric_failures"])
    # judge says pass false even with all dimensions high: not a pass.
    denied = d._build_qc_verdict(mech, {"text": json.dumps({
        "pass": False, "rubric": _ten_scores(9), "issues": ["fabricated quote"]})})
    assert d._qc_verdict_passed(denied) is False
    # a mechanical failure is never a pass.
    failed_mech = {"pass": False,
                   "failures": [{"code": "AF-EP-EMDASH", "check": 1, "message": "x"}]}
    mechanical_fail = d._build_qc_verdict(failed_mech, {"text": json.dumps({
        "pass": True, "rubric": _ten_scores(9), "issues": []})})
    assert d._qc_verdict_passed(mechanical_fail) is False
    assert mechanical_fail["tier1_failures"] == [1]


def test_record_qc_passing_verdict_allows_generating_art(tmp_path, capsys):
    import argparse
    env = dict(os.environ, PODCAST_ENGINE_STATE_DIR=str(tmp_path / "state"))
    db, job = _create(tmp_path)
    _state(db, "advance", "--job-id", job, "--to", "researching", env=env)
    _state(db, "advance", "--job-id", job, "--to", "writing", env=env)
    _state(db, "advance", "--job-id", job, "--to", "in_qc", env=env)
    mech = _mech_file(tmp_path, {"pass": True, "failures": [],
                                 "true_spoken_word_count": 1400,
                                 "target_words": [980, 2100]})
    judge = _judge_file(tmp_path, {"pass": True, "rubric": _ten_scores(9),
                                   "issues": []})
    out = json.loads(_driver(db, "record-qc", "--job-id", job, "--mechanical",
                             mech, "--judge", judge, env=env).stdout)
    assert out["pass"] is True and out["gate_action"] == "ACCEPT"
    verified = _driver(db, "verify", "--job-id", job, env=env)
    assert verified.returncode == 0
    os.environ["PODCAST_ENGINE_STATE_DIR"] = str(tmp_path / "state")
    try:
        rc = d.cmd_next(argparse.Namespace(job_id=job, db_path=str(db), json=True))
        capped = json.loads(capsys.readouterr().out)
    finally:
        os.environ.pop("PODCAST_ENGINE_STATE_DIR", None)
    assert rc == d.EXIT_OK
    assert capped["step"] is None and capped["advance_to"] == "generating_art"


def test_record_qc_failed_verdict_blocks_later_steps(tmp_path, capsys):
    import argparse
    env = dict(os.environ, PODCAST_ENGINE_STATE_DIR=str(tmp_path / "state"))
    db, job = _create(tmp_path)
    for target in ("researching", "writing", "in_qc"):
        _state(db, "advance", "--job-id", job, "--to", target, env=env)
    mech = _mech_file(tmp_path, {"pass": True, "failures": []})
    scores = _ten_scores(9)
    scores["opening_power"] = 6
    judge = _judge_file(tmp_path, {"pass": False, "rubric": scores,
                                   "issues": ["weak opening"]})
    out = json.loads(_driver(db, "record-qc", "--job-id", job, "--mechanical",
                             mech, "--judge", judge, env=env).stdout)
    assert out["pass"] is False
    assert "opening_power" in out["blocked_reason"]
    os.environ["PODCAST_ENGINE_STATE_DIR"] = str(tmp_path / "state")
    try:
        # verify refuses the transition out of in_qc.
        verified = _driver(db, "verify", "--job-id", job, env=env, ok=False)
        assert verified.returncode == d.EXIT_TRANSITION
        # even an agent that advances anyway is not given the next step.
        _state(db, "advance", "--job-id", job, "--to", "generating_art", env=env)
        rc = d.cmd_next(argparse.Namespace(job_id=job, db_path=str(db), json=True))
        blocked = json.loads(capsys.readouterr().out)
    finally:
        os.environ.pop("PODCAST_ENGINE_STATE_DIR", None)
    assert rc == d.EXIT_TRANSITION
    assert blocked["step"] is None and blocked["command"] is None
    assert "has not passed" in blocked["note"]


# --- (5) the chosen persona blend directive reaches the writing prompts ----

_BLEND_FIXTURE = {
    "persona_id": "fixture-voice", "persona_name": "Fixture Voice",
    "mode": "blend", "content_task": True, "topic": "Vulnerable",
    "resolved_audience": {"source": "confirmed", "candidates": [],
                          "confidence": "high", "label": "founders",
                          "ask": None, "confirm_required": False},
    "confirm_required": False,
    "voice": {"audience_persona": {"id": "fixture-voice", "why": "fixture"},
              "topic_persona": {"id": "fixture-voice", "why": "fixture"},
              "collapsed": True, "collapsed_persona_id": "fixture-voice",
              "topic_as_task_guidance": True},
    "blend_directive": ("Write as Fixture Voice. STYLE-INSPIRED, NEVER "
                        "IMPERSONATION (mandatory, non-removable): adopt the "
                        "cadence of the named voice as inspiration only."),
    "task_personas": [], "rationale": {"collapse": "fixture"},
    "fallbacks": {"default_persona": "blackceo-house-voice"},
    "catalog_version": "1.3",
}


def _payload_from_command(command):
    start = command.index("<<'JSON'\n") + len("<<'JSON'\n")
    end = command.index("\nJSON", start)
    return json.loads(command[start:end])


def test_writing_prompt_carries_the_blend_directive():
    row = {"mode": "personal_podcast_style", "style": "vulnerable",
           "episode_title": "T"}
    directive = _BLEND_FIXTURE["blend_directive"]
    command = d._emit_content_command(6, "pj_1", row,
                                      blend_directive=directive)
    payload = _payload_from_command(command)
    assert directive in payload["messages"][0]["content"]
    assert payload["context"]["blend_directive"] == directive


def test_step_two_records_the_directive_and_step_six_prompt_uses_it(tmp_path):
    env = dict(os.environ, PODCAST_ENGINE_STATE_DIR=str(tmp_path / "state"),
               PERSONA_FOR_JOB_FIXTURE=json.dumps(_BLEND_FIXTURE))
    db, job = _create(tmp_path)
    _state(db, "advance", "--job-id", job, "--to", "researching", env=env)
    _state(db, "advance", "--job-id", job, "--to", "writing", env=env)
    recorded = json.loads(_driver(db, "record-blend", "--job-id", job, env=env).stdout)
    assert recorded["blend_directive"] == _BLEND_FIXTURE["blend_directive"]
    assert recorded["persona_id"] == "fixture-voice"
    for step, kind, payload in (
            (4, "sizing", {"runtime_minutes": 10}),
            (5, "blueprint", {"title": "A title"})):
        evidence = tmp_path / ("step-%d.json" % step)
        evidence.write_text(json.dumps(payload), encoding="utf-8")
        _state(db, "artifact", "--job-id", job, "--step", str(step),
               "--kind", kind, "--file", evidence, env=env)
    work = json.loads(_driver(db, "next", "--job-id", job, env=env).stdout)
    assert work["step"] == 6
    payload = _payload_from_command(work["command"])
    assert _BLEND_FIXTURE["blend_directive"] in payload["messages"][0]["content"]


# --- (6) cost tracking gets the client id on every paid step ---------------

def test_every_paid_content_step_context_carries_the_client_id():
    row = {"mode": "interview_style_podcast", "style": "vulnerable",
           "episode_title": "T", "client_id": "client-abc-123",
           "product": "basic"}
    directive = _BLEND_FIXTURE["blend_directive"]
    for step in (3, 4, 5, 6, 7, 8, 9, "12.5"):
        command = d._emit_content_command(step, "pj_1", row,
                                          cast_size=1,
                                          blend_directive=directive)
        payload = _payload_from_command(command)
        assert payload["context"]["client"] == "client-abc-123", step
        assert payload["context"]["client_id"] == "client-abc-123", step


# --- (8) Personal episodes append to the running spreadsheet ---------------

def test_personal_terminal_action_appends_the_sheet_row(tmp_path, capsys):
    import argparse
    db, job = _create(tmp_path, mode="personal_podcast_style")
    cp = d._checkpoint(job, 17)
    _state(db, "receipt", "begin", "--job-id", job, "--step", "17",
           "--action", cp["action"], "--idempotency-key", cp["idempotency_key"])
    state_dir = tmp_path / "client-state"
    rc = d.cmd_terminal_action(argparse.Namespace(
        job_id=job, db_path=str(db), state_dir=str(state_dir),
        work_dir=str(tmp_path / "work"), json=True))
    out = json.loads(capsys.readouterr().out)
    assert rc == d.EXIT_OK
    assert out["kind"] == "running-spreadsheet"
    sheets = list(state_dir.glob("*.csv"))
    assert len(sheets) == 1
    lines = sheets[0].read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2 and "vulnerable" in lines[1]


# --- (9) release date, episode type, explicit reach the publish command -----

def test_step_fifteen_passes_release_date_episode_type_and_explicit():
    row = {"mode": "interview_style_podcast", "episode_title": "T",
           "style": "vulnerable", "product": "basic"}
    cmd = d._emit_step_command(15, "pj_1", row, {
        "show_name": "Show", "first_name": "Ann",
        "publish_timestamp": "2031-03-04T09:30:00Z",
        "episode_type": "bonus", "explicit": "explicit"}, {}, cast_size=1)
    assert "--release-date 2031-03-04T09:30:00+00:00" in cmd
    assert "--episode-type bonus" in cmd
    assert "--explicit explicit" in cmd


def test_step_fifteen_normalises_the_survey_date_and_keeps_clean_default():
    row = {"mode": "personal_podcast_style", "episode_title": "T",
           "style": "vulnerable", "product": "basic"}
    cmd = d._emit_step_command(15, "pj_1", row, {
        "publish_timestamp": "11/01/2026", "episode_type": "full",
        "explicit": "clean"}, {}, cast_size=1)
    assert "--release-date 2026-11-01T" in cmd
    assert "--episode-type full" in cmd
    assert "--explicit" not in cmd


def _scheduled_publishing_job(tmp_path, publish_timestamp):
    env = dict(os.environ, PODCAST_ENGINE_STATE_DIR=str(tmp_path / "state"))
    db, job = _create(tmp_path, payload={
        "preset": "interview", "publish_timestamp": publish_timestamp})
    verdict = tmp_path / "verdict.json"
    verdict.write_text(json.dumps({
        "step": 9, "pass": True, "mechanical_pass": True, "judge_pass": True,
        "tier1_failures": [], "rubric_failures": [], "fabrication_failed": False,
        "rubric": _ten_scores(9)}, indent=2), encoding="utf-8")
    _state(db, "artifact", "--job-id", job, "--step", "9", "--kind",
           "qc-verdict", "--file", verdict, env=env)
    outputs = {
        "episode_title": "T", "cover_image_url": "https://x/c.jpg",
        "episode_package_url": "https://x/p", "episode_description": "x" * 800,
        "speech_script_url": "https://x/s", "book_teaser_url": "https://x/t",
        "mp3_media_url": "https://x/a.mp3", "podbean_permalink": "https://x/live",
    }
    for field, value in outputs.items():
        _state(db, "output", "--job-id", job, "--field", field, "--value", value,
               env=env)
    for target in ("researching", "writing", "in_qc", "generating_art",
                   "producing_audio", "publishing"):
        _state(db, "advance", "--job-id", job, "--to", target, env=env)
    return db, job, env


def test_scheduled_episode_is_not_live_before_its_time(tmp_path, capsys):
    import argparse
    db, job, env = _scheduled_publishing_job(tmp_path, "2031-01-01T00:00:00Z")
    os.environ["PODCAST_ENGINE_STATE_DIR"] = str(tmp_path / "state")
    try:
        rc = d.cmd_next(argparse.Namespace(job_id=job, db_path=str(db), json=True))
        out = json.loads(capsys.readouterr().out)
    finally:
        os.environ.pop("PODCAST_ENGINE_STATE_DIR", None)
    assert rc == d.EXIT_OK
    assert out["step"] is None and out["command"] is None
    assert out["scheduled"] is True
    assert out["goes_live_at"].startswith("2031-01-01")
    assert "not treated as live" in out["note"]


def test_a_release_time_in_the_past_is_live_and_gets_step_sixteen(tmp_path, capsys):
    import argparse
    db, job, env = _scheduled_publishing_job(tmp_path, "2020-01-01T00:00:00Z")
    os.environ["PODCAST_ENGINE_STATE_DIR"] = str(tmp_path / "state")
    try:
        rc = d.cmd_next(argparse.Namespace(job_id=job, db_path=str(db), json=True))
        out = json.loads(capsys.readouterr().out)
    finally:
        os.environ.pop("PODCAST_ENGINE_STATE_DIR", None)
    assert rc == d.EXIT_OK
    assert out["step"] == 16
    assert "link-back" in out["command"]
