#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: qc-attempt-gate pass and ten scores
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: a temp ledger directory, no network.
# An ACCEPT needs result.pass true, a clean Tier 1 and all ten rubric scores
# at or above the threshold. A missing pass or score set is never a pass.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_qc_attempt_gate.py
# =============================================================================
"""A quality gate result without a pass and all ten rubric scores never ACCEPTs."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_TARGET = _HERE.parent.parent / "qc-attempt-gate.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("qc_attempt_gate", str(_TARGET))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


QG = _load_module()
CFG = QG.load_config(None)


def _passing(**extra):
    result = {
        "pass": True,
        "tier1_failures": [],
        "rubric_failures": [],
        "rubric": {str(d): 9 for d in range(1, 11)},
    }
    result.update(extra)
    return result


class QcAttemptGatePassScoresTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="qc-gate-test-")
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _record(self, episode, result):
        _ledger, payload = QG.record(episode, result, CFG, ledger_dir=self.dir)
        return payload

    def test_pass_true_and_ten_scores_accepts(self):
        self.assertEqual(self._record("ep-ok", _passing())["action"], "ACCEPT")

    def test_missing_pass_is_refused(self):
        result = _passing()
        result.pop("pass")
        self.assertEqual(self._record("ep-nopass", result)["action"], "RETRY")

    def test_pass_false_is_refused(self):
        self.assertEqual(self._record("ep-false", _passing(**{"pass": False}))["action"], "RETRY")

    def test_missing_rubric_scores_are_refused(self):
        result = _passing()
        result.pop("rubric")
        self.assertEqual(self._record("ep-noscores", result)["action"], "RETRY")

    def test_nine_scores_are_refused(self):
        result = _passing(rubric={str(d): 9 for d in range(1, 10)})
        self.assertEqual(self._record("ep-nine", result)["action"], "RETRY")

    def test_a_score_below_eight_is_refused(self):
        result = _passing(rubric={str(d): (7 if d == 3 else 9) for d in range(1, 11)})
        payload = self._record("ep-low", result)
        self.assertEqual(payload["action"], "RETRY")
        self.assertTrue(payload.get("targeted_failures"))

    def test_missing_scores_are_not_counted_as_failed_dimensions(self):
        result = {"pass": False, "tier1_failures": [], "draft_score": 0.5,
                  "rubric_failures": [{"dimension": d, "score": 6} for d in range(1, 5)]}
        payload = self._record("ep-four", result)
        self.assertEqual(payload["action"], "RETRY")
        self.assertEqual(payload.get("authorized_scope"), "targeted")


if __name__ == "__main__":
    unittest.main()
