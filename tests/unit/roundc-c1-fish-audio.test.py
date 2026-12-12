#!/usr/bin/env python3
"""C1R: B2 missed Monique (final3). Live-only custom head must link.

Final3 evidence (FINAL-PROOF-PROBLEMS-20261212 lines 25, 40): fish-audio
199 files only under /data/openclaw-master-files/.../departments/fish-audio,
absent in /data/.openclaw/workspace/departments, agent dept-fish-audio live.

M5 snapshot shape (state-snapshots/monique-20261212T000901Z-m5):
- agent-ids.json: dept-fish-audio workspace=master/.../fish-audio
- interview-state-dept-rows.json: companySlug=aim-global-strategies-girl-overdue,
  departments = 34 shipped-match slugs, NO fish-audio row
- snapshot-meta.json state_keys (000856Z): companySlug present,
  companyRoot ABSENT, no customDepartments key

B2's test shape set companyRoot + customDepartments explicitly, so B2
passed hermetically yet never linked on Monique: roster custom_heads is
empty for her state, and departments_root falls back to the workspace
tree when HOME/Downloads misses. Two seams fixed in
``_ensure_custom_workspace_tree`` + ``_pending_custom_workspace_links``:

1. Candidate discovery falls back to live config: dept-<slug> entries
   outside every shipped id, workspace directly under the master
   departments root, outside the workspace tree.
2. ``consolidated_now``/check count a pending link as work, so the
   updater (which only applies when check says work) reaches apply on
   an already-retired box instead of reporting consolidated.

Prove line::

    python3 -I tests/unit/roundc-c1-fish-audio.test.py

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
SLUG = "aim-global-strategies-girl-overdue"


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


class C1RMoniqueShape(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._saved_home = os.environ.get("HOME")
        cls.tmp = Path(tempfile.mkdtemp(prefix="roundc-c1r-"))
        cls.stub = cls.tmp / "bin"
        cls.stub.mkdir()
        cls.base = build_tree(cls.tmp / "base" / ".openclaw", cls.stub)
        exe = cls.stub / "openclaw"
        exe.write_text(STUB % {"python": sys.executable}, encoding="utf-8")
        exe.chmod(0o755)
        # Fake HOME carrying the Docker /data master layout under
        # Downloads (departments_root's first slug candidate), so no
        # companyRoot is needed, exactly as on Monique.
        cls.home = cls.tmp / "home"
        cls.home_master = (cls.home / "Downloads" / "openclaw-master-files"
                           / "zero-human-company" / SLUG / "departments")

    @classmethod
    def tearDownClass(cls):
        if cls._saved_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = cls._saved_home
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        # Direct module calls read Path.home() in-process; align it with
        # the fake HOME the subprocess runs use.
        os.environ["HOME"] = str(self.home)

    def fresh(self, name):
        write_json(self.stub / "jobs.json", CANONICAL_JOBS)
        dst = self.tmp / name / ".openclaw"
        shutil.copytree(self.base, dst)
        return dst

    def run_conv(self, root, *args):
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = str(self.stub) + os.pathsep + env.get("PATH", "")
        env["STUB_BOX"] = str(root)
        env["STUB_JOBS"] = str(self.stub / "jobs.json")
        for key in ("STUB_DELETE_SLEEP", "STUB_MUTATE_MEMORY", "STUB_NO_DELETE"):
            env.pop(key, None)
        return subprocess.run(
            [sys.executable, "-I", str(CONVERTER), "--root", str(root), *args],
            capture_output=True, text=True, timeout=600, env=env)

    def monique_shape(self, root):
        """M5 shape: slug only, no companyRoot, no customDepartments,
        no fish-audio department row; live agent at master folder."""
        master = self.home_master
        # Reset master tree between tests.
        shutil.rmtree(master.parent, ignore_errors=True)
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
        pre.mkdir(parents=True, exist_ok=True)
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
        state.pop("companyRoot", None)
        state.pop("customDepartments", None)
        state.pop("customKeeps", None)
        state["companySlug"] = SLUG
        if "fish-audio" in json.dumps(state.get("departments") or []):
            state["departments"] = [d for d in state["departments"]
                                    if "fish-audio" not in json.dumps(d)]
        write_json(state_path, state)
        cfg_path = Path(root) / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        cfg["agents"]["entries"]["dept-fish-audio"] = {"name": "Fish Audio", "workspace": str(fish)}
        cfg["agents"]["entries"]["dept-aim-apparel"] = {"name": "Aim Apparel", "workspace": str(pre)}
        write_json(cfg_path, cfg)
        return fish, pre, ws_depts

    def test_live_only_custom_linked_byte_identical(self):
        root = self.fresh("link")
        fish, pre, ws_depts = self.monique_shape(root)
        self.assertFalse((ws_depts / "fish-audio").exists())
        module = load_module("cc_c1r_unit", CONVERTER)
        state = json.loads((Path(root) / "workspace" / ".workforce-build-state.json").read_text())
        self.assertNotIn("companyRoot", state)
        plan = module.plan_roster(state, json.loads((Path(root) / "openclaw.json").read_text()))
        self.assertIsNotNone(plan)
        self.assertEqual(plan.get("custom_heads"), [],
                         "Monique roster carries no fish-audio custom head")
        before_fish = tree_hashes(fish)
        before_pre = tree_hashes(pre)
        proc = self.run_conv(root, "--apply", "--phase", "convert")
        out = proc.stdout + proc.stderr
        self.assertIn("STATUS=consolidated", out, out)
        self.assertIn("custom department(s) linked into workspace tree: dept-fish-audio", out)
        self.assertEqual(tree_hashes(ws_depts / "fish-audio"), before_fish,
                         "workspace copy must be byte-identical to master folder")
        self.assertEqual(tree_hashes(fish), before_fish, "master folder modified")
        self.assertEqual(tree_hashes(pre), before_pre,
                         "existing workspace custom folder must never be overwritten")
        proc2 = self.run_conv(root, "--apply", "--phase", "convert")
        out2 = proc2.stdout + proc2.stderr
        self.assertEqual(tree_hashes(ws_depts / "fish-audio"), before_fish)
        self.assertNotIn("linked into workspace tree: dept-fish-audio", out2)

    def test_pending_link_blocks_consolidated_check(self):
        """Retired box missing the link: check must say work, not consolidated.

        The updater only applies when check says work, so a retired box
        with a pending link must not read consolidated (final3 path).
        """
        root = self.fresh("pending")
        fish, pre, ws_depts = self.monique_shape(root)
        state_path = Path(root) / "workspace" / ".workforce-build-state.json"
        state = json.loads(state_path.read_text())
        state["rosterModel"] = "core-v1"
        state["coreCompanyPhase"] = "retired"
        write_json(state_path, state)
        module = load_module("cc_c1r_pending", CONVERTER)

        class Box:
            def __init__(self):
                self.root = Path(root)
                self.config = Path(root) / "openclaw.json"
                self.agents = Path(root) / "agents"
                self.state = state_path
                self.receipt = Path(root) / "workspace" / ".core-company-convert.receipt.json"

            def cfg(self):
                return json.loads(self.config.read_text())

            def maybe_cfg(self):
                return self.cfg()

            def st(self):
                return json.loads(self.state.read_text())

            def rc(self):
                return {}
        box = Box()
        self.assertEqual(module._pending_custom_workspace_links(box, box.st()),
                         ["dept-fish-audio"])
        proc = self.run_conv(root)
        out = proc.stdout + proc.stderr
        self.assertIn("STATUS=work", out, out)
        # After linking, check says consolidated and pending clears.
        proc2 = self.run_conv(root, "--apply", "--phase", "convert")
        self.assertIn("STATUS=consolidated", proc2.stdout + proc2.stderr)
        self.assertEqual(module._pending_custom_workspace_links(box, box.st()), [])
        self.assertTrue(module.consolidated_now(box))
        proc3 = self.run_conv(root)
        self.assertIn("STATUS=consolidated", proc3.stdout + proc3.stderr)

    def test_existing_workspace_folder_never_overwritten(self):
        root = self.fresh("keep")
        fish, pre, ws_depts = self.monique_shape(root)
        (ws_depts / "fish-audio").mkdir(parents=True)
        (ws_depts / "fish-audio" / "keep.md").write_text("mine\n", encoding="utf-8")
        module = load_module("cc_c1r_keep", CONVERTER)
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

            def maybe_cfg(self):
                return self.cfg()

            def st(self):
                return json.loads(self.state.read_text())

            def rc(self):
                return {}
        linked = module._ensure_custom_workspace_tree(Box(), Box().st())
        self.assertEqual(linked, [])
        self.assertEqual((ws_depts / "fish-audio" / "keep.md").read_text(), "mine\n")
        self.assertFalse((ws_depts / "fish-audio" / "AGENTS.md").exists())

    def test_shipped_head_at_master_not_copied_by_live_fallback(self):
        """A shipped specialty agent at a master folder is not a custom
        candidate: only roster custom heads link, shipped layout is the
        converter's own work."""
        root = self.fresh("shipped")
        fish, pre, ws_depts = self.monique_shape(root)
        module = load_module("cc_c1r_shipped", CONVERTER)
        _root = Path(root)
        cfg_path = _root / "openclaw.json"
        cfg = json.loads(cfg_path.read_text())
        # dept-graphics is shipped (creative-media specialty); point it at
        # the master creative-media folder. No workspace copy must appear
        # under a new graphics folder from the live fallback.
        graphics_master = self.home_master / "creative-media"
        cfg["agents"]["entries"]["dept-graphics"] = {
            "name": "dept-graphics", "workspace": str(graphics_master)}
        write_json(cfg_path, cfg)

        class Box:
            def __init__(self):
                self.root = _root
                self.config = _root / "openclaw.json"
                self.agents = _root / "agents"
                self.state = _root / "workspace" / ".workforce-build-state.json"
                self.receipt = _root / "workspace" / ".core-company-convert.receipt.json"

            def cfg(self):
                return json.loads(self.config.read_text())

            def maybe_cfg(self):
                return self.cfg()

            def st(self):
                return json.loads(self.state.read_text())

            def rc(self):
                return {}
        linked = module._ensure_custom_workspace_tree(Box(), Box().st())
        self.assertNotIn("dept-graphics", linked)
        self.assertFalse((ws_depts / "graphics").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
