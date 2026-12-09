#!/usr/bin/env python3
"""the roll receipts are read back: a test install is proven, unproven or red from its own facts.

P11's order was closed UNVERIFIED, and every fact needed to settle it is already in the operator's
roll folders. This proves the reader refuses a green that its own receipt contradicts.

Run: python3 -B tests/unit/test-test-install-status.py
Sandbox only: every fixture is a temp folder.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "scripts" / "fleet-roll" / "test-install-status.py"

GREEN_LEDGER = "\troll\tbox\tverify\t2026-12-08T13:53:18Z\tclaim_gate=CURRENT gateway=200 cc=1 skills=79 updater_rc=0"
BAD_LEDGER = "\troll\tbox\tverify\t2026-12-08T13:53:18Z\tclaim_gate=BEHIND gateway=200 cc=1 skills=79 updater_rc=2"


class Box(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.rolls = Path(self._t.name) / "rolls"
        self.rolls.mkdir(parents=True)

    def tearDown(self):
        self._t.cleanup()

    def roll(self, name, slug, receipt, ledger_lines=None):
        d = self.rolls / name
        (d / "receipts").mkdir(parents=True, exist_ok=True)
        (d / "receipts" / ("%s.json" % slug)).write_text(json.dumps(receipt), encoding="utf-8")
        lines = ["# LEDGER"] + ["\t".join([name, slug] + l) for l in (ledger_lines or [])]
        if ledger_lines is None:
            outcome = str(receipt.get("outcome") or "already-current")
            lines.append("\t".join([name, slug, "end", "2026-12-08T13:53:18Z",
                                    outcome + " claim_gate=CURRENT gateway=200 cc=1 updater_rc=0"]))
        ledger = d / "LEDGER.md"
        body = "\n".join(lines[1:]) + ("\n" if len(lines) > 1 else "")
        if ledger.exists():
            with ledger.open("a", encoding="utf-8") as f:
                f.write(body)
        else:
            ledger.write_text("# LEDGER\n" + body, encoding="utf-8")

    def run_tool(self, boxes):
        r = subprocess.run([sys.executable, str(TOOL), "--rolls", str(self.rolls), "--boxes", boxes],
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr

    # ---- the control: a clean green is a pass ----
    def test_a_green_receipt_with_clean_facts_is_proven(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [],
                                 "job": {"rc": "0", "cc_premerge": "current"},
                                 "end_utc": "2026-12-08T01:00:00Z"})
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 0, out)
        self.assertIn("TEST-INSTALL box-a: PROVEN-CURRENT", out)

    # ---- a green the receipt itself contradicts is never a pass ----
    def test_a_green_receipt_with_a_blocked_cc_premerge_is_unproven(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [],
                                 "job": {"rc": "64", "cc_premerge": "blocked"},
                                 "end_utc": "2026-12-08T02:52:24Z"})
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNPROVEN", out)
        self.assertIn("pre-merge blocked", out)

    def test_a_green_receipt_whose_end_line_shows_updater_rc_2_is_unproven(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [],
                                  "job": {"rc": "0"}, "end_utc": "2026-12-08T13:00:00Z"},
                  ledger_lines=[["end", "2026-12-08T13:53:18Z", "already-current " + BAD_LEDGER]])
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("did not exit 0", out)

    def test_a_green_receipt_with_a_failed_job_is_unproven(self):
        self.roll("r1", "box-a", {"outcome": "updated", "failed": ["updater_rc=2"], "job": {"rc": "0"}})
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNPROVEN", out)

    def test_a_red_receipt_is_red(self):
        self.roll("r1", "box-a", {"outcome": "blocked", "failed": ["BLOCKED: library gate"], "job": {}})
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("TEST-INSTALL box-a: RED", out)

    def test_no_receipt_is_not_a_pass(self):
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("NO-RECEIPT", out)

    # ---- the newest receipt wins, and the earlier one is still named ----
    def test_the_newest_receipt_decides_and_the_earlier_one_is_named(self):
        self.roll("r1", "box-a", {"outcome": "blocked", "failed": ["x"], "job": {},
                                  "end_utc": "2026-12-08T01:00:00Z"})
        self.roll("r2", "box-a", {"outcome": "already-current", "failed": [],
                                  "job": {"rc": "0", "cc_premerge": "current"},
                                  "end_utc": "2026-12-08T02:00:00Z"})
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 0, out)
        self.assertIn("roll=r2", out)
        self.assertIn("earlier: r1 blocked", out)

    def test_a_three_box_run_with_one_unproven_box_is_not_a_pass(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [], "job": {"rc": "0"},
                                  "end_utc": "2026-12-08T01:00:00Z"})
        self.roll("r1", "box-b", {"outcome": "already-current", "failed": [], "job": {"rc": "0"},
                                  "end_utc": "2026-12-08T02:00:00Z"})
        self.roll("r1", "box-c", {"outcome": "already-current", "failed": [], "job": {"rc": "64"},
                                  "end_utc": "2026-12-08T03:00:00Z"})
        rc, out = self.run_tool("box-a,box-b,box-c")
        self.assertEqual(rc, 1, out)
        self.assertIn("2 proven, 1 unproven, 0 red, 0 no-receipt", out)

    def test_a_green_with_no_job_or_end_line_is_unproven_not_proven(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [],
                                 "end_utc": "2026-12-08T01:00:00Z"}, ledger_lines=[])
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNPROVEN", out)
        self.assertIn("cannot be re-read", out)

    def test_a_green_whose_end_line_disagrees_is_unproven_not_proven(self):
        self.roll("r1", "box-a", {"outcome": "updated", "failed": [], "job": {"rc": "0"},
                                 "end_utc": "2026-12-08T01:00:00Z"},
                  ledger_lines=[["end", "2026-12-08T01:00:00Z", "needs-fix claim_gate=BEHIND"]])
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNPROVEN", out)
        self.assertIn("does not re-read", out)

    def test_a_green_with_updater_rc_none_is_unproven_not_proven(self):
        self.roll("r1", "box-a", {"outcome": "already-current", "failed": [], "job": {"rc": "0"},
                                 "end_utc": "2026-12-08T01:00:00Z"},
                  ledger_lines=[["end", "2026-12-08T01:00:00Z", "already-current updater_rc=None"]])
        rc, out = self.run_tool("box-a")
        self.assertEqual(rc, 1, out)
        self.assertIn("UNPROVEN", out)
        self.assertIn("did not exit 0", out)

    def test_a_missing_rolls_folder_is_usage_error_not_a_verdict(self):
        r = subprocess.run([sys.executable, str(TOOL), "--rolls", str(self.rolls / "nope"),
                            "--boxes", "box-a"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
