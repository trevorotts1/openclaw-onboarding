#!/usr/bin/env python3
"""DONE-C: the backfill, the heal, and the operator's word.

Each evidence kind alone must produce a receipt that names it; an empty box must
produce nothing; the heal must turn an explicit false into true only when a
receipt exists; the operator tool must refuse without a reason.

Every case runs in its own sandbox under a HOME made by the test, so no real box
is read or written.

    HOME=$(mktemp -d) python3 -I 23-ai-workforce-blueprint/scripts/test_backfill_interview_receipt.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "23-ai-workforce-blueprint" / "scripts"
BACKFILL = SCRIPTS / "backfill-interview-receipt.py"
MARK = SCRIPTS / "mark-interview-complete.sh"
TIMEOUT = 60


class Box:
    """One isolated box: its own HOME, workspace, openclaw root and state file."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.openclaw = self.home / ".openclaw"
        self.openclaw.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.state = self.workspace / ".workforce-build-state.json"
        self.env = dict(os.environ, HOME=str(self.home),
                        OPENCLAW_ROOT=str(self.openclaw),
                        OPENCLAW_WORKSPACE_PATH=str(self.workspace),
                        WORKFORCE_BUILD_STATE_FILE=str(self.state),
                        WORKFORCE_STATE_LOCK_TIMEOUT="10")
        for key in ("OPENCLAW_WORKSPACE_ROOT", "OC_CONFIG", "OC_ROOT"):
            self.env.pop(key, None)

    def write_state(self, **fields):
        base = {"version": 1, "interviewComplete": False, "ownerChat": 42, "departments": {}}
        base.update(fields)
        self.state.write_text(json.dumps(base), encoding="utf-8")
        return self.state.read_text(encoding="utf-8")

    def read_state(self):
        return json.loads(self.state.read_text(encoding="utf-8"))

    def run(self, *args):
        return subprocess.run(list(args), cwd=str(self.root), env=self.env,
                              text=True, capture_output=True, timeout=TIMEOUT)

    def backfill(self, *extra):
        return self.run(sys.executable, "-I", str(BACKFILL), "--json", *extra)

    def mark(self, *extra):
        return self.run("bash", str(MARK), *extra)

    def receipt(self):
        path = self.workspace / "company-discovery" / "interview-completion-receipt.json"
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def close(self):
        self._tmp.cleanup()


class Backfill(unittest.TestCase):
    def setUp(self):
        self.box = Box()

    def tearDown(self):
        self.box.close()

    def _kinds(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        return [item["kind"] for item in report["evidence"]], report

    def test_each_evidence_alone_makes_a_receipt_naming_it(self):
        cases = {}

        def flag(box):
            box.write_state(interviewComplete=True)

        def built(box):
            box.write_state(buildCompletedAt="2026-01-02T03:04:05Z")

        def closeout(box):
            box.write_state(closeoutStatus="sent")

        def marker(box):
            box.write_state()
            (box.workspace / ".interview-complete-latch.json").write_text("{}", encoding="utf-8")

        def answers(box):
            box.write_state()
            memory = box.workspace / "memory"
            memory.mkdir()
            (memory / "workforce-interview-answers.md").write_text("x" * 700, encoding="utf-8")
            (box.workspace / "departments" / "marketing" / "acquisition-coach").mkdir(parents=True)

        cases = {
            "interviewComplete": flag,
            "buildCompletedAt": built,
            "closeoutStatus": closeout,
            "commandCenterMarker": marker,
            "answersAndDepartments": answers,
        }
        for expected, arrange in cases.items():
            with self.subTest(kind=expected):
                self.box.close()
                self.box = Box()
                arrange(self.box)
                kinds, report = self._kinds(self.box.backfill())
                self.assertIn(expected, kinds, report)
                receipt = self.box.receipt()
                self.assertIsNotNone(receipt, "no receipt written for %s" % expected)
                self.assertEqual(receipt["how"], "backfill")
                self.assertIn(expected, receipt["evidence"]["sources"])
                self.assertIs(self.box.read_state()["interviewComplete"], True)

    def test_empty_box_writes_nothing(self):
        before = self.box.write_state()
        kinds, report = self._kinds(self.box.backfill())
        self.assertEqual(kinds, [], report)
        self.assertIsNone(self.box.receipt())
        self.assertEqual(self.box.state.read_text(encoding="utf-8"), before)
        self.assertEqual(report["heal"]["reason"], "no-receipt")

    def test_heal_needs_a_receipt(self):
        self.box.write_state(interviewComplete=False)
        self.box.backfill()
        self.assertIs(self.box.read_state()["interviewComplete"], False)

        built = self.box.write_state(interviewComplete=False,
                                     buildCompletedAt="2026-03-04T05:06:07Z")
        self.assertIn("false", built)
        self.box.backfill()
        after = self.box.read_state()
        self.assertIs(after["interviewComplete"], True)
        self.assertEqual(after["interviewCompletedAt"], "2026-03-04T05:06:07Z")

    def test_dry_run_writes_nothing(self):
        before = self.box.write_state(interviewComplete=False, closeoutStatus="done")
        result = self.box.backfill("--dry-run")
        kinds, report = self._kinds(result)
        self.assertEqual(kinds, ["closeoutStatus"])
        self.assertEqual(report["receipt"], "would-write")
        self.assertIsNone(self.box.receipt())
        self.assertEqual(self.box.state.read_text(encoding="utf-8"), before)

    def test_dry_run_on_a_box_that_already_has_a_receipt_says_exists(self):
        """A receipt already on disk is the record: the dry run reports it, no promise."""
        self.box.write_state(interviewComplete=False, closeoutStatus="done")
        self.box.backfill()                       # a real run writes the receipt
        receipt = self.box.receipt()
        self.assertIsNotNone(receipt)
        receipt_path = self.box.workspace / "company-discovery" / "interview-completion-receipt.json"
        bytes_before = receipt_path.read_bytes()
        state_before = self.box.state.read_text(encoding="utf-8")

        kinds, report = self._kinds(self.box.backfill("--dry-run"))
        # The real run's heal wrote interviewComplete=true, so both kinds are
        # true today; the point of this case is the receipt word, not the kinds.
        self.assertEqual(kinds, ["interviewComplete", "closeoutStatus"])
        self.assertEqual(report["receipt"], "exists")
        self.assertEqual(receipt_path.read_bytes(), bytes_before,
                         "the dry run changed the receipt")
        self.assertEqual(self.box.state.read_text(encoding="utf-8"), state_before,
                         "the dry run changed the state")

    def test_dry_run_says_exists_even_when_no_evidence_kind_fires_today(self):
        """The receipt is the evidence: no other kind needs to fire for exists."""
        self.box.write_state(interviewComplete=False, closeoutStatus="done")
        self.box.backfill()
        self.box.write_state(interviewComplete=False)   # evidence kinds now all false
        kinds, report = self._kinds(self.box.backfill("--dry-run"))
        self.assertEqual(kinds, [])
        self.assertEqual(report["receipt"], "exists")

    def test_operator_refuses_without_a_reason(self):
        before = self.box.write_state()
        result = self.box.mark()
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIsNone(self.box.receipt())
        self.assertEqual(self.box.state.read_text(encoding="utf-8"), before)

        blank = self.box.mark("--reason", "   ")
        self.assertEqual(blank.returncode, 2, blank.stdout + blank.stderr)
        self.assertIsNone(self.box.receipt())

    def test_operator_records_the_word_and_heals(self):
        self.box.write_state(interviewComplete=False)
        result = self.box.mark("--reason", "finished with the operator in March")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        receipt = self.box.receipt()
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt["how"], "operator")
        self.assertEqual(receipt["evidence"]["reason"], "finished with the operator in March")
        self.assertIs(self.box.read_state()["interviewComplete"], True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
