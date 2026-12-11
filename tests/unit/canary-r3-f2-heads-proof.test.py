#!/usr/bin/env python3
"""CANARY ROUND 3 F2: kept-head shared-core proof + stale settings refusal.

Rerun2 item 3 (Mac): the converter never reached CONSOLIDATED because
``_proof_heads`` demanded every kept head's ``agentDir`` AGENTS/TOOLS/USER be
byte-identical to the CEO template. On the real box the shared core is read
through each entry's ``workspace`` (the CEO workspace ``~/clawd`` and the
department folders, which read back the same bytes), while
``dept-general-task``'s ``agentDir/AGENTS.md`` is a stale 1,622-byte Jul 8 file
next to a 58,165-byte ``main/AGENTS.md``. The converter is create-only, so that
proof could never pass. A second, misleading blocker was a stale receipt
``refused`` value (``settings agents.defaults changed`` from the Dec 10 run)
surviving runs whose fresh settings proof passed.

This fixture mirrors that Mac shape on the shared ``build_tree`` box:

* the CEO workspace (``main.workspace`` -> ``<home>/clawd``) holds the full
  shared core; every head entry's ``workspace`` resolves to a department
  folder holding the same bytes;
* ``dept-general-task`` is registered as the ``general`` head with a stale
  small stub in its ``agentDir`` (1,622-byte shape) while its workspace reads
  the full core -- the proof must pass and the run must consolidate;
* the same stale stub with a workspace pointing at DIFFERENT content must
  still fail the proof (never a blanket pass);
* a receipt carrying ``refused: "settings agents.defaults changed"`` with a
  live value unchanged since the receipt's before-copy must have that stale
  refusal cleared by a no-op run that re-proves settings.

Run: python3 -I tests/unit/canary-r3-f2-heads-proof.test.py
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

sys.path.insert(0, str(SCRIPTS))
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]
SHARED = ("AGENTS.md", "TOOLS.md", "USER.md")
STALE_REFUSAL = "settings agents.defaults changed"


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


class F2HeadsProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r3-f2-"))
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
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def receipt(self, root):
        return json.loads((Path(root) / "workspace"
                           / ".core-company-convert.receipt.json").read_text())

    def mac_shape(self, root, *, workspace_matches=True):
        """Real Mac shape: CEO workspace is the core; dept-general-task is the
        kept ``general`` head whose agentDir AGENTS.md is a stale stub."""
        home = Path(root).parent
        ws_main = home / "clawd"
        ws_main.mkdir(parents=True, exist_ok=True)
        core = {
            "AGENTS.md": ("# Shared rules\n" + "shared core line\n" * 4000
                          + "PLAIN_STOP_MESSAGE_V1\n"),
            "TOOLS.md": "# Tools\n" + "tool line\n" * 400,
            "USER.md": "# User\n" + "user line\n" * 300,
        }
        for name, text in core.items():
            (ws_main / name).write_text(text, encoding="utf-8")
        # Every department folder (the heads' workspaces) reads the same core.
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if folder.is_dir():
                for name, text in core.items():
                    (folder / name).write_text(text, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws_main)
        # dept-general-task: kept head for `general`, workspace is the real
        # department folder, agentDir holds the stale 1,622-byte stub.
        general_ws = depts / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        if workspace_matches:
            for name, text in core.items():
                (general_ws / name).write_text(text, encoding="utf-8")
        else:
            for name, text in core.items():
                (general_ws / name).write_text(
                    "# DIFFERENT workspace content for %s\n" % name, encoding="utf-8")
        agent_dir = Path(root) / "agents" / "dept-general-task"
        agent_dir.mkdir(parents=True, exist_ok=True)
        (agent_dir / "AGENTS.md").write_text("# old stub\n" + "s" * 1600,
                                             encoding="utf-8")
        (agent_dir / "TOOLS.md").write_text("# old tools stub\n" + "t" * 900,
                                            encoding="utf-8")
        (agent_dir / "USER.md").write_text(core["USER.md"], encoding="utf-8")
        cfg["agents"]["entries"]["dept-general-task"] = {
            "name": "Head Of General",
            "workspace": str(general_ws),
            "agentDir": str(agent_dir),
        }
        # A stale settings refusal from a Dec 10-shaped run, plus the receipt
        # the converter resumes from (added/retired rows are resumable state).
        receipt_path = Path(root) / "workspace" / ".core-company-convert.receipt.json"
        write_json(receipt_path, {
            "version": 1, "phase": "convert", "completed": False,
            "refused": STALE_REFUSAL,
            "added": [{"id": "dept-creative-media"}],
            "retired": [],
        })
        write_json(Path(root) / "openclaw.json", cfg)
        return core

    def test_stale_stub_head_on_shared_core_consolidates_and_clears_refusal(self):
        root = self.fresh("shared-core")
        self.mac_shape(root, workspace_matches=True)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        receipt = self.receipt(root)
        self.assertNotIn("refused", receipt,
                         "stale settings refusal survived a proved no-op run")
        self.assertNotIn(STALE_REFUSAL, out)

    def test_head_pointing_at_different_content_still_fails(self):
        root = self.fresh("different")
        self.mac_shape(root, workspace_matches=False)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("STATUS=consolidated", out)
        self.assertIn("dept-general-task", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
