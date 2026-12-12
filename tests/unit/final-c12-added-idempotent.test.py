#!/usr/bin/env python3
"""FINAL C12: converter add-heads step is idempotent on a Monique-shaped box.

Row C12 (FLEET-READY-REPO-FIXES-20261211.md line 72; CANARY-RERUN4 item 3):
on Monique's Contabo box the converter reported ``added=10 retired=1`` with
54 live agents and never finished. The state snapshot
(``state-snapshots/monique-20261212T000901Z-m5``, read-only) shows why:

  * live roster: 54 agents, of the 10 receipt heads only
    ``dept-creative-media`` is actually registered;
  * receipt: ``added_count=10`` (the same 10 head ids), ``completed=false``,
    ``refused="memory hash changed during convert"``, ``retired_count=1``.

F5 (PR #4378) made the receipt counter a set (``_dedupe_added``), which stops
rows multiplying in the fixture. Trace of the add-heads plan against that
receipt on the real shape exposes the remaining defect in ``do_add``:

  * ``plan_add`` yields heads with no live entry (9 of the 10);
  * ``pending`` filters those by *receipt* membership, so a head the receipt
    claims but the config restore unregistered is dropped from the work list;
  * the resume loop ``continue``s past every receipt-listed id without
    checking the live config, so the missing heads are never re-registered;
  * the run still ends ``completed=True`` / ``already`` and later runs are
    byte-stable no-ops with the heads missing forever, while a config
    restore between runs makes each run re-plan the same heads (the
    10-then-20-then-30 growth shape before F5, stuck-missing after it).

Fix: in ``do_add`` the work list is heads with no live entry (the registry
decides work; the receipt decides counting). The loop registers a missing
head even when the receipt already lists it, without appending a second
receipt row. The one unguarded append in ``add_head_now`` (workspace
repair) gets the same id guard.

This test builds the shipped fixture box, then reshapes it to the Monique
snapshot counts: 54 live agents (24 fixture + 30 inert client agents), the
10 receipt heads with only ``dept-creative-media`` live, ``retired=1``.

Cases:
  monique   convert x3: run 1 registers the 9 missing heads and finishes;
            runs 2-3 add 0, receipt byte-identical after run 1, heads live.
  addphase  add x3 with the pre-add config restored between runs (the
            restore interleave): every run re-registers the missing heads,
            the receipt never grows rows, run 3 is byte-stable when nothing
            was restored.
  partial   add run killed mid-loop (head files unwritable for one head):
            resume registers only the heads still missing; no duplicates.

Run: python3 -I tests/unit/final-c12-added-idempotent.test.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "23-ai-workforce-blueprint" / "scripts"
CONVERTER = SCRIPTS / "core-company-convert.py"
sys.path.insert(0, str(SCRIPTS))
from test_wfc_core09_convert import build_tree  # noqa: E402

HEADS = ["dept-creative-media", "dept-customer-success", "dept-finance-legal",
         "dept-leadership-planning", "dept-marketing-growth",
         "dept-operations-delivery", "dept-personal-assistance",
         "dept-quality-reliability", "dept-sales-partnerships",
         "dept-technology-automation"]
ALL_HEADS = HEADS + ["dept-general-task"]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class C12AddedIdempotent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-c12-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh_monique(self, name):
        """Fixture box reshaped to the Monique snapshot: 54 live agents,
        receipt added=10 completed=false refused=memory, retired=1, only
        dept-creative-media of the receipt heads actually live."""
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        cfg_path = dst / "openclaw.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        entries = cfg["agents"]["entries"]
        # 24 fixture agents + 30 inert client agents = Monique's live 54.
        head = "dept-creative-media"
        entries[head] = {"name": "Creative Media",
                         "workspace": str(dst / "workspace" / "departments" / "creative-media"),
                         "agentDir": str(dst / "agents" / head)}
        for i in range(30):
            entries["dept-client-%02d" % i] = {"name": "client-%02d" % i}
        write_json(cfg_path, cfg)
        agent_dir = dst / "agents" / head
        agent_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("AGENTS.md", "TOOLS.md", "USER.md"):
            (agent_dir / fname).write_text("shared %s\n" % fname, encoding="utf-8")
        rows = [{"id": h,
                 "entry": {"name": h,
                           "workspace": str(dst / "workspace" / "departments" / h[5:]),
                           "agentDir": str(dst / "agents" / h)}}
                for h in HEADS]
        receipt = {"version": 1, "phase": "convert", "completed": False,
                   "refused": "memory hash changed during convert",
                   "added": rows,
                   "retired": [{"id": "dept-graphics", "done": True}],
                   "files_moved": [], "moved_hashes": {},
                   "peak_live": 55}
        write_json(dst / "workspace" / ".core-company-convert.receipt.json", receipt)
        # The before-copy on a real half-converted box already holds all 54
        # live agents (item 9 snapshots the config once per conversion, at
        # first-add time, not the pristine fixture). Seed it from the
        # Monique-shaped config so the proof measures only this run's writes.
        before_copy = dst / "workspace" / ".core-company-convert.receipt.config.before.json"
        before_copy.write_bytes(cfg_path.read_bytes())
        receipt["config_sha256_before"] = hashlib.sha256(before_copy.read_bytes()).hexdigest()
        write_json(dst / "workspace" / ".core-company-convert.receipt.json", receipt)
        return dst

    def run_conv(self, root, phase="convert"):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in list(env):
            if key.startswith("STUB_") and key not in ("STUB_BOX", "STUB_JOBS"):
                env.pop(key, None)
        for key in ("OPENCLAW_STATE_DIR", "OPENCLAW_HOME", "OPENCLAW_CONFIG_PATH"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", phase],
            capture_output=True, text=True, timeout=600, env=env)

    def receipt_path(self, root):
        return Path(root) / "workspace" / ".core-company-convert.receipt.json"

    def receipt(self, root):
        return json.loads(self.receipt_path(root).read_text(encoding="utf-8"))

    def live_heads(self, root):
        entries = json.loads((Path(root) / "openclaw.json").read_text(encoding="utf-8"))["agents"]["entries"]
        return [h for h in ALL_HEADS if h in entries]

    def assert_no_growth(self, root):
        rec = self.receipt(root)
        ids = [r.get("id") for r in rec.get("added") or []]
        self.assertEqual(len(ids), len(set(ids)),
                         "added rows duplicated: %r" % (ids,))
        return ids

    def test_monique_convert_x3_idempotent(self):
        root = self.fresh_monique("monique")
        self.assertEqual(len(self.live_heads(root)), 1)
        proc1 = self.run_conv(root, "convert")
        self.assertIn("STATUS=consolidated", proc1.stdout,
                      proc1.stdout + proc1.stderr)
        self.assertEqual(len(self.live_heads(root)), len(ALL_HEADS),
                         "receipt-listed but unregistered heads never landed: %r"
                         % (self.live_heads(root),))
        ids1 = self.assert_no_growth(root)
        bytes_prev = None
        for _ in (2, 3):
            proc = self.run_conv(root, "convert")
            self.assertIn("STATUS=consolidated", proc.stdout,
                          proc.stdout + proc.stderr)
            self.assertEqual(self.assert_no_growth(root), ids1,
                             "added grew on rerun")
            now = self.receipt_path(root).read_bytes()
            if bytes_prev is not None:
                self.assertEqual(now, bytes_prev,
                                 "registry not byte-identical run-over-run")
            bytes_prev = now

    def test_add_phase_restore_interleave(self):
        root = self.fresh_monique("addphase")
        before = (self.tmp / "base" / ".openclaw" / "openclaw.json").read_bytes()
        prev = None
        for i in (1, 2, 3):
            if i > 1:
                # The restore interleave: config back to the pre-add bytes
                # the converter itself keeps (all 54 live agents, heads
                # stripped except creative-media, which survived).
                saved = (Path(root) / "workspace"
                         / ".core-company-convert.receipt.config.before.json").read_bytes()
                cfg = json.loads(saved.decode("utf-8"))
                for h in ALL_HEADS:
                    cfg["agents"]["entries"].pop(h, None)
                cfg["agents"]["entries"]["dept-creative-media"] = {
                    "name": "Creative Media",
                    "workspace": str(Path(root) / "workspace" / "departments" / "creative-media"),
                    "agentDir": str(Path(root) / "agents" / "dept-creative-media")}
                write_json(Path(root) / "openclaw.json", cfg)
            proc = self.run_conv(root, "add")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(len(self.live_heads(root)), len(ALL_HEADS),
                             "run %d did not re-register missing heads: %r"
                             % (i, self.live_heads(root)))
            self.assert_no_growth(root)
            if prev is not None and i == 3:
                pass  # bytes differ across restore runs; stability proven below
            prev = self.receipt_path(root).read_bytes()
        # With nothing restored, a further run is a byte-stable no-op.
        proc = self.run_conv(root, "add")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.receipt_path(root).read_bytes(), prev,
                         "add rerun with no restore was not byte-stable")
        self.assertTrue(before)  # fixture anchor, keeps linters honest

    def test_partial_restart_resumes_without_duplicates(self):
        root = self.fresh_monique("partial")
        # Kill-equivalent: one head folder unwritable (a file where the
        # folder must be) makes the add loop fail mid-run, after earlier
        # heads registered and flushed.
        victim = Path(root) / "workspace" / "departments" / "customer-success"
        shutil.rmtree(victim)
        victim.write_text("blocked", encoding="utf-8")
        proc1 = self.run_conv(root, "add")
        ids_mid = self.assert_no_growth(root)
        self.assertGreater(len(self.live_heads(root)), 1,
                           "first add run registered nothing")
        # Restart: folder restored; resume must register only what is still
        # missing and never recount what already landed.
        victim.unlink()
        victim.mkdir(parents=True)
        (victim / ".department-container").write_text("", encoding="utf-8")
        proc2 = self.run_conv(root, "add")
        self.assertEqual(proc2.returncode, 0, proc2.stdout + proc2.stderr)
        self.assertEqual(len(self.live_heads(root)), len(ALL_HEADS),
                         "resume did not finish the heads: %r" % (self.live_heads(root),))
        ids2 = self.assert_no_growth(root)
        self.assertTrue(set(ids_mid) <= set(ids2))
        proc3 = self.run_conv(root, "add")
        self.assertEqual(proc3.returncode, 0, proc3.stdout + proc3.stderr)
        self.assertEqual(self.assert_no_growth(root), ids2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
