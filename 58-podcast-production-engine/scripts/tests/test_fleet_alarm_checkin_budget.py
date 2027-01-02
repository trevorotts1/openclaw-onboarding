#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: check-in budget (audit fix 17)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live box: throwaway state dir with the
# real shipped monitor config and tasks. Covers the check-in default budget in
# podcast-monitor-checkin.py: it covers the tasks the monitor runs instead of
# one fifth of the interval.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_fleet_alarm_checkin_budget.py
# =============================================================================
"""Deterministic tests for the check-in default budget in podcast-monitor-checkin.py."""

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
_SCRIPTS = _HERE.parent.parent
_SCRIPT = _SCRIPTS / "podcast-monitor-checkin.py"
_TASKS = _SCRIPTS.parent / "config" / "monitor-tasks.json"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_monitor_checkin", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CH = _load_module()

_FIXED_NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


class FleetAlarmCheckinBudgetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-fleet-checkin-budget-")
        self.db_dir = os.path.join(self.tmp.name, "db")
        os.makedirs(self.db_dir, exist_ok=True)
        self.db_path = os.path.join(self.db_dir, "podcast-engine.db")
        self.addCleanup(self.tmp.cleanup)
        orig_now = CH._now_utc
        CH._now_utc = lambda: _FIXED_NOW
        self.addCleanup(setattr, CH, "_now_utc", orig_now)
        with open(_TASKS, encoding="utf-8") as fh:
            self.tasks = json.load(fh)

    def _write(self, name, obj, mode=0o600):
        path = os.path.join(self.db_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
        os.chmod(path, mode)

    def test_task_budget_covers_every_task_timeout(self):
        cfg, err = CH._load_monitor_tasks()
        self.assertIsNone(err)
        total = sum(float(t["timeout_seconds"]) for t in self.tasks)
        self.assertGreaterEqual(cfg["task_budget_seconds"], total + 1)
        self.assertEqual(cfg["task_budget_seconds"], 1111)
        self.assertEqual(cfg["task_budget_seconds"],
                         int(total + CH.DAILY_SWEEP_FALLBACK_SECONDS
                             + CH.ROUNDTABLE_CHECK_ALLOWANCE_SECONDS
                             + CH.ALERT_DEDUP_ALLOWANCE_SECONDS) + 1)

    def test_default_tick_budget_covers_task_timeouts(self):
        stamp = "2027-01-01T12:00:00Z"
        self._write("fleet-alarm-enrollment.json", {"box_key": "box-1", "client_key": "client-1"})
        self._write("monitor-checkin-state.json", {
            "tick_ids": [], "last_interval": "1", "last_interval_tick": "old",
            "updated_at": stamp,
        })
        self._write("monitor-status.json", {
            "last_run": stamp, "last_good_run": stamp,
            "tasks": {t["name"]: {"ok": True, "last_success": stamp, "reason": "ok"}
                      for t in self.tasks},
        })
        self._write("alert-undelivered.json", [])
        timeouts = []

        def fake_run(cmd, **kwargs):
            timeouts.append(kwargs.get("timeout"))
            return mock.Mock(returncode=0)

        buf = io.StringIO()
        with mock.patch.object(CH.subprocess, "run", fake_run):
            with mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path}):
                with contextlib.redirect_stdout(buf):
                    code = CH.main(["tick", "--box-key", "box-1", "--tick", "tick-1"])
        self.assertEqual(code, CH.EXIT_OK, buf.getvalue())
        answer = json.loads(buf.getvalue().strip().splitlines()[-1])
        self.assertEqual(answer["status"], "ok", answer)
        task_total = sum(float(t["timeout_seconds"]) for t in self.tasks)
        self.assertEqual(len(timeouts), 1)
        self.assertGreaterEqual(timeouts[0], task_total)
        self.assertEqual(timeouts[0], 1110)

    def _tick(self, status):
        stamp = "2027-01-01T12:00:00Z"
        self._write("fleet-alarm-enrollment.json", {"box_key": "box-1", "client_key": "client-1"})
        self._write("monitor-checkin-state.json", {
            "tick_ids": [], "last_interval": "1", "last_interval_tick": "old",
            "updated_at": stamp,
        })
        self._write("monitor-status.json", status)
        self._write("alert-undelivered.json", [])
        buf = io.StringIO()
        with mock.patch.object(CH.subprocess, "run",
                               lambda cmd, **kw: mock.Mock(returncode=0)):
            with mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path}):
                with contextlib.redirect_stdout(buf):
                    code = CH.main(["tick", "--box-key", "box-1", "--tick", "tick-1"])
        self.assertEqual(code, CH.EXIT_OK, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def _good_status(self, stamp="2027-01-01T12:00:00Z"):
        tasks = {t["name"]: {"ok": True, "last_success": stamp, "reason": "ok"}
                 for t in self.tasks}
        tasks["roundtable_start_check"] = {"ok": True, "last_success": stamp, "reason": "ok"}
        return {"last_run": stamp, "last_good_run": stamp, "tasks": tasks,
                "daily": {"ok": True, "reason": "ok"}}

    def test_failed_roundtable_task_makes_answer_unhealthy(self):
        status = self._good_status()
        status["tasks"]["roundtable_start_check"] = {
            "ok": False, "last_success": None, "reason": "check failed"}
        answer = self._tick(status)
        self.assertEqual(answer["status"], "unhealthy")
        self.assertIs(answer["ok"], False)
        self.assertIn("roundtable_start_check", answer["failed_tasks"])
        self.assertIs(answer["tasks"]["roundtable_start_check"]["ok"], False)

    def test_failed_daily_sweep_makes_answer_unhealthy(self):
        status = self._good_status()
        status["daily"] = {"ok": False, "reason": "sweep failed"}
        answer = self._tick(status)
        self.assertEqual(answer["status"], "unhealthy")
        self.assertIs(answer["ok"], False)


if __name__ == "__main__":
    unittest.main()
