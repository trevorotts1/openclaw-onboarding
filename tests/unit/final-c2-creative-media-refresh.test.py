#!/usr/bin/env python3
"""FINAL C2: mid-file divergent head copy must refresh; custom content must not.

Canary6 Mac: ``dept-creative-media/AGENTS.md`` differed from the CEO core
only mid-file, inside the updater's transient UPDATE PENDING notice
(applied-on dates). G2 (#4384) healed prefix-only lagging copies, so this
shape failed the heads proof forever. link-shared would copy the canonical
over it, but it runs after the converter in update-skills.sh.

Fixture mirrors the G2 test shape, with the creative-media workspace copy
equal to the CEO core except the notice dates (mid-file change, same
shipped revision). Before the fix the convert fails the heads proof;
after it the copy refreshes from the CEO core and consolidates.
Adversarial control: genuinely custom divergent content still fails and
stays byte-identical.

Run: python3 -I tests/unit/final-c2-creative-media-refresh.test.py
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
from test_canary_convert_finish import STUB  # noqa: E402
from test_wfc_core09_convert import build_tree  # noqa: E402

CANONICAL_JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]

NOTICE = (
    "## UPDATE PENDING -- Skill Update to v28.0.1\n"
    "\n"
    "A skill update was applied via update-skills.sh on {date}. Activate each new skill below\n"
    "and run the verification gate.\n"
    "\n"
    "**You do NOT need to delete this section.** update-skills.sh owns it: the next run REMOVES it\n"
    "automatically once the verification gate passes.\n"
    "\n"
    "### When the GATE passes\n"
    "- This section is removed AUTOMATICALLY by the next update-skills.sh run. Leave it alone.\n"
    "- Optional: add one line to MEMORY.md under \"## System Updates\":\n"
    "  \"v28.0.1 update applied on {date}. Verification gate PASSED. Skills activated: none.\"\n"
)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


class FinalC2MidFileRefresh(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-c2-"))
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

    def shape(self, root, mode):
        home = Path(root).parent
        ws_main = home / "clawd"
        ws_main.mkdir(parents=True, exist_ok=True)
        core_agents = ("# Shared rules\n" + "shared core line\n" * 2000
                       + NOTICE.format(date="2026-12-11")
                       + "PLAIN_STOP_MESSAGE_V1\n")
        core = {
            "AGENTS.md": core_agents,
            "TOOLS.md": "# Tools\n" + "tool line\n" * 400,
            "USER.md": "# User\n" + "user line\n" * 300,
        }
        for name, text in core.items():
            (ws_main / name).write_text(text, encoding="utf-8")
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if folder.is_dir():
                for name, text in core.items():
                    (folder / name).write_text(text, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws_main)
        cm_ws = depts / "creative-media"
        if mode == "midfile-notice-dates":
            stale = core_agents.replace("2026-12-11", "2026-12-10")
            self.assertNotEqual(stale, core_agents)
            (cm_ws / "AGENTS.md").write_text(stale, encoding="utf-8")
        elif mode == "custom-divergent":
            (cm_ws / "AGENTS.md").write_text(
                "# Creative Media custom playbook\n"
                "This department writes every client script by hand.\n"
                "Never replace this file.\n"
                + "custom line\n" * 2000, encoding="utf-8")
        else:
            raise ValueError(mode)
        agent_dir = Path(root) / "agents" / "dept-creative-media"
        agent_dir.mkdir(parents=True, exist_ok=True)
        for name, text in core.items():
            (agent_dir / name).write_text(text, encoding="utf-8")
        cfg["agents"]["entries"]["dept-creative-media"] = {
            "name": "Head Of Creative Media",
            "workspace": str(cm_ws),
            "agentDir": str(agent_dir),
        }
        write_json(Path(root) / "openclaw.json", cfg)
        return core

    def test_midfile_notice_date_copy_refreshes_and_consolidates(self):
        root = self.fresh("midfile")
        core = self.shape(root, "midfile-notice-dates")
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        self.assertNotEqual((cm_ws / "AGENTS.md").read_bytes(),
                            core["AGENTS.md"].encode())
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertEqual((cm_ws / "AGENTS.md").read_bytes(),
                         core["AGENTS.md"].encode(),
                         "mid-file divergent copy was not refreshed")
        receipt = self.receipt(root)
        rows = {row.get("id"): row for row in (receipt.get("heads_healed") or [])
                if isinstance(row, dict)}
        self.assertIn("dept-creative-media", rows, out)
        self.assertEqual(
            rows["dept-creative-media"]["files"]["AGENTS.md"],
            sha_bytes(core["AGENTS.md"].encode()))

    def test_genuinely_custom_content_still_fails_untouched(self):
        root = self.fresh("custom")
        self.shape(root, "custom-divergent")
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        custom = (cm_ws / "AGENTS.md").read_bytes()
        before = sha_bytes(custom)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("STATUS=consolidated", out)
        self.assertIn("dept-creative-media", out)
        self.assertEqual((cm_ws / "AGENTS.md").read_bytes(), custom)
        self.assertEqual(sha_bytes((cm_ws / "AGENTS.md").read_bytes()), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
