"""Order R26: swarm size, critical path first, speed -- measured, or reported unknown.

These tests fail on main (scripts/lib/swarm_run_ledger.py does not exist there) and
pass on dec8/ROW-R26. The fixture that matters most is the real December 6 record
shape: clock times with no date. It must come back UNMEASURABLE, never a number.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import swarm_run_ledger as led  # noqa: E402

MODULE = ROOT / "scripts" / "lib" / "swarm_run_ledger.py"


def run(workflow, started, ended, agents, critical_ids=()):
    return {"workflow": workflow, "kind": "build", "started_at": started,
            "ended_at": ended, "agents": agents,
            "units": [{"id": u, "critical_path": True} for u in critical_ids]}


class UndatedRecordTests(unittest.TestCase):
    def test_dec6_clock_times_are_unmeasurable_not_a_number(self):
        # The real control/runs.json shape: "started": "10:39 AM", "ended": "ended".
        runs = [{"workflow": "wf_bbbb8d1d", "started_at": "10:39 AM",
                 "ended_at": "ended", "agents": 6}]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "UNMEASURABLE")
        self.assertIsNone(summary["peak_workflows"])
        self.assertIsNone(summary["peak_agents"])
        self.assertTrue(any(r.startswith("undated_run wf_bbbb8d1d") for r in reasons))

    def test_empty_record_is_unmeasurable(self):
        verdict, summary, reasons = led.measure([])
        self.assertEqual(verdict, "UNMEASURABLE")
        self.assertTrue(any(r.startswith("no_runs") for r in reasons))

    def test_cli_exit_2_and_no_percentage_for_undated(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "runs.json"
            path.write_text(json.dumps({"runs": [
                {"workflow": "wf_x", "started_at": "10:39 AM", "ended_at": "ended", "agents": 6}]}))
            proc = subprocess.run([sys.executable, "-I", str(MODULE), "measure", "--runs", str(path)],
                                  capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("peak_workflows=UNKNOWN", proc.stdout)
        self.assertIn("REASON undated_run wf_x", proc.stdout)


class CapTests(unittest.TestCase):
    def test_peak_within_dec6_cap(self):
        runs = [run(f"wf{i}", "2026-12-06T11:00:00-05:00", "2026-12-06T12:00:00-05:00", 10,
                    critical_ids=[f"U{i}"]) for i in range(20)]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "WITHIN", reasons)
        self.assertEqual(summary["peak_workflows"], 20)
        self.assertEqual(summary["peak_agents"], 200)

    def test_peak_over_dec6_cap_is_breach(self):
        runs = [run(f"wf{i}", "2026-12-06T11:00:00-05:00", "2026-12-06T12:00:00-05:00", 10,
                    critical_ids=[f"U{i}"]) for i in range(24)]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "BREACH")
        self.assertTrue(any(r.startswith("peak_over_cap 2026-12-06") for r in reasons))

    def test_later_order_replaces_the_cap(self):
        # Same 24 workflows, but on Dec 7 after ORDER-MAX-SWARM (20 build + 4 QC): within.
        runs = [run(f"wf{i}", "2026-12-07T07:10:00-05:00", "2026-12-07T08:10:00-05:00", 10,
                    critical_ids=[f"U{i}"]) for i in range(24)]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "WITHIN", reasons)
        self.assertIn("ORDER-MAX-SWARM", led.cap_at(led.parse_stamp("2026-12-07T07:10:00-05:00"))[3])

    def test_trevors_3am_cap_allows_20_by_10(self):
        runs = [run(f"wf{i}", "2026-12-09T04:00:00-05:00", "2026-12-09T05:00:00-05:00", 10,
                    critical_ids=[f"U{i}"]) for i in range(20)]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "WITHIN", reasons)
        self.assertEqual(summary["peak_agents"], 200)

    def test_agents_per_workflow_over_ten_is_breach(self):
        runs = [run("wf_big", "2026-12-09T04:00:00-05:00", "2026-12-09T05:00:00-05:00", 11,
                    critical_ids=["U1"])]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(verdict, "BREACH")
        self.assertTrue(any(r.startswith("agents_per_workflow wf_big") for r in reasons))


class CriticalPathTests(unittest.TestCase):
    def test_critical_unit_behind_a_trivial_run_is_flagged(self):
        runs = [
            run("wf_trivial", "2026-12-06T11:00:00-05:00", "2026-12-06T11:30:00-05:00", 3),
            run("wf_critical", "2026-12-06T12:00:00-05:00", "2026-12-06T13:00:00-05:00", 3,
                critical_ids=["CORE-06"]),
        ]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(summary["critical_first"], "no")
        self.assertTrue(any(r.startswith("critical_not_first") for r in reasons))
        self.assertEqual(verdict, "BREACH")

    def test_critical_first_is_yes(self):
        runs = [
            run("wf_critical", "2026-12-06T11:00:00-05:00", "2026-12-06T12:00:00-05:00", 3,
                critical_ids=["CORE-06"]),
            run("wf_later", "2026-12-06T12:00:00-05:00", "2026-12-06T13:00:00-05:00", 3),
        ]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(summary["critical_first"], "yes")
        self.assertEqual(verdict, "WITHIN", reasons)

    def test_no_flag_is_unknown_not_a_pass(self):
        runs = [run("wf_a", "2026-12-06T11:00:00-05:00", "2026-12-06T12:00:00-05:00", 3)]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(summary["critical_first"], "unknown")
        self.assertTrue(any(r.startswith("critical_path_unflagged") for r in reasons))


class OpenRunTests(unittest.TestCase):
    def test_open_run_counts_as_live_until_latest_stamp(self):
        runs = [
            run("wf_open", "2026-12-06T11:00:00-05:00", None, 5, critical_ids=["U1"]),
            run("wf_b", "2026-12-06T11:30:00-05:00", "2026-12-06T12:30:00-05:00", 5),
        ]
        verdict, summary, reasons = led.measure(runs)
        self.assertEqual(summary["open_runs"], 1)
        self.assertEqual(summary["peak_workflows"], 2)
        self.assertEqual(verdict, "WITHIN", reasons)


class RecordTests(unittest.TestCase):
    """The recorder exists so tomorrow's record is never unmeasurable like Dec 6's."""

    def test_record_then_measure_round_trip(self):
        from datetime import datetime, timezone, timedelta
        est = timezone(timedelta(hours=-5))
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "runs.json")
            led.record(path, "wf_a", 10, critical=["CORE-06"], now=datetime(2026, 12, 9, 4, 0, tzinfo=est))
            led.record(path, "wf_b", 10, now=datetime(2026, 12, 9, 4, 5, tzinfo=est))
            led.record(path, "wf_a", 10, ended="wf_a", now=datetime(2026, 12, 9, 4, 30, tzinfo=est))
            verdict, summary, reasons = led.measure(led.load_runs(path))
        self.assertEqual(verdict, "WITHIN", reasons)
        self.assertEqual(summary["peak_workflows"], 2)
        self.assertEqual(summary["peak_agents"], 20)
        self.assertEqual(summary["critical_first"], "yes")
        self.assertEqual(summary["open_runs"], 1)

    def test_record_refuses_duplicate_open_workflow(self):
        from datetime import datetime, timezone, timedelta
        est = timezone(timedelta(hours=-5))
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "runs.json")
            led.record(path, "wf_a", 4, now=datetime(2026, 12, 9, 4, 0, tzinfo=est))
            with self.assertRaises(SystemExit):
                led.record(path, "wf_a", 4, now=datetime(2026, 12, 9, 4, 1, tzinfo=est))


if __name__ == "__main__":
    unittest.main(verbosity=2)
