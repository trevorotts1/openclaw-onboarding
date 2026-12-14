#!/usr/bin/env python3
"""Z07 box-done: missing evidence fails the release decision.

Three predicates the card names, each with its control:
  * blank converter output at rc 0 -> UNREAD, never DONE
  * nonzero converter rc on a consolidated word -> NOT DONE (word kept)
  * not-applicable with no recorded reason and interviewComplete not
    explicitly false -> NOT DONE (optional absence unproven)
Run: python3 -I tests/unit/z07-box-done-evidence.test.py
"""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BOX_DONE = REPO / "scripts" / "box-done.py"
ROLL = "z07-fixture"

# A stub converter stands in for core-company-convert.py so each branch is
# driven exactly; FCR_BD_CONVERT is the tool's own documented override.
STUB = """#!/usr/bin/env python3
import os, sys
sys.stdout.write(os.environ.get("Z07_STUB_OUT", ""))
raise SystemExit(int(os.environ.get("Z07_STUB_RC", "0")))
"""


class BoxDoneEvidence(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="z07boxdone-"))
        self.root = self.tmp / "box"
        (self.root / "workspace").mkdir(parents=True)
        self.stub = self.tmp / "stub-convert.py"
        self.stub.write_text(STUB)
        self.base_env = dict(os.environ, FCR_BD_CONVERT=str(self.stub),
                             FCR_BD_PROOF_OUTPUT="", FCR_BD_UPDATER_RECEIPT="",
                             FCR_BD_ROLL_ID="")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def state(self, **kw):
        (self.root / "workspace" / ".workforce-build-state.json").write_text(json.dumps(kw))

    def run_box(self, *, out="", rc=0, extra_env=None):
        env = dict(self.base_env, Z07_STUB_OUT=out, Z07_STUB_RC=str(rc))
        env.update(extra_env or {})
        return subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(self.root),
                               "--slug", "fixture", "--roll-id", ROLL],
                              capture_output=True, text=True, timeout=120, env=env)

    def test_blank_output_rc0_is_unread(self):
        self.state(interviewComplete=True)
        r = self.run_box(out="", rc=0)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: UNREAD", r.stdout)
        self.assertIn("blank output", r.stdout)

    def test_nonzero_rc_on_consolidated_word_is_not_done(self):
        # The word survives as its own diagnostic; the rc still refuses DONE.
        self.state(interviewComplete=True)
        out = ("core-convert: STATUS=consolidated live=1 expected=1 added=0 "
               "retired=0 kept=0 reason=ok\n"
               '{"marker": "core-v1", "phase": "retired", "live": 1, "expected": 1}\n')
        r = self.run_box(out=out, rc=3)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: NOT DONE", r.stdout)
        self.assertIn("rc=3", r.stdout)

    def test_not_applicable_without_recorded_reason_is_not_done(self):
        # No interviewComplete key at all: the old code read this DONE.
        self.state(rosterModel=None)
        out = "core-convert: STATUS=not-applicable live=0 expected=0 added=0 retired=0 kept=0 reason=-\n"
        r = self.run_box(out=out, rc=0)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("optional absence unproven", r.stdout)

    def test_not_applicable_explicit_false_is_done(self):
        # Control: the documented legitimate case still passes.
        self.state(interviewComplete=False)
        out = "core-convert: STATUS=not-applicable live=0 expected=0 added=0 retired=0 kept=0 reason=-\n"
        r = self.run_box(out=out, rc=0)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: DONE", r.stdout)

    def test_json_result_carries_the_contract_keys(self):
        self.state(interviewComplete=False)
        out = "core-convert: STATUS=not-applicable live=0 expected=0 added=0 retired=0 kept=0 reason=-\n"
        env = dict(Z07_STUB_OUT=out, Z07_STUB_RC="0")
        r = subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(self.root),
                            "--slug", "fixture", "--roll-id", ROLL, "--json"],
                           capture_output=True, text=True, timeout=120,
                           env=dict(self.base_env, **env))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(r.stdout.strip().rsplit("\n", 1)[0])
        for k in ("tool", "version", "verdict", "client", "attempt", "pins",
                  "scope", "evidence", "checks", "reasons", "pending_work"):
            self.assertIn(k, doc)
        self.assertEqual(doc["verdict"], "DONE")
        self.assertEqual(doc["attempt"], ROLL)
        self.assertEqual(doc["pending_work"], [])
        self.assertIn("BOX-DONE fixture: DONE", r.stdout)



    def _consolidated(self, live_ids=None, exp_ids=None):
        body = {"marker": "core-v1", "phase": "retired", "live": 1, "expected": 1}
        if live_ids is not None: body["live_agents"] = live_ids
        if exp_ids is not None: body["expected_agents"] = exp_ids
        return "core-convert: STATUS=consolidated live=1 expected=1 added=0 retired=0 kept=0 reason=ok\n" + json.dumps(body) + "\n"

    def _roll_files(self):
        d = self.tmp / "roll"
        d.mkdir(exist_ok=True)
        (d / "proof.txt").write_text("READY-CHECK: READY\nroll=%s\n" % ROLL)
        (d / "status.txt").write_text("finished=x\nupdater_rc=0\nrc=0\nroll=%s\n" % ROLL)
        return d

    def _run_consolidated(self, out, extra=None):
        d = self._roll_files()
        return subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(self.root), "--slug", "fixture", "--roll-id", ROLL, "--proof-output", str(d / "proof.txt"), "--updater-receipt", str(d / "status.txt")] + (extra or []), capture_output=True, text=True, timeout=120, env=dict(self.base_env, Z07_STUB_OUT=out, Z07_STUB_RC="0"))

    def test_d06_d07_consolidated_done_carries_result(self):
        self.state(interviewComplete=True)
        r = self._run_consolidated(self._consolidated(["main"], ["main"]), ["--json"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.loads(r.stdout.strip().rsplit("\n", 1)[0])
        self.assertEqual(doc["verdict"], "DONE")
        self.assertEqual(doc["attempt"], ROLL)
        self.assertEqual(doc["evidence"].get("expected_ids"), ["main"])

    def test_d06_consolidated_not_done_carries_result(self):
        self.state(interviewComplete=True)
        r = subprocess.run([sys.executable, "-I", str(BOX_DONE), "--root", str(self.root), "--slug", "fixture", "--roll-id", ROLL, "--json"], capture_output=True, text=True, timeout=120, env=dict(self.base_env, Z07_STUB_OUT=self._consolidated(), Z07_STUB_RC="0"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        doc = json.loads(r.stdout.strip().rsplit("\n", 1)[0])
        self.assertEqual(doc["verdict"], "NOT DONE")
        self.assertEqual(doc["attempt"], ROLL)

    def test_d07_counts_match_but_plan_id_swap_is_not_done(self):
        self.state(interviewComplete=True)
        r = self._run_consolidated(self._consolidated(["main"], ["dept-other"]))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("live agent ids != planned ids", r.stdout)

    def test_d07_real_converter_shape_swap_is_not_done(self):
        # Real do_status shape after CORRECT3: live_agents is the ID list,
        # live_count carries the count. Counts equal (1==1) but the planned
        # ID is missing and an extra ID is live -> NOT DONE by plan IDs.
        self.state(interviewComplete=True)
        body = {"marker": "core-v1", "phase": "retired", "live_count": 1,
                "expected": 1, "live_agents": ["dept-main"],
                "expected_agents": ["dept-other"]}
        out = ("core-convert: STATUS=consolidated live=1 expected=1 added=0 "
               "retired=0 kept=0 reason=ok\n" + json.dumps(body) + "\n")
        r = self._run_consolidated(out)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: NOT DONE", r.stdout)
        self.assertIn("live agent ids != planned ids", r.stdout)
        self.assertIn("missing dept-other", r.stdout)
        self.assertIn("extra dept-main", r.stdout)

    def test_d07_real_converter_shape_match_is_done(self):
        self.state(interviewComplete=True)
        body = {"marker": "core-v1", "phase": "retired", "live_count": 1,
                "expected": 1, "live_agents": ["main"],
                "expected_agents": ["main"]}
        out = ("core-convert: STATUS=consolidated live=1 expected=1 added=0 "
               "retired=0 kept=0 reason=ok\n" + json.dumps(body) + "\n")
        r = self._run_consolidated(out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: DONE", r.stdout)

    def test_d07_converter_emits_live_agents_as_id_list(self):
        # Producer pin: do_status must print the live ID list (plan-ID
        # consumers), with the count in live_count. An int live_agents is
        # the D07 regression shape.
        src = (REPO / "23-ai-workforce-blueprint" / "scripts"
               / "core-company-convert.py").read_text(encoding="utf-8")
        self.assertIn('"live_agents": list(live)', src)
        self.assertIn('"live_count": len(live)', src)
        self.assertNotIn('"live_agents": len(live)', src)

    def test_d10_not_applicable_nonzero_rc_is_not_done(self):
        self.state(interviewComplete=False)
        out = "core-convert: STATUS=not-applicable live=0 expected=0 added=0 retired=0 kept=0 reason=ok\n"
        r = self.run_box(out=out, rc=2)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("BOX-DONE fixture: NOT DONE", r.stdout)
        self.assertIn("rc=2", r.stdout)

if __name__ == "__main__":
    unittest.main(verbosity=2)
