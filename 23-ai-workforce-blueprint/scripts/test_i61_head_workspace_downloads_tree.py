#!/usr/bin/env python3
"""Item 61: a head workspace in the box's own departments tree outside the box
root (~/Downloads/openclaw-master-files/zero-human-company/<slug>/departments)
is accepted, so the zero-loss client-SOP carry works there. A folder outside
every departments tree, and a copy-mode run, still get None / refusal.

Run::
    python3 -I test_i61_head_workspace_downloads_tree.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def load():
    spec = importlib.util.spec_from_file_location("ccc_i61", str(HERE / "core-company-convert.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class HeadWorkspaceOutsideRoot(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.env = {k: os.environ.get(k) for k in ("HOME", "OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG")}
        os.environ["HOME"] = str(self.tmp)
        for k in ("OPENCLAW_ROOT", "OC_ROOT", "OC_CONFIG"):
            os.environ.pop(k, None)
        self.root = self.tmp / ".openclaw"
        (self.root / "workspace").mkdir(parents=True)
        self.tree = (self.tmp / "Downloads" / "openclaw-master-files" / "zero-human-company"
                     / "acme" / "departments")
        self.head_ws = self.tree / "sales-partnerships"
        self.head_ws.mkdir(parents=True)
        self.stray = self.tmp / "elsewhere" / "sales-partnerships"
        self.stray.mkdir(parents=True)
        (self.root / "workspace" / ".workforce-build-state.json").write_text(
            json.dumps({"companySlug": "acme"}))
        self.cfg = {"agents": {"list": [
            {"id": "dept-sales-partnerships", "workspace": str(self.head_ws)},
            {"id": "dept-stray", "workspace": str(self.stray)}]}}
        (self.root / "openclaw.json").write_text(json.dumps(self.cfg))
        self.mod = load()
        self.box = self.mod.Box(self.root)

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_head_in_departments_tree_outside_root_is_accepted(self):
        self.assertEqual(self.mod._head_workspace(self.box, "dept-sales-partnerships", tree=True),
                         self.head_ws.resolve())
        # repair writes keep the strict default: the root only
        self.assertIsNone(self.mod._head_workspace(self.box, "dept-sales-partnerships"))

    def test_folder_outside_every_departments_tree_stays_refused(self):
        self.assertIsNone(self.mod._head_workspace(self.box, "dept-stray", tree=True))

    def test_live_root_pin_still_accepts_the_tree(self):
        # update-skills.sh exports OPENCLAW_ROOT=<live root> before the converter
        # runs (oc_root_pin, front door); that live pin must not hide the tree.
        os.environ["OPENCLAW_ROOT"] = str(self.root)
        self.assertEqual(self.mod._head_workspace(self.box, "dept-sales-partnerships", tree=True),
                         self.head_ws.resolve())

    def test_copy_mode_pin_keeps_the_live_tree_out(self):
        copy = self.tmp / "copy" / ".openclaw"
        (copy / "workspace").mkdir(parents=True)
        # the copied build state still names the LIVE tree (the mover's resolver
        # returns it unbounded); the head must stay refused all the same.
        (copy / "workspace" / ".workforce-build-state.json").write_text(json.dumps(
            {"companySlug": "acme", "buildArtifactVerification": {"root": str(self.tree)}}))
        (copy / "openclaw.json").write_text(json.dumps(self.cfg))
        os.environ["OPENCLAW_ROOT"] = str(copy)
        box = self.mod.Box(copy)
        self.assertIsNone(self.mod._head_workspace(box, "dept-sales-partnerships", tree=True))

    def test_client_sop_carry_lands_in_the_tree_head_workspace(self):
        agent = self.root / "agents" / "dept-sales"
        agent.mkdir(parents=True)
        sop = agent / "PLAYBOOK-2026-12-06.md"
        sop.write_text("client's own playbook\n")
        fake = type("R", (), {})()
        fake._shipped_hashes = lambda: {"x"}
        fake._is_shipped_file = lambda path, shipped: False
        self.mod.roster = fake
        out = self.mod._carry_retired_client_sops(self.box, "dept-sales", "dept-sales-partnerships")
        self.assertEqual(len(out), 1)
        dst = self.head_ws / ".carried-client-sops" / "dept-sales" / "PLAYBOOK-2026-12-06.md"
        self.assertEqual(Path(out[0]["dst"]), dst)
        self.assertEqual(dst.read_text(), "client's own playbook\n")
        self.assertTrue(sop.is_file())


if __name__ == "__main__":
    unittest.main()
