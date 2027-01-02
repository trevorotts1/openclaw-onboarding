#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: cost ledger client-day tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline. The ledger's daily file and daily limits use
# the client's own time zone when client settings hold one, else the box local
# day. No network, no model.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_cost_ledger_client_tz.py
# =============================================================================
"""Daily totals and limits follow the client's own time zone."""

from __future__ import annotations

import importlib.util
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

_SCRIPTS = Path(__file__).resolve().parent.parent
LEDGER = _SCRIPTS / "podcast-cost-ledger.py"

_CLEAN_KEYS = ("PODCAST_CLIENT_TZ", "PODCAST_ENGINE_CONFIG",
               "PODCAST_PROVISION_LEDGER_DIR", "PODCAST_CLIENT_SLUG")


def _load():
    spec = importlib.util.spec_from_file_location("podcast_cost_ledger_tz", str(LEDGER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _clean_env(**over):
    env = dict(os.environ)
    for key in _CLEAN_KEYS:
        env.pop(key, None)
    env.update(over)
    return env


class ClientTimezoneUnitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load()

    def test_env_timezone_moves_day_boundary(self):
        now = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, _clean_env(PODCAST_CLIENT_TZ="America/New_York"),
                             clear=True):
            self.assertEqual(self.mod._local_date(now), "2027-01-01")

    def test_no_client_zone_keeps_box_local_day(self):
        now = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            self.assertEqual(self.mod._local_date(now),
                             now.astimezone().date().isoformat())

    def test_skill_config_client_time_zone_is_used(self):
        now = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="podcast-ledger-tz-") as tmp:
            cfg = os.path.join(tmp, "podcast-engine.json")
            Path(cfg).write_text(
                json.dumps({"client": {"time_zone": "Asia/Tokyo"}}), encoding="utf-8"
            )
            with mock.patch.dict(os.environ, _clean_env(PODCAST_ENGINE_CONFIG=cfg),
                                 clear=True):
                self.assertEqual(self.mod._local_date(now), "2027-01-02")

    def test_provision_ledger_timezone_is_used_when_no_other_setting(self):
        now = datetime(2027, 1, 1, 20, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory(prefix="podcast-ledger-tz-") as tmp:
            Path(os.path.join(tmp, "sample-slug.json")).write_text(
                json.dumps({"facts": {"timezone": "Pacific/Kiritimati"}}),
                encoding="utf-8",
            )
            env = _clean_env(PODCAST_CLIENT_SLUG="sample-slug",
                             PODCAST_PROVISION_LEDGER_DIR=tmp)
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(self.mod._local_date(now), "2027-01-02")


class LedgerCliClientDayTest(unittest.TestCase):
    def test_daily_ledger_file_is_named_for_the_client_day(self):
        now_utc = datetime.now(timezone.utc)
        local_date = now_utc.astimezone().date()
        zone_name = None
        for name in ("Pacific/Kiritimati", "Pacific/Pago_Pago", "Pacific/Auckland"):
            if now_utc.astimezone(ZoneInfo(name)).date() != local_date:
                zone_name = name
                break
        self.assertIsNotNone(zone_name, "no candidate client zone differs from box local")
        with tempfile.TemporaryDirectory(prefix="podcast-ledger-tz-") as tmp:
            env = _clean_env(PODCAST_CLIENT_TZ=zone_name)
            proc = subprocess.run(
                [sys.executable, str(LEDGER), "--state-dir", tmp, "record",
                 "--client", "unit-client", "--kind", "research", "--units", "1"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            out = json.loads(proc.stdout)
            self.assertEqual(out["date"],
                             datetime.now(ZoneInfo(zone_name)).date().isoformat())
            daily = os.path.join(tmp, "ledger", out["date"] + ".json")
            self.assertTrue(os.path.isfile(daily), daily)


if __name__ == "__main__":
    unittest.main()
