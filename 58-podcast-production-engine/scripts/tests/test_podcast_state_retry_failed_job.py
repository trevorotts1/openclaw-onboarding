#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: retry of a failed job (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# An operator-sanctioned retry (webhook/ledger.register_retry resets the intake
# ledger record to received and appends its note) must put the failed job row
# back at received so the step driver resumes, while a plain duplicate
# redelivery leaves the failed row untouched.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_retry_failed_job.py
# =============================================================================
"""Deterministic tests for the failed-job retry reset in podcast_state.py create."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podcast_state.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()

JOB_KEY = "pd-RetryGuest01-0123456789abcdef"


class RetryFailedJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-retry-failed-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.ledger_dir = os.path.join(self.tmp, "intake-ledger")
        os.makedirs(self.ledger_dir, exist_ok=True)
        self.payload = os.path.join(self.tmp, "payload.json")
        with open(self.payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview", "show_name": "Fixture Show"}))
        self.env = dict(os.environ)
        self.env.update({
            "PODCAST_DB_PATH": self.db,
            "PODCAST_LEDGER_DIR": self.ledger_dir,
            "PODCAST_JOBINDEX_DIR": os.path.join(self.tmp, "job-index"),
            "PODCAST_ENGINE_STATE_DIR": os.path.join(self.tmp, "engine-state"),
        })
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _create(self):
        return self._ps("create", "--client-id", "client-one",
                        "--location-id", "loc-one", "--contact-id", "RetryGuest01",
                        "--mode", "interview_style_podcast", "--style", "vulnerable",
                        "--payload-file", self.payload, "--job-key", JOB_KEY,
                        "--ledger-dir", self.ledger_dir)

    def _record_path(self):
        return os.path.join(self.ledger_dir, JOB_KEY + ".json")

    def _write_ledger(self, state, notes):
        with open(self._record_path(), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"job_key": JOB_KEY, "state": state, "notes": notes}))

    def _job(self):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM podcast_jobs").fetchone()
        payload = conn.execute(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (row["job_id"],)).fetchone()
        conn.close()
        return dict(row), payload

    def _failed_job(self):
        created = self._create()
        self.assertEqual(created.returncode, 0, created.stderr)
        self._write_ledger("received", [])
        job, _payload = self._job()
        failed = self._ps("fail", "--job-id", job["job_id"], "--step", "5",
                          "--error", "step 5 broke")
        self.assertEqual(failed.returncode, 0, failed.stderr)
        job, payload = self._job()
        self.assertEqual(job["status"], "failed")
        self.assertIsNone(payload, "cmd_fail removes the held payload row")
        return job

    def _set_failure_columns(self, job):
        conn = sqlite3.connect(self.db)
        conn.execute("UPDATE podcast_jobs SET attempt_count = 2 WHERE job_id = ?",
                     (job["job_id"],))
        conn.commit()
        conn.close()

    def test_operator_retry_resets_failed_job_to_received(self):
        job = self._failed_job()
        self._set_failure_columns(job)
        self._write_ledger("received", [
            {"at": "2027-01-01T00:00:00Z", "note": "operator-sanctioned retry"}])
        again = self._create()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("status=received", again.stdout)
        row, payload = self._job()
        self.assertEqual(row["status"], "received")
        self.assertIsNone(row["failed_step"])
        self.assertIsNone(row["last_error"])
        self.assertEqual(row["queue_state"], "none")
        self.assertEqual(row["attempt_count"], 0)
        self.assertIsNotNone(payload, "the retried job's payload is restored")
        self.assertEqual(json.loads(payload["payload_json"])["show_name"],
                         "Fixture Show")

    def test_plain_duplicate_leaves_the_failed_row_failed(self):
        job = self._failed_job()
        self._write_ledger("failed", [
            {"at": "2027-01-01T00:00:00Z", "note": "bridged to SQLite job roster"}])
        again = self._create()
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("status=duplicate", again.stdout)
        row, payload = self._job()
        self.assertEqual(row["status"], "failed")
        self.assertIsNone(payload)


if __name__ == "__main__":
    unittest.main()
