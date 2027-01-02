#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: lost intake case close (audit fix 9)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB with the
# real shipped schema. Covers the intake case closing block in journey.py:
#   1. An open intake case that dropped out of intake-open-cases.json closes
#      only when the saved handoff 3 journey evidence proves a job now exists
#      for that submission (observed_job_ids, or a same-contact job created in
#      the submission window).
#   2. Without that proof the case stays open, however old it is; it never
#      closes by age.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_intake_close.py
# =============================================================================
"""Deterministic tests for the lost intake case closing block in journey.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "journey.py"

def _load_module():
    spec = importlib.util.spec_from_file_location("journey", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

J = _load_module()

class JourneyIntakeCloseTest(unittest.TestCase):
    """Throwaway file DB, ledger and state dirs; no intake-open-cases.json, so
    every open missing or ambiguous case has dropped out of the reconcile list."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-intake-close-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "show_name TEXT, contact_id TEXT, status TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _add_job(self, job_id, contact_id, created_at):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, contact_id, status, created_at, updated_at) "
            "VALUES (?,?,?,?,?)",
            (job_id, contact_id, "received", created_at, created_at),
        )
        conn.close()

    def _add_open_case(self, case_id, journey_id, contact_id, opened_at,
                       observed_job_ids, submitted_at):
        """An open intake case plus the saved handoff 3 journey evidence from
        the sweep that opened it."""
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_cases (case_id, journey_id, contact_id, handoff, kind, "
            "state, owner, opened_at, last_checked_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (case_id, journey_id, contact_id, 3, "missing", "open", "operator",
             opened_at, opened_at),
        )
        evidence = {
            "proof": "none", "source": "intake_open_cases", "kind": "missing",
            "submitted_at": submitted_at, "first_seen_at": opened_at,
            "last_seen_at": opened_at,
        }
        if observed_job_ids is not None:
            evidence["observed_job_ids"] = observed_job_ids
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, contact_id, handoff, state, "
            "evidence, owner, updated_at) VALUES (?,?,?,?,?,?,?)",
            (journey_id, contact_id, 3, "failed", json.dumps(evidence), "operator", opened_at),
        )
        conn.close()

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main([
                "--db-path", self.db, "--ledger-dir", self.ledger,
                "--state-dir", self.state, "sweep",
            ])
        self.assertEqual(code, 0, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def _case(self, case_id):
        conn = J._connect(self.db)
        row = conn.execute("SELECT * FROM podcast_cases WHERE case_id = ?", (case_id,)).fetchone()
        conn.close()
        return dict(row)

    def test_saved_handoff_evidence_closes_the_case_when_the_job_exists(self):
        self._add_job("job-1", "c1", "2027-01-01T12:00:00Z")
        self._add_open_case("sub-1", "jrn-sub-1", "c1", "2026-12-01T00:00:00Z",
                            ["job-1"], "2027-01-01T11:00:00Z")
        out = self._sweep()
        case = self._case("sub-1")
        self.assertEqual(case["state"], "resolved")
        self.assertIn("submission matched to job job-1", case["outcome"])
        self.assertGreaterEqual(out["cases_resolved"], 1)

    def test_same_contact_job_in_the_submission_window_closes_the_case(self):
        self._add_job("job-2", "c2", "2027-01-01T12:00:00Z")
        self._add_open_case("sub-2", "jrn-sub-2", "c2", "2026-12-01T00:00:00Z",
                            [], "2027-01-01T11:00:00Z")
        self._sweep()
        case = self._case("sub-2")
        self.assertEqual(case["state"], "resolved")
        self.assertIn("submission matched to job job-2", case["outcome"])

    def test_case_stays_open_without_job_proof_however_old(self):
        self._add_open_case("sub-3", "jrn-sub-3", "c3", "2020-01-01T00:00:00Z",
                            [], "2020-01-01T00:00:00Z")
        self._sweep()
        case = self._case("sub-3")
        self.assertEqual(case["state"], "open")
        self.assertIsNone(case["resolved_at"])

    def test_same_contact_job_outside_the_window_does_not_close_the_case(self):
        self._add_job("job-4", "c4", "2027-01-04T00:00:00Z")
        self._add_open_case("sub-4", "jrn-sub-4", "c4", "2027-01-01T00:00:00Z",
                            [], "2027-01-01T00:00:00Z")
        self._sweep()
        case = self._case("sub-4")
        self.assertEqual(case["state"], "open")

if __name__ == "__main__":
    unittest.main()
