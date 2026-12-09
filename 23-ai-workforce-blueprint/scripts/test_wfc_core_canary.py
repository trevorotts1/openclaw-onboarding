#!/usr/bin/env python3
"""ROW A19: the operator-box canary and its five proofs (core_canary.py).

Prove line::

    TMPDIR=<lane>/tmp HOME=<lane>/tmp python3 -I test_wfc_core_canary.py

The order (audit P2#65, P6#B4): "Operator box first, five proofs, before any
client box". On main this file's subject does not exist and the converter has
no gate: every case below is red there. Cases:

  t1  no receipt is NOT a pass: --status exits 1, says NOT PROVEN, lists all
      five missing proofs.
  t2  one recorded proof is still not a pass (1/5, exit 1).
  t3  five passes plus --mark-converted is 5/5 converted, exit 0.
  t4  a client box may not record a proof (exit 2) and the refusal writes
      nothing.
  t5  --approve refuses below 5/5 and writes no file; at 5/5 converted it
      writes an approval whose own validator returns None.
  t6  release_gate: operator box -> operator; client + valid approval ->
      approved; client + no approval -> not-proven; client + a tampered
      approval -> invalid; client + unreadable file -> unread.
  t7  the converter's gate (OC_CORE_CANARY=require): off by default, refuses a
      client box with no approval, allows the operator box and an approved
      release, and never touches a box when the variable is unset.

Nothing outside this test's own temp tree is read or written; HOME is the
temp tree, and the operator marker comes from the environment or a marker
file inside it, exactly as the repository's emergency_owner.py defines it.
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
CANARY = HERE / "core_canary.py"
CONVERTER = HERE / "core-company-convert.py"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _box(root, operator=True):
    """A minimal OpenClaw root: only the files the canary reads."""
    root = Path(root)
    (root / "workspace").mkdir(parents=True, exist_ok=True)
    if operator:
        (root / ".operator-is-owner").write_text("", encoding="utf-8")
    return root


class Canary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # An absent tool is a FAILURE, never a skip: a skipped suite would be
        # a silent pass on main, which is exactly the false green this file
        # exists to end.
        if not CANARY.is_file():
            raise AssertionError("core_canary.py absent: the canary was never "
                                 "built (red on main, by design)")
        cls.mod = _load(CANARY, "row_a19_canary")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="a19-canary-"))
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("IS_OPERATOR_BOX", "OPERATOR_BOX",
                                 "CC_OPERATOR_IS_OWNER")}
        self.old = dict(os.environ)
        os.environ.clear()
        os.environ.update(self.env)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_cli(self, args, env_extra=None):
        env = dict(os.environ)
        env.update(env_extra or {})
        env["HOME"] = str(self.tmp / "home")
        (self.tmp / "home").mkdir(exist_ok=True)
        return subprocess.run([sys.executable, "-I", str(CANARY)] + args,
                              capture_output=True, text=True, timeout=60, env=env)

    # ── t1 ──────────────────────────────────────────────────────────────────
    def test_t1_no_receipt_is_never_a_pass(self):
        root = _box(self.tmp / "t1")
        proc = self.run_cli(["--root", str(root), "--status"])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("NOT PROVEN", proc.stdout)
        for pid in self.mod.PROOF_IDS:
            self.assertIn(pid, proc.stdout)
        self.assertIn("0/5", proc.stdout)

    # ── t2 ──────────────────────────────────────────────────────────────────
    def test_t2_one_proof_is_still_not_a_pass(self):
        root = _box(self.tmp / "t2")
        proc = self.run_cli(["--root", str(root), "--record", "head-starts",
                             "--result", "pass"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        receipt = json.loads((root / "workspace" / ".core-company-canary.json").read_text())
        self.assertEqual(receipt["proofs"]["head-starts"]["result"], "pass")
        proc = self.run_cli(["--root", str(root), "--status"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("1/5", proc.stdout)

    # ── t3 ──────────────────────────────────────────────────────────────────
    def test_t3_five_proofs_and_the_conversion_is_a_pass(self):
        root = _box(self.tmp / "t3")
        state = {"rosterModel": "core-v1", "coreCompanyPhase": "retired"}
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps(state), encoding="utf-8")
        for pid in self.mod.PROOF_IDS:
            proc = self.run_cli(["--root", str(root), "--record", pid,
                                 "--result", "pass"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # Five proofs alone are not the conversion: still not a pass.
        proc = self.run_cli(["--root", str(root), "--status"])
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("converted=no", proc.stdout)
        proc = self.run_cli(["--root", str(root), "--mark-converted"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        proc = self.run_cli(["--root", str(root), "--status"])
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn("PROVEN", proc.stdout)
        self.assertIn("5/5", proc.stdout)
        self.assertIn("converted=yes", proc.stdout)

    # ── t4 ──────────────────────────────────────────────────────────────────
    def test_t4_a_client_box_may_not_record_proofs(self):
        root = _box(self.tmp / "t4", operator=False)
        proc = self.run_cli(["--root", str(root), "--record", "head-starts",
                             "--result", "pass"])
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn("client box", proc.stdout)
        self.assertFalse((root / "workspace" / ".core-company-canary.json").exists(),
                         "a refusal must write nothing")
        # An absent marker is a client even when the env says nothing:
        self.assertFalse(self.mod.is_operator_box(root, env={}))

    # ── t5 ──────────────────────────────────────────────────────────────────
    def test_t5_approval_refuses_below_five_and_writes_at_five(self):
        root = _box(self.tmp / "t5")
        out = self.tmp / "t5" / "release" / "canary-approval.json"
        proc = self.run_cli(["--root", str(root), "--approve", "--out", str(out)])
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertFalse(out.exists())
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"rosterModel": "core-v1", "coreCompanyPhase": "retired"}),
            encoding="utf-8")
        for pid in self.mod.PROOF_IDS:
            self.run_cli(["--root", str(root), "--record", pid, "--result", "pass"])
        # 5/5 but not converted: still no approval.
        proc = self.run_cli(["--root", str(root), "--approve", "--out", str(out)])
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertFalse(out.exists())
        self.run_cli(["--root", str(root), "--mark-converted"])
        proc = self.run_cli(["--root", str(root), "--approve", "--out", str(out)])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(out.is_file())
        approval = json.loads(out.read_text())
        self.assertIsNone(self.mod.approval_problem(approval))

    # ── t6 ──────────────────────────────────────────────────────────────────
    def test_t6_release_gate_reads_operator_approved_absent_tampered_unread(self):
        operator = _box(self.tmp / "t6op")
        self.assertEqual(self.mod.release_gate(operator, self.tmp / "no-release")[0],
                         "operator")
        client = _box(self.tmp / "t6cl", operator=False)
        release = self.tmp / "release"
        release.mkdir()
        self.assertEqual(self.mod.release_gate(client, release)[0], "not-proven")
        good = self.tmp / "good"
        self.run_receipt(good)
        out = release / "canary-approval.json"
        self.assertEqual(
            self.mod.main(["--root", str(good), "--approve", "--out", str(out)]), 0)
        self.assertEqual(self.mod.release_gate(client, release)[0], "approved")
        bad = json.loads(out.read_text())
        bad["proofs"]["head-starts"]["result"] = "fail"
        out.write_text(json.dumps(bad), encoding="utf-8")
        self.assertEqual(self.mod.release_gate(client, release)[0], "invalid")
        out.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.mod.release_gate(client, release)[0], "unread")
        # A missing proof in an approval is invalid, never a pass.
        out.write_text(json.dumps({"version": 1, "proven": True, "proofs": {},
                                   "converted": True}), encoding="utf-8")
        self.assertEqual(self.mod.release_gate(client, release)[0], "invalid")

    def run_receipt(self, root):
        root = _box(root)
        (root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"rosterModel": "core-v1", "coreCompanyPhase": "retired"}),
            encoding="utf-8")
        for pid in self.mod.PROOF_IDS:
            self.assertEqual(
                self.mod.main(["--root", str(root), "--record", pid,
                               "--result", "pass"]), 0)
        self.assertEqual(self.mod.main(["--root", str(root), "--mark-converted"]), 0)
        return root

    # ── t7 ──────────────────────────────────────────────────────────────────
    def test_t7_converter_gate_off_by_default_and_refuses_unapproved(self):
        if not CONVERTER.is_file():
            self.fail("core-company-convert.py absent")
        conv = _load(CONVERTER, "row_a19_converter")
        self.assertTrue(hasattr(conv, "_canary_gate"),
                        "the converter carries no canary gate: red on main")
        # Every mutating phase must consult the gate, not only convert:
        # --phase add and --phase retire are separate dispatch paths.
        self.assertEqual(
            CONVERTER.read_text(encoding="utf-8").count(
                "canary_refusal = _canary_gate(box)"), 3,
            "do_convert, do_add and do_retire must each consult the gate")
        client = _box(self.tmp / "t7cl", operator=False)
        box = conv.Box(client)
        mod = os.environ.get("OC_CORE_CANARY")
        try:
            os.environ.pop("OC_CORE_CANARY", None)
            self.assertIsNone(conv._canary_gate(box), "unset = off, unchanged")
            os.environ["OC_CORE_CANARY"] = "require"
            refusal = conv._canary_gate(box)
            self.assertIsInstance(refusal, str)
            self.assertIn("canary not proven", refusal)
            operator = _box(self.tmp / "t7op")
            self.assertIsNone(conv._canary_gate(conv.Box(operator)))
        finally:
            if mod is None:
                os.environ.pop("OC_CORE_CANARY", None)
            else:
                os.environ["OC_CORE_CANARY"] = mod


if __name__ == "__main__":
    unittest.main(verbosity=2)
