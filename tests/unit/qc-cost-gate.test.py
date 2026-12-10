#!/usr/bin/env python3
"""tests/unit/qc-cost-gate.test.py

Order R10 ("quality checks and fixes cost less than the build"; status row R10;
audit part 07 row 1 and part 09 row R57).

WHAT THIS FILE PROVES (hermetic: imports the module, writes only a tempdir, no
network, no model calls, nothing outside a tempdir touched):

  R1  a unit whose QC+fix tokens pass its build tokens goes to the referee, once
  R2  a third fix round is refused — two rounds, then the referee, never round three
  R3  an agent over its turn cap is INCOMPLETE, never PASS, whatever the ratio
  R4  the job-level ratio comes from one source: the same rows decide() reads
  ONE a number that was not read is undetermined, never a zero and never a pass

The positive control is the December job's own last report (4.59 to 1) AND its
job-start report (0.22 to 1): the gate must reject the first and accept the
second, so a gate stuck in one polarity fails this suite.

Run: python3 -I tests/unit/qc-cost-gate.test.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared-utils"))
import qc_cost_gate as g  # noqa: E402

MODULE = ROOT / "shared-utils" / "qc_cost_gate.py"


def unit(**kw):
    row = {"unit": "U1", "build_tokens": 100.0, "qcfix_tokens": 22.0, "fix_rounds": 0,
           "agents": [{"role": "checker", "turns": 12}, {"role": "builder", "turns": 40}]}
    row.update(kw)
    return row


class RatioTests(unittest.TestCase):
    def test_r1_worse_than_build_goes_to_the_referee_once(self):
        # the December job's real last report: build 689.3M, checker 1710.6M + fix 1445.8M
        # build 689.3M; checker 1710.6M + fix 1445.8M + referee 7.1M = the report's 4.59
        d = g.decide(unit(build_tokens=689.3e6,
                          qcfix_tokens=1710.6e6 + 1445.8e6 + 7.1e6))
        self.assertEqual(d["verdict"], "referee")
        self.assertAlmostEqual(d["ratio"], 4.59, places=2)

    def test_r1_job_start_control_is_accepted(self):
        # the same job at its start was 0.22 to 1; a gate that rejects this is stuck
        self.assertEqual(g.decide(unit(qcfix_tokens=22.0))["verdict"], "pass")

    def test_r1_exact_equality_is_not_under_budget(self):
        # "cost less than the build" is strict: equal is not less, so it goes to the referee
        self.assertEqual(g.decide(unit(qcfix_tokens=100.0))["verdict"], "referee")


class RoundTests(unittest.TestCase):
    def test_r2_two_rounds_are_legal(self):
        self.assertEqual(g.decide(unit(fix_rounds=2))["verdict"], "pass")

    def test_r2_a_third_round_is_refused(self):
        d = g.decide(unit(fix_rounds_requested=3))
        self.assertEqual(d["verdict"], "refuse-round-three")
        self.assertIn("only 2", d["reasons"][0])

    def test_r2_refusal_carries_no_ratio_decision(self):
        # refused before the ratio is consulted: it is not a "referee" verdict
        d = g.decide(unit(fix_rounds=2, fix_rounds_requested=3, qcfix_tokens=900.0))
        self.assertEqual(d["verdict"], "refuse-round-three")


class TurnCapTests(unittest.TestCase):
    def test_r3_caps_are_the_ordered_numbers(self):
        self.assertEqual(g.CAPS, {"checker": 25, "referee": 25, "builder": 60,
                                  "fixer": 60, "merge": 60})

    def test_r3_over_cap_is_incomplete_never_pass(self):
        for role, cap in g.CAPS.items():
            ok = g.decide(unit(agents=[{"role": role, "turns": cap}]))
            self.assertEqual(ok["verdict"], "pass", role)
            over = g.decide(unit(agents=[{"role": role, "turns": cap + 1}]))
            self.assertEqual(over["verdict"], "incomplete", role)
            self.assertIn("over its cap", over["reasons"][0], role)

    def test_r3_over_cap_beats_a_good_ratio(self):
        d = g.decide(unit(qcfix_tokens=1.0, agents=[{"role": "referee", "turns": 26}]))
        self.assertEqual(d["verdict"], "incomplete")

    def test_r3_unknown_role_is_not_a_pass(self):
        self.assertEqual(g.decide(unit(agents=[{"role": "wizard", "turns": 1}]))["verdict"],
                         "incomplete")

    def test_r3_unread_turns_are_not_a_pass(self):
        self.assertEqual(g.decide(unit(agents=[{"role": "checker"}]))["verdict"], "incomplete")


class HonestyTests(unittest.TestCase):
    def test_one_missing_number_is_undetermined_not_zero(self):
        d = g.decide({"unit": "X", "qcfix_tokens": 5})
        self.assertEqual(d["verdict"], "incomplete")
        self.assertTrue(any("build_tokens not read" in r for r in d["reasons"]))

    def test_a_zero_build_is_undetermined_not_a_pass(self):
        self.assertEqual(g.decide(unit(build_tokens=0))["verdict"], "undetermined")

    def test_negative_and_boolean_are_not_numbers(self):
        for bad in (-1, True, "100", None):
            self.assertEqual(g.decide(unit(build_tokens=bad))["verdict"], "incomplete", repr(bad))

    def test_job_ratio_names_the_units_it_could_not_read(self):
        j = g.job_ratio([unit(), {"unit": "BAD"}])
        self.assertEqual(j["unread_units"], ["BAD"])
        self.assertAlmostEqual(j["ratio"], 0.22, places=2)

    def test_job_ratio_with_zero_build_is_undetermined(self):
        j = g.job_ratio([unit(build_tokens=0)])
        self.assertIsNone(j["ratio"])
        self.assertTrue(j["undetermined"])

    def test_gate_picks_the_worst_verdict(self):
        dec6 = unit(unit="DEC6", build_tokens=689.3e6, qcfix_tokens=3156.4e6)
        out = g.gate([unit(), dec6])
        self.assertEqual(out["gate"], "over-budget")
        self.assertEqual(out["blocking_units"], ["DEC6"])
        self.assertEqual(g.gate([unit()])["gate"], "under-budget")


class CliTests(unittest.TestCase):
    def _run(self, *a):
        return subprocess.run([sys.executable, "-I", str(MODULE), *a],
                              capture_output=True, text=True)

    def test_cli_undetermined_exit_2(self):
        r = self._run("--ledger", "/nonexistent/qc-ledger.json")
        self.assertEqual(r.returncode, 2)
        self.assertIn("UNDETERMINED", r.stdout)

    def test_cli_reports_the_ratio_and_exits_1_over_budget(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "ledger.json"
            p.write_text(json.dumps({"units": [unit(qcfix_tokens=250.0)]}))
            r = self._run("--ledger", str(p))
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("ratio=2.50 to 1", r.stdout)
            self.assertIn("UNIT U1: REFEREE", r.stdout)

    def test_cli_under_budget_exit_0(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "ledger.json"
            p.write_text(json.dumps([unit()]))
            r = self._run("--ledger", str(p))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("QC-COST: UNDER-BUDGET", r.stdout)

    def test_cli_refuses_a_third_round(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "u.json"
            p.write_text(json.dumps(unit(fix_rounds_requested=3)))
            r = self._run("--unit-json", str(p))
            self.assertEqual(r.returncode, 1)
            self.assertIn("REFUSE-ROUND-THREE", r.stdout)

    def test_self_test_passes(self):
        self.assertEqual(self._run("--self-test").returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
