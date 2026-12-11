#!/usr/bin/env python3
"""CANARY-RERUN R1: converter falls back to the CEO workspace for shared files.

Problem 1: ``_shared_template()`` only accepted an existing agent folder
holding all three AGENTS/TOOLS/USER. On the canary Mac none did (the three
live in the CEO workspace, ``~/clawd``), so ``shared_src`` was None, nothing
was copied, the heads proof failed every run (``shared copy missing for
dept-creative-media: AGENTS.md``), the marker was never set and the 50
retirements never ran.

This test builds the fixture box from ``test_wfc_core09_convert.build_tree``
then strips every agent folder of the shared files, and proves:

  * with the three only in the CEO workspace (the ``main`` entry's
    ``workspace``), ``_shared_template`` resolves there, head copies are
    written from it, the heads proof passes and the run consolidates;
  * with neither an agent folder nor the CEO workspace holding all three,
    ``_shared_template`` is None and the run still fails closed
    (retire-pending, heads proof named, never consolidated).

Run: python3 -I tests/unit/canary-rerun-r1-shared-template.test.py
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


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def strip_agent_shared(root):
    for folder in (Path(root) / "agents").iterdir():
        for name in SHARED:
            (folder / name).unlink(missing_ok=True)


class R1SharedTemplate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r1-"))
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
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY",
                    "OC_CONVERT_DELETE_TIMEOUT", "OC_CONVERT_DELETE_POLL_SECONDS",
                    "OC_CONVERT_DELETE_POLL_INTERVAL"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", "convert"],
            capture_output=True, text=True, timeout=600, env=env)

    def ceo_workspace(self, root):
        """The CEO workspace the fixture declares: main.workspace -> ~/clawd shape."""
        ws = Path(root).parent / "clawd"
        for name in SHARED:
            (ws / name).parent.mkdir(parents=True, exist_ok=True)
            (ws / name).write_text("ceo shared %s\n" % name, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws)
        write_json(Path(root) / "openclaw.json", cfg)
        return ws

    def test_falls_back_to_ceo_workspace_and_consolidates(self):
        root = self.fresh("ceo-ws")
        strip_agent_shared(root)
        ws = self.ceo_workspace(root)
        proc = self.run_conv(root)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("STATUS=consolidated", proc.stdout, proc.stdout + proc.stderr)
        head_dir = root / "agents" / "dept-creative-media"
        for name in SHARED:
            mine = head_dir / name
            self.assertTrue(mine.is_file() and mine.read_bytes(), name)
            self.assertEqual(mine.read_bytes(), (ws / name).read_bytes(), name)

    def test_fails_closed_when_nowhere_holds_all_three(self):
        root = self.fresh("nowhere")
        strip_agent_shared(root)
        # CEO workspace exists but holds only AGENTS.md: still no template.
        ws = Path(root).parent / "clawd"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "AGENTS.md").write_text("ceo only\n", encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws)
        write_json(Path(root) / "openclaw.json", cfg)
        proc = self.run_conv(root)
        self.assertNotIn("STATUS=consolidated", proc.stdout + proc.stderr)
        self.assertIn("shared copy missing", proc.stdout + proc.stderr)
        self.assertIn("STATUS=retire-pending", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
