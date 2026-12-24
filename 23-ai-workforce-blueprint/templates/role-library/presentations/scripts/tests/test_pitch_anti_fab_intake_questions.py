#!/usr/bin/env python3
"""test_pitch_anti_fab_intake_questions.py — F11 regression pin.

GROUND TRUTH THIS FILE PINS
----------------------------
pitch_engines_check.chk_branded_method reads `intake.json`'s TRUE ROOT
`named_methodology` key directly -- deliberate anti-fabrication design: the
copywriter must never be able to invent a method name, only the CLIENT can
supply it (or tap a drafted one).

SUPERSEDED IN PART: Presentation Dept spec drops the mandatory version.
`pages/questions.json` carries `named_methodology` as an OPTIONAL plan row
(`required: false`, "It has no name. Go on without one.", tap-to-accept
draft per R59), and there is no `time_to_result` question at all. The old
required+blocking bank rows (both questions, conditional on
`pitch_included`) were removed with the bank. What survives, pinned here:
the driver still writes the client's answered name at the intake root, the
real checker still passes its anti-fabrication clause when the client
supplied the name, and still flags AF-METHOD-FABRICATED when they did not.
(The checker's separate `time_to_result` clause now has no supplying
question; see the unit report question.)

Unit-level, no kie.ai spend, no renderer, no network.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent
PRES_DEPT = SCRIPTS.parent
PAGES_PATH = (PRES_DEPT / "intake" / "interview-app" / "pages"
              / "questions.json")
DRIVER_PATH = SCRIPTS / "deck-intake-driver.py"

sys.path.insert(0, str(SCRIPTS))

import pytest  # noqa: E402

import pitch_engines_check as pec  # noqa: E402


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _load_pages() -> dict:
    return json.loads(PAGES_PATH.read_text(encoding="utf-8"))


def _question(pages: dict, qid: str) -> dict:
    for q in pages.get("questions", []):
        if q.get("id") == qid:
            return q
    raise AssertionError(f"question id {qid!r} not found in {PAGES_PATH}")


def _run_driver(run_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(DRIVER_PATH), "--run-dir", str(run_dir), *args],
        capture_output=True, text=True,
        # PD-004c: this file proves anti-fabrication, not provenance.
        env={**os.environ, "PRESENTATION_INTAKE_PROVENANCE": "warn"},
    )


def _drive_minimal_intake(run_dir: Path, named_methodology: str) -> dict:
    """Drive the REAL deck-intake-driver.py CLI (never a hand-authored
    intake.json) in question order through --next/--answer, answering
    `named_methodology` with the supplied client answer when the plan
    screen emits it, then --complete. Returns the written intake.json.
    """
    overrides = {
        "presentation_type": "from_scratch",
        "goal": "just_learn",
        "deliverables": "script",
        "topic": "Bees",
        "audience": "garden club",
        "source_kind": "start_fresh",
        "client_notes": "none",
        "named_methodology": named_methodology,
    }
    run_dir.mkdir(parents=True, exist_ok=True)
    for _ in range(80):
        proc = _run_driver(run_dir, "--next")
        assert proc.returncode == 0, f"--next failed: {proc.stdout}\n{proc.stderr}"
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
        proc = _run_driver(run_dir, "--answer", qid, str(answer))
        assert proc.returncode == 0, f"{qid}={answer}: {proc.stdout}\n{proc.stderr}"
    proc = _run_driver(run_dir, "--complete")
    assert proc.returncode == 0, f"--complete failed: {proc.stdout}\n{proc.stderr}"
    intake_path = run_dir / "working" / "copy" / "intake.json"
    assert intake_path.is_file(), "driver did not write working/copy/intake.json"
    return json.loads(intake_path.read_text(encoding="utf-8"))


ARC_COPY_WITH_METHOD_AND_EXPECTATION = (
    "<!-- ARC: NAMED_METHOD -->\n"
    "Introducing the Three-Move Pipeline System.\n\n"
    "<!-- ARC: EXPECTATION -->\n"
    "Most clients see their first shift within 2 weeks, and the full "
    "result lands by week 8.\n"
)


# ---------------------------------------------------------------------------
# 1. the question file itself
# ---------------------------------------------------------------------------
class TestPagesAntiFabricationQuestions:
    def test_named_methodology_is_an_optional_plan_row(self):
        pages = _load_pages()
        q = _question(pages, "named_methodology")
        assert q.get("storeOn") == "deck_brief.NAMED_METHODOLOGY"
        assert q.get("required") is False
        assert q.get("screen") == "plan"
        assert q.get("none_label") == "It has no name. Go on without one."
        assert q.get("recommended") == {"from": "draft"}

    def test_time_to_result_is_the_one_m8_question(self):
        # M8 (2026-12-24): exactly one time question, right after the offer
        # list, in the owner's words. When it is asked (offer deck, switch
        # on old, no stated time) is enforced by the doors + writer.
        pages = _load_pages()
        rows = pages.get("questions", [])
        times = [q for q in rows if q.get("id") == "time_to_result"]
        assert len(times) == 1
        q = times[0]
        assert q.get("prompt") == "How soon does your buyer see the result?"
        assert q.get("storeOn") == "deck_brief.TIME_TO_RESULT"
        assert q.get("required") is False
        assert q.get("conditional_on") == {"id": "needs_offer", "equals": "yes"}
        stack = _question(pages, "offer_stack")
        assert stack.get("order") < q.get("order") < _question(pages, "proof").get("order")

    def test_named_methodology_store_target_is_the_row_storeon(self):
        pages = _load_pages()
        q = _question(pages, "named_methodology")
        assert q.get("storeOn") == "deck_brief.NAMED_METHODOLOGY"
        assert "storeTarget" not in pages or (
            pages["storeTarget"].get("NAMED_METHODOLOGY")
            == "deck_brief.NAMED_METHODOLOGY")


# ---------------------------------------------------------------------------
# 2 + 3. end-to-end through the REAL driver + the REAL checker
# ---------------------------------------------------------------------------
class TestDriverAndPitchCheckIntegration:
    def test_driver_writes_true_root_flat_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            intake = _drive_minimal_intake(
                run_dir, "Three-Move Pipeline System")
            assert intake.get("named_methodology") == "Three-Move Pipeline System"
            assert "time_to_result" not in intake

    def test_pitch_check_anti_fabrication_clause_passes_when_answered(self):
        """The exact consumer (pitch_engines_check.py) sees the client's own
        answer and does NOT auto-fail AF-NO-BRANDED-METHOD /
        AF-METHOD-FABRICATED."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            intake = _drive_minimal_intake(
                run_dir, "Three-Move Pipeline System")
            run = {
                "intake": intake,
                "slides_copy": ARC_COPY_WITH_METHOD_AND_EXPECTATION,
                "method_approval": None,
            }
            method_fails = pec.chk_branded_method(run)
            method_codes = {f.get("code") for f in method_fails if "code" in f}
            assert "AF-NO-BRANDED-METHOD" not in method_codes
            assert "AF-METHOD-FABRICATED" not in method_codes

    def test_pitch_check_still_fails_when_fields_absent(self):
        """NON-VACUOUSNESS PROOF: drive the SAME real driver but withhold the
        name (empty answer -- the "go on without one" path submits no name)
        -- the anti-fab check must still fire, proving the passes-when-
        answered test above is a real assertion, not a tautology."""
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            intake = _drive_minimal_intake(run_dir, "")
            assert intake.get("named_methodology") in (None, "")
            assert "time_to_result" not in intake
            run = {
                "intake": intake,
                "slides_copy": ARC_COPY_WITH_METHOD_AND_EXPECTATION,
                "method_approval": None,
            }
            method_fails = pec.chk_branded_method(run)
            method_codes = {f.get("code") for f in method_fails if "code" in f}
            assert "AF-METHOD-FABRICATED" in method_codes, (
                "a NAMED_METHOD beat with no client-supplied name and no "
                "owner_approved record must still be flagged as fabricated")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
