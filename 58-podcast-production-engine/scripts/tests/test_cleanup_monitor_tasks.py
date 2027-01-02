#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: scheduled cleanup monitor tasks
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live database: throwaway job database
# and ledger base with made-up data. Proves the five-minute monitor now runs
# the 90-day PII scrub (every due job, never one that is not, safe to repeat,
# nothing private printed) and the intake-ledger retention sweep, and that the
# fleet alarm check-in allows both scripts.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_cleanup_monitor_tasks.py
# =============================================================================
"""The monitor runs the due PII scrub and the ledger sweep, safely and repeatedly."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_SKILL = _SCRIPTS.parent
_STATE = _SCRIPTS / "podcast_state.py"
_TASKS = _SKILL / "config" / "monitor-tasks.json"
_MONITOR = _SCRIPTS / "podcast_monitor.py"
_CHECKIN = _SCRIPTS / "podcast-monitor-checkin.py"
_LEDGER = _SCRIPTS / "webhook" / "ledger.py"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MON = _load("podcast_monitor_cleanup_test", _MONITOR)
CH = _load("podcast_monitor_checkin_cleanup_test", _CHECKIN)
LEDGER = _load("podcast_ledger_cleanup_test", _LEDGER)


def _stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class CleanupMonitorTasksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-cleanup-tasks-")
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.ledger_base = self.root / "ledger-base"
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("PODCAST_DB_PATH", "PODCAST_LEDGER_DIR",
                                 "PODCAST_ENGINE_STATE_DIR")}
        self.env["PODCAST_DB_PATH"] = str(self.db)
        self.env["PODCAST_ENGINE_STATE_DIR"] = str(self.ledger_base)
        self.addCleanup(self.tmp.cleanup)
        self.assertEqual(self._state("init").returncode, 0)
        self._tasks = MON._load_tasks(str(_TASKS))

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json"]
            + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _sql(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    def _task(self, name):
        for task in self._tasks:
            if task["name"] == name:
                return task
        self.fail("monitor task %s is missing" % name)

    def _create_job(self, tag, contact):
        payload = self.root / ("payload-%s.json" % tag)
        payload.write_text(json.dumps({"preset": "interview", "_test": True,
                                       "show_name": "Fixture Show", "seed": tag}),
                           encoding="utf-8")
        job_id = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", contact,
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", "Fixture Show",
            "--first-name", "FixtureFirst" + tag,
            "--last-name", "FixtureLast" + tag,
            "--email", "fixture-email-" + tag,
            "--phone", "fixture-phone-" + tag))["job_id"]
        return job_id

    def _job(self, job_id):
        return self._sql("SELECT * FROM podcast_jobs WHERE job_id = ?", (job_id,))[0]

    def _events(self, job_id):
        return self._sql("SELECT note FROM podcast_job_events WHERE job_id = ?", (job_id,))

    def _payload_count(self, job_id):
        return self._sql("SELECT COUNT(*) AS n FROM podcast_job_payloads WHERE job_id = ?",
                         (job_id,))[0]["n"]

    def test_config_and_allowlist_cover_both_cleanup_tasks(self):
        raw = json.loads(_TASKS.read_text(encoding="utf-8"))
        by_name = {item["name"]: item for item in raw}
        self.assertEqual(by_name["podcast_state_scrub_pii_due"]["command"],
                         "podcast_state.py scrub-pii --due")
        self.assertEqual(by_name["webhook_ledger_sweep"]["command"],
                         "webhook/ledger.py sweep")
        self.assertEqual(by_name["podcast_state_scrub_pii_due"]["timeout_seconds"], 120)
        self.assertEqual(by_name["webhook_ledger_sweep"]["timeout_seconds"], 120)
        self.assertTrue((_SCRIPTS / "podcast_state.py").is_file())
        self.assertTrue(_LEDGER.is_file())
        self.assertIn("podcast_state.py", CH.ALLOWED_TASK_SCRIPTS)
        self.assertIn("ledger.py", CH.ALLOWED_TASK_SCRIPTS)
        cfg, err = CH._load_monitor_tasks()
        self.assertIsNone(err)
        self.assertEqual(cfg["blocked"], [])
        self.assertIn("podcast_state_scrub_pii_due", cfg["names"])
        self.assertIn("webhook_ledger_sweep", cfg["names"])

    def test_scrub_pii_due_handles_every_due_job_and_never_one_that_is_not(self):
        now = datetime.now(timezone.utc)
        old = _stamp(now - timedelta(days=91))
        inside = _stamp(now - timedelta(days=89))

        inflight = self._create_job("inflight", "guest-inflight")
        self._sql("UPDATE podcast_jobs SET updated_at = ? WHERE job_id = ?", (old, inflight))

        recent = self._create_job("recent", "guest-recent")
        self._data(self._state("fail", "--job-id", recent, "--step", "writing",
                               "--error", "fixture failure"))

        due_failed = self._create_job("duefailed", "guest-duefailed")
        self._data(self._state("fail", "--job-id", due_failed, "--step", "writing",
                               "--error", "fixture failure"))
        self._sql("UPDATE podcast_jobs SET updated_at = ? WHERE job_id = ?", (old, due_failed))
        self._sql("UPDATE podcast_job_events SET note = ? WHERE job_id = ?",
                  ("fixture private note duefailed", due_failed))

        due_complete = self._create_job("duecomplete", "guest-duecomplete")
        self._sql("UPDATE podcast_jobs SET status = 'complete', completed_at = ?, "
                  "updated_at = ? WHERE job_id = ?", (old, old, due_complete))
        self._sql("INSERT OR REPLACE INTO podcast_job_payloads (job_id, payload_json, stored_at) "
                  "VALUES (?, ?, ?)", (due_complete, '{"q1_answer": "fixture answer"}', old))
        self._sql("UPDATE podcast_job_events SET note = ? WHERE job_id = ?",
                  ("fixture private note duecomplete", due_complete))

        inside_window = self._create_job("inside", "guest-inside")
        self._sql("UPDATE podcast_jobs SET status = 'complete', completed_at = ?, "
                  "updated_at = ? WHERE job_id = ?", (inside, inside, inside_window))

        already = self._create_job("already", "guest-already")
        self._sql("UPDATE podcast_jobs SET status = 'complete', completed_at = ?, "
                  "updated_at = ?, pii_scrubbed_at = ?, submitter_email = ? WHERE job_id = ?",
                  (old, old, old, "kept-already-fixture", already))

        result = subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json",
             "scrub-pii", "--due"],
            capture_output=True, text=True, env=self.env, check=False)
        out = self._data(result)
        self.assertEqual(out["scrubbed_count"], 2)
        self.assertEqual(sorted(out["scrubbed_jobs"]), sorted([due_failed, due_complete]))
        for secret in ("FixtureFirstduefailed", "fixture-email-duefailed",
                       "fixture-phone-duecomplete", "FixtureLastduecomplete"):
            self.assertNotIn(secret, result.stdout)
            self.assertNotIn(secret, result.stderr)

        for job_id in (due_failed, due_complete):
            row = self._job(job_id)
            self.assertIsNotNone(row["pii_scrubbed_at"], job_id)
            for col in ("submitter_first_name", "submitter_last_name",
                        "submitter_email", "submitter_phone"):
                self.assertIsNone(row[col], "%s %s" % (job_id, col))
            self.assertEqual(self._payload_count(job_id), 0)
            for event in self._events(job_id):
                self.assertIsNone(event["note"])

        row = self._job(inflight)
        self.assertEqual(row["submitter_email"], "fixture-email-inflight")
        self.assertIsNone(row["pii_scrubbed_at"])
        self.assertTrue(any(e["note"] for e in self._events(inflight)))

        row = self._job(recent)
        self.assertEqual(row["submitter_email"], "fixture-email-recent")
        self.assertIsNone(row["pii_scrubbed_at"])

        row = self._job(inside_window)
        self.assertEqual(row["submitter_email"], "fixture-email-inside")
        self.assertIsNone(row["pii_scrubbed_at"])

        row = self._job(already)
        self.assertEqual(row["submitter_email"], "kept-already-fixture")
        self.assertEqual(row["pii_scrubbed_at"], old)

        again = self._data(subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json",
             "scrub-pii", "--due"],
            capture_output=True, text=True, env=self.env, check=False))
        self.assertEqual(again["scrubbed_count"], 0)
        self.assertEqual(again["scrubbed_jobs"], [])

        bad = subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db),
             "scrub-pii", "--due", "--force"],
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(bad.returncode, 2)

        # The monitor runs the task the way the shipped list names it.
        late = self._create_job("late", "guest-late")
        self._data(self._state("fail", "--job-id", late, "--step", "writing",
                               "--error", "fixture failure"))
        self._sql("UPDATE podcast_jobs SET updated_at = ? WHERE job_id = ?", (old, late))
        first = MON._run_one_task(self._task("podcast_state_scrub_pii_due"),
                                  str(_SCRIPTS), self.env, now, None)
        self.assertEqual(first, {"ok": True, "reason": "ok"})
        self.assertIsNotNone(self._job(late)["pii_scrubbed_at"])
        second = MON._run_one_task(self._task("podcast_state_scrub_pii_due"),
                                   str(_SCRIPTS), self.env, now, None)
        self.assertEqual(second, {"ok": True, "reason": "ok"})

    def test_ledger_sweep_task_removes_old_terminal_records_only(self):
        canonical = {"contact_id": "fixture-contact", "location_id": "fixture-location",
                     "podcast_id": "fixture-show", "mode": "interview_style_podcast",
                     "style": "provocative", "q1_answer": "fixture answer"}
        base = str(self.ledger_base)
        now = datetime.now(timezone.utc)
        old_time = (now - timedelta(days=100)).timestamp()

        jobs = {}
        for name, state, old_mtime in (
                ("pd-FIXTURE-old-terminal", "complete", True),
                ("pd-FIXTURE-fresh-terminal", "complete", False),
                ("pd-FIXTURE-old-open", "writing", True),
                ("pd-FIXTURE-old-test", "test", True)):
            key = name + "-0000000000000000"
            LEDGER.dedup_claim(key, canonical, base=base)
            LEDGER.update_state(key, state, base=base)
            if old_mtime:
                os.utime(str(LEDGER.record_path(key, base)), (old_time, old_time))
            jobs[name] = key

        task = self._task("webhook_ledger_sweep")
        first = MON._run_one_task(task, str(_SCRIPTS), self.env, now, None)
        self.assertEqual(first, {"ok": True, "reason": "ok"})

        old_terminal = jobs["pd-FIXTURE-old-terminal"]
        self.assertFalse(LEDGER.record_path(old_terminal, base).exists())
        self.assertFalse(LEDGER.payload_path(old_terminal, base).exists())
        for name in ("pd-FIXTURE-fresh-terminal", "pd-FIXTURE-old-open",
                     "pd-FIXTURE-old-test"):
            key = jobs[name]
            self.assertTrue(LEDGER.record_path(key, base).is_file(), name)

        second = MON._run_one_task(task, str(_SCRIPTS), self.env, now, None)
        self.assertEqual(second, {"ok": True, "reason": "ok"})
        for name in ("pd-FIXTURE-fresh-terminal", "pd-FIXTURE-old-open",
                     "pd-FIXTURE-old-test"):
            key = jobs[name]
            self.assertTrue(LEDGER.record_path(key, base).is_file(), name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
