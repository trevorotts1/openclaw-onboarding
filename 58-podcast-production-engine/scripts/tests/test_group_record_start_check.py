#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: Roundtable start check tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: the real podcast_state.py, journey.py and
# podcast_monitor.py against a temp database. No network, no model, no home
# database.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_group_record_start_check.py
# =============================================================================
"""The five-minute monitor runs group_record.py check for each waiting
Roundtable: an all-ready group starts, a deadline with too few ready opens one
host-choice case, and running the check again changes nothing."""

from __future__ import annotations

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
_STATE = _SCRIPTS / "podcast_state.py"
_GROUP_RECORD = _SCRIPTS / "group_record.py"
_MONITOR = _SCRIPTS / "podcast_monitor.py"


def _stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class GroupRecordStartCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="group-record-check-")
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.state_dir = self.root / "engine-state"
        self.env = dict(
            os.environ,
            PODCAST_DB_PATH=str(self.db),
            PODCAST_ENGINE_STATE_DIR=str(self.state_dir),
        )
        self._saved_env = {k: os.environ.get(k)
                           for k in ("PODCAST_DB_PATH", "PODCAST_ENGINE_STATE_DIR")}
        os.environ["PODCAST_DB_PATH"] = str(self.db)
        os.environ["PODCAST_ENGINE_STATE_DIR"] = str(self.state_dir)
        self.assertEqual(self._state("init").returncode, 0)

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json"]
            + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _run(self, script, *args):
        return subprocess.run(
            [sys.executable, str(script), *[str(a) for a in args]],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _make_group(self, deadline, min_guests=None, max_guests=None):
        payload = self.root / "payload.json"
        payload.write_text(
            json.dumps({"preset": "interview", "_test": True,
                        "show_name": "Fixture Show"}),
            encoding="utf-8",
        )
        job_id = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", "host-one",
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", "Fixture Show",
            "--product", "roundtable"))["job_id"]
        args = ["group", "create", "--job-id", job_id, "--deadline-at", deadline]
        if min_guests is not None:
            args += ["--min-guests", min_guests]
        if max_guests is not None:
            args += ["--max-guests", max_guests]
        self._data(self._state(*args))
        return job_id

    def _add_guest(self, job_id, contact_id, ready):
        args = ["speaker", "add", "--job-id", job_id, "--role", "guest",
                "--contact-id", contact_id, "--display-name", "Guest " + contact_id]
        if ready:
            args += ["--answers-state", "finished", "--sample-state", "ready"]
        self._data(self._state(*args))

    def _query(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def test_check_waiting_starts_all_ready_group_and_repeats_safely(self):
        now = datetime.now(timezone.utc)
        job_id = self._make_group(_stamp(now + timedelta(hours=72)),
                                  min_guests=2, max_guests=4)
        self._add_guest(job_id, "guest-one", ready=True)
        self._add_guest(job_id, "guest-two", ready=True)

        first = self._run(_GROUP_RECORD, "--db-path", self.db, "check", "--waiting")
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        out = json.loads(first.stdout)
        self.assertIs(out["ok"], True)
        self.assertEqual(out["waiting_count"], 1)
        self.assertEqual(out["checked"][0]["status"], "started")
        self.assertEqual(out["checked"][0]["action"], "started")

        group = self._query("SELECT * FROM podcast_groups WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(group["state"], "started")
        self.assertTrue(group["cast_frozen_at"])
        frozen = group["cast_frozen_at"]
        included = self._query(
            "SELECT * FROM podcast_speakers WHERE job_id = ? AND included = 1 "
            "ORDER BY speaker_index", (job_id,))
        self.assertEqual([int(r["speaker_index"]) for r in included], [1, 2])

        # The started group is skipped on the next pass: nothing moves.
        again = self._run(_GROUP_RECORD, "--db-path", self.db, "check", "--waiting")
        self.assertEqual(again.returncode, 0, again.stderr or again.stdout)
        out = json.loads(again.stdout)
        self.assertIs(out["ok"], True)
        self.assertEqual(out["waiting_count"], 0)
        group = self._query("SELECT * FROM podcast_groups WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(group["cast_frozen_at"], frozen)

    def test_check_waiting_opens_one_host_case_after_deadline(self):
        now = datetime.now(timezone.utc)
        job_id = self._make_group(_stamp(now - timedelta(hours=1)),
                                  min_guests=2, max_guests=4)
        self._add_guest(job_id, "guest-one", ready=True)

        # The single-job check still works as before and opens the first case.
        single = self._run(_GROUP_RECORD, "--db-path", self.db, "check",
                           "--job-id", job_id)
        self.assertEqual(single.returncode, 0, single.stderr or single.stdout)
        out = json.loads(single.stdout)
        self.assertEqual(out["status"], "host_choice_needed")
        self.assertEqual(out["action"], "case_opened")
        self.assertIs(out["case"]["created"], True)

        group = self._query("SELECT * FROM podcast_groups WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(group["state"], "open")
        self.assertIsNone(group["cast_frozen_at"])

        # Running the check again reuses the open case: no duplicate case, no
        # start.
        again = self._run(_GROUP_RECORD, "--db-path", self.db, "check", "--waiting")
        self.assertEqual(again.returncode, 0, again.stderr or again.stdout)
        out = json.loads(again.stdout)
        self.assertIs(out["ok"], True)
        self.assertEqual(out["waiting_count"], 1)
        self.assertEqual(out["checked"][0]["status"], "host_choice_needed")
        self.assertIs(out["checked"][0]["case"]["created"], False)
        cases = self._query(
            "SELECT * FROM podcast_cases WHERE job_id = ? AND kind = ?",
            (job_id, "roundtable_not_enough_guests"))
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["state"], "open")

    def test_monitor_runs_the_roundtable_check_each_run(self):
        now = datetime.now(timezone.utc)
        job_id = self._make_group(_stamp(now + timedelta(hours=72)),
                                  min_guests=2, max_guests=4)
        self._add_guest(job_id, "guest-one", ready=True)
        self._add_guest(job_id, "guest-two", ready=True)
        tasks_path = self.root / "monitor-tasks.json"
        tasks_path.write_text(json.dumps([{
            "name": "skip_missing_script",
            "command": "script_not_installed_here.py --noop",
            "timeout_seconds": 30,
        }]), encoding="utf-8")

        # The skipped task keeps its status written but the run is not good.
        first = self._run(_MONITOR, "run", "--tasks", tasks_path,
                          "--db-path", self.db, "--state-dir", self.state_dir)
        self.assertEqual(first.returncode, 1, first.stderr or first.stdout)
        status = json.loads(first.stdout)
        task = status["tasks"]["roundtable_start_check"]
        self.assertIs(task["ok"], True, task)
        self.assertEqual(task["reason"], "ok")
        self.assertIsNone(status["tasks"]["skip_missing_script"]["ok"])
        group = self._query("SELECT * FROM podcast_groups WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(group["state"], "started")
        self.assertTrue(group["cast_frozen_at"])
        frozen = group["cast_frozen_at"]

        written = json.loads((self.root / "monitor-status.json").read_text(encoding="utf-8"))
        self.assertIs(written["tasks"]["roundtable_start_check"]["ok"], True)

        # A second pass is safe: the check runs again and changes nothing.
        again = self._run(_MONITOR, "run", "--tasks", tasks_path,
                          "--db-path", self.db, "--state-dir", self.state_dir)
        self.assertEqual(again.returncode, 1, again.stderr or again.stdout)
        self.assertIs(json.loads(again.stdout)["tasks"]["roundtable_start_check"]["ok"], True)
        group = self._query("SELECT * FROM podcast_groups WHERE job_id = ?", (job_id,))[0]
        self.assertEqual(group["cast_frozen_at"], frozen)


if __name__ == "__main__":
    unittest.main()
