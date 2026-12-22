#!/usr/bin/env python3
"""A20 / addendum WS20-a: the client hears the reorganisation sentence once.

Prove line (lane ROW-A20)::

    TMPDIR=<lane>/tmp python3 -I test_wfc_a20_client_sentence.py

Cases:

  a1  the first conversion that ends ``consolidated`` prints the exact sentence
      once, on one CLIENT-NOTE line, and records it in the receipt as printed
      -- NOT as sent: printing to a log is not delivery (Kiesett).
  a2  once delivery is proven (convertedNote.sent set by the deliverer), a
      second conversion prints it not at all; while it is NOT proven, the
      next run prints it again so it can still be delivered.
  a3  a refusal (build running) prints it not at all and writes no marker.
      D1: an unfinished interview is no longer a refusal; the box consolidates
      and the sentence is sent once like any other.
  a4  the plan (no --apply) and ``--status`` print it not at all.
  a5  the wording is the order's wording, verbatim.
  a6  a detached --apply whose stdout only reaches a log file leaves
      convertedNote.sent unset (the Kiesett false-sent marker).

Nothing live is read; every fixture lives under a temporary directory.
"""
import importlib.util
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SENTENCE = ("Your team was reorganized: a CEO and a leader for each department. "
            "Nothing was deleted. Everything they knew is still there.")


def load_harness():
    """Reuse the CORE-09 test's box builder and fake gateway, unchanged."""
    spec = importlib.util.spec_from_file_location(
        "a20_harness", str(HERE / "test_wfc_core09_convert.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ClientSentence(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.h = load_harness()
        cls.tmp = Path(tempfile.mkdtemp(prefix="a20-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def box(self, name):
        root = self.h.build_tree(self.tmp / name / ".openclaw", self.stub)
        self.h.write_json(self.stub / "jobs.json", [
            {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
        ])
        return root

    def run_conv(self, root, *args):
        case = self.h.Converter("run")
        case.stub = self.stub
        case.tmp = self.tmp
        return case.run_conv(root, *args)

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    # ── a1 ──────────────────────────────────────────────────────────────────
    def test_a1_first_conversion_says_it_once(self):
        root = self.box("a1")
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout)
        self.assertEqual(proc.stdout.count(SENTENCE), 1,
                         "the first consolidated run carries the sentence once:\n"
                         + proc.stdout)
        self.assertIn("CLIENT-NOTE: " + SENTENCE, proc.stdout)
        note = self.receipt(root).get("convertedNote") or {}
        # printed to stdout is NOT delivery: sent stays unset until a real
        # deliverer stamps it (Kiesett).
        self.assertTrue(note.get("printed"))
        self.assertNotEqual(note.get("sent"), True)
        self.assertEqual(note.get("sentence"), SENTENCE)

    # ── a2 ──────────────────────────────────────────────────────────────────
    def test_a2_second_conversion_is_silent_once_delivered(self):
        root = self.box("a2")
        first = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        # a run that never got delivered still reprints so delivery can happen
        again = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)
        self.assertIn("CLIENT-NOTE: " + SENTENCE, again.stdout)
        # prove delivery (what update-skills.sh's _oc_mark_client_note_delivered does)
        rc_path = Path(root) / "workspace" / ".core-company-convert.receipt.json"
        rc = json.loads(rc_path.read_text())
        rc["convertedNote"].update({"sent": True, "sent_utc": "2026-12-21T23:00:00Z",
                                    "via": "sent-operator"})
        rc["clientNoticeSent"] = True
        rc_path.write_text(json.dumps(rc, indent=2, sort_keys=True))
        second = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("STATUS=consolidated", second.stdout)
        self.assertNotIn(SENTENCE, second.stdout, "the client must not hear it twice")

    # ── a6 ──────────────────────────────────────────────────────────────────
    def test_a6_detached_apply_log_only_never_marks_sent(self):
        """Kiesett: stdout went to a log file; convertedNote.sent must stay unset."""
        root = self.box("a6")
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        rc = self.receipt(root)
        note = rc.get("convertedNote") or {}
        self.assertNotEqual(note.get("sent"), True,
                            "a printed CLIENT-NOTE line is not a proven delivery")
        self.assertNotEqual(rc.get("clientNoticeSent"), True)
        self.assertTrue(note.get("printed"))

    # ── a3 ──────────────────────────────────────────────────────────────────
    def test_a3_refused_run_says_nothing(self):
        root = self.box("a3")
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["status"] = "building"
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("STATUS=refused", proc.stdout)
        self.assertNotIn(SENTENCE, proc.stdout)
        receipt = Path(root) / "workspace" / ".core-company-convert.receipt.json"
        self.assertFalse(receipt.exists() and (self.receipt(root).get("convertedNote")))

    # ── a4 ──────────────────────────────────────────────────────────────────
    def test_a4_plan_and_status_say_nothing(self):
        root = self.box("a4")
        plan = self.run_conv(root)
        self.assertNotIn(SENTENCE, plan.stdout, "the plan sends nothing")
        status = self.run_conv(root, "--status")
        self.assertNotIn(SENTENCE, status.stdout, "--status sends nothing")

    # ── a5 ──────────────────────────────────────────────────────────────────
    def test_a5_wording_is_the_order(self):
        spec = importlib.util.spec_from_file_location(
            "a20_conv", str(HERE / "core-company-convert.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.CLIENT_REORG_SENTENCE, SENTENCE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
