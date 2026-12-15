#!/usr/bin/env python3
"""ONB-STUBMAKERS: the installer side of the stub playbooks.

Class 3: no installer path augments a folder INSIDE a role folder (a director's
SOP/, the Master Orchestrator's media/), and a role folder is never offered as a
specialty, in the container branch and in the link branch of iter_specialties.
Class 2: role names on disk that differ from the library title only by
decoration resolve to the real library template; a template under 3072 bytes is
never used to fill.
Front door: the role folder name reaches the matcher on every path the roll runs, and the
front door runs author-missing-sops.py --deterministic-only: real template fills only, never
model authoring, records still open are reported (exit 3), never "ok".

Every tree is a sandbox under a temp folder. Run:
    python3 -B tests/unit/test_onb_stubmakers.py
"""
import importlib.util
import json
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
os.environ.setdefault("OPENCLAW_PLATFORM", "mac")  # a bare CI runner has no ~/.openclaw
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

    def test_infographic_template_is_now_real_and_fills(self):
        ok, how = self.fill("operations", "35-infographic-checklist", "Infographic Checklist")
        self.assertTrue(ok, how)  # ONB-SOPGATE: the template grew from 2842 B to a real playbook above the floor

    def test_template_under_the_floor_is_never_used(self):
        # the refusal path stays covered: raise the floor above the (now real) template
        old = fph.MIN_BYTES
        fph.MIN_BYTES = 10 ** 6
        try:
            ok, how = self.fill("operations", "35-infographic-checklist", "Infographic Checklist")
        finally:
            fph.MIN_BYTES = old
        self.assertFalse(ok)
        self.assertIn("below 1000000B", how)  # matched, then refused; not "no comparable template"

    def test_unrelated_role_still_has_no_template(self):
        ok, how = self.fill("operations", "09-llama-whisperer", "Llama Whisperer")
        self.assertFalse(ok)
        self.assertIn("no comparable template", how)


# Dana Sample's real stubs (diagnosis 2026-12-07): container, department, folder, title on disk.
NICOLE = [
    ("creative-media", "presentations", "35-infographic-checklist", "Infographic Checklist"),
    ("customer-success", "account-management", "03-email-deliverability",
     "Email Deliverability"),
    ("operations-delivery", "course-creator", "20-brainstorming-buddy-video",
     "Brainstorming Buddy (NEW -- v12.1.0)"),
    ("personal-assistance", "personal-assistant", "06-research-answers", "Research Answers"),
    ("technology-automation", "engineering", "17-brainstorming-buddy-app-development",
     "Brainstorming Buddy (NEW -- v12.1.0)"),
]
FILLED = NICOLE[1:]  # the four checked for exact template identity below; infographic-checklist is filled too (ONB-SOPGATE made its template real)


def _routed(title, dept):
    return crw.routing_how_to(title, dept.replace("-", " ").title(), dept, "Test Co", "Testing", "SOPN-1")


def _py(script, *args, tmp):
    import subprocess
    env = dict(os.environ, ROLE_LIBRARY_PATH=str(BLUEPRINT), TMPDIR=str(tmp),
               OPENCLAW_MAINTENANCE_SILENT="1")
    r = subprocess.run([sys.executable, "-I", "-B", str(SCRIPTS / script), *args],
                       capture_output=True, text=True, env=env, timeout=300)
    return r.returncode, (r.stderr or "") + (r.stdout or "")


class ClientFrontDoorOrder(unittest.TestCase):
    """Hint-free front-door order on a client's real departments: repair with no hint
    argument, then the author step in the front door's own mode."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.base = Path(self._t.name)
        self.manifest = self.base / "SOP-NEEDED.json"
        self.roles = {}
        for container, dept, folder, title in NICOLE:
            d = self.base / "departments" / container / dept / folder
            _write(d / "how-to.md", _routed(title, dept))
            self.roles[folder] = (container, dept, d)

    def tearDown(self):
        self._t.cleanup()

    def test_repair_then_author_fills_all_five_including_infographic(self):
        for container, dept, folder, _t in NICOLE:
            rc, out = _py("repair/repair-placeholder-sops.py", "--departments-dir",
                          str(self.base / "departments" / container),
                          "--sop-needed", str(self.manifest), tmp=self.base)
            self.assertIn(rc, (0, 3), out)
        sizes = {}
        for container, dept, folder, _t in FILLED:
            text = self.roles[folder][2].joinpath("how-to.md").read_text(encoding="utf-8")
            self.assertNotIn("ROUTED", text.splitlines()[1] if text.startswith("<!--") else text[:300], folder)
            self.assertIn("workforce-provenance", text, folder)
            sizes[folder] = len(text.encode("utf-8"))
            self.assertGreaterEqual(sizes[folder], 3072, folder)
        # about 19.8 KB, 20.0 KB, 97.2 KB, 40.4 KB (real templates, in library order of the list)
        self.assertGreater(sizes["03-email-deliverability"], 90000)
        self.assertGreater(sizes["06-research-answers"], 35000)
        info = self.roles["35-infographic-checklist"][2] / "how-to.md"
        text = info.read_text(encoding="utf-8")
        self.assertIn("role-slug=infographic-checklist", text)
        self.assertGreaterEqual(len(text.encode("utf-8")), 3072)
        # every role was filled from the library, so nothing was handed to authoring: the repair writes NO manifest
        self.assertFalse(self.manifest.exists(), "nothing was handed to authoring, so no SOP-NEEDED.json is written")
        # author step, front-door mode, on an explicit empty manifest: it must run, find nothing open, and exit 0
        self.manifest.write_text(json.dumps({"records": []}), encoding="utf-8")
        rc, out = _py("author-missing-sops.py", "--sop-needed", str(self.manifest),
                      "--deterministic-only", tmp=self.base)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("sub-agent spawn", out)

    def test_whole_departments_folder_repair_in_one_run(self):
        """The real front-door call: ONE repair run over the whole departments folder, no
        container or department hint. Each filled file carries its own role slug in the
        provenance line, and the brainstorming roles keep their real template sizes."""
        import re
        # The real layout: each specialty is linked at the top of departments/ next to
        # the ten containers (the old path), so a whole-folder walk reaches its roles.
        for container, dept, _f, _t in NICOLE:
            os.symlink(f"{container}/{dept}", self.base / "departments" / dept,
                       target_is_directory=True)
        rc, out = _py("repair/repair-placeholder-sops.py", "--departments-dir",
                      str(self.base / "departments"), "--sop-needed", str(self.manifest),
                      tmp=self.base)
        self.assertIn(rc, (0, 3), out)
        expected = {"03-email-deliverability": "email-deliverability-optimization-specialist",
                    "06-research-answers": "research-answers-specialist-phase2",
                    "20-brainstorming-buddy-video": "brainstorming-buddy-video",
                    "17-brainstorming-buddy-app-development": "brainstorming-buddy-app-development"}
        for container, dept, folder, _t in FILLED:
            text = self.roles[folder][2].joinpath("how-to.md").read_text(encoding="utf-8")
            m = re.match(r"<!-- workforce-provenance: .*?role-slug=(\S+)", text)
            self.assertIsNotNone(m, folder)
            self.assertEqual(m.group(1), expected[folder], folder)
            self.assertGreaterEqual(len(text.encode("utf-8")), 3072, folder)
        for folder in ("20-brainstorming-buddy-video", "17-brainstorming-buddy-app-development"):
            size = len(self.roles[folder][2].joinpath("how-to.md").read_bytes())
            self.assertTrue(19000 < size < 21000, (folder, size))  # the real ~20 KB template
        info = self.roles["35-infographic-checklist"][2] / "how-to.md"
        text = info.read_text(encoding="utf-8")
        self.assertIn("role-slug=infographic-checklist", text)
        self.assertGreaterEqual(len(text.encode("utf-8")), 3072)

    def test_author_step_fills_template_records_without_any_model_call(self):
        """NOT mocked: records the installer left open are filled from the real templates."""
        recs = []
        for n, (container, dept, folder, title) in enumerate(NICOLE):
            recs.append({"id": f"SOPN-{n}", "role": title, "department": dept,
                         "role_folder": str(self.roles[folder][2]), "status": "open",
                         "reason": "no template matched"})
        self.manifest.write_text(json.dumps({"records": recs}), encoding="utf-8")
        mod = _load("author_missing_sops_under_test", "author-missing-sops.py")
        for rec, (_c, _d, folder, _t) in zip(recs, NICOLE):
            ok, why = mod.deterministic_fill(rec, None)
            self.assertTrue(ok, why)
            self.assertIn("deterministic fill via", why)
            text = (self.roles[folder][2] / "how-to.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith("<!-- workforce-provenance:"), folder)
            self.assertEqual(text.splitlines()[0].count("\\n"), 0)  # real newline, not a literal \n
            self.assertGreaterEqual(len(text.encode("utf-8")), 3072)

    def test_deterministic_only_never_starts_model_authoring(self):
        llama = self.base / "departments" / "technology-automation" / "engineering" / "09-llama-whisperer"
        _write(llama / "how-to.md", _routed("Llama Whisperer", "engineering"))
        recs = [{"id": "SOPN-9", "role": "Llama Whisperer", "department": "engineering",
                 "role_folder": str(llama),
                 "status": "open", "reason": "x"}]
        self.manifest.write_text(json.dumps({"records": recs}), encoding="utf-8")
        mod = _load("author_missing_sops_under_test2", "author-missing-sops.py")
        mod.openclaw_available = lambda: (_ for _ in ()).throw(AssertionError("model path touched"))
        mod.author_one_inline_queue = mod.author_one_subagent = \
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("model path touched"))
        rc = mod.main(["--sop-needed", str(self.manifest), "--deterministic-only"])
        self.assertEqual(rc, 3)
        self.assertFalse((self.base / ".sop-author-queue").exists())


class FrontDoorNeverStartsModelAuthoring(unittest.TestCase):
    def test_unresolved_company_folder_is_not_run_and_not_ok(self):
        mod = _load("author_missing_sops_under_test3", "author-missing-sops.py")
        mod.find_sop_needed = lambda explicit=None: None
        mod.company_dir_resolved = lambda: False
        self.assertEqual(mod.main(["--deterministic-only"]), 1)

    def test_author_step_is_deterministic_only(self):
        extra = {name: x for name, _p, x in oct4_frontdoor.REPAIR_PY}
        self.assertEqual(extra["author-missing-sops"], ["--deterministic-only"])
        self.assertNotIn("--apply", extra["author-missing-sops"])

    def test_records_left_are_reported_not_ok(self):
        with tempfile.TemporaryDirectory() as td:
            skills = Path(td)
            rel = dict((n, p) for n, p, _x in oct4_frontdoor.REPAIR_PY)["author-missing-sops"]
            script = skills / rel
            script.parent.mkdir(parents=True)
            # Real contract: --deterministic-only with records left exits 3.
            script.write_text("import sys\nsys.exit(3 if '--deterministic-only' in sys.argv else 4)\n")
            rep = oct4_frontdoor.run_repair_runner(skills)
            step = rep["steps"]["author-missing-sops"]
            self.assertEqual(step["meaning"], "gaps-left-for-human", step)
            self.assertNotEqual(rep["status"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
