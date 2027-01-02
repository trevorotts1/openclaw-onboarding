#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: fleet alarm pending alerts (audit fix 9)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live box: throwaway state dir with the
# real shipped monitor config and tasks. Covers the check-in answer when
# alert-undelivered.json holds more entries than MAX_PENDING_ALERTS:
#   1. The answer returns the NEWEST pending alerts, not the oldest, and
#      pending_alerts_total still reports how many are waiting.
#   2. A file at or under the limit returns every pending alert in order.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_fleet_alarm_pending_alerts.py
# =============================================================================
"""Deterministic tests for pending alert selection in podcast-monitor-checkin.py."""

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

def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_monitor_checkin", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

CH = _load_module()

_FIXED_NOW = datetime(2027, 1, 1, 12, 0, 0, tzinfo=timezone.utc)

def _alert(index):
    return {
        "at": "2027-01-01T00:%02d:%02dZ" % (index // 60, index % 60),
        "client": "show-a",
        "service": "journey",
        "failure_class": "stuck_case",
        "severity": "status",
        "message": "Pending alert %d" % index,
        "episodes": [],
        "owner": "operator",
        "affected_guests": 1,
        "oldest_wait_minutes": index,
        "escalated": False,
        "rc_or_error": "exit 1",
    }

class FleetAlarmPendingAlertsTest(unittest.TestCase):
    """Throwaway state dir; the check-in reads the real monitor config and tasks."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-fleet-alarm-pending-")
        self.db_dir = os.path.join(self.tmp.name, "db")
        os.makedirs(self.db_dir, exist_ok=True)
        self.db_path = os.path.join(self.db_dir, "podcast-engine.db")
        self.addCleanup(self.tmp.cleanup)
        orig_now = CH._now_utc
        CH._now_utc = lambda: _FIXED_NOW
        self.addCleanup(setattr, CH, "_now_utc", orig_now)

    def _write(self, name, obj, mode=0o600):
        path = os.path.join(self.db_dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
        os.chmod(path, mode)

    def _tick(self, entries, tick="tick-1"):
        every = CH._load_monitor_config()[0]["every_minutes"]
        interval_key = str(int(_FIXED_NOW.timestamp() // (every * 60)))
        with open(_SCRIPTS.parent / "config" / "monitor-tasks.json", encoding="utf-8") as fh:
            task_names = [t["name"] for t in json.load(fh)]
        stamp = "2027-01-01T12:00:00Z"
        self._write("fleet-alarm-enrollment.json", {"box_key": "box-1", "client_key": "client-1"})
        self._write("monitor-checkin-state.json", {
            "tick_ids": ["earlier-tick"], "last_interval": interval_key,
            "last_interval_tick": "earlier-tick", "updated_at": stamp,
        })
        self._write("monitor-status.json", {
            "last_run": stamp, "last_good_run": stamp,
            "tasks": {name: {"ok": True, "last_success": stamp, "reason": "ok"}
                      for name in task_names},
        })
        self._write("alert-undelivered.json", entries)
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path}):
            with contextlib.redirect_stdout(buf):
                code = CH.main(["tick", "--box-key", "box-1", "--tick", tick])
        self.assertEqual(code, CH.EXIT_OK, buf.getvalue())
        return json.loads(buf.getvalue().strip().splitlines()[-1])

    def test_more_pending_than_the_limit_returns_the_newest_alerts(self):
        entries = [_alert(i) for i in range(CH.MAX_PENDING_ALERTS + 10)]
        answer = self._tick(entries)
        newest = entries[-CH.MAX_PENDING_ALERTS:]
        self.assertEqual(
            [a["id"] for a in answer["pending_alerts"]],
            [CH._alert_identifier(e) for e in newest],
        )
        self.assertEqual(answer["pending_alerts_total"], len(entries))
        self.assertEqual(answer["pending_alerts"][-1]["message"], "Pending alert %d" % (len(entries) - 1))

    def test_pending_at_or_under_the_limit_returns_every_alert_in_order(self):
        entries = [_alert(i) for i in range(3)]
        answer = self._tick(entries)
        self.assertEqual(
            [a["id"] for a in answer["pending_alerts"]],
            [CH._alert_identifier(e) for e in entries],
        )
        self.assertEqual(answer["pending_alerts_total"], 3)

if __name__ == "__main__":
    unittest.main()
