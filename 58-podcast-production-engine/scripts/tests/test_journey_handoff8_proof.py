#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: handoff 8 link proof (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# handoff 8 in journey.py: a step 16 link-back artifact alone is not proof the
# contact link matches; only the recorded verify-link ok marks handoff 8 ok.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_handoff8_proof.py
# =============================================================================
"""Deterministic tests for handoff 8 link proof in journey.py."""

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


class JourneyHandoff8ProofTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-link-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "contact_id TEXT, submission_fingerprint TEXT, status TEXT, product TEXT, "
            "podbean_permalink TEXT, cover_image_url TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT)"
        )
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _add_job(self, job_id, fingerprint, status="enrolling"):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, contact_id, "
            "submission_fingerprint, status, product, podbean_permalink, "
            "cover_image_url, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (job_id, "cl1", "c1", fingerprint, status, "basic",
             "https://example.invalid/episode", "https://example.invalid/cover.jpg",
             "2027-01-01T00:00:00Z", "2027-01-01T02:00:00Z"),
        )
        conn.close()

    def _add_link_back_artifact(self, job_id):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
            "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
            (job_id, "16", "link-back", "abc", "{}", "2027-01-01T02:00:00Z"),
        )
        conn.close()

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "sweep"])
        self.assertEqual(code, 0, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def _handoff8(self, job_id):
        conn = J._connect(self.db)
        row = conn.execute(
            "SELECT state, evidence FROM podcast_journey WHERE job_id = ? AND handoff = 8",
            (job_id,),
        ).fetchone()
        conn.close()
        return dict(row)

    def test_artifact_alone_stays_unknown(self):
        self._add_job("job-art", "pd-art")
        self._add_link_back_artifact("job-art")
        self._sweep()
        row = self._handoff8("job-art")
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(json.loads(row["evidence"])["proof"], "link_back_artifact_only")

    def test_recorded_verify_link_ok_is_kept(self):
        self._add_job("job-ok", "pd-ok")
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, job_id, handoff, state, evidence, "
            "happened_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("jrn-pd-ok", "job-ok", 8, "ok",
             "episode link on contact record matches the job Podbean link",
             "2027-01-01T02:05:00Z", "2027-01-01T02:05:00Z"),
        )
        conn.close()
        self._sweep()
        row = self._handoff8("job-ok")
        self.assertEqual(row["state"], "ok")

    def test_old_artifact_derived_ok_row_is_not_trusted(self):
        self._add_job("job-old", "pd-old")
        self._add_link_back_artifact("job-old")
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, job_id, handoff, state, evidence, "
            "happened_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("jrn-pd-old", "job-old", 8, "ok",
             json.dumps({"proof": "link_back_artifact", "sha256": "abc"}),
             "2027-01-01T02:00:00Z", "2027-01-01T02:00:00Z"),
        )
        conn.close()
        self._sweep()
        row = self._handoff8("job-old")
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(json.loads(row["evidence"])["proof"], "link_back_artifact_only")

    def test_old_artifact_derived_ok_row_is_rewritten_without_artifact(self):
        self._add_job("job-early", "pd-early", status="in_qc")
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, job_id, handoff, state, evidence, "
            "happened_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("jrn-pd-early", "job-early", 8, "ok",
             json.dumps({"proof": "link_back_artifact", "sha256": "abc"}),
             "2027-01-01T02:00:00Z", "2027-01-01T02:00:00Z"),
        )
        conn.close()
        self._sweep()
        row = self._handoff8("job-early")
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(json.loads(row["evidence"])["proof"],
                         "published_no_link_readback")


if __name__ == "__main__":
    unittest.main()
