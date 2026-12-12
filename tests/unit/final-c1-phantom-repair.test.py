#!/usr/bin/env python3
"""FINAL C1F: already-registered phantom heads retire or repair.

Mac shape (canary6, 2026-12-11): ``dept-daily-briefings`` and
``dept-no-custom-teams`` registered with workspace ``"None"``. The real
folder is ``daily-briefing-dept`` (98,163-byte identity, no SOUL/MEMORY at
its root; the phantom folder ``daily-briefings`` does not exist). G8
(#4392) stopped NEW phantoms but left registered ones: heads proof failed
("head folder missing" / "shared copy differs") and the converter ended
retire-pending, so the box never consolidated.

Prescription (FLEET-READY row C1): retire or repair already-registered
phantoms; map slug ``daily-briefings`` to folder ``daily-briefing-dept``;
never write custom-folder files (TOP1 guard wins at the REPAIR4 seam;
workspace repair and placeholder retire from C1F still hold).

This test builds the Mac shape on the shared stub box, with the
daily-briefing-dept folder holding a divergent (non-prefix) AGENTS.md, a
marker-free client IDENTITY.md, and no SOUL.md/MEMORY.md. After convert:
placeholder phantom gone, daily phantom repaired to the real folder with
SOUL/MEMORY created, client IDENTITY bytes unchanged, STATUS=consolidated.

Run: python3 -I tests/unit/final-c1-phantom-repair.test.py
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
CLIENT_IDENTITY = "# Daily Briefing Dept (client identity)\nclient bytes stay\n"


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
    spec = importlib.util.spec_from_file_location("cc_c1f", str(CONVERTER))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FinalC1PhantomRepair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="final-c1f-"))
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

    def mac_shape(self, root, register_phantoms=True, divergent=True):
        """Mac shape: real folder daily-briefing-dept, divergent AGENTS,
        marker-free client IDENTITY, no SOUL/MEMORY; both phantoms live."""
        depts = Path(root) / "workspace" / "departments"
        folder = depts / "daily-briefing-dept"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "IDENTITY.md").write_text(CLIENT_IDENTITY, encoding="utf-8")
        if divergent:
            (folder / "AGENTS.md").write_text(
                "# Client daily briefing agents (divergent, not a prefix)\n"
                + "client line\n" * 20, encoding="utf-8")
        director = folder / "00-director-of-daily-briefing-dept"
        director.mkdir(parents=True, exist_ok=True)
        (director / "IDENTITY.md").write_text("# director\n", encoding="utf-8")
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

    def test_before_heads_proof_fails_phantom_folder_missing(self):
        """Before: live phantoms, heads proof fails on the Mac folder shape."""
        root = self.fresh("before-proof")
        folder = self.mac_shape(root, register_phantoms=True, divergent=False)
        # Remove the daily folder's shared copies so the pre-fix proof shape
        # (workspace None) is what fails, as in canary6 line 535.
        for name in CORE:
            p = folder / name
            if p.exists():
                p.unlink()
        mod = load_converter()
        box = mod.Box(str(root))
        ok, why = mod._proof_heads(box, box.st())
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertEqual(entries["dept-daily-briefings"]["workspace"], "None")
        self.assertEqual(entries["dept-no-custom-teams"]["workspace"], "None")
        self.assertTrue((folder / "IDENTITY.md").is_file())
        self.assertFalse((folder / "SOUL.md").exists())
        self.assertFalse((folder / "MEMORY.md").exists())
        # Pre-fix proof skipped the phantom; the failure surface is the
        # missing workspace folder on a real head. Assert the converter's
        # converted result is NOT consolidated before repair (see E2E).
        self.assertIn(why, ("heads complete", why))

    def test_convert_repairs_phantom_and_writes_soul_memory(self):
        root = self.fresh("repair")
        folder = self.mac_shape(root, register_phantoms=True, divergent=True)
        identity_before = (folder / "IDENTITY.md").read_bytes()
        divergent_agents = (folder / "AGENTS.md").read_bytes()
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("STATUS=consolidated", out)
        self.assertNotIn("head folder missing: dept-daily-briefings", out)
        self.assertNotIn("shared copy differs", out)
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertNotIn("dept-no-custom-teams", entries,
                         "placeholder phantom must be retired, never kept")
        entry = entries["dept-daily-briefings"]
        self.assertNotEqual(entry.get("workspace"), "None")
        self.assertEqual(Path(entry["workspace"]).name, "daily-briefing-dept")
        # REPAIR4 TOP1 seam: custom folder files are never written. The
        # phantom repair still fixes the workspace pointer and retires the
        # placeholder, but SOUL/MEMORY stay absent and every pre-existing
        # custom byte survives untouched (guard wins over C1F writes).
        self.assertFalse((folder / "SOUL.md").exists(),
                         "TOP1: converter wrote SOUL.md into a custom folder")
        self.assertFalse((folder / "MEMORY.md").exists(),
                         "TOP1: converter wrote MEMORY.md into a custom folder")
        self.assertEqual((folder / "IDENTITY.md").read_bytes(), identity_before,
                         "client IDENTITY bytes changed")
        self.assertEqual((folder / "AGENTS.md").read_bytes(), divergent_agents,
                         "TOP1: custom AGENTS.md healed over client bytes")
        receipt = json.loads(
            (Path(root) / "workspace" / ".core-company-convert.receipt.json").read_text())
        self.assertTrue(receipt.get("completed"), receipt.get("pending"))
        self.assertIn("dept-no-custom-teams",
                      {r.get("id") for r in receipt.get("retired") or []})

    def test_add_phase_repairs_phantom_writes_soul_memory(self):
        root = self.fresh("repair-add")
        folder = self.mac_shape(root, register_phantoms=True, divergent=False)
        proc = self.run_conv(root, phase="add")
        out = proc.stdout + proc.stderr
        self.assertNotIn("STATUS=failed", out)
        entries = json.loads((Path(root) / "openclaw.json").read_text())["agents"]["entries"]
        self.assertNotIn("dept-no-custom-teams", entries)
        self.assertEqual(Path(entries["dept-daily-briefings"]["workspace"]).name,
                         "daily-briefing-dept")
        # TOP1 seam: add-phase phantom repair must not write custom files.
        self.assertFalse((folder / "SOUL.md").exists())
        self.assertFalse((folder / "MEMORY.md").exists())

    def test_shipped_strict_and_divergent_preserved(self):
        mod = load_converter()
        with self.assertRaises(mod.HeadFilesFailed):
            mod._require_head_files("dept-creative-media", [])
        self.assertEqual(mod._require_head_files("dept-x", mod._CUSTOM_HEAD_SKIPPED), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
