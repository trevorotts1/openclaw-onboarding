#!/usr/bin/env python3
"""Offline checks for scripts/run_record.py (order R16: every workflow visible; every run recorded).
Run: python3 -I tests/unit/test_run_record.py   -- no network, no model calls, temp files only."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "run_record.py"

spec = importlib.util.spec_from_file_location("run_record", SCRIPT)
assert spec is not None and spec.loader is not None
run_record = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_record)


class RunRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.runs = self.dir / "runs.json"
        self.runs.write_text(json.dumps({"runs": []}) + "\n")
        self.args = self.dir / "wf.args.json"
        self.args.write_text(json.dumps({"units": ["A"], "models": {"builder": "deepseek-chain"}}))
        self.log = self.dir / "LOG.md"

    def call(self, *argv):
        return run_record.main(list(argv))

    def rows(self):
        return json.loads(self.runs.read_text())["runs"]

    # --- record: a launch whose inputs are not saved is refused, never half-recorded ---
    def test_record_refuses_no_args_file(self):
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111"), 2)
        self.assertEqual(self.rows(), [])

    def test_record_refuses_missing_args_file(self):
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111",
                                   "--args-file", str(self.dir / "absent.json")), 2)
        self.assertEqual(self.rows(), [])

    def test_record_refuses_empty_or_non_json_args_file(self):
        empty = self.dir / "empty.json"
        empty.write_text("")
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111",
                                   "--args-file", str(empty)), 2)
        junk = self.dir / "junk.json"
        junk.write_text("not json")
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111",
                                   "--args-file", str(junk)), 2)
        self.assertEqual(self.rows(), [])

    # --- record: one launch, one row, with its inputs named ---
    def test_record_saves_the_row_with_its_inputs(self):
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111",
                                   "--kind", "build", "--route", "deepseek-chain", "--units", "A,B",
                                   "--args-file", str(self.args)), 0)
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["run"], "wf_aaaa1111")
        self.assertEqual(rows[0]["units"], ["A", "B"])
        self.assertEqual(rows[0]["args_file"], str(self.args))

    def test_record_refuses_a_second_row_for_the_same_run(self):
        self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111", "--args-file", str(self.args))
        self.assertEqual(self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111",
                                   "--args-file", str(self.args)), 2)
        self.assertEqual(len(self.rows()), 1)

    def test_record_leaves_no_temp_file_behind(self):
        self.call("record", "--runs", str(self.runs), "--run", "wf_aaaa1111", "--args-file", str(self.args))
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".runs.")], [])

    # --- verify: names every run whose inputs are not saved (the audit's 41 of 79) ---
    def test_verify_names_runs_without_saved_inputs(self):
        self.runs.write_text(json.dumps({"runs": [
            {"run": "wf_have", "args_file": str(self.args)},
            {"run": "wf_none"},
            {"run": "wf_gone", "args_file": str(self.dir / "gone.json")},
            {"session": "no-run-id"},
        ]}))
        self.assertEqual(self.call("verify", "--runs", str(self.runs)), 1)
        report = subprocess.run([sys.executable, "-I", str(SCRIPT), "verify", "--runs", str(self.runs), "--json"],
                                capture_output=True, text=True, check=False)
        self.assertEqual(report.returncode, 1, report.stderr)
        reasons = json.loads(report.stdout)["reasons"]
        joined = "\n".join(reasons)
        self.assertIn("wf_none: no args_file", joined)
        self.assertIn("wf_gone: args_file not on disk", joined)
        self.assertIn("entry 3 has no run id", joined)
        self.assertNotIn("wf_have", joined)

    # --- verify: a run named in the log but absent from the register is missing, by name ---
    def test_verify_names_a_logged_run_missing_from_the_register(self):
        self.log.write_text("launched wf_202a2876 and wf_have; wf_have again\n")
        self.runs.write_text(json.dumps({"runs": [{"run": "wf_have", "args_file": str(self.args)}]}))
        self.assertEqual(self.call("verify", "--runs", str(self.runs), "--log", str(self.log)), 1)
        out = subprocess.run([sys.executable, "-I", str(SCRIPT), "verify", "--runs", str(self.runs),
                              "--log", str(self.log)], capture_output=True, text=True, check=False)
        self.assertIn("wf_202a2876: named in", out.stdout)
        self.assertNotIn("wf_have: named in", out.stdout)

    # --- verify: a clean register says OK and exits 0 ---
    def test_verify_clean(self):
        self.log.write_text("launched wf_have\n")
        self.runs.write_text(json.dumps({"runs": [{"run": "wf_have", "args_file": str(self.args)}]}))
        self.assertEqual(self.call("verify", "--runs", str(self.runs), "--log", str(self.log)), 0)

    # --- verify: a relative args path is judged from the runs file's folder, not the caller's cwd ---
    def test_verify_resolves_relative_args_from_the_register_folder(self):
        (self.dir / "wf.args.json").write_text("{}")
        self.runs.write_text(json.dumps({"runs": [{"run": "wf_rel", "args_file": "wf.args.json"}]}))
        self.assertEqual(self.call("verify", "--runs", str(self.runs)), 0)


if __name__ == "__main__":
    unittest.main()
