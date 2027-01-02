#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: gate column (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py reading podcast_jobs.gate and reporting a gate wait as
# waiting_on_person instead of an unexplained unknown row.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_gate_column.py
# =============================================================================
"""Deterministic tests for the podcast_jobs.gate wait reason in journey.py."""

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


class JourneyGateColumnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-gate-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "contact_id TEXT, submission_fingerprint TEXT, status TEXT, product TEXT, "
            "gate TEXT, cover_image_url TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT)"
        )
        conn.close()
        self.addCleanup(self.tmp.cleanup)

    def _job(self, job_id, status, gate, artifact=False):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, contact_id, "
            "submission_fingerprint, status, product, gate, cover_image_url, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job_id, "cl1", "c1", "pd-" + job_id, status, "roundtable", gate,
             "https://example.invalid/cover.jpg", "2027-01-01T00:00:00Z",
             "2027-01-01T01:00:00Z"),
        )
        if artifact:
            conn.execute(
                "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
                "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
                (job_id, "9", "judge", "x", json.dumps({"pass": True}),
                 "2027-01-01T00:30:00Z"),
            )
        conn.close()

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "sweep"])
        self.assertEqual(code, 0, buf.getvalue())

    def _row(self, job_id, handoff):
        conn = J._connect(self.db)
        row = conn.execute(
            "SELECT state, evidence, owner, expected_next FROM podcast_journey "
            "WHERE job_id = ? AND handoff = ?", (job_id, handoff),
        ).fetchone()
        conn.close()
        return dict(row)

    def test_gate_is_read_from_job_columns(self):
        self.assertIn("gate", J.JOB_COLUMNS)

    def test_waiting_voice_gate_shows_at_handoff_5(self):
        self._job("job-g5", "received", "waiting_voice")
        self._sweep()
        row = self._row("job-g5", 5)
        self.assertEqual(row["state"], "waiting_on_person")
        self.assertEqual(row["owner"], "guest")
        ev = json.loads(row["evidence"])
        self.assertEqual(ev["proof"], "gate")
        self.assertEqual(ev["gate"], "waiting_voice")
        self.assertEqual(row["expected_next"], "gate waiting_voice is cleared")

    def test_waiting_review_gate_shows_at_handoff_6(self):
        self._job("job-g6", "producing_audio", "waiting_review", artifact=True)
        self._sweep()
        row5 = self._row("job-g6", 5)
        self.assertEqual(row5["state"], "ok")
        row6 = self._row("job-g6", 6)
        self.assertEqual(row6["state"], "waiting_on_person")
        self.assertEqual(row6["owner"], "operator")
        ev = json.loads(row6["evidence"])
        self.assertEqual(ev["proof"], "gate")
        self.assertEqual(ev["gate"], "waiting_review")

    def test_no_gate_keeps_previous_unknown_row(self):
        self._job("job-ng", "received", "none")
        self._sweep()
        row = self._row("job-ng", 5)
        self.assertIn(row["state"], ("unknown", "late"))
        self.assertEqual(row["expected_next"], "step 1 Ingest")


if __name__ == "__main__":
    unittest.main()
