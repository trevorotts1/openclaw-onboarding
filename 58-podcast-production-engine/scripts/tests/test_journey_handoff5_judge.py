#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: handoff 5 judge proof (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# handoff 5 in journey.py: an explicit passing judge verdict is the only proof;
# a recorded (no verdict) or failing judge result never marks handoff 5 ok,
# even after the job moved past the writing stage into artwork.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_handoff5_judge.py
# =============================================================================
"""Deterministic tests for handoff 5 judge proof in journey.py."""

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


class JourneyHandoff5JudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-judge-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "show_name TEXT, contact_id TEXT, status TEXT, product TEXT, "
            "cover_image_url TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT)"
        )
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _add_job(self, job_id):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, contact_id, status, product, "
            "cover_image_url, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
            (job_id, "cl1", "c1", "generating_art", "basic",
             "https://example.invalid/cover.jpg",
             "2027-01-01T00:00:00Z", "2027-01-01T01:00:00Z"),
        )
        conn.close()

    def _add_judge_artifact(self, job_id, content):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
            "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
            (job_id, "9", "judge", "x", json.dumps(content),
             "2027-01-01T00:30:00Z"),
        )
        conn.close()

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "sweep"])
        self.assertEqual(code, 0, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def _handoff5(self, job_id):
        conn = J._connect(self.db)
        row = conn.execute(
            "SELECT state, evidence FROM podcast_journey WHERE job_id = ? AND handoff = 5",
            (job_id,),
        ).fetchone()
        conn.close()
        return dict(row)

    def test_passing_judge_verdict_marks_handoff_5_ok(self):
        self._add_job("job-pass")
        self._add_judge_artifact("job-pass", {"pass": True})
        self._sweep()
        row = self._handoff5("job-pass")
        self.assertEqual(row["state"], "ok")
        self.assertEqual(json.loads(row["evidence"])["judge_result"], "pass")

    def test_recorded_judge_without_verdict_is_not_ok(self):
        self._add_job("job-recorded")
        self._add_judge_artifact("job-recorded", {"verdict": "recorded", "note": "x"})
        self._sweep()
        row = self._handoff5("job-recorded")
        self.assertNotEqual(row["state"], "ok")
        self.assertEqual(json.loads(row["evidence"])["judge_result"], "recorded")

    def test_missing_judge_artifact_is_not_ok_after_art_starts(self):
        self._add_job("job-missing")
        self._sweep()
        row = self._handoff5("job-missing")
        self.assertNotEqual(row["state"], "ok")
        self.assertEqual(json.loads(row["evidence"])["judge_result"], "pending")

    def test_failed_judge_verdict_is_not_ok(self):
        self._add_job("job-fail")
        self._add_judge_artifact("job-fail", {"pass": False})
        self._sweep()
        row = self._handoff5("job-fail")
        self.assertNotEqual(row["state"], "ok")
        self.assertEqual(json.loads(row["evidence"])["judge_result"], "fail")


if __name__ == "__main__":
    unittest.main()
