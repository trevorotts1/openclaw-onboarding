#!/usr/bin/env python3
"""Dec 20 (E.R. Spaulding box): consolidate_homes renames finance-legal/billing -> billing-finance and
legal-compliance -> legal, and the top-level department symlinks dangled. Placeholder bodies only.
Run: python3 -I tests/unit/dec20-dangling-dept-links.test.py
"""
import importlib.util, json, os, sys, tempfile, types, unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
_s = importlib.util.spec_from_file_location("cer", SCRIPTS / "core_ceo_repair.py")
CER = importlib.util.module_from_spec(_s); _s.loader.exec_module(CER)
_c = importlib.util.spec_from_file_location("conv", SCRIPTS / "core-company-convert.py")
CONV = importlib.util.module_from_spec(_c); _c.loader.exec_module(CONV)
_f = importlib.util.spec_from_file_location("f4", Path(__file__).resolve().parent / "fable-f4-ready-check.test.py")
F4 = importlib.util.module_from_spec(_f); _f.loader.exec_module(F4)


class DanglingDeptLinks(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.d = self.root / "workspace" / "departments"
        for old in ("billing", "legal-compliance"):
            (self.d / "finance-legal" / old / "sops").mkdir(parents=True)
            (self.d / "finance-legal" / old / "sops" / "x.md").write_text("placeholder %s\n" % old)
            os.symlink("finance-legal/" + old, self.d / old)  # relative, like the box
        os.symlink(str(self.d / "finance-legal" / "billing" / "sops"), self.root / "workspace" / "abs-link")

    def test_rename_repoints_every_link_and_records_it(self):
        self.assertEqual(CER.dangling_department_links(self.d), [])
        CER.consolidate_homes(self.root, self.d)
        self.assertTrue((self.d / "finance-legal" / "billing-finance").is_dir())
        self.assertEqual(CER.dangling_department_links(self.d), [])
        self.assertEqual((self.d / "billing" / "sops" / "x.md").read_text(), "placeholder billing\n")
        self.assertEqual(os.readlink(self.d / "billing"), "finance-legal/billing-finance")
        self.assertEqual(os.readlink(self.root / "workspace" / "abs-link"),
                         str(self.d / "finance-legal" / "billing-finance" / "sops"))
        rec = json.loads((self.root / "state" / "department-link-repoints.json").read_text())["repoints"]
        self.assertIn(str(self.d / "billing"), [r["link"] for r in rec])

    def test_check_flags_a_dangling_department_link(self):
        os.symlink("finance-legal/nowhere", self.d / "ghost")
        self.assertEqual([Path(l).name for l, _ in CER.dangling_department_links(self.d)], ["ghost"])

    # checker break-it (Dec 20): each of these failed on bdc5d6ce
    def test_stale_temp_link_never_aborts_the_rename_or_its_fold_record(self):
        os.symlink("nowhere", str(self.d / "billing") + ".repoint-tmp")  # left by a killed run
        CER.consolidate_homes(self.root, self.d)
        self.assertEqual(os.readlink(self.d / "billing"), "finance-legal/billing-finance")
        self.assertTrue((self.root / "state" / "department-fold-moves.json").is_file())

    def test_tree_outside_the_workspace_has_its_links_repointed(self):
        other = Path(tempfile.mkdtemp()) / "zero-human-company" / "departments"
        (other / "finance-legal" / "billing").mkdir(parents=True)
        (other / "finance-legal" / "billing" / "a.md").write_text("placeholder\n")
        os.symlink("finance-legal/billing", other / "billing")
        CER.consolidate_homes(self.root, [self.d, other])
        self.assertEqual(CER.dangling_department_links(other), [])
        self.assertEqual(CER.dangling_department_links(self.d), [])

    def test_absolute_link_spelled_through_another_path_is_repointed(self):
        alias = Path(tempfile.mkdtemp()) / "alias"; os.symlink(str(self.root), alias)
        CER.consolidate_homes(alias, alias / "workspace" / "departments")  # the box's root spelled another way
        self.assertTrue((self.root / "workspace" / "abs-link" / "x.md").is_file())
        self.assertEqual(CER.dangling_department_links(self.d), [])

    def test_link_to_a_differing_duplicate_file_follows_its_own_bytes(self):
        for g, body in (("leadership-planning", "one\n"), ("creative-media", "two\n")):
            (self.d / g / "presentations" / "sops").mkdir(parents=True)
            (self.d / g / "presentations" / "sops" / "s.md").write_text("placeholder %s" % body)
        os.symlink(str(self.d / "leadership-planning" / "presentations" / "sops" / "s.md"), self.root / "workspace" / "lp-s")
        CER.consolidate_homes(self.root, self.d)
        self.assertEqual((self.root / "workspace" / "lp-s").read_text(), "placeholder one\n")

    def test_converter_receipt_names_a_dangling_link(self):
        fake = types.SimpleNamespace(finish=lambda *a, **k: {"dangling_links": [(str(self.d / "ghost"), "finance-legal/nowhere")]},
                                     repair_cfg=lambda cfg, state: [])
        saved = CONV.repair, CONV._config_write, CONV.departments_trees
        CONV.repair, CONV._config_write, CONV.departments_trees = fake, (lambda box, f: None), (lambda box, st: [self.d])
        try:
            receipt = {}
            box = types.SimpleNamespace(root=self.root, cfg=lambda: {}, agents=self.root / "agents", st=lambda: {})
            CONV._repair_step(box, {}, receipt)
        finally:
            CONV.repair, CONV._config_write, CONV.departments_trees = saved
        self.assertEqual(receipt["repair"]["dangling_links"], [(str(self.d / "ghost"), "finance-legal/nowhere")])


class ReadyCheckFlagsDanglingLink(unittest.TestCase):
    setUp, tearDown, run_tool, snap, verify = (F4.ReadyCheck.setUp, F4.ReadyCheck.tearDown, F4.ReadyCheck.run_tool,
                                             F4.ReadyCheck.snap, F4.ReadyCheck.verify)

    def test_dangling_top_level_link_is_a_warning_and_a_live_one_is_not(self):
        d = self.root / "workspace" / "departments"
        (d / "finance-legal" / "legal").mkdir(parents=True, exist_ok=True)
        os.symlink("finance-legal/legal", d / "legal-live")
        before = self.snap("before.json")
        os.symlink("finance-legal/legal-compliance", d / "legal-compliance")
        rc, out = self.verify(before)
        self.assertIn("WARN dangling department link: %s -> finance-legal/legal-compliance" % (d / "legal-compliance"), out)
        self.assertNotIn("legal-live", out)


if __name__ == "__main__":
    unittest.main()
