#!/usr/bin/env python3
"""D1 (fleet roll, Dec 17 revision 3): an interview-not-finished box gets the
same consolidation as a finished one.

A fixture box with ``interviewComplete: false`` and the standard departments
must convert exactly like the same fixture with ``interviewComplete: true``:
the same fold list, the same heads, the same STATUS line, and the same receipt
(compared box-relative; the two fixtures live under different temp folders).

The preconditions that stay still refuse: a missing departments tree is
not-applicable, and a build in progress is refused.

Run: python3 -I test_wfc_d1_interview_not_finished.py
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONVERTER = HERE / "core-company-convert.py"

def _load_harness():
    spec = importlib.util.spec_from_file_location(
        "d1_core09", str(HERE / "test_wfc_core09_convert.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

H = _load_harness()

class InterviewNotFinished(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="d1-interview-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _jobs(self):
        return [
            {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
            {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
            {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
        ]

    def _box(self, name, interview):
        root = H.build_tree(self.tmp / name / ".openclaw", self.stub)
        state_path = root / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["interviewComplete"] = interview
        H.write_json(state_path, state)
        return root

    def _run(self, root, *args):
        H.write_json(self.stub / "jobs.json", self._jobs())
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args],
            capture_output=True, text=True, timeout=180, env=env)

    def _entries(self, root):
        return json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]

    def _receipt(self, root):
        path = Path(root) / "workspace" / ".core-company-convert.receipt.json"
        return json.loads(path.read_text())

    def _norm(self, value, root):
        text = json.dumps(value, sort_keys=True)
        # Wall-clock stamps differ between the two runs by seconds; they are
        # not part of "converts exactly like".
        import re as _re
        text = _re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\"]*", "<TS>", text)
        text = _re.sub(r"(?<=\D)1[67]\d{8}(?=\D)", "0", text)
        for prefix in sorted({str(Path(root).resolve()), str(Path(root).parent.resolve()),
                              str(root), str(Path(root).parent)},
                             key=len, reverse=True):
            text = text.replace(prefix, "<BOX>" if prefix in
                                {str(Path(root).resolve()), str(root)} else "<PARENT>")
        return json.loads(text)

    def _status(self, proc):
        lines = [l for l in proc.stdout.splitlines() if l.startswith("core-convert: STATUS=")]
        self.assertEqual(len(lines), 1, proc.stdout + proc.stderr)
        return lines[-1]

    def test_interview_false_converts_exactly_like_interview_true(self):
        done = self._box("done", True)
        open_box = self._box("open", False)
        p_done = self._run(done, "--apply", "--phase", "convert")
        p_open = self._run(open_box, "--apply", "--phase", "convert")
        self.assertEqual(p_done.returncode, 0, p_done.stdout + p_done.stderr)
        self.assertEqual(p_open.returncode, 0, p_open.stdout + p_open.stderr)
        self.assertIn("STATUS=consolidated", self._status(p_open))
        self.assertEqual(self._status(p_done), self._status(p_open),
                         "the status line must match")
        r_done, r_open = self._receipt(done), self._receipt(open_box)
        self.assertEqual([r.get("id") for r in r_open.get("retired") or []],
                         [r.get("id") for r in r_done.get("retired") or []],
                         "fold list differs")
        self.assertTrue(r_open.get("retired"), "nothing folded")
        self.assertTrue(all(r.get("done") for r in r_open["retired"]),
                        r_open.get("retired"))
        self.assertEqual([r.get("id") for r in r_open.get("added") or []],
                         [r.get("id") for r in r_done.get("added") or []],
                         "heads differ")
        self.assertEqual(sorted(self._entries(open_box)), sorted(self._entries(done)),
                         "registered agents differ")
        self.assertEqual(self._norm(r_open, open_box), self._norm(r_done, done),
                         "the receipts differ")

    def test_departments_tree_missing_is_still_not_applicable(self):
        root = self._box("notree", False)
        shutil.rmtree(Path(root) / "workspace" / "departments")
        proc = self._run(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=not-applicable", self._status(proc))
        self.assertIn("reason=departments tree missing", self._status(proc))

    def test_build_running_is_still_refused(self):
        root = self._box("building", False)
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["status"] = "building"
        H.write_json(state_path, state)
        proc = self._run(root, "--apply", "--phase", "convert")
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("STATUS=refused", self._status(proc))
        self.assertIn("reason=build running", self._status(proc))

if __name__ == "__main__":
    unittest.main(verbosity=2)
