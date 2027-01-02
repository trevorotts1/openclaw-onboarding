#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: recover job lock (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py recover: a per-job exclusive lock is held from the claim through
# the outcome save, so a second recover on the same job (even a different
# case) is refused while the first is still working.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_recover_job_lock.py
# =============================================================================
"""Deterministic tests for the per-job recover lock in journey.py."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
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


class JourneyRecoverJobLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-recover-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        for case_id in ("case-1", "case-2"):
            conn.execute(
                "INSERT INTO podcast_cases (case_id, journey_id, contact_id, job_id, "
                "handoff, kind, state, owner, opened_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (case_id, "jrn-pd-job1", "c1", "job-1", 7, "late", "open",
                 "operator", "2027-01-01T00:00:00Z"),
            )
        conn.close()
        self.addCleanup(self.tmp.cleanup)

    def _args(self, case_id):
        return J.build_parser().parse_args([
            "--db-path", self.db, "--state-dir", self.state, "recover",
            "--case-id", case_id, "--action", "refresh_link", "--by", "operator"])

    def _case(self, case_id):
        conn = J._connect(self.db)
        row = conn.execute("SELECT * FROM podcast_cases WHERE case_id = ?",
                           (case_id,)).fetchone()
        conn.close()
        return dict(row)

    def test_lock_helper_refuses_second_holder(self):
        fd, why = J._recover_job_lock(self.tmp.name, "job-1")
        self.assertEqual(why, "")
        self.assertIsNotNone(fd)
        try:
            fd2, why2 = J._recover_job_lock(self.tmp.name, "job-1")
            self.assertIsNone(fd2)
            self.assertEqual(why2, "busy")
        finally:
            J.fcntl.flock(fd, J.fcntl.LOCK_UN)
            os.close(fd)

    def test_concurrent_recover_on_same_job_is_refused(self):
        entered = threading.Event()
        release = threading.Event()
        holder = {}

        def fake_dispatch(conn, action, case, db_path, state_dir):
            entered.set()
            release.wait(timeout=10)
            return J._recover_result("completed", "completed: test", step="16",
                                     name="Link back", exit_code=0)

        def first_run():
            conn = J._connect(self.db)
            try:
                holder["out"] = J.cmd_recover(conn, self._args("case-1"))
            except Exception as exc:  # noqa: BLE001 - reported by assertion
                holder["error"] = exc
            finally:
                conn.close()

        with mock.patch.object(J, "_recover_dispatch", fake_dispatch):
            thread = threading.Thread(target=first_run)
            thread.start()
            self.assertTrue(entered.wait(timeout=10))
            conn = J._connect(self.db)
            try:
                with self.assertRaises(J._Refused) as ctx:
                    J.cmd_recover(conn, self._args("case-2"))
                self.assertIn("already working on job job-1", str(ctx.exception))
            finally:
                conn.close()
            self.assertIsNone(self._case("case-2")["last_action"])
            self.assertEqual(self._case("case-1")["outcome"], "pending")
            release.set()
            thread.join(timeout=10)
        self.assertNotIn("error", holder)
        self.assertTrue(holder["out"]["ok"])
        self.assertEqual(holder["out"]["status"], "completed")
        self.assertIn("completed:", self._case("case-1")["outcome"])
        self.assertIsNone(self._case("case-2")["outcome"])


if __name__ == "__main__":
    unittest.main()
