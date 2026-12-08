#!/usr/bin/env python3
"""ONB-STUBMAKERS: the installer side of the stub playbooks.

Class 3: no installer path augments a folder INSIDE a role folder (a director's
SOP/, the Master Orchestrator's media/), and a role folder is never offered as a
specialty, in the container branch and in the link branch of iter_specialties.
Class 2: role names on disk that differ from the library title only by
decoration resolve to the real library template; a template under 3072 bytes is
never used to fill.
Front door: author-missing-sops.py is run with --apply (without it the script is
a dry run that exits 0, which used to be reported "ok" while nothing was authored).

Every tree is a sandbox under a temp folder. Run:
    python3 -B tests/unit/test_onb_stubmakers.py
"""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BLUEPRINT = ROOT / "23-ai-workforce-blueprint"
SCRIPTS = BLUEPRINT / "scripts"

# The library the repo ships, never a box's installed copy.
os.environ["ROLE_LIBRARY_PATH"] = str(BLUEPRINT)
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / "shared-utils"))

import create_role_workspaces as crw  # noqa: E402
import department_layout  # noqa: E402
import oct4_frontdoor  # noqa: E402


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


fph = _load("fill_pending_howtos_under_test", "fill-pending-howtos.py")


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _files(folder):
    return sorted(str(p.relative_to(folder)) for p in Path(folder).rglob("*") if p.is_file())


class _Sandbox(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.base = Path(self._t.name)
        self.root = self.base / "departments"
        self.root.mkdir()
        self.ws = self.base / "workspace"
        self.ws.mkdir()

    def tearDown(self):
        self._t.cleanup()

    def director(self, department="creative-media"):
        d = self.root / department / f"00-director-of-{department}"
        _write(d / "IDENTITY.md", "# Director\n")
        _write(d / "how-to.md", "# Director - how-to.md\n" + "real procedure line\n" * 200)
        (d / "SOP").mkdir()
        _write(d / "media" / "brief.md", "x\n")
        _write(self.root / department / "audio" / "roles" / "editor.md")
        return d


class RoleFoldersAreNotSpecialties(_Sandbox):
    def test_container_branch_skips_role_folder(self):
        self.director()
        rows = [(d, s) for d, s, _ in department_layout.iter_specialties(self.root)]
        self.assertEqual(rows, [("creative-media", "audio")])

    def test_link_branch_skips_role_folder_link(self):
        self.director()
        (self.root / "00-director-of-creative-media").symlink_to(
            "creative-media/00-director-of-creative-media")
        (self.root / "audio").symlink_to("creative-media/audio")
        rows = [(d, s) for d, s, _ in department_layout.iter_specialties(self.root)]
        self.assertEqual(rows, [("creative-media", "audio")])

    def test_numbered_custom_specialty_without_role_files_is_kept(self):
        _write(self.root / "creative-media" / "audio" / "roles" / "editor.md")
        _write(self.root / "creative-media" / "01-lead" / "notes.md")
        rows = [s for _d, s, _ in department_layout.iter_specialties(self.root)]
        self.assertIn("01-lead", rows)


class NothingInsideARoleFolderIsAugmented(_Sandbox):
    def test_director_children_are_never_roles(self):
        d = self.director()
        crw.augment_all_existing_role_folders(str(d), str(self.ws))
        # the folder-level ROSTER.md is the department's own; the children must be untouched
        self.assertEqual(_files(d / "SOP"), [])
        self.assertEqual(_files(d / "media"), ["brief.md"])

    def test_augment_role_folder_refuses_a_child_of_a_role_folder(self):
        d = self.director()
        before = _files(d)
        res = crw.augment_role_folder(d / "SOP", self.ws)
        self.assertEqual(res["written"], [])
        self.assertIn("skipped", res)
        self.assertEqual(_files(d), before)
        self.assertEqual(_files(d / "SOP"), [])

    def test_sop_is_a_skipped_name_in_any_folder(self):
        dept = self.root / "marketing-growth" / "marketing"
        _write(dept / "roles" / "x.md")
        (dept / "SOP").mkdir()
        (dept / "cmo").mkdir()
        crw.augment_all_existing_role_folders(str(dept), str(self.ws))
        self.assertEqual(_files(dept / "SOP"), [])
        self.assertTrue((dept / "cmo" / "IDENTITY.md").is_file())

    def test_master_orchestrator_media_is_not_a_role(self):
        mo = self.root / "leadership-planning" / "master-orchestrator"
        _write(mo / "IDENTITY.md")
        _write(mo / "media" / "clip.md")
        crw.augment_all_existing_role_folders(str(mo), str(self.ws))
        self.assertEqual(_files(mo / "media"), ["clip.md"])

    def test_whole_chain_writes_nothing_under_a_sop_folder(self):
        d = self.director()
        (self.root / "00-director-of-creative-media").symlink_to(
            "creative-media/00-director-of-creative-media")
        for _dep, _spec, real in department_layout.iter_specialties(self.root):
            crw.augment_all_existing_role_folders(str(real), str(self.ws))
        self.assertEqual(_files(d / "SOP"), [])
        self.assertEqual(_files(d / "media"), ["brief.md"])


class MatcherAliases(_Sandbox):
    def fill(self, dept, folder, title):
        dept_dir = self.root / dept
        role = dept_dir / folder
        _write(role / "how-to.md", f"# {title} - how-to.md\n")
        return fph.fill_one(dept_dir, role, 0.6, False, 0.85)

    def test_decorated_titles_fill_from_the_real_templates(self):
        cases = [
            ("marketing", "03-email-deliverability", "Email Deliverability",
             "email-deliverability-optimization-specialist"),
            ("crm", "03-email-deliverability-flagship-role-full-time-permanent",
             "03 Email Deliverability Flagship Role Full Time Permanent",
             "email-deliverability-optimization-specialist"),
            ("research", "06-research-answers", "Research Answers",
             "research-answers-specialist-phase2"),
            ("marketing", "20-brainstorming-buddy-video",
             "Brainstorming Buddy (NEW -- v12.1.0)", "brainstorming-buddy-video"),
            ("operations", "17-brainstorming-buddy-app-development",
             "Brainstorming Buddy (NEW -- v12.1.0)", "brainstorming-buddy-app-development"),
        ]
        for dept, folder, title, slug in cases:
            with self.subTest(folder=folder, dept=dept):
                ok, how = self.fill(dept, folder, title)
                self.assertTrue(ok, how)
                self.assertTrue(how.endswith("/" + slug), how)

    def test_template_under_the_floor_is_never_used(self):
        ok, how = self.fill("operations", "35-infographic-checklist", "Infographic Checklist")
        self.assertFalse(ok)
        self.assertIn("below 3072B", how)  # matched, then refused; not "no comparable template"

    def test_unrelated_role_still_has_no_template(self):
        ok, how = self.fill("operations", "09-llama-whisperer", "Llama Whisperer")
        self.assertFalse(ok)
        self.assertIn("no comparable template", how)


class FrontDoorRunsTheRealAuthoringStep(unittest.TestCase):
    def test_author_step_gets_apply_and_dry_run_is_not_ok(self):
        extra = {name: x for name, _p, x in oct4_frontdoor.REPAIR_PY}
        self.assertIn("--apply", extra["author-missing-sops"])
        with tempfile.TemporaryDirectory() as td:
            skills = Path(td)
            rel = dict((n, p) for n, p, _x in oct4_frontdoor.REPAIR_PY)["author-missing-sops"]
            script = skills / rel
            script.parent.mkdir(parents=True)
            # Behaves like the real script: no --apply is a dry run that exits 0;
            # --apply with the inline queue exits 4.
            script.write_text("import sys\nsys.exit(4 if '--apply' in sys.argv else 0)\n")
            rep = oct4_frontdoor.run_repair_runner(skills)
            step = rep["steps"]["author-missing-sops"]
            self.assertEqual(step["meaning"], "queued-inline-work", step)
            self.assertNotEqual(rep["status"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
