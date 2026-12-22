#!/usr/bin/env python3
"""Fable fix D5 (item 27): a declined department whose state record was lost is
still declined while its archive sits in .declined-orphans.

Repro (fails before the fix): a build state with NO decline for devops, and a
``<companyRoot>/.declined-orphans/devops`` folder on disk. Before D5 no reader
looked at that folder, so the decline set was empty, the floor/builder offered
devops again and floor-fill-driver created departments/devops.

Covers the live naming too: the box that hit this (Oct 24) left
``.declined-orphans-<stamp>`` and ``.declined-orphans-global-<stamp>`` beside
``.declined-orphans``; all three are read.

Run: python3 -I -B test_fable_d5_declined_orphans.py
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cd = _load("canonical_decline_d5", "canonical_decline.py")
df = _load("department_floor_d5", "department-floor.py")
bw = _load("build_workforce_d5", "build-workforce.py")


def _orphan_dir(root):
    for name in sorted(os.listdir(root)):
        if name == ".declined-orphans" or name.startswith(".declined-orphans-"):
            return root / name
    return None


class TestDeclinedOrphans(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.company = Path(self.tmp.name) / "zero-human-company" / "acme"
        (self.company / ".declined-orphans" / "devops").mkdir(parents=True)
        self.state = {"companyRoot": str(self.company)}

    def test_repro_state_without_decline_orphan_folder_present(self):
        # The fixture from the plan: state without the decline, .declined-orphans/devops present.
        declined = cd.canonical_decline_set(self.state, quiet=True)
        self.assertIn("devops", declined,
                      "a .declined-orphans/devops folder must read as a decline (fails before D5)")
        # Both shared readers agree (lockstep).
        self.assertEqual(declined, df.declined_set(self.state))
        self.assertEqual(declined, bw._canonical_decline_set(self.state))

    def test_stamped_and_global_dir_names_are_read(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / ".declined-orphans-20261024-090021" / "merchandising").mkdir(parents=True)
        (root / ".declined-orphans-global-20261024-090054" / "product-management").mkdir(parents=True)
        declined = cd.canonical_decline_set({"companyRoot": str(root)}, quiet=True)
        self.assertIn("merchandising", declined)
        self.assertIn("productmanagement", declined)

    def test_control_no_orphan_folder_no_decline(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        root.mkdir(exist_ok=True)
        declined = cd.canonical_decline_set({"companyRoot": str(root)}, quiet=True)
        self.assertNotIn("devops", declined)
        self.assertIsNone(_orphan_dir(root))

    def test_floor_fill_driver_never_creates_an_orphan_declined_department(self):
        """The update path's one creator of missing department folders."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        depts = base / "departments"
        depts.mkdir()
        state_path = base / ".workforce-build-state.json"
        state_path.write_text(json.dumps({"companyRoot": str(base / "company")}))
        (base / "company" / ".declined-orphans" / "engineering").mkdir(parents=True)
        gap = base / "gap.json"
        gap.write_text(json.dumps({
            "engineering": {"kind": "roster", "missing_roles": ["devils-advocate"]},
        }))
        ffd = _load("floor_fill_driver_d5", "floor-fill-driver.py")
        old_home = os.environ.get("HOME")
        os.environ["HOME"] = str(base)
        try:
            rc = ffd.main(["--gap-file", str(gap), "--workspace", str(depts),
                           "--workspace-root", str(base), "--apply",
                           "--build-state-file", str(state_path),
                           "--declared-packs", "saas"])
        finally:
            if old_home is not None:
                os.environ["HOME"] = old_home
        self.assertFalse((depts / "engineering").exists(),
                         "floor-fill-driver created a department listed in .declined-orphans/ (rc=%s)" % rc)


if __name__ == "__main__":
    unittest.main(verbosity=2)
