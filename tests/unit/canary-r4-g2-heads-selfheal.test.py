#!/usr/bin/env python3
"""CANARY ROUND 4 G2: heads-proof lagging-copy mismatch must self-heal.

Roll-4 (fleet-roll-20261211T174724Z-bfr-canary4, Mac blackceomacmini, both
passes) printed:

    core-convert: STATUS=failed ... reason=head files not written for
    dept-daily-briefings: CORE-05 wrote none (warn: no department row for
    'daily-briefings'; also heads proof: shared copy differs from the CEO's:
    dept-creative-media/AGENTS.md)

The ``dept-daily-briefings`` half is G1's item; this file owns the second
half named in ORDER-ROUND4 G2: the ``dept-creative-media/AGENTS.md`` heads
proof mismatch. F2 (#4377, in the roll-4 pin) made ``_proof_heads`` accept a
head whose ``workspace/AGENTS.md`` resolves to the CEO core even when its
``agentDir`` copy is a stale stub (rerun2 item 3: dept-general-task). The
roll-4 shape differs: on the real Mac box the creative-media head's
``workspace`` is the department folder ``departments/creative-media/`` -- a
real folder outside the CEO workspace (``~/clawd``) holding its own
``AGENTS.md`` bytes -- so F2's workspace shortcut never fires, the proof
reads the workspace copy, it differs from the CEO core, and conversion is
blocked forever. The converter's create-only heal only fills missing/empty
``agentDir`` copies and never refreshes a lagging workspace copy.

Fixture mirrors the roll-4 Mac shape on the shared ``build_tree`` box:

* the CEO workspace (``main.workspace`` -> ``<home>/clawd``) holds the full
  shared core (130,188-byte shape is scaled down, bytes still distinct);
* ``dept-creative-media`` is a kept head registered with
  ``workspace = departments/creative-media`` holding a LAGGING (older,
  non-empty, different) ``AGENTS.md`` -- the roll-4 mismatch. Before the
  fix the convert run fails the heads proof and never consolidates; after
  the fix the head's own copy is refreshed from the CEO core, the receipt
  records ``heads_healed``, and the run reaches CONSOLIDATED;
* adversarial control: a workspace whose ``AGENTS.md`` is genuinely
  DIVERGENT custom content (unrelated text, not a prefix/older revision of
  the core) must still fail the proof and never consolidate -- the heal
  never overwrites custom content, and a symlink to divergent content
  still fails (F2's property preserved).

Run: python3 -I tests/unit/canary-r4-g2-heads-selfheal.test.py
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
SHARED = ("AGENTS.md", "TOOLS.md", "USER.md")


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


class G2HeadsSelfHeal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r4-g2-"))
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

    def roll4_shape(self, root, mode):
        """Roll-4 Mac shape (kind 1) for dept-creative-media.

        mode="lagging": workspace AGENTS.md is an older non-empty revision
        of the core (first half only). mode="divergent": workspace
        AGENTS.md is unrelated custom content. mode="symlink-divergent":
        workspace AGENTS.md is a symlink to divergent content.
        Returns the CEO core dict.
        """
        home = Path(root).parent
        ws_main = home / "clawd"
        ws_main.mkdir(parents=True, exist_ok=True)
        core = {
            "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 4000
                         + "PLAIN_STOP_MESSAGE_V1\n",
            "TOOLS.md": "# Tools\n" + "tool line\n" * 400,
            "USER.md": "# User\n" + "user line\n" * 300,
        }
        for name, text in core.items():
            (ws_main / name).write_text(text, encoding="utf-8")
        # Department folders hold the same core (F2's shared-core layout);
        # creative-media's own AGENTS.md is then overwritten with the
        # roll-4 shape below.
        depts = Path(root) / "workspace" / "departments"
        for folder in depts.iterdir():
            if folder.is_dir():
                for name, text in core.items():
                    (folder / name).write_text(text, encoding="utf-8")
        cfg = json.loads((Path(root) / "openclaw.json").read_text())
        cfg["agents"]["entries"]["main"]["workspace"] = str(ws_main)
        cm_ws = depts / "creative-media"
        if mode == "lagging":
            # Older revision of the same core: a strict prefix of the bytes.
            (cm_ws / "AGENTS.md").write_text(core["AGENTS.md"][:2000],
                                            encoding="utf-8")
            (cm_ws / "TOOLS.md").write_text(core["TOOLS.md"][:800],
                                            encoding="utf-8")
        elif mode == "divergent":
            (cm_ws / "AGENTS.md").write_text(
                "# Creative Media custom playbook\n"
                "This department writes every client script by hand.\n"
                "Never replace this file.\n", encoding="utf-8")
        elif mode == "symlink-divergent":
            target = home / "elsewhere" / "AGENTS.md"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# Symlinked divergent content\n"
                              "Unrelated to the CEO core.\n", encoding="utf-8")
            (cm_ws / "AGENTS.md").unlink()
            (cm_ws / "AGENTS.md").symlink_to(target)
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

    def test_lagging_creative_media_self_heals_and_consolidates(self):
        root = self.fresh("lagging")
        core = self.roll4_shape(root, "lagging")
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        self.assertNotEqual((cm_ws / "AGENTS.md").read_bytes(),
                            core["AGENTS.md"].encode())
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        healed = (cm_ws / "AGENTS.md").read_bytes()
        self.assertEqual(healed, core["AGENTS.md"].encode(),
                         "lagging head copy was not refreshed from CEO core")
        receipt = self.receipt(root)
        rows = {row.get("id"): row for row in (receipt.get("heads_healed") or [])
                if isinstance(row, dict)}
        self.assertIn("dept-creative-media", rows, out)
        row = rows["dept-creative-media"]
        self.assertIn("AGENTS.md", row.get("files") or {})
        self.assertEqual(row["files"]["AGENTS.md"],
                         sha_bytes(core["AGENTS.md"].encode()))

    def test_divergent_workspace_content_still_fails(self):
        root = self.fresh("divergent")
        self.roll4_shape(root, "divergent")
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        custom = (cm_ws / "AGENTS.md").read_bytes()
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("STATUS=consolidated", out)
        self.assertIn("dept-creative-media", out)
        self.assertEqual((cm_ws / "AGENTS.md").read_bytes(), custom,
                         "divergent custom content was overwritten")

    def test_symlink_to_divergent_content_still_fails(self):
        root = self.fresh("symlink-divergent")
        self.roll4_shape(root, "symlink-divergent")
        cm_ws = Path(root) / "workspace" / "departments" / "creative-media"
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertNotEqual(proc.returncode, 0, out)
        self.assertNotIn("STATUS=consolidated", out)
        self.assertTrue((cm_ws / "AGENTS.md").is_symlink(),
                        "symlink to divergent content was replaced")


if __name__ == "__main__":
    unittest.main(verbosity=2)
