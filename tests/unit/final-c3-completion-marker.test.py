#!/usr/bin/env python3
"""FINAL C3: a finished conversion writes the marker in the same run.

Canary6 Mac (job-fleet-roll-20261212T003128Z-bfr-canary6mac.log lines
325-328 and 534-537):

    core-convert: heads proof: shared copy differs from the CEO's:
    dept-creative-media/AGENTS.md  (pass 1)
    core-convert: heads proof: shared copy differs from the CEO's:
    dept-daily-briefings/AGENTS.md  (pass 2)
    core-convert: retire-pending: 35 live, 35 expected
    core-convert: STATUS=retire-pending live=35 expected=35 ...

Marker (rosterModel=core-v1) is written only inside ``if done:`` in
do_convert. ``done`` requires ok_heads. When the heads proof fails, the
run falls to retire-pending with live == expected and no marker, so
box-done stays NOT DONE and the guard refuses registration every pass.

Cases (build_tree fixture, G2 roll-4 shapes):

  finished   already-converted roster (first run consolidates) plus a
             lagging head copy healed this run: marker written, receipt
             completed, STATUS=consolidated, box-done DONE same run.
  incomplete a genuinely divergent head copy: proof still fails, no
             marker, STATUS=retire-pending (or failed), box-done NOT DONE.

Run: python3 -I tests/unit/final-c3-completion-marker.test.py
"""
from __future__ import annotations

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
BOX_DONE = REPO / "scripts" / "box-done.py"

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]
CORE = {
    "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 4000 + "PLAIN_STOP_MESSAGE_V1\n",
    "TOOLS.md": "# Tools\n" + "tool line\n" * 400,
    "USER.md": "# User\n" + "user line\n" * 300,
}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class FinalC3Marker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-c3-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def env(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for k in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                  "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                  "OC_CONVERT_DELETE_POLL_INTERVAL",
                  "OC_CONVERT_GATEWAY_WAIT_SECONDS"):
            env.pop(k, None)
        return env

    def run_conv(self, root):
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=self.env(root))

    def run_box_done(self, root):
        # B5 round1: consolidated DONE needs current-roll proof+updater.
        # Seed the per-roll receipts for roll fixture-c3 beside the box.
        roll = "fixture-c3"
        snap = Path(root) / "state-snapshots"
        snap.mkdir(parents=True, exist_ok=True)
        (snap / ("consolidation-proof-%s.txt" % roll)).write_text(
            "CONSOLIDATION-PROOF: CONSOLIDATED agents=1 expected=1 roll=%s\n" % roll,
            encoding="utf-8")
        job = Path(root) / "fleet-refresh" / "bfr"
        job.mkdir(parents=True, exist_ok=True)
        (job / ("status-%s" % roll)).write_text(
            "updater_rc=0\nrc=0\nfinished=2026-12-12T00:00:00Z\n", encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-I", str(BOX_DONE), "--root", str(root),
             "--slug", "fixture", "--roll-id", roll],
            capture_output=True, text=True, timeout=600, env=self.env(root))

    def state(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".workforce-build-state.json").read_text())

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def shape(self, root, mode):
        """G2 Mac shape: CEO clawd core, dept folders hold core, creative-media lagging/divergent."""
        home = Path(root).parent
        ws_main = home / "clawd"
        ws_main.mkdir(parents=True, exist_ok=True)
        for name, text in CORE.items():
            (ws_main / name).write_text(text, encoding="utf-8")
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if folder.is_dir():
                for name, text in CORE.items():
                    (folder / name).write_text(text, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws_main)
        cm_ws = depts / "creative-media"
        if mode == "lagging":
            (cm_ws / "AGENTS.md").write_text(CORE["AGENTS.md"][:2000], encoding="utf-8")
            (cm_ws / "TOOLS.md").write_text(CORE["TOOLS.md"][:800], encoding="utf-8")
        elif mode == "divergent":
            (cm_ws / "AGENTS.md").write_text(
                "# Creative Media custom playbook\nNever replace this file.\n",
                encoding="utf-8")
        agent_dir = Path(root) / "agents" / "dept-creative-media"
        agent_dir.mkdir(parents=True, exist_ok=True)
        for name, text in CORE.items():
            (agent_dir / name).write_text(text, encoding="utf-8")
        cfg["agents"]["entries"]["dept-creative-media"] = {
            "name": "Head Of Creative Media",
            "workspace": str(cm_ws),
            "agentDir": str(agent_dir),
        }
        write_json(Path(root) / "openclaw.json", cfg)
        return cm_ws

    def test_finished_conversion_writes_marker_same_run(self):
        # First pass: full convert on lagging shape must reach consolidated
        # with marker in the same run (no second run needed).
        root = self.fresh("finished")
        self.shape(root, "lagging")
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1", out)
        self.assertEqual(self.state(root).get("coreCompanyPhase"), "retired", out)
        self.assertTrue(self.receipt(root).get("completed"), out)
        done = self.run_box_done(root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("BOX-DONE fixture: DONE", done.stdout)

    def test_noop_second_run_keeps_marker_and_consolidated(self):
        # Already-converted box (live == expected) with a stale receipt:
        # second run must still write/keep marker and say consolidated.
        root = self.fresh("noop")
        self.shape(root, "lagging")
        self.assertEqual(self.run_conv(root).returncode, 0)
        # Simulate canary6 stuck receipt: completed false, no marker.
        st = self.state(root)
        st.pop("rosterModel", None)
        st.pop("coreCompanyPhase", None)
        write_json(Path(root) / "workspace" / ".workforce-build-state.json", st)
        rc = self.receipt(root)
        rc["completed"] = False
        rc["pending"] = {"left": "35 live, 35 expected"}
        write_json(Path(root) / "workspace" / ".core-company-convert.receipt.json", rc)
        # Re-lag the head copy so heal must run again this pass.
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        (cm_ws / "AGENTS.md").write_text(CORE["AGENTS.md"][:2000], encoding="utf-8")
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertEqual(self.state(root).get("rosterModel"), "core-v1", out)
        self.assertTrue(self.receipt(root).get("completed"), out)
        done = self.run_box_done(root)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("BOX-DONE fixture: DONE", done.stdout)

    def test_incomplete_proof_stays_honest_no_marker(self):
        root = self.fresh("incomplete")
        self.shape(root, "divergent")
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("STATUS=consolidated", out)
        self.assertIsNone(self.state(root).get("rosterModel"), out)
        self.assertFalse(self.receipt(root).get("completed"), out)
        self.assertIn("heads proof", out)
        done = self.run_box_done(root)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("BOX-DONE fixture: NOT DONE", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
