#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: step times (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py step times:
#   1. Stage durations come from the writing and audio step receipts, not the
#      whole job created_at to completed_at span.
#   2. Handoff 9's delivery deadline starts at the live episode link time
#      (handoff 7 / step 15), not a late handoff 8 link-back time.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_stage_times.py
# =============================================================================
"""Deterministic tests for step-own times in journey.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "journey.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("journey", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


J = _load_module()


class JourneyStageTimesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-times-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "contact_id TEXT, submission_fingerprint TEXT, status TEXT, product TEXT, "
            "podbean_permalink TEXT, cover_image_url TEXT, publish_timestamp TEXT, "
            "created_at TEXT, updated_at TEXT, completed_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_receipts (job_id TEXT, step TEXT, action TEXT, "
            "state TEXT, begun_at TEXT, completed_at TEXT)"
        )
        conn.close()
        self.addCleanup(self.tmp.cleanup)

    def _receipt(self, job_id, step, begun, completed):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_step_receipts (job_id, step, action, state, begun_at, "
            "completed_at) VALUES (?,?,?,?,?,?)",
            (job_id, str(step), "a", "complete", begun, completed),
        )
        conn.close()

    def _job(self, job_id, status="complete", updated="2027-01-01T09:00:00Z",
             created="2027-01-01T00:00:00Z", completed="2027-01-03T00:00:00Z",
             fingerprint=None):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, contact_id, "
            "submission_fingerprint, status, product, podbean_permalink, "
            "cover_image_url, publish_timestamp, created_at, updated_at, "
            "completed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, "cl1", "c1", fingerprint or ("pd-" + job_id), status, "basic",
             "https://example.invalid/episode", "https://example.invalid/cover.jpg",
             None, created, updated, completed),
        )
        conn.close()

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "sweep"])
        self.assertEqual(code, 0, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def _row(self, job_id, handoff):
        conn = J._connect(self.db)
        row = conn.execute(
            "SELECT state, evidence, happened_at, deadline_at FROM podcast_journey "
            "WHERE job_id = ? AND handoff = ?", (job_id, handoff),
        ).fetchone()
        conn.close()
        return dict(row)

    def test_stage_durations_use_step_times_not_whole_job(self):
        for i in range(5):
            job_id = "job-%d" % i
            self._job(job_id, created="2027-01-01T00:00:00Z",
                      completed="2027-01-03T00:00:00Z")
            # Writing steps 3..8 run 10:00 to 11:00 (60 minutes).
            for step in J.WRITING_STEPS:
                self._receipt(job_id, step, "2027-01-01T10:00:00Z",
                              "2027-01-01T10:30:00Z" if step != "8" else
                              "2027-01-01T11:00:00Z")
            # Audio step 11 runs 11:10 to 11:40 (30 minutes); store media 14
            # finishes inside the same finish time.
            self._receipt(job_id, "11", "2027-01-01T11:10:00Z",
                          "2027-01-01T11:40:00Z")
            self._receipt(job_id, "14", "2027-01-01T11:35:00Z",
                          "2027-01-01T11:40:00Z")
        conn = J._connect(self.db)
        jobs = J._read_jobs(conn)
        durations = J._stage_durations(conn, jobs, J._load_cfg())
        conn.close()
        self.assertEqual(durations["writing"]["basic"], 120.0)
        self.assertEqual(durations["audio"]["basic"], 60.0)

    def test_delivery_deadline_starts_at_live_link_time(self):
        self._job("job-9", status="enrolling",
                  updated="2027-01-01T09:00:00Z", fingerprint="pd-9")
        self._receipt("job-9", "15", "2027-01-01T04:55:00Z",
                      "2027-01-01T05:00:00Z")
        job_dir = os.path.join(self.state, "jobs", "job-9")
        os.makedirs(job_dir, exist_ok=True)
        with open(os.path.join(job_dir, "destination.json"), "w", encoding="utf-8") as fh:
            json.dump({"status": "ok", "channel_id": "ch-1",
                       "checked_at": "2027-01-01T05:05:00Z"}, fh)
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, job_id, handoff, state, evidence, "
            "happened_at, updated_at) VALUES (?,?,?,?,?,?,?)",
            ("jrn-pd-9", "job-9", 8, "ok", "verify-link matched",
             "2027-01-01T09:00:00Z", "2027-01-01T09:00:00Z"),
        )
        conn.close()
        fixed = datetime(2027, 1, 2, 0, 0, 0, tzinfo=timezone.utc)
        with mock.patch.object(J, "_now_dt", lambda: fixed):
            self._sweep()
        row7 = self._row("job-9", 7)
        self.assertEqual(row7["state"], "ok")
        self.assertEqual(row7["happened_at"], "2027-01-01T05:00:00Z")
        row9 = self._row("job-9", 9)
        self.assertEqual(row9["deadline_at"], "2027-01-01T05:10:00Z")


if __name__ == "__main__":
    unittest.main()
