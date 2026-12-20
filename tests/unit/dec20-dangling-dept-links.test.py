#!/usr/bin/env python3
"""Dec 20 (E.R. Spaulding box): consolidate_homes renames finance-legal/billing -> billing-finance and
legal-compliance -> legal, and the top-level department symlinks dangled. Placeholder bodies only.
Run: python3 -I tests/unit/dec20-dangling-dept-links.test.py
"""
import importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "23-ai-workforce-blueprint" / "scripts"
sys.path.insert(0, str(SCRIPTS))
_s = importlib.util.spec_from_file_location("cer", SCRIPTS / "core_ceo_repair.py")
CER = importlib.util.module_from_spec(_s); _s.loader.exec_module(CER)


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


if __name__ == "__main__":
    unittest.main()
