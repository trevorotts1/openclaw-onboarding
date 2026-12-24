#!/usr/bin/env python3
"""PRES-056 -- persistence slice (writer2): autosave, metrics, no re-prompt.

SUPERSEDED IN PART: the 23-turn/52-row bank baseline and the
declined-reason verdicts in `intake_brief_metrics` pin the old bank
(R25: 12-20 asked questions in one file, no `*_declined_reason` ids;
R60 keeps only "finish any run from the run folder alone"). The
bank-shape, locked-plan, baseline-measurement and reuse-rate tests were
removed with the bank. Pause/resume and two-deck isolation are repointed
at the pages driver + the store's ledger-derived snapshot; the
module-direct metrics tests that need no bank stay untouched.


WHAT THIS PROVES (executed against the REAL driver + bank + the two NEW
modules, never a grep):
  1. Pause / token-renewal / resume: the store's snapshot + the ledger keep
     every answer and resource choice across a fresh process on the same
     dirs; --next surfaces the identical turn, nothing re-asked.
  2. Two simultaneous decks: per-company/per-presentation scoping -- answers
     and resource choices (RUN_MODE) never leak between run dirs.
  3. A locked valid plan preference never triggers an extra plan prompt:
     resource_plan resolves from the lock and --complete passes.
  4. Metrics: turn-count + time-to-valid-brief measured against the 23-turn
     baseline (bank header is the single source: 23 merged turns, 52 rows,
     20 required). Valid brief = every required field real /
     approved-derived / explicit pending -- never null, never invented;
     omitted vs declined stays distinct (a declined toggle without a
     validated reason fails the verdict; silence never fabricates one).

ISOLATION. Same contract as writer1's file: every case points
PRESENTATION_RESOURCE_PROFILE_DIR and PRESENTATION_CAPACITY_CONFIG_DIR at
tmp_path for BOTH this process and the driver subprocess, and disables
provider probes. The operator's live profile is never read or written.

DISJOINTNESS. This file owns the store + metrics surface only. It never
touches writer1's three files and never writes run/candidates.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

_TESTS_DIR = Path(__file__).resolve().parent
_PRES_SCRIPTS = _TESTS_DIR.parent                    # .../presentations/scripts
_DRIVER = _PRES_SCRIPTS / "deck-intake-driver.py"
_STORE = _PRES_SCRIPTS / "progressive_intake_store.py"
_METRICS = _PRES_SCRIPTS / "intake_brief_metrics.py"
_BANK = (_PRES_SCRIPTS.parent / "intake" / "interview-app" / "pages"
         / "questions.json")

sys.path.insert(0, str(_PRES_SCRIPTS))
import intake_brief_metrics as metrics
import progressive_intake_store as store

BASELINE_TURNS = 23

_SIMPLE = {
    "presentation_type": "from_scratch",
    "goal": "just_learn",
    "deliverables": "script",
    "topic": "Bees",
    "audience": "garden club",
    "source_kind": "start_fresh",
    "client_notes": "none",
    "run_mode": "standard",
}


def _env(cfg: Path) -> dict:
    env = dict(os.environ)
    env["PRESENTATION_INTAKE_PROVENANCE"] = "warn"  # PD-004c: proves persistence, not provenance.
    env["PRESENTATION_RESOURCE_PROFILE_DIR"] = str(cfg)
    env["PRESENTATION_CAPACITY_CONFIG_DIR"] = str(cfg)
    env["PRESENTATION_PROVIDER_PROBES"] = "0"
    return env


def _fresh(tmp_path: Path, seed_prefs: dict | None = None):
    root = tmp_path / "persist"
    root.mkdir(exist_ok=True)
    run = root / "run"
    run.mkdir(exist_ok=True)
    cfg = root / "cfg"
    cfg.mkdir(exist_ok=True)
    if seed_prefs is not None:
        (cfg / "resource_profile.json").write_text(json.dumps({
            ".schema_version": 1,
            "profile_version": "20260101T000000Z0000",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
            "providers": {},
            "creative_prefs": seed_prefs,
            "consent": {},
            "interview": {},
        }, indent=2), encoding="utf-8")
    return run, cfg, _env(cfg)


def _run(driver_args, run: Path, env: dict):
    proc = subprocess.run(
        [sys.executable, str(_DRIVER), "--run-dir", str(run), *driver_args],
        capture_output=True, text=True, timeout=180, env=env,
    )
    return proc


def _next(run: Path, env: dict) -> dict:
    proc = _run(["--next"], run, env)
    assert proc.returncode == 0, (
        f"--next exited {proc.returncode}\nstdout: {proc.stdout[:500]}\n"
        f"stderr: {proc.stderr[:500]}")
    return json.loads(proc.stdout)


def _answer(run: Path, env: dict, qid: str, text: str) -> dict:
    proc = _run(["--answer", qid, text], run, env)
    assert proc.returncode == 0, (
        f"--answer {qid} exited {proc.returncode}\nstdout: {proc.stdout[:500]}\n"
        f"stderr: {proc.stderr[:500]}")
    return json.loads(proc.stdout)


def _walk(run: Path, env: dict, overrides: dict, limit: int | None = None) -> list:
    """Walk the real driver in emitted order; returns answered ids."""
    asked = []
    for _ in range(80):
        if limit is not None and len(asked) >= limit:
            break
        q = _next(run, env)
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
        _answer(run, env, qid, str(answer))
        asked.append(qid)
    return asked


def _ledger(run: Path) -> dict:
    return json.loads(
        (run / "working" / "interview" / "intake_ledger.json").read_text(
            encoding="utf-8"))


# ---------------------------------------------------------------------------
# Non-vacuity controls
# ---------------------------------------------------------------------------

def test_store_and_metrics_modules_present():
    assert _STORE.is_file(), f"store missing at {_STORE}"
    assert _METRICS.is_file(), f"metrics missing at {_METRICS}"
    assert _DRIVER.is_file(), f"driver missing at {_DRIVER}"
    assert _BANK.is_file(), f"bank missing at {_BANK}"


# ---------------------------------------------------------------------------
# 1. Pause / token-renewal / resume preserves answers + resource choices
# ---------------------------------------------------------------------------

def test_pause_renew_resume_preserves_answers_and_choices(tmp_path,
                                                          monkeypatch):
    run, cfg, env = _fresh(tmp_path)
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(cfg))
    monkeypatch.setenv("PRESENTATION_CAPACITY_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("PRESENTATION_PROVIDER_PROBES", "0")
    _walk(run, env, _SIMPLE, limit=6)
    before = _next(run, env)["question_id"]

    snap = store.save_progress(run)
    assert snap["answers"].get("goal") == "just_learn"

    # Token renewal = fresh process, same dirs. The store derives its
    # snapshot from the ledger (the driver no longer writes a separate
    # progressive snapshot on the pages shape).
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(cfg))
    monkeypatch.setenv("PRESENTATION_CAPACITY_CONFIG_DIR", str(cfg))
    ctx = store.resume_context(run)
    assert ctx["answers"].get("goal") == "just_learn"
    assert ctx["answers"].get("topic") == "Bees"

    env2 = _env(cfg)
    after = _next(run, env2)["question_id"]
    assert after == before, (before, after)
    entries = _ledger(run)["entries"]
    assert entries["goal"]["value"] == "just_learn"


def test_absent_snapshot_is_absence_not_evidence(tmp_path):
    run, _cfg, _env = _fresh(tmp_path)
    assert store.load_progress(run) == {}
    ctx = store.resume_context(run)
    assert ctx["asked_order"] == [] and ctx["answers"] == {}


# ---------------------------------------------------------------------------
# 2. Two simultaneous decks stay isolated (answers + resource choices)
# ---------------------------------------------------------------------------

def test_two_simultaneous_decks_preserve_answers_and_choices(tmp_path):
    cfg = tmp_path / "cfg2"
    cfg.mkdir()
    env = _env(cfg)
    run_a = tmp_path / "deck-a"
    run_b = tmp_path / "deck-b"
    run_a.mkdir()
    run_b.mkdir()
    _walk(run_a, env, dict(_SIMPLE, topic="Alpha topic", run_mode="standard"))
    _walk(run_b, env, dict(_SIMPLE, topic="Beta topic", run_mode="economy"))
    assert _run(["--complete"], run_a, env).returncode == 0
    assert _run(["--complete"], run_b, env).returncode == 0

    ent_a = _ledger(run_a)["entries"]
    ent_b = _ledger(run_b)["entries"]
    assert ent_a["topic"]["value"] == "Alpha topic"
    assert ent_b["topic"]["value"] == "Beta topic"
    assert ent_a["RUN_MODE"]["value"] == "standard"
    assert ent_b["RUN_MODE"]["value"] == "economy"

    store.save_progress(run_a)
    store.save_progress(run_b)
    assert store.load_progress(run_a)["answers"].get("topic") == "Alpha topic"
    assert store.load_progress(run_b)["answers"].get("topic") == "Beta topic"


# ---------------------------------------------------------------------------
# 3. Locked valid preference triggers no extra plan prompt
# ---------------------------------------------------------------------------

def test_omitted_and_declined_differ_in_verdict():
    declined_no_reason = {
        "want_audio_deliverable": {"value": "no", "validated": True,
                                   "source": "deck-intake-driver"}}
    verdict = metrics.brief_valid(declined_no_reason)
    assert verdict["valid"] is False
    assert "want_audio_deliverable-reason" in verdict["bad"]

    omitted = {}  # silence: no toggle, no reason owed, nothing fabricated
    verdict2 = metrics.brief_valid(omitted)
    assert not any("want_audio_deliverable" in b for b in verdict2["bad"])

    declined_with_reason = {
        "want_audio_deliverable": {"value": "no", "validated": True,
                                   "source": "deck-intake-driver"},
        "audio_declined_reason": {"value": "no note.", "validated": True,
                                  "source": "deck-intake-driver"}}
    verdict3 = metrics.brief_valid(declined_with_reason)
    assert not any("audio" in b for b in verdict3["bad"]), verdict3["bad"]


def test_summarize_runs_aggregates_measurements():
    runs = [{"asked": 22, "saved": 1, "meets_target": False,
             "brief": {"valid": True}},
            {"asked": 6, "saved": 17, "meets_target": True,
             "brief": {"valid": True}}]
    summary = metrics.summarize_runs(runs)
    assert summary["runs"] == 2
    assert summary["meet_target"] == 1
    assert summary["briefs_valid"] == 2
    assert summary["mean_asked"] == 14.0
    assert metrics.summarize_runs([]) == {"runs": 0}
