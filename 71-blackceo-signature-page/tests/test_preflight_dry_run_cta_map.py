#!/usr/bin/env python3
"""B20: the installed-runtime preflight dry run must follow the spec CTA map.

The dry-run manuscript used to carry one [CTA BUTTON: Continue] per section,
including standard-v6 sections 6, 7, 8, 9, 11 and 12 whose cta.standalone is
"forbidden". build_production_request correctly refused section 6, so every
fresh install GAPed: "dry run: build_production_request — REFUSED: section 6:
1 CTA buttons ['Continue']; the standard copy forbids a button in this section".

This test runs the preflight dry run against this tree and pins that the
section-6 refusal is gone. On a tree with no client brand data the expected
outcome is the recognised client-data refusal (brand colors unresolved),
which the preflight reports as PASS, not a GAP.
"""
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


class PreflightDryRunCtaMapTest(unittest.TestCase):
    def test_dry_run_does_not_refuse_section_6_cta(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "preflight_installed.py")],
            cwd=str(ROOT), capture_output=True, text=True, timeout=300,
        )
        out = proc.stdout + proc.stderr
        self.assertNotIn("section 6: 1 CTA buttons ['Continue']", out)
        self.assertNotIn("[GAP] dry run: build_production_request", out)
        self.assertIn("dry run: build_production_request", out)


if __name__ == "__main__":
    unittest.main()
