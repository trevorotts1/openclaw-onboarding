#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: monitor good-run status tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: the real podcast_state.py and podcast_monitor.py
# against temp databases and temp task scripts. No network, no model.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_monitor_status.py
# =============================================================================
"""A skipped or failed monitor task never counts as good: the overall result
and the last good time move only when every required task really passed, and a
task whose script is absent is shown as off (ok null), not good or failed."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_STATE = _SCRIPTS / "podcast_state.py"
_MONITOR = _SCRIPTS / "podcast_monitor.py"


def _load_monitor():
    spec = importlib.util.spec_from_file_location("podcast_monitor_status", str(_MONITOR))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class OverallGoodUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mon = _load_monitor()

    def test_all_required_tasks_and_daily_pass_is_good(self):
        results = {"a": {"ok": True}, "b": {"ok": True}}
        self.assertIs(self.mon._overall_good(results, {"ok": True}), True)

    def test_skipped_task_ok_null_is_not_good(self):
        results = {"a": {"ok": True}, "b": {"ok": None}}
        self.assertIs(self.mon._overall_good(results, {"ok": True}), False)

    def test_failed_task_is_not_good(self):
        results = {"a": {"ok": True}, "b": {"ok": False}}
        self.assertIs(self.mon._overall_good(results, {"ok": True}), False)

    def test_daily_sweep_not_passed_is_not_good(self):
        results = {"a": {"ok": True}}
        for daily in ({"ok": False}, {"ok": None}, {}, None):
            self.assertIs(self.mon._overall_good(results, daily), False)

    def test_missing_result_is_not_good(self):
        self.assertIs(self.mon._overall_good({}, {"ok": True}), False)
        self.assertIs(self.mon._overall_good({"a": {}}, {"ok": True}), False)


class MonitorClientDateUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mon = _load_monitor()

    @staticmethod
    def _env(**over):
        env = dict(os.environ)
        for key in ("PODCAST_CLIENT_TZ", "PODCAST_ENGINE_CONFIG",
                    "PODCAST_PROVISION_LEDGER_DIR", "PODCAST_CLIENT_SLUG"):
            env.pop(key, None)
        env.update(over)
        return env

    def test_client_timezone_moves_the_daily_date(self):
        now = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, self._env(PODCAST_CLIENT_TZ="America/New_York"),
                             clear=True):
            self.assertEqual(self.mon._client_date(now), "2027-01-01")

    def test_no_client_timezone_keeps_box_local_date(self):
        now = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, self._env(), clear=True):
            self.assertEqual(self.mon._client_date(now), now.astimezone().date().isoformat())

    def test_skill_config_client_time_zone_is_used(self):
        now = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="podcast-monitor-tz-") as tmp:
            cfg = os.path.join(tmp, "podcast-engine.json")
            Path(cfg).write_text(
                json.dumps({"client": {"time_zone": "Asia/Tokyo"}}), encoding="utf-8"
            )
            with mock.patch.dict(os.environ, self._env(PODCAST_ENGINE_CONFIG=cfg),
                                 clear=True):
                self.assertEqual(self.mon._client_date(now), "2027-01-02")

    def test_provision_ledger_timezone_is_used_when_no_other_setting(self):
        now = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="podcast-monitor-tz-") as tmp:
            Path(os.path.join(tmp, "sample-slug.json")).write_text(
                json.dumps({"facts": {"timezone": "Pacific/Kiritimati"}}),
                encoding="utf-8",
            )
            env = self._env(PODCAST_CLIENT_SLUG="sample-slug",
                            PODCAST_PROVISION_LEDGER_DIR=tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.mon._client_date(now), "2027-01-02")


def _zone_with_other_date():
    now_utc = datetime.now(timezone.utc)
    local_date = now_utc.astimezone().date()
    for name in ("Pacific/Kiritimati", "Pacific/Pago_Pago", "Pacific/Auckland"):
        if now_utc.astimezone(ZoneInfo(name)).date() != local_date:
            return name
    return None


class MonitorRunStatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-monitor-status-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.state_dir = self.root / "engine-state"
        self.ledger_dir = self.root / "intake-ledger"
        self.ledger_dir.mkdir()
        self.env = dict(os.environ)
        for key in ("PODCAST_CLIENT_TZ", "PODCAST_ENGINE_CONFIG",
                    "PODCAST_PROVISION_LEDGER_DIR", "PODCAST_CLIENT_SLUG"):
            self.env.pop(key, None)
        self.env["PODCAST_DB_PATH"] = str(self.db)
        self.env["PODCAST_ENGINE_STATE_DIR"] = str(self.state_dir)
        self.env["PODCAST_LEDGER_DIR"] = str(self.ledger_dir)
        init = subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json", "init"],
            capture_output=True, text=True, env=self.env, check=False,
        )
        self.assertEqual(init.returncode, 0, init.stderr or init.stdout)

    def _script(self, name, code):
        path = self.root / name
        path.write_text(code, encoding="utf-8")
        return path

    @staticmethod
    def _quote(path):
        # temp paths may hold spaces; the monitor splits commands with shlex.
        return "'%s'" % path

    def _run(self, tasks, previous=None):
        tasks_path = self.root / "tasks.json"
        tasks_path.write_text(json.dumps(tasks), encoding="utf-8")
        status_path = self.root / "monitor-status.json"
        if previous is not None:
            status_path.write_text(json.dumps(previous), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(_MONITOR), "run", "--tasks", str(tasks_path),
             "--db-path", str(self.db), "--state-dir", str(self.state_dir)],
            capture_output=True, text=True, env=self.env, check=False,
        )
        return proc, json.loads(proc.stdout)

    def test_skipped_task_is_off_and_never_moves_last_good_run(self):
        ok = self._script("ok_task.py", "import sys\nsys.exit(0)\n")
        previous = {"last_good_run": "2027-01-01T00:00:00Z", "tasks": {}}
        tasks = [
            {"name": "ok_task", "command": self._quote(ok), "timeout_seconds": 30},
            {"name": "absent_task", "command": "script_not_installed_here.py --noop",
             "timeout_seconds": 30},
        ]
        _proc, status = self._run(tasks, previous)
        self.assertIs(status["tasks"]["ok_task"]["ok"], True)
        self.assertIs(status["tasks"]["absent_task"]["ok"], None)
        self.assertIn("skipped", status["tasks"]["absent_task"]["reason"])
        self.assertEqual(status["last_good_run"], "2027-01-01T00:00:00Z")
        self.assertNotEqual(status["last_run"], "2027-01-01T00:00:00Z")

        # Once every task really passes, the good time moves to this run.
        _proc2, status2 = self._run([tasks[0]])
        self.assertIs(status2["tasks"]["ok_task"]["ok"], True)
        self.assertEqual(status2["last_good_run"], status2["last_run"])

    def test_failed_task_never_moves_last_good_run(self):
        bad = self._script(
            "bad_task.py",
            "import sys\nsys.stderr.write('kaboom')\nsys.exit(2)\n",
        )
        previous = {"last_good_run": "2027-01-01T00:00:00Z", "tasks": {}}
        _proc, status = self._run(
            [{"name": "bad_task", "command": self._quote(bad), "timeout_seconds": 30}],
            previous,
        )
        task = status["tasks"]["bad_task"]
        self.assertIs(task["ok"], False)
        self.assertIn("exit 2", task["reason"])
        self.assertEqual(status["last_good_run"], "2027-01-01T00:00:00Z")

    def test_failed_task_exits_nonzero_after_saving_status(self):
        bad = self._script("bad_task.py", "import sys\nsys.exit(2)\n")
        proc, status = self._run(
            [{"name": "bad_task", "command": self._quote(bad), "timeout_seconds": 30}]
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        written = json.loads(
            (self.root / "monitor-status.json").read_text(encoding="utf-8")
        )
        self.assertIs(written["tasks"]["bad_task"]["ok"], False)
        self.assertEqual(written["last_run"], status["last_run"])

    def test_skipped_task_exits_nonzero_after_saving_status(self):
        proc, _status = self._run(
            [{"name": "absent_task", "command": "script_not_installed_here.py --noop",
              "timeout_seconds": 30}]
        )
        self.assertEqual(proc.returncode, 1, proc.stderr)
        written = json.loads(
            (self.root / "monitor-status.json").read_text(encoding="utf-8")
        )
        self.assertIs(written["tasks"]["absent_task"]["ok"], None)

    def test_every_required_task_passing_exits_zero(self):
        ok = self._script("ok_task.py", "import sys\nsys.exit(0)\n")
        proc, status = self._run(
            [{"name": "ok_task", "command": self._quote(ok), "timeout_seconds": 30}]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(status["last_good_run"], status["last_run"])

    def test_daily_sweep_date_uses_client_timezone(self):
        zone_name = _zone_with_other_date()
        self.assertIsNotNone(zone_name, "no candidate client zone differs from box local")
        self.env["PODCAST_CLIENT_TZ"] = zone_name
        ok = self._script("ok_task.py", "import sys\nsys.exit(0)\n")
        proc, status = self._run(
            [{"name": "ok_task", "command": self._quote(ok), "timeout_seconds": 30}]
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        expected = datetime.now(ZoneInfo(zone_name)).date().isoformat()
        self.assertEqual(status["daily"]["date"], expected)

    def test_skipped_task_blocks_recovery_alert_check(self):
        mon = _load_monitor()
        ok = self._script("ok_task.py", "import sys\nsys.exit(0)\n")
        tasks_path = self.root / "tasks.json"
        tasks_path.write_text(json.dumps([
            {"name": "ok_task", "command": self._quote(ok), "timeout_seconds": 30},
            {"name": "absent_task", "command": "script_not_installed_here.py --noop",
             "timeout_seconds": 30},
        ]), encoding="utf-8")
        args = argparse.Namespace(tasks=str(tasks_path), db_path=str(self.db),
                                  state_dir=str(self.state_dir))
        seen = []
        with mock.patch.object(mon, "_process_alerts",
                               lambda *a, **k: seen.append(a[-1])):
            with mock.patch.dict(os.environ, self.env, clear=True):
                with contextlib.redirect_stdout(io.StringIO()):
                    mon.cmd_run(args)
        self.assertEqual(seen, [False])


if __name__ == "__main__":
    unittest.main()
