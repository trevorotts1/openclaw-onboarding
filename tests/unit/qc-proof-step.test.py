#!/usr/bin/env python3
"""tests/unit/qc-proof-step.test.py

Order R14 (status row R14; audit part 07 rows 7 to 11): one checker proof step,
mechanical checks first, one brief per role.

WHAT THIS FILE PROVES (hermetic: imports the module, a scratch git repo for the
merge-base case; no network, no model calls, nothing outside a tempdir written):

  C3  the proof step compares against the MERGE BASE, never a fixed main commit —
      the stale-BASE bug that produced the false "files outside the card" failures
      cannot come back
  C4  a MECH FAIL line ends the check and the unit goes to a fixer; no judgment
  C5  a fixer brief names the proof output, and a re-check refuses anything but a
      full 40-hex PREV_SHA
  C7  one brief per role: shared text, then the role text, then `=== UNIT BLOCK`
      last — and an unknown role is refused, never defaulted
  ONE the module is the repository's only proof-step implementation

Run: python3 -I tests/unit/qc-proof-step.test.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared-utils"))
import qc_proof_step as qps  # noqa: E402


class ProofStepTests(unittest.TestCase):
    def test_c3_base_is_the_merge_base(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            run = lambda *a: subprocess.run(a, cwd=t, capture_output=True, text=True, check=True)
            run("git", "init", "-q", "-b", "main")
            run("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                "--allow-empty", "-m", "one")
            run("git", "checkout", "-q", "-b", "unit")
            run("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                "--allow-empty", "-m", "two")
            run("git", "checkout", "-q", "main")
            run("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                "--allow-empty", "-m", "main moved ahead")
            # the merge base is the first commit, NOT main's tip — which is the bug
            self.assertEqual(qps.merge_base("main", "unit", cwd=str(t)),
                             run("git", "rev-parse", "HEAD~1").stdout.strip())
            self.assertNotEqual(qps.merge_base("main", "unit", cwd=str(t)),
                                run("git", "rev-parse", "main").stdout.strip())
        self.assertIn("git merge-base origin/main", qps.proof_step())

    def test_c4_mechanical_first(self):
        self.assertIn("MECH FAIL", qps.proof_step())
        self.assertEqual(qps.classify_mech("ok\nMECH FAIL H1 outside the card: x\n"),
                         ("fixer", ["MECH FAIL H1 outside the card: x"]))
        self.assertEqual(qps.classify_mech("all green\n"), ("judge", []))

    def test_c5_fixer_brief_and_prev_sha(self):
        brief = qps.role_brief("fixer", "UNIT: U1\nPROOF OUTPUT: /lane/qc-r1/proof-output.txt")
        self.assertIn("proof-output", brief)
        self.assertEqual(qps.recheck_record("a" * 40), {"prev_sha": "a" * 40})
        for bad in ("", "abc", "z" * 40, "a" * 39, "a" * 41):
            with self.assertRaises(ValueError):
                qps.recheck_record(bad)

    def test_c7_one_brief_per_role(self):
        brief = qps.role_brief("checker", "UNIT: U1\nkind: repo")
        self.assertEqual(brief.count("=== UNIT BLOCK"), 1)
        self.assertGreater(brief.index("=== UNIT BLOCK"), brief.index("ROLE: CHECKER"))
        self.assertIn("TURN CAP: 25", brief)
        self.assertIn("Never PASS at the cap", brief)
        # an already-headed block does not get a second heading
        self.assertEqual(qps.role_brief("checker", "=== UNIT BLOCK\nUNIT: U1").count("=== UNIT BLOCK"), 1)
        for role in ("checker", "fixer", "builder", "referee"):
            self.assertIn("ROLE:", qps.role_brief(role, "UNIT: U1"))
        with self.assertRaises(ValueError):
            qps.role_brief("nope", "UNIT: U1")
        with self.assertRaises(ValueError):
            qps.role_brief("checker", "   ")

    def test_one_implementation_in_the_repository(self):
        """C7's mechanical arm: no second copy of the proof step or of the role text
        in any script. A file that pastes its own STEP_EOF or its own ROLE: CHECKER
        text is the exact defect the order names."""
        allowed = {Path("shared-utils/qc_proof_step.py"),
                   Path("tests/unit/qc-proof-step.test.py"),
                   Path("scripts/ci/fast-guards.d/qc-proof-step-guard.sh")}
        roots = [ROOT / d for d in ("scripts", "shared-utils", "tools", "qc")]
        roots += sorted(p for p in ROOT.glob("*.sh")) + sorted(p for p in ROOT.glob("*.py"))
        offenders = []
        for base in roots:
            paths = [base] if base.is_file() else base.rglob("*")
            for p in paths:
                if not p.is_file() or ".git" in p.parts or p.suffix not in {".py", ".sh", ".js"}:
                    continue
                rel = p.relative_to(ROOT)
                if rel in allowed:
                    continue
                try:
                    text = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "STEP_EOF" in text or "ROLE: CHECKER for one unit" in text:
                    offenders.append(str(rel))
        self.assertEqual(offenders, [], f"second proof-step copies: {offenders}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
