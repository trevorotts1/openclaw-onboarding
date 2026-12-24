"""EVERY invocable intake driver must record the client's RUN-MODE declaration.

SUPERSEDED SHAPE: run mode is no longer a subfield of the merged
`resource_plan` turn. Presentation Dept spec R9 keeps the modes and U22
puts `run_mode` on the plan screen as its own row in
`pages/questions.json` (R57: one question file at every door). The gate
below now walks each discovered driver in order to that row and reads
back the same ledger key the poller reads.


WHAT WENT WRONG. Two intake implementations existed against the SAME question
bank (intake/deck-intake-questions.json): the role-library driver, which mirrors
the order-9 ``resource_plan`` turn's ``run_mode`` subfield onto the ``RUN_MODE``
ledger key via ``_record_run_mode()``, and the two skill-23 copies
(``23-ai-workforce-blueprint/scripts/deck-intake-driver.py`` and
``deck-intake-turngate.py``), which did not. Both banks, one behaviour missing.

A client answering that turn with "mode: ultra" through either copy got
``{"status": "accepted", ... "validated": true}`` back -- a success -- while
RUN_MODE was silently dropped. ``presentation-intake-poll.sh::read_run_mode()``
reads exactly that ledger key to set the run-mode door (``launcher --mode`` on
the resume path, ``PRESENTATION_MODE`` on the new-intake path), so it found
nothing and the run executed STANDARD. Ultra was declared and never delivered,
and nothing anywhere failed.

WHY THIS TEST IS BEHAVIOURAL, NOT A GREP. A string check for "_record_run_mode"
or "RUN_MODE" is satisfied by a comment mentioning it -- which is exactly how a
gate whose clause was a literal-string grep got broken by accident in this repo.
So each driver is EXECUTED against a real run directory and the ledger it
actually wrote is read back.

WHY IT DISCOVERS RATHER THAN LISTS. The defect was a NEW copy appearing beside
an old one. Hard-coding today's three paths would let tomorrow's fourth copy
reintroduce it untested, so every ``deck-intake-*.py`` in either scripts
directory that exposes the answer-recording CLI is collected and must pass.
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
_SKILL23 = _PRES_SCRIPTS.parents[3]                  # .../23-ai-workforce-blueprint
_SKILL23_SCRIPTS = _SKILL23 / "scripts"
_PAGES = (_PRES_SCRIPTS.parent / "intake" / "interview-app" / "pages"
          / "questions.json")

# The pages row that carries the run-mode axis, and the ledger key it lands on.
_RUN_MODE_TURN = "run_mode"
_RUN_MODE_KEY = "RUN_MODE"
_WALK_OVERRIDES = {
    "presentation_type": "from_scratch",
    "goal": "just_learn",
    "deliverables": "script",
    "topic": "Sample topic",
    "audience": "sample audience",
    "source_kind": "start_fresh",
    "client_notes": "none",
}


def _is_intake_driver(path: Path) -> bool:
    """A driver is a deck-intake script exposing the answer-recording CLI.

    Anchored on the CLI surface rather than the filename so a rename (which is
    how deck-intake-turngate.py came to exist) cannot slip a copy past this
    gate, and so non-driver helpers that merely sit in the same directory are
    not dragged in.
    """
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return '"--answer"' in src or "'--answer'" in src


def _discover_drivers() -> list:
    found = []
    for d in (_PRES_SCRIPTS, _SKILL23_SCRIPTS):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("deck-intake-*.py")):
            if _is_intake_driver(p):
                found.append(p)
    return found


_DRIVERS = _discover_drivers()
_IDS = [str(p.relative_to(_SKILL23.parent)) for p in _DRIVERS]


def _record(driver: Path, run_dir: Path, run_mode):
    """Walk one driver in order to the `run_mode` row; return (proc, ledger).

    With run_mode=None the walk stops the moment the driver emits the row:
    nothing declared, nothing recorded. With a mode, that row is answered
    with it; every other emitted question takes its first allowed value or
    a sample text (the axis under test is the run-mode ledger key, not the
    answers around it)."""
    # Never use the operator's live profile for an offline regression.
    cfg = run_dir / "test-profile"
    cfg.mkdir(exist_ok=True)
    (cfg / "resource_profile.json").write_text(json.dumps({
        ".schema_version": 1,
        "providers": {"deepseek-direct": {"provider": "deepseek-direct",
                     "presence": True, "wired_models": ["deepseek-flash"]}},
        "creative_prefs": {}, "consent": {}, "interview": {}
    }))
    env = dict(os.environ, PRESENTATION_INTAKE_PROVENANCE="warn",
               PRESENTATION_RESOURCE_PROFILE_DIR=str(cfg),
               PRESENTATION_CAPACITY_CONFIG_DIR=str(cfg),
               PRESENTATION_PROVIDER_PROBES="0")
    answers = dict(_WALK_OVERRIDES)
    if run_mode is not None:
        answers[_RUN_MODE_TURN] = run_mode

    def call(*args):
        return subprocess.run(
            [sys.executable, str(driver), "--run-dir", str(run_dir), *args],
            capture_output=True, text=True, timeout=120, env=env)

    proc = None
    for _ in range(80):
        proc = call("--next")
        if proc.returncode != 0:
            break
        try:
            q = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            break
        if q.get("status") == "complete" or not q.get("question_id"):
            break
        qid = q["question_id"]
        if run_mode is None and qid == _RUN_MODE_TURN:
            break
        if qid in answers:
            answer = answers[qid]
        elif q.get("allowed_values"):
            answer = str(q["allowed_values"][0])
        elif q.get("kind") == "integer":
            answer = "45"
        else:
            answer = "sample text"
        proc = call("--answer", qid, str(answer))
        if proc.returncode != 0:
            break
    if run_mode is not None:
        # The RUN_MODE mirror key lands in the ledger when the driver
        # finalizes (--complete), alongside the `run_mode` answer key the
        # walk just recorded.
        call("--complete")
    ledger_path = run_dir / "working" / "interview" / "intake_ledger.json"
    ledger = {}
    if ledger_path.is_file():
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            ledger = {}
    return proc, ledger


def _run_mode_value(ledger: dict):
    entry = (ledger.get("entries") or {}).get(_RUN_MODE_KEY)
    if isinstance(entry, dict):
        return entry.get("value")
    return entry


# ---------------------------------------------------------------------------
# Discovery control -- a gate that inspects nothing must never report green.
# ---------------------------------------------------------------------------

def test_discovery_found_the_drivers():
    """Without this, an empty _DRIVERS list would make every parametrised case
    below vanish and the suite would pass having proved nothing. The canonical
    role-library driver must be among them."""
    assert _DRIVERS, (
        "no intake drivers discovered under "
        f"{_PRES_SCRIPTS} or {_SKILL23_SCRIPTS} -- the run-mode gate inspected "
        "nothing. Either the layout moved or _is_intake_driver() no longer "
        "recognises the answer-recording CLI."
    )
    canonical = _PRES_SCRIPTS / "deck-intake-driver.py"
    assert canonical in _DRIVERS, (
        f"the canonical driver {canonical} was not discovered; the gate is "
        "not looking where the shipping implementation lives."
    )


def test_the_run_mode_axis_is_the_pages_run_mode_row():
    """Anchors the fixture: if the pages file ever moves the run_mode axis,
    the parametrised cases would silently stop exercising it while still
    passing. Fail here instead, loudly."""
    pages = json.loads(_PAGES.read_text(encoding="utf-8"))
    row = next((q for q in pages["questions"] if q.get("id") == _RUN_MODE_TURN), None)
    assert row is not None, f"{_RUN_MODE_TURN} row is gone from pages/questions.json"
    assert row.get("storeOn") == "pre_presentation_capture.RUN_MODE"
    assert row.get("screen") == "plan"
    assert [str(v).lower() for v in (row.get("allowed_values") or [])] == [
        "ultra", "standard", "economy"]


# ---------------------------------------------------------------------------
# The gate itself -- executed, per driver.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("driver", _DRIVERS, ids=_IDS)
def test_declared_ultra_reaches_the_ledger(driver, tmp_path):
    """Declare ultra through this driver; RUN_MODE=ultra must land in the
    ledger presentation-intake-poll.sh reads. This is the whole defect."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    proc, ledger = _record(driver, run_dir, "ultra")

    assert proc.returncode == 0, (
        f"{driver} exited {proc.returncode} recording the run-mode turn\n"
        f"stdout: {proc.stdout[:800]}\nstderr: {proc.stderr[:800]}"
    )
    assert ledger, (
        f"{driver} wrote no readable intake ledger under {run_dir}\n"
        f"stdout: {proc.stdout[:800]}\nstderr: {proc.stderr[:800]}"
    )
    assert _run_mode_value(ledger) == "ultra", (
        f"{driver} accepted a client's ULTRA declaration but did not record "
        f"{_RUN_MODE_KEY} in the intake ledger. presentation-intake-poll.sh "
        "reads that key to open the run-mode door; without it the run "
        "silently executes STANDARD while every report says success. Every "
        "driver a caller can invoke must record the run mode -- delegate the "
        "ledger-writing commands to the canonical role-library driver rather "
        "than reimplementing them. Ledger entries seen: "
        f"{sorted((ledger.get('entries') or {}).keys())}"
    )


@pytest.mark.parametrize("driver", _DRIVERS, ids=_IDS)
def test_no_declaration_records_no_run_mode(driver, tmp_path):
    """The negative half of the gate. Without it, a driver that hardcoded
    RUN_MODE="ultra" unconditionally would pass the test above -- and would
    launch every client at the operator ceiling. Absence must stay absence:
    nothing silently escalates to ultra."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    proc, ledger = _record(driver, run_dir, None)

    assert proc.returncode == 0, (
        f"{driver} exited {proc.returncode} on a mode-less answer\n"
        f"stderr: {proc.stderr[:800]}"
    )
    assert _run_mode_value(ledger) is None, (
        f"{driver} invented a run mode from an answer that declared none "
        f"(recorded {_run_mode_value(ledger)!r}). An omitted declaration must "
        "record NOTHING so the launcher's own default applies -- never ultra "
        "by default."
    )
