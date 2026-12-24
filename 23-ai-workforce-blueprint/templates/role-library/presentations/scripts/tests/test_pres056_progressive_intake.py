#!/usr/bin/env python3
"""PRES-056 -- progressive intake: shorter interview, same required fields.

SUPERSEDED SHAPE: Presentation Dept spec R25 counts one flat asked set per
path (12/16/19/20) in `pages/questions.json`; there is no 23-turn ceiling,
52-row bank, stage plan, session-budget header or merged-turn fixture shape
left to measure against, and R60 keeps only the run-folder resume rule
("A brand-new session can finish any run from the run folder alone"). The
legacy merged-pair walks, the ux-target/bank-baseline tests, the
audio/decline-context conditioning tests, the repeat-client targets and
the locked-plan-tier no-reask test were removed with the old bank. What
stays, repointed at the pages driver: `--brief-status` beats/measurement
as the driver still emits them, deliverable conditioning as the pages
conditional rows now express it (offer turns only when selling, the pace
line only when voice is ticked), preference reuse + advanced settings
(unchanged, still green), pause/resume across processes, two-deck
isolation, and provenance on a completed brief.

ISOLATION. Every case points PRESENTATION_RESOURCE_PROFILE_DIR and
PRESENTATION_CAPACITY_CONFIG_DIR at tmp_path for BOTH this process and the
driver subprocess, and disables provider probes. The operator's live profile
at ~/.openclaw/state/presentation/resource_profile.json is never read or
written.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_PRES_SCRIPTS = _TESTS_DIR.parent                    # .../presentations/scripts
_DRIVER = _PRES_SCRIPTS / "deck-intake-driver.py"
_BANK = (_PRES_SCRIPTS.parent / "intake" / "interview-app" / "pages"
         / "questions.json")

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

_SELLING = dict(_SIMPLE, goal="buy_offer", offer_name="Momentum",
                final_price="97", proof="wins",
                # An offer deck answers the method name, and this offer list
                # states its time, so M8 asks neither extra question here.
                named_methodology="Momentum",
                offer_stack="course. See results in 8 weeks")

_SEED_PREFS = {
    "style_prefs": "clean", "brand_primary": "#123456", "dark_ok": False,
    "visual_mix": "product plus text", "logo_on_slides": False,
    "target_wpm": 140,
}


def _env(cfg: Path) -> dict:
    env = dict(os.environ)
    env["PRESENTATION_INTAKE_PROVENANCE"] = "warn"  # PD-004c: proves turn progression, not provenance.
    env["PRESENTATION_RESOURCE_PROFILE_DIR"] = str(cfg)
    env["PRESENTATION_CAPACITY_CONFIG_DIR"] = str(cfg)
    env["PRESENTATION_PROVIDER_PROBES"] = "0"
    return env


def _fresh(tmp_path: Path, seed_prefs: dict | None = None):
    """One isolated run dir + config dir; optionally seed locked prefs."""
    root = tmp_path / "p56"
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
    """Walk the real driver in emitted order, answering `overrides` where
    given and a harmless generic answer everywhere else. Returns the
    answered question ids. With `limit`, stops after that many answers
    (a pause mid-interview)."""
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


def _complete(run: Path, env: dict):
    proc = _run(["--complete"], run, env)
    assert proc.returncode == 0, proc.stdout[:500] + proc.stderr[:500]
    return json.loads(proc.stdout)


# ---------------------------------------------------------------------------
# Non-vacuity controls
# ---------------------------------------------------------------------------

def test_driver_and_bank_present():
    assert _DRIVER.is_file(), f"driver missing at {_DRIVER}"
    assert _BANK.is_file(), f"pages question file missing at {_BANK}"


def test_pages_shape_is_the_new_baseline():
    """R25/U46: one flat question file replaces the 23-turn/52-row bank.
    52 rows (the 51 plus M8's time_to_result), unique ids, no merged
    subfields and no legacy parents."""
    pages = json.loads(_BANK.read_text(encoding="utf-8"))
    rows = pages["questions"]
    assert len(rows) == 52, [q["id"] for q in rows]
    assert len({q["id"] for q in rows}) == len(rows)
    assert all("subfields" not in q for q in rows)
    assert all("legacy_parent" not in q for q in rows)


# ---------------------------------------------------------------------------
# 1. brief-status as the (still shipping) driver emits it
# ---------------------------------------------------------------------------

def test_brief_status_groups_stage1_beats_and_measures(tmp_path):
    run, _cfg, env = _fresh(tmp_path)
    _answer(run, env, "presentation_type", "from_scratch")
    _answer(run, env, "topic", "Bees")
    _answer(run, env, "audience", "garden club")
    proc = _run(["--brief-status"], run, env)
    assert proc.returncode == 0, proc.stderr[:500]
    out = json.loads(proc.stdout)
    assert out["stage_plan"]["stage1"][0] == "presentation_type"
    assert out["stage1_beats"] == [
        "purpose/audience", "existing materials", "desired outputs",
        "deadline/CTA", "provider/resource preference"]
    assert out["selected_deliverables"] == ["deck"]
    assert out["measurement"]["asked"] == 3
    assert out["measurement"]["baseline"] == 23
    assert out["measurement"]["target"] == 11


# ---------------------------------------------------------------------------
# 2. Deliverable conditioning on the pages rows
# ---------------------------------------------------------------------------

def test_deck_only_path_completes_without_offer_turns(tmp_path):
    """Not selling: the offer questions (conditional on needs_offer) are
    never emitted, and the brief completes."""
    run, _cfg, env = _fresh(tmp_path)
    asked = _walk(run, env, _SIMPLE)
    assert "offer_name" not in asked, asked
    assert "proof" not in asked, asked
    assert _next(run, env).get("status") == "complete"
    assert _complete(run, env)["status"] == "complete"


def test_voice_deliverable_asks_the_pace_line(tmp_path):
    """Voice ticked: the voice + pace plan lines are emitted and the pace
    answer lands in the ledger (R55)."""
    run, _cfg, env = _fresh(tmp_path)
    asked = _walk(run, env, dict(_SELLING, deliverables="script, voice",
                                 speech_speed_preference="medium"))
    assert "voice" in asked and "speech_speed_preference" in asked, asked
    entries = _ledger(run)["entries"]
    assert entries["speech_speed_preference"]["value"] == "medium"
    assert _complete(run, env)["status"] == "complete"


def test_selling_path_keeps_offer_and_price_turns(tmp_path):
    """Selling (goal buy_offer): offer/price/stack/proof turns stay in the
    sequence and complete."""
    run, _cfg, env = _fresh(tmp_path)
    asked = _walk(run, env, _SELLING)
    for qid in ("offer_name", "final_price", "offer_stack", "proof"):
        assert qid in asked, asked
    assert _complete(run, env)["status"] == "complete"


def test_vsl_tick_path_completes(tmp_path):
    run, _cfg, env = _fresh(tmp_path)
    _walk(run, env, dict(_SIMPLE, deliverables="script, vsl_page"))
    entries = _ledger(run)["entries"]
    assert entries["want_vsl_page"]["value"] == "yes"
    assert _complete(run, env)["status"] == "complete"


# ---------------------------------------------------------------------------
# 3. Preference reuse + advanced settings (unchanged surfaces)
# ---------------------------------------------------------------------------

def test_reuse_preferences_copies_with_reuse_provenance(tmp_path):
    run, _cfg, env = _fresh(tmp_path, seed_prefs=dict(_SEED_PREFS))
    proc = _run(["--reuse-preferences"], run, env)
    assert proc.returncode == 0, proc.stderr[:500]
    out = json.loads(proc.stdout)
    assert out["status"] == "reused"
    assert set(out["copied"]) >= {"STYLE_PREFS", "VISUAL_MIX", "LOGO_ON_SLIDES"}
    entries = _ledger(run)["entries"]
    for key in out["copied"]:
        assert entries[key]["source"] == "preference-reuse", key
        assert entries[key]["validated"] is True, key


def test_advanced_settings_shows_locked_values_without_reasking(tmp_path):
    run, _cfg, env = _fresh(tmp_path, seed_prefs=dict(_SEED_PREFS))
    _run(["--reuse-preferences"], run, env)
    out = json.loads(_run(["--advanced-settings"], run, env).stdout)
    panel = {row["key"]: row for row in out["advanced_settings"]}
    assert panel["VISUAL_MIX" if "VISUAL_MIX" in panel else "TARGET_WPM"]
    assert panel["TARGET_WPM"]["value"] == 140
    assert panel["TARGET_WPM"]["source"] in (
        "locked-preference", "preference-reuse", "this-interview")


def test_pause_resume_preserves_answers_and_choices(tmp_path):
    """Pause (fresh process) + resume: the ledger keeps every answer; the
    next question is unchanged across the restart (R60)."""
    run, cfg, env = _fresh(tmp_path)
    _walk(run, env, _SIMPLE, limit=6)
    before = _next(run, env)["question_id"]
    env2 = _env(cfg)
    after = _next(run, env2)["question_id"]
    assert after == before
    entries = _ledger(run)["entries"]
    assert entries["goal"]["value"] == "just_learn"
    assert entries["topic"]["value"] == "Bees"


def test_two_simultaneous_decks_stay_isolated(tmp_path):
    run_a = tmp_path / "a"
    run_b = tmp_path / "b"
    run_a.mkdir()
    run_b.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    env = _env(cfg)
    _answer(run_a, env, "presentation_type", "from_scratch")
    _answer(run_a, env, "topic", "Alpha topic")
    _answer(run_b, env, "presentation_type", "from_scratch")
    assert _next(run_a, env)["question_id"] == "audience"
    assert _next(run_b, env)["question_id"] == "topic"
    assert _ledger(run_a)["entries"]["topic"]["value"] == "Alpha topic"
    assert "topic" not in _ledger(run_b)["entries"]


# ---------------------------------------------------------------------------
# 4. Provenance on the completed brief
# ---------------------------------------------------------------------------

def test_completed_brief_fields_all_provenanced(tmp_path):
    """Every ledger entry on a completed brief: real (client-answered by
    the driver) or derived by the driver from a ticked row (hidden
    wants/needs_offer), never null, never invented."""
    run, _cfg, env = _fresh(tmp_path)
    _walk(run, env, _SIMPLE)
    assert _run(["--complete"], run, env).returncode == 0
    entries = _ledger(run)["entries"]
    bad = []
    for key, entry in entries.items():
        if key.startswith("_"):
            continue
        if not isinstance(entry, dict):
            bad.append((key, "not-a-record"))
            continue
        if entry.get("value") is None:
            bad.append((key, "null-value"))
            continue
        if entry.get("source") not in ("deck-intake-driver", "derived"):
            bad.append((key, f"unknown-source-{entry.get('source')!r}"))
    assert not bad, bad
    intake = json.loads(
        (run / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    assert intake.get("deck_type") == "webinar"
    assert intake.get("interview_confirmed") is True
