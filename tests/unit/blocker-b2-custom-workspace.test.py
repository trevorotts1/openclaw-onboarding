#!/usr/bin/env python3
"""B2: custom department always present in the workspace tree.

Final2 shape (Monique VPS, FINAL-PROOF-PROBLEMS-20261212): 199 files under
``/data/openclaw-master-files/.../departments/fish-audio``, folder absent in
``/data/.openclaw/workspace/departments``, agent ``dept-fish-audio`` exists.
Root cause: the converter registers a custom head at its master-files
folder, then TOP1 forbids every workspace write, so nothing ever links the
folder into the workspace tree. Other custom departments were present only
because their agents were registered at workspace-tree folders.

Fix under test (``_ensure_custom_workspace_tree`` in core-company-convert.py):
create-only byte copy of each roster custom folder that resolves under the
master tree into ``<root>/workspace/departments/<folder>``. An existing
workspace custom folder is never touched (TOP1 guard composes).

Prove line::

    python3 -I tests/unit/blocker-b2-custom-workspace.test.py

Hermetic: temp trees only, stub openclaw, fake HOME. Never touches a box.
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

CANONICAL_JOBS = [{"id": "rr1", "name": "rr-repair-desk-nightly",
                   "agent": "dept-rescue-rangers"}]
SHIPPED = ("creative-media", "customer-success", "finance-legal",
           "leadership-planning", "marketing-growth", "operations-delivery",
           "personal-assistance", "quality-reliability", "sales-partnerships",
           "technology-automation", "general")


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


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class B2CustomWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="blocker-b2-"))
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

    def run_conv(self, root, phase="convert"):
        env = dict(os.environ)
        env["HOME"] = str(Path(root).parent)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root),
             "--apply", "--phase", phase],
            capture_output=True, text=True, timeout=600, env=env)

    def final2_shape(self, root):
        """Master tree holds fish-audio; workspace tree lacks it (final2)."""
        master = Path(root).parent / "openclaw-master-files" / "zero-human-company" / "acme" / "departments"
        fish = master / "fish-audio"
        fish.mkdir(parents=True)
        (fish / "AGENTS.md").write_text("# Fish Audio own rules\ncustom\n", encoding="utf-8")
        (fish / "IDENTITY.md").write_text("# Fish Audio\n", encoding="utf-8")
        (fish / "SOP").mkdir()
        (fish / "SOP" / "00-INDEX.md").write_text("# sop\n", encoding="utf-8")
        (fish / "memory").mkdir()
        (fish / "memory" / "2026-12-01.md").write_text("# mem\n", encoding="utf-8")
        core = {"AGENTS.md": "# Shared rules\n" + "shared core line\n" * 400,
                "TOOLS.md": "# Tools\n" + "tool line\n" * 200,
                "USER.md": "# User\n" + "user line\n" * 100}
        for dept in SHIPPED:
            fd = master / dept
            fd.mkdir(parents=True, exist_ok=True)
            for name, text in core.items():
                (fd / name).write_text(text, encoding="utf-8")
            (fd / "IDENTITY.md").write_text("# %s\n" % dept, encoding="utf-8")
        ws_depts = Path(root) / "workspace" / "departments"
        pre = ws_depts / "aim-apparel"
        pre.mkdir(parents=True)
        (pre / "AGENTS.md").write_text("# Aim Apparel own\n", encoding="utf-8")
        (pre / "IDENTITY.md").write_text("# Aim\n", encoding="utf-8")
        for dept in SHIPPED:
            fd = ws_depts / dept
            fd.mkdir(parents=True, exist_ok=True)
            for name in core:
                (fd / name).write_text(core[name], encoding="utf-8")
            (fd / "IDENTITY.md").write_text("# %s\n" % dept, encoding="utf-8")
        for name, text in core.items():
            (Path(root) / "workspace" / name).write_text(text, encoding="utf-8")
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["companyRoot"] = str(Path(root).parent / "openclaw-master-files" / "zero-human-company" / "acme")
        state["companySlug"] = "acme"
        state["customDepartments"] = [{"slug": "fish-audio", "name": "Fish Audio"},
                                     {"slug": "aim-apparel", "name": "Aim Apparel"}]
        state.setdefault("departments", []).extend([
            {"slug": "fish-audio", "name": "Fish Audio", "status": "pending"},
            {"slug": "aim-apparel", "name": "Aim Apparel", "status": "pending"}])
        write_json(state_path, state)
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["dept-fish-audio"] = {"name": "Fish Audio", "workspace": str(fish)}
        cfg["agents"]["entries"]["dept-aim-apparel"] = {"name": "Aim Apparel", "workspace": str(pre)}
        write_json(cfg_path, cfg)
        return fish, pre, ws_depts

    def test_custom_folder_linked_into_workspace_tree(self):
        root = self.fresh("link")
        fish, pre, ws_depts = self.final2_shape(root)
        self.assertFalse((ws_depts / "fish-audio").exists())
        before_fish = tree_hashes(fish)
        before_pre = tree_hashes(pre)
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertIn("STATUS=consolidated", out, out)
        self.assertIn("custom department(s) linked into workspace tree: dept-fish-audio", out)
        self.assertEqual(tree_hashes(ws_depts / "fish-audio"), before_fish,
                         "workspace copy must be byte-identical to master folder")
        self.assertEqual(tree_hashes(fish), before_fish, "master folder modified")
        self.assertEqual(tree_hashes(pre), before_pre,
                         "existing workspace custom folder must never be overwritten")
        # Second run is a no-op for the link (create-only, idempotent).
        proc2 = self.run_conv(root)
        out2 = proc2.stdout + proc2.stderr
        self.assertEqual(tree_hashes(ws_depts / "fish-audio"), before_fish)
        self.assertNotIn("linked into workspace tree: dept-fish-audio", out2)

    def test_ensure_unit_skips_existing_workspace_folder(self):
        """Direct unit: existing destination (even empty) is never filled."""
        root = self.fresh("unit")
        fish, pre, ws_depts = self.final2_shape(root)
        (ws_depts / "fish-audio").mkdir()
        (ws_depts / "fish-audio" / "keep.md").write_text("mine\n", encoding="utf-8")
        module = load_module("cc_b2_unit", CONVERTER)
        _root = Path(root)

        class Box:
            def __init__(self):
                self.root = _root
                self.config = _root / "openclaw.json"
                self.agents = _root / "agents"
                self.state = _root / "workspace" / ".workforce-build-state.json"
                self.receipt = _root / "workspace" / ".core-company-convert.receipt.json"

            def cfg(self):
                return json.loads(self.config.read_text())

            def st(self):
                return json.loads(self.state.read_text())

            def rc(self):
                return {}
        linked = module._ensure_custom_workspace_tree(Box(), Box().st())
        self.assertEqual(linked, [])
        self.assertEqual((ws_depts / "fish-audio" / "keep.md").read_text(), "mine\n")
        self.assertFalse((ws_depts / "fish-audio" / "AGENTS.md").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
