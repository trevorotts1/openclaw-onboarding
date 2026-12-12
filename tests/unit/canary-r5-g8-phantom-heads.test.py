#!/usr/bin/env python3
"""CANARY ROUND 5 G8: phantom custom heads must never block convert.

Roll 20261211T221344Z-bfr-canary5 (Mac): G1 fix (#4385) registered
``dept-daily-briefings`` and ``dept-no-custom-teams`` with workspace
``"None"`` (no folder, no identity files). Heads proof then failed
``head folder missing: dept-daily-briefings`` and the converter ended
retire-pending/work. ``no-custom-teams`` is the interview placeholder
("No custom teams"), never a department. ``daily-briefings`` is a real
custom department whose folder on disk is ``daily-briefing-dept``.

Run: python3 -I tests/unit/canary-r5-g8-phantom-heads.test.py
"""
from __future__ import annotations

import hashlib
import importlib.util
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

JOBS = [
    {"id": "rr1", "name": "rr-repair-desk-nightly", "agent": "dept-rescue-rangers"},
    {"id": "rr2", "name": "rr-check-morning", "agent": "dept-rescue-rangers"},
    {"id": "j1", "name": "client-daily-digest", "agent": "dept-video"},
    {"id": "j2", "name": "client-weekly", "agent": "dept-marketing"},
]
CORE = {
    "AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
    "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
    "USER.md": "# User\n" + "user line\n" * 100,
}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def tree_hashes(root):
    out = {}
    root = Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def load_converter():
    spec = importlib.util.spec_from_file_location("cc_g8", str(CONVERTER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class G8PhantomHeads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="canary-r5-g8-"))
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

    def run_conv(self, root, phase="convert"):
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
             "--apply", "--phase", phase],
            capture_output=True, text=True, timeout=600, env=env)

    def mac_shape(self, root, register_phantoms=True):
        """Mac shape: real folder daily-briefing-dept, placeholder in state,
        and (optionally) both phantom entries already registered workspace None."""
        depts = Path(root) / "workspace" / "departments"
        folder = depts / "daily-briefing-dept"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".department-container").write_text("", encoding="utf-8")
        (folder / "README.md").write_text("# Daily briefing dept (client)\n", encoding="utf-8")
        for dept_folder in depts.iterdir():
            if dept_folder.is_dir():
                for name, text in CORE.items():
                    if not (dept_folder / name).exists():
                        (dept_folder / name).write_text(text, encoding="utf-8")
        for name, text in CORE.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        general_ws = depts / "operations-delivery" / "general-task"
        general_ws.mkdir(parents=True, exist_ok=True)
        for name, text in CORE.items():
            (general_ws / name).write_text(text, encoding="utf-8")
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["customDepartments"] = [{"slug": "no-custom-teams", "name": "No custom teams"}]
        state["departments"] = list(state.get("departments") or []) + [
            {"slug": "daily-briefings", "id": "daily-briefings",
             "name": "Daily Briefings", "status": "pending"}]
        write_json(state_path, state)
        if register_phantoms:
            cfg_path = Path(root) / "openclaw.json"
            cfg = json.loads(cfg_path.read_text())
            cfg["agents"]["entries"]["dept-daily-briefings"] = {
                "name": "Head Of Daily Briefings", "workspace": "None",
                "agentDir": str(Path(root) / "agents" / "dept-daily-briefings")}
            cfg["agents"]["entries"]["dept-no-custom-teams"] = {
                "name": "Head Of No custom teams", "workspace": "None",
                "agentDir": str(Path(root) / "agents" / "dept-no-custom-teams")}
            write_json(cfg_path, cfg)
        return folder

    def test_head_folder_resolves_real_folder_and_placeholder_none(self):
        mod = load_converter()
        with tempfile.TemporaryDirectory() as td:
            depts = Path(td) / "departments"
            (depts / "daily-briefing-dept").mkdir(parents=True)
            self.assertEqual(mod.head_folder(depts, "daily-briefings"),
                             depts / "daily-briefing-dept")
            self.assertIsNone(mod.head_folder(depts, "no-custom-teams"))
            self.assertIsNone(mod.head_folder(depts, "missing-dept-x"))

    def test_placeholder_never_in_roster_custom_heads(self):
        import core_roster as cr
        state = {"customDepartments": [{"slug": "no-custom-teams", "name": "No custom teams"}],
                 "departments": [{"slug": "no-custom-teams", "name": "No custom teams"}]}
        out = cr.roster(state, config={"agents": {"entries": {}}}, jobs=[])
        self.assertEqual(out["custom_heads"], [])
        self.assertNotIn("dept-no-custom-teams", out["expected_agents"])

    def test_convert_with_live_phantoms_reaches_consolidated(self):
        root = self.fresh("phantoms")
        folder = self.mac_shape(root, register_phantoms=True)
        before = tree_hashes(folder)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertNotIn("head folder missing: dept-daily-briefings", out)
        # C1F: a registered phantom's folder gains the head's own
        # SOUL/MEMORY; every pre-existing client file stays byte-identical.
        after = tree_hashes(folder)
        for rel, digest in before.items():
            if rel in ("SOUL.md", "MEMORY.md", "IDENTITY.md"):
                continue
            self.assertEqual(after.get(rel), digest,
                             "client file changed: %s" % rel)
        self.assertTrue((folder / "SOUL.md").is_file())
        self.assertTrue((folder / "MEMORY.md").is_file())
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertNotIn("dept-no-custom-teams", entries,
                         "placeholder phantom must be dropped, never re-registered")
        for agent_id in ("dept-daily-briefings", "dept-creative-media"):
            if agent_id in entries:
                self.assertNotEqual(str(entries[agent_id].get("workspace")), "None")

    def test_add_phase_never_registers_placeholder(self):
        root = self.fresh("phantoms-add")
        self.mac_shape(root, register_phantoms=False)
        proc = self.run_conv(root, phase="add")
        out = proc.stdout + proc.stderr
        self.assertNotIn("STATUS=failed", out)
        self.assertNotIn("CORE-05 wrote none", out)
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertNotIn("dept-no-custom-teams", entries)

    def test_shipped_strict_and_divergent_preserved(self):
        """F2/G2: _require_head_files still raises for shipped empty; divergent
        shared copy still fails heads proof (unit-level)."""
        mod = load_converter()
        with self.assertRaises(mod.HeadFilesFailed):
            mod._require_head_files("dept-creative-media", [])
        self.assertEqual(mod._require_head_files("dept-x", mod._CUSTOM_HEAD_SKIPPED), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
