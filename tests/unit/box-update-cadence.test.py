#!/usr/bin/env python3
"""Row O11: the box updates more than twice a week, and the box can say how many.

Trevor (P10#36): "make sure that, in the latest update, it updates more than a
couple times a week. Tell me how many times."

The schedule lived only as a literal comment in shared-utils/cron-lib.sh and the
only cadence math in the repo sat inside a bash heredoc in scripts/rr-triage.sh
that judges a job against its OWN declared cadence — it answers "did this job run
on time", never "how often does the box update". So the second half of Trevor's
order ("tell me how many times") had no answer anywhere.

These tests cover the answer: the cron math, the floor, and the refusal to
report a pass when the box cannot be read.

Hermetic: temp dirs, a fake `openclaw` on PATH where needed, no network.

    python3 tests/unit/box-update-cadence.test.py
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "box-update-cadence.py"
CRON_LIB = REPO / "shared-utils" / "cron-lib.sh"


def run_script(args, env=None):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(
        [sys.executable or "python3", str(SCRIPT)] + list(args),
        capture_output=True, text=True, env=e, timeout=60,
    )


def load_mod():
    spec = importlib.util.spec_from_file_location("cadence", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FiresPerWeek(unittest.TestCase):
    """The cron math."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_mod()

    def test_shipped_schedule_is_three_a_week(self):
        self.assertEqual(self.mod.fires_per_week("0 2 * * 0,2,5"), 3.0)

    def test_two_a_week_is_not_above_the_floor(self):
        self.assertEqual(self.mod.fires_per_week("0 2 * * 0,3"), 2.0)
        self.assertFalse(self.mod.fires_per_week("0 2 * * 0,3") > self.mod.FLOOR)

    def test_daily_and_weekly(self):
        self.assertEqual(self.mod.fires_per_week("0 2 * * *"), 7.0)
        self.assertEqual(self.mod.fires_per_week("0 3 * * 0"), 1.0)
        self.assertEqual(self.mod.fires_per_week("30 4 * * 0"), 1.0)

    def test_every_fifteen_minutes(self):
        self.assertAlmostEqual(self.mod.fires_per_week("*/15 * * * *"), 4 * 24 * 7)

    def test_junk_is_not_a_number(self):
        # "0 2 1 * 3" is excluded on purpose: Vixie cron ORs the two day fields,
        # so that expression has no single count and the tool must say so.
        for bad in ("", "0 2 * *", "0 2 * * 0 9", "0 2 * * mon-funday", "0 2 1 * 3"):
            with self.subTest(expr=bad):
                self.assertIsNone(self.mod.fires_per_week(bad))

    def test_floor_is_strictly_more_than_two(self):
        self.assertEqual(self.mod.FLOOR, 2)

    def test_the_math_agrees_with_the_shipped_literal(self):
        """The schedule in cron-lib.sh is the one this tool counts."""
        import re

        text = CRON_LIB.read_text(encoding="utf-8")
        m = re.search(r'^OC_BOX_UPDATE_SCHEDULE="([^"]+)"', text, re.M)
        self.assertIsNotNone(m, "OC_BOX_UPDATE_SCHEDULE not found in cron-lib.sh")
        self.assertGreater(self.mod.fires_per_week(m.group(1)), self.mod.FLOOR,
                           "the shipped box update schedule is at or below the floor")


class LiveShaped(unittest.TestCase):
    """The tool as it answers a box."""

    @staticmethod
    def _jobs(expr, enabled=True):
        return {"jobs": [{
            "id": "j1", "name": "weekly-onboarding-update", "enabled": enabled,
            "schedule": {"kind": "cron", "expr": expr, "tz": "America/New_York"},
        }]}

    def _run(self, payload):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "jobs.json"
            p.write_text(json.dumps(payload), encoding="utf-8")
            return run_script(["--jobs", str(p)])

    def test_shipped_schedule_passes(self):
        r = self._run(self._jobs("0 2 * * 0,2,5"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("UPDATES_PER_WEEK=3", r.stdout)
        self.assertIn("STATUS=pass", r.stdout)

    def test_two_a_week_fails_the_floor(self):
        r = self._run(self._jobs("0 2 * * 0,3"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("STATUS=below-floor", r.stdout)

    def test_disabled_job_does_not_count(self):
        r = self._run(self._jobs("0 2 * * 0,2,5", enabled=False))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("STATUS=not-registered", r.stdout)

    def test_no_job_is_not_a_pass(self):
        r = self._run({"jobs": []})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertNotIn("STATUS=pass", r.stdout)

    def test_unreadable_box_is_cannot_tell_never_a_pass(self):
        with tempfile.TemporaryDirectory() as td:
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            fake = bin_dir / "openclaw"
            fake.write_text("#!/bin/sh\necho 'gateway down' >&2\nexit 7\n", encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
            r = run_script([], env={"PATH": "%s:%s" % (bin_dir, os.environ.get("PATH", ""))})
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.assertIn("STATUS=cannot-tell", r.stdout)
        self.assertNotIn("STATUS=pass", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
