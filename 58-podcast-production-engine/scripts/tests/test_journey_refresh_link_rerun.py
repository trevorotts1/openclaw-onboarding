#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: refresh_link rerun (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py recover refresh_link: a link_mismatch case with a completed step
# 16 receipt reopens the claim and runs the driver link-back again instead of
# returning already_complete.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_refresh_link_rerun.py
# =============================================================================
"""Deterministic tests for refresh_link rerun in journey.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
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


class JourneyRefreshLinkRerunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-refresh-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "location_id TEXT, contact_id TEXT, status TEXT, episode_title TEXT, "
            "episode_description TEXT, episode_package_url TEXT, "
            "speech_script_url TEXT, podbean_permalink TEXT, failed_step TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_receipts (job_id TEXT, step TEXT, action TEXT, "
            "state TEXT, idempotency_key TEXT, result_sha256 TEXT, provider_ref TEXT, "
            "begun_at TEXT, completed_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT)"
        )
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "status, episode_title, episode_description, episode_package_url, "
            "speech_script_url, podbean_permalink, failed_step) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("job-rl", "cl1", "loc1", "c1", "enrolling", "Title", "Desc",
             "https://example.invalid/pkg", "https://example.invalid/script",
             "https://example.invalid/ep", None),
        )
        conn.execute(
            "INSERT INTO podcast_step_receipts (job_id, step, action, state, "
            "idempotency_key, result_sha256, provider_ref, begun_at, completed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("job-rl", "16", "link-back", "complete",
             "podcast:job-rl:16:link-back", "oldsha", None,
             "2027-01-01T00:00:00Z", "2027-01-01T01:00:00Z"),
        )
        conn.execute(
            "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
            "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
            ("job-rl", "16", "link-back", "oldsha", "{}", "2027-01-01T01:00:00Z"),
        )
        conn.close()
        self.addCleanup(self.tmp.cleanup)

    def _case(self, kind, handoff):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_cases (case_id, journey_id, contact_id, job_id, "
            "handoff, kind, state, owner, opened_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("case-rl", "jrn-pd-rl", "c1", "job-rl", handoff, kind, "open",
             "operator", "2027-01-01T02:00:00Z"),
        )
        conn.close()

    def _run(self, fake):
        buf = io.StringIO()
        with mock.patch.object(J, "_run_cmd", fake):
            with contextlib.redirect_stdout(buf):
                code = J.main(["--db-path", self.db, "--state-dir", self.state,
                               "recover", "--case-id", "case-rl",
                               "--action", "refresh_link", "--by", "operator"])
        return code, json.loads(buf.getvalue().strip().splitlines()[-1])

    def test_link_mismatch_reopens_completed_receipt_and_reruns(self):
        self._case("link_mismatch", 8)
        seen = []

        def fake(argv, cwd=None, timeout=180):
            seen.append(argv)
            conn = J._connect(self.db)
            row = conn.execute(
                "SELECT state FROM podcast_step_receipts WHERE job_id = 'job-rl' "
                "AND step = '16' AND action = 'link-back'").fetchone()
            self.assertEqual(row["state"], "begun")
            conn.execute(
                "UPDATE podcast_step_receipts SET state = 'complete', "
                "result_sha256 = 'newsha', completed_at = '2027-01-02T00:00:00Z' "
                "WHERE job_id = 'job-rl' AND step = '16' AND action = 'link-back'")
            conn.execute(
                "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
                "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
                ("job-rl", "16", "link-back", "newsha", "{}",
                 "2027-01-02T00:00:00Z"))
            conn.close()
            return 0, json.dumps({"job_id": "job-rl", "step": 16,
                                  "link_back_verified": True}), "", ""

        code, out = self._run(fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(len(seen), 1)
        self.assertIn("link-back", seen[0])
        conn = J._connect(self.db)
        receipt = conn.execute(
            "SELECT state, result_sha256 FROM podcast_step_receipts "
            "WHERE job_id = 'job-rl' AND step = '16'").fetchone()
        arts = conn.execute(
            "SELECT sha256 FROM podcast_step_artifacts WHERE job_id = 'job-rl' "
            "AND step = '16' AND kind = 'link-back'").fetchall()
        conn.close()
        self.assertEqual(receipt["state"], "complete")
        self.assertEqual(receipt["result_sha256"], "newsha")
        self.assertEqual([a["sha256"] for a in arts], ["newsha"])

    def test_non_mismatch_complete_receipt_stays_already_complete(self):
        self._case("late", 7)
        seen = []

        def fake(argv, cwd=None, timeout=180):
            seen.append(argv)
            return 0, json.dumps({"job_id": "job-rl", "step": 16,
                                  "disposition": "already_complete"}), "", ""

        code, out = self._run(fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(out["status"], "already_complete")
        conn = J._connect(self.db)
        receipt = conn.execute(
            "SELECT state, result_sha256 FROM podcast_step_receipts "
            "WHERE job_id = 'job-rl' AND step = '16'").fetchone()
        conn.close()
        self.assertEqual(receipt["state"], "complete")
        self.assertEqual(receipt["result_sha256"], "oldsha")


if __name__ == "__main__":
    unittest.main()
