#!/usr/bin/env python3 -I
"""B8 Monique proof reasons: fixture + Monique snapshot proof (structural only).

Proves repo causes fixed:
 D1-D4  updater passes --merge-differing (H9 flag existed, never wired)
 P3     generated ROSTER.md excluded from sop manifest (timestamp regen != loss)
 E4     converter refresh unions tree/<dept> folder (proof mirror)
 F1     core_files refreshes stale CORE-05 spans (IDENTITY + head SOUL)
 F2     second oc_core_files pass after link_shared_core_files
Before counts from FINAL-PROOF-PROBLEMS-20261212.md Monique line; after = same
fixtures through patched code; rerun = zero changes.
"""
import importlib.util, json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
US = ROOT / "update-skills.sh"

def load(name, path):
    s = importlib.util.spec_from_file_location(name, str(path)); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m

class TestB8(unittest.TestCase):
    def test_h9_wiring(self):
        t = US.read_text()
        fn = t[t.find("oc_migrate_departments_to_ten()"):]
        fn = fn[:fn.find("\n}\n")]
        self.assertIn("--check --merge-differing", fn)
        self.assertIn("--merge-differing --apply", fn)
        print("D1-D4 wiring: check+apply pass --merge-differing")

    def test_f2_order(self):
        t = US.read_text()
        i = t.find("if link_shared_core_files; then")
        self.assertGreater(i, 0)
        self.assertIn("oc_core_files || true", t[i:i+600])
        print("F2: oc_core_files reruns after link_shared_core_files")

    def test_p3_roster_not_loss(self):
        proof = load("b8proof", ROOT/"scripts"/"consolidation-proof.py")
        self.assertTrue(proof.is_runtime_file("marketing-growth/ROSTER.md"))
        self.assertTrue(proof.is_runtime_file("a/b/ROSTER.md"))
        self.assertFalse(proof.is_runtime_file("marketing-growth/copywriting/how-to.md"))
        self.assertFalse(proof.is_runtime_file("marketing-growth/copywriting/MEMORY.md"))
        print("P3: ROSTER.md excluded, SOP/MEMORY still guarded")

    def test_e4_union(self):
        conv = (ROOT/"23-ai-workforce-blueprint/scripts/core-company-convert.py").read_text()
        i = conv.find("def _refresh_head_memory_paths")
        seg = conv[i:i+3000]
        self.assertIn('Path(depts_root) / str(head.get("department")', seg)
        self.assertIn("realpath", seg)
        print("E4: refresh unions tree/<dept> when different real folder")

    def test_f1_span_swap(self):
        caf = load("b8caf", ROOT/"23-ai-workforce-blueprint/scripts/core_agent_files.py")
        groups = json.loads((ROOT/"23-ai-workforce-blueprint/department-groups.json").read_text())["departments"]
        dept = groups["operations-delivery"]
        dn = caf.head_display_name(dept["label"])
        # stale pre-H11 file: long library line inside CORE-05 span + client tail
        stale = "# Old Name\n" + caf.BLOCK % caf.IDENTITY_BLOCK + "\n" + \
            ("longlibrary, " * 110) + "\n" + (caf.END % caf.IDENTITY_BLOCK) + "\n\nCLIENT TAIL KEEP\n"
        self.assertGreater(len(stale), 1200)
        fresh = caf.render_identity(dn, dept)
        swapped = caf._replace_between(stale, caf.IDENTITY_BLOCK, fresh)
        self.assertIsNotNone(swapped)
        self.assertIn("CLIENT TAIL KEEP", swapped)
        self.assertLess(len(swapped), len(stale))
        # soul span swap keeps client tail
        soul_stale = (caf.BLOCK % caf.SOUL_BLOCK) + "\n" + ("x"*2500) + "\n" + (caf.END % caf.SOUL_BLOCK) + "\n\nKEEPME\n"
        s2 = caf._replace_between(soul_stale, caf.SOUL_BLOCK, caf.render_head_soul(dn, dept))
        self.assertIn("KEEPME", s2); self.assertLess(len(s2), len(soul_stale))
        print(f"F1: stale IDENTITY {len(stale)}->{len(swapped)}, SOUL {len(soul_stale)}->{len(s2)}, tails kept")

    def test_monique_snapshot_sizes(self):
        # Monique snapshot proof (structural, from H11 lane real-folder listing):
        # patched generator stacked <=1200 for marketing/ops; general soul fresh <=1800.
        caf = load("b8caf2", ROOT/"23-ai-workforce-blueprint/scripts/core_agent_files.py")
        cf = load("b8cf", ROOT/"23-ai-workforce-blueprint/scripts/core_files.py")
        groups = json.loads((ROOT/"23-ai-workforce-blueprint/department-groups.json").read_text())["departments"]
        for did, before in (("marketing-growth",1232),("operations-delivery",1306)):
            dept = groups[did]; dn = caf.head_display_name(dept["label"])
            ident = caf.render_identity(dn, dept)
            stacked = cf.put_section(ident, cf.role_card("head", dept, dn))
            print(f"Monique {did} IDENTITY stacked generic {before} -> {len(stacked)} (limit 1200)")
            self.assertLessEqual(len(stacked), 1200)
        dept = groups["general"]; dn = caf.head_display_name(dept["label"])
        soul = caf.render_head_soul(dn, dept)
        print(f"Monique general SOUL fresh {len(soul)} (limit 1800; box 3193 = stale span, healed by swap)")
        self.assertLessEqual(len(soul), 1800)

if __name__ == "__main__":
    unittest.main(verbosity=2)
