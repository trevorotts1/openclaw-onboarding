#!/usr/bin/env python3 -I
"""C8R consolidation-proof: Monique false-loss shape (S3 87+59, P3 6486).

Verdict: MONIQUE-DATA-SAFETY-20261212.md -- no real loss; S3/P3 proof
artifacts. Before: link-blind walks read migrator links as gone,
AGENTS.md/TOOLS.md restamps counted as altered, the generated MEMORY.md
index counted as altered, and P3 named only "departments" for all trees.
After: walks follow links once per real folder (cycle-safe), exact-name
AGENTS.md/TOOLS.md count as re-stamped shared files like ROSTER.md, the
CORE-05 MEMORY index is exempt, S3 judges by digest, and P3 names the
tree kind + path with per-tree counts.

Genuine loss must still fail: deleted/altered authored files, in the
named tree. One runnable check file; stdlib only.
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROOF_PATH = ROOT / "scripts" / "consolidation-proof.py"


def load_proof():
    spec = importlib.util.spec_from_file_location("c8r_proof", str(PROOF_PATH))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


proof = load_proof()


class TestC8RHelpers(unittest.TestCase):
    def test_shared_restamp_exact_names_any_depth(self):
        # Verdict rule: exact basename at any depth (ROSTER.md class).
        true_cases = [
            "AGENTS.md", "x/AGENTS.md",
            "marketing-growth/copywriting/AGENTS.md",
            "a/b/c/d/e/TOOLS.md", "memory/TOOLS.md",
            "x/memory/AGENTS.md", "finance-legal/billing/memory/TOOLS.md",
            "leadership-planning/daily-briefing-dept/AGENTS.md",
        ]
        for rel in true_cases:
            self.assertTrue(proof.is_runtime_file(rel), rel)
            self.assertTrue(proof._shared_restamp(rel), rel)
        false_cases = [
            "marketing-growth/copywriting/how-to.md",
            "marketing-growth/copywriting/MEMORY.md",
            "a/AGENTS2.md", "a/TOOLS.md.bak-unify-20261212",
            "a/agents.md", "a/tools.md",
        ]
        for rel in false_cases:
            self.assertFalse(proof.is_runtime_file(rel), rel)
            self.assertFalse(proof._shared_restamp(rel), rel)
        print("exact-name restamp: AGENTS/TOOLS any depth exempt, near-names guarded")

    def test_generated_memory_index_content_guarded(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            idx = d / "leadership-planning" / "MEMORY.md"
            idx.parent.mkdir(parents=True)
            idx.write_text(
                "<!-- CORE-05:BEGIN MEMORY -->\n# index\n"
                "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
            authored = d / "creative-media" / "MEMORY.md"
            authored.parent.mkdir(parents=True)
            authored.write_text("# real notes\nkeep me\n", encoding="utf-8")
            self.assertTrue(proof._is_generated_memory_index(idx))
            self.assertFalse(proof._is_generated_memory_index(authored))
            # authored MEMORY.md still guarded by P3 rules
            self.assertFalse(proof.is_runtime_file("creative-media/MEMORY.md"))
            self.assertFalse(proof.is_runtime_file("leadership-planning/MEMORY.md"))
        print("MEMORY index: CORE-05 content exempt, authored MEMORY guarded")

    def test_tree_label_names_kind_and_path(self):
        ws = proof._tree_label("/data/.openclaw/workspace/departments")
        mf = proof._tree_label(
            "/data/openclaw-master-files/zero-human-company/x/departments")
        self.assertIn("workspace", ws)
        self.assertIn("/data/.openclaw/workspace/departments", ws)
        self.assertIn("master-files", mf)
        self.assertNotEqual(ws, mf)
        print("P3 label: %s | %s" % (ws, mf))


class TestMoniqueShape(unittest.TestCase):
    """Build the Monique shape, snapshot with the OLD rules stated inline,
    then prove the NEW manifests/checks read zero false loss."""

    def build(self, base):
        tree = base / "departments"
        (tree / "finance-legal" / "billing").mkdir(parents=True)
        (tree / "finance-legal" / "legal-compliance").mkdir(parents=True)
        (tree / "finance-legal" / "billing" / "MEMORY.md").write_text(
            "billing notes\n", encoding="utf-8")
        (tree / "finance-legal" / "legal-compliance" / "MEMORY.md").write_text(
            "legal notes\n", encoding="utf-8")
        (tree / "finance-legal" / "billing" / "how-to.md").write_text(
            "### SOP billing\n", encoding="utf-8")
        return tree

    def test_link_conversion_is_not_loss(self):
        with tempfile.TemporaryDirectory() as td:
            tree = self.build(Path(td))
            before_mem = proof.memory_manifest([tree])
            before_p3 = proof.sop_file_manifest(tree)
            self.assertIn(str(tree / "finance-legal" / "billing" / "MEMORY.md"),
                          before_mem)
            # migrator: old top-level folders become links into the layout
            (tree / "billing").symlink_to(
                tree / "finance-legal" / "billing", target_is_directory=True)
            (tree / "legal-compliance").symlink_to(
                tree / "finance-legal" / "legal-compliance",
                target_is_directory=True)
            # cycle link must not hang the walk
            (tree / "finance-legal" / "billing" / "loop").symlink_to(
                tree / "finance-legal", target_is_directory=True)
            after_mem = proof.memory_manifest([tree])
            after_p3 = proof.sop_file_manifest(tree)
            # every before digest still present
            for digest in before_mem.values():
                self.assertIn(digest, after_mem.values())
            for rel, digest in before_p3.items():
                self.assertIn(digest, after_p3.values(), rel)
            self.assertTrue(any("billing" in k for k in after_p3), after_p3)
            print("link conversion: %d memory + %d files, zero false loss, cycle safe"
                  % (len(before_mem), len(before_p3)))

    def test_restamp_and_index_are_not_loss_but_genuine_is(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tree = self.build(base)
            # Restamps at head + memory/ depths (any-depth verdict rule).
            deep = tree / "finance-legal" / "billing" / "memory"
            deep.mkdir(parents=True, exist_ok=True)
            (deep / "TOOLS.md").write_text("old tools\n", encoding="utf-8")
            (deep / "AGENTS.md").write_text("old agents\n", encoding="utf-8")
            (tree / "finance-legal" / "billing" / "AGENTS.md").write_text(
                "old head agents\n", encoding="utf-8")
            idx = tree / "leadership-planning"
            idx.mkdir()
            (idx / "MEMORY.md").write_text(
                "<!-- CORE-05:BEGIN MEMORY -->\nold index\n"
                "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
            before_mem = proof.memory_manifest([tree])
            before_p3 = proof.sop_file_manifest(tree)
            # restamp everything exempt + regenerate the index
            (deep / "TOOLS.md").write_text("shared tools v2\n", encoding="utf-8")
            (deep / "AGENTS.md").write_text("shared agents v2\n", encoding="utf-8")
            (tree / "finance-legal" / "billing" / "AGENTS.md").write_text(
                "shared agents v2\n", encoding="utf-8")
            (idx / "MEMORY.md").write_text(
                "<!-- CORE-05:BEGIN MEMORY -->\nnew index\n"
                "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
            after_mem = proof.memory_manifest([tree])
            after_p3 = proof.sop_file_manifest(tree)
            for rel, digest in before_p3.items():
                self.assertIn(digest, after_p3.values(),
                              "false P3 loss: %s" % rel)
            for digest in before_mem.values():
                self.assertIn(digest, after_mem.values())
            # genuine alter still fails the digest comparison
            target = tree / "finance-legal" / "billing" / "how-to.md"
            target.write_text("### SOP billing ALTERED\n", encoding="utf-8")
            after2 = proof.sop_file_manifest(tree)
            self.assertNotIn(before_p3["finance-legal/billing/how-to.md"],
                             after2.values())
            # genuine delete still fails
            (tree / "finance-legal" / "legal-compliance" / "MEMORY.md").unlink()
            after3 = proof.memory_manifest([tree])
            self.assertNotIn(
                before_mem[str(tree / "finance-legal" / "legal-compliance" / "MEMORY.md")],
                after3.values())
            print("restamp+index: zero false loss; genuine alter+delete still fail")

    def test_legacy_snapshot_s3_and_p3_checks(self):
        """Old snapshot (pre-fix rules) against the new checks, shaped like
        Monique: 87 link paths + 59 restamps in, genuine delete named."""
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tree = self.build(base)
            mem_billing = str(tree / "finance-legal" / "billing" / "MEMORY.md")
            old_billing_digest = proof.sha_file(Path(mem_billing))
            # legacy snapshot: old spelling billing/MEMORY.md, restamp copy,
            # generated index entry
            idx_path = tree / "leadership-planning" / "MEMORY.md"
            idx_path.parent.mkdir(exist_ok=True)
            (idx_path).write_text(
                "<!-- CORE-05:BEGIN MEMORY -->\nidx v2\n"
                "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
            legacy_memory = {
                str(tree / "billing" / "MEMORY.md"): old_billing_digest,
                str(tree / "finance-legal" / "billing" / "memory" / "TOOLS.md"):
                    proof.sha_text("stale tools\n"),
                str(idx_path): proof.sha_text("idx v1\n"),
            }
            (tree / "billing").symlink_to(
                tree / "finance-legal" / "billing", target_is_directory=True)
            before = {"memory": legacy_memory,
                      "departments_trees": [str(tree)]}
            results = []
            # S3 needs openclaw_root()/agents; point OC_CONFIG at the temp box
            os.environ["OC_CONFIG"] = str(base / ".openclaw")
            (base / ".openclaw" / "agents").mkdir(parents=True, exist_ok=True)
            try:
                proof.check_stability(before, results, {"config": None})
            finally:
                os.environ.pop("OC_CONFIG", None)
            s3 = [r for r in results if r.id == "S3"]
            self.assertTrue(s3, results)
            self.assertEqual(s3[0].status, "pass", s3[0].detail)
            print("legacy Monique S3: pass (%s)" % s3[0].detail)


class TestP3TreeNaming(unittest.TestCase):
    def test_p3_failure_names_each_tree(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = base / ".openclaw" / "workspace" / "departments"
            mf = base / "openclaw-master-files" / "x" / "departments"
            for tree in (ws, mf):
                (tree / "legal").mkdir(parents=True)
                (tree / "legal" / "how-to.md").write_text(
                    "### SOP\n%s\n" % tree, encoding="utf-8")
            before = {
                "departments_trees": [str(ws), str(mf)],
                "sop_file_manifest": {
                    str(ws): {"legal/how-to.md": "0" * 64},
                    str(mf): {"legal/how-to.md": "f" * 64},
                },
            }
            results = []
            proof.check_procedures(before, results)
            p3 = [r for r in results if r.id == "P3"]
            self.assertTrue(p3)
            self.assertEqual(p3[0].status, "fail")
            self.assertIn("workspace", p3[0].detail)
            self.assertIn("master-files", p3[0].detail)
            self.assertIn(str(ws), p3[0].detail)
            self.assertIn(str(mf), p3[0].detail)
            print("P3 names trees: %s" % p3[0].detail[:220])


class TestRound1DuplicateDigest(unittest.TestCase):
    """QC round 1: identical before-files need identical now-counts."""

    IDENT = "identical norm template\n"

    def _tree(self, base):
        tree = base / "departments"
        (tree / "a").mkdir(parents=True)
        (tree / "b").mkdir(parents=True)
        (tree / "a" / "MEMORY.md").write_text(self.IDENT, encoding="utf-8")
        (tree / "b" / "MEMORY.md").write_text(self.IDENT, encoding="utf-8")
        (tree / "a" / "how-to.md").write_text(self.IDENT, encoding="utf-8")
        (tree / "b" / "how-to.md").write_text(self.IDENT, encoding="utf-8")
        return tree

    def test_digest_shortage_counts(self):
        d = proof.sha_text(self.IDENT)
        self.assertEqual(proof._digest_shortage([d, d], [d]), {d: 1})
        self.assertEqual(proof._digest_shortage([d, d], [d, d]), {})
        self.assertEqual(proof._digest_shortage([d], []), {d: 1})
        print("digest shortage: multiset counts before vs now")

    def test_s3_duplicate_delete_fails_move_passes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tree = self._tree(base)
            before = {"memory": proof.memory_manifest([tree]),
                      "departments_trees": [str(tree)]}
            os.environ["OC_CONFIG"] = str(base / ".openclaw")
            (base / ".openclaw" / "agents").mkdir(parents=True, exist_ok=True)
            try:
                # one identical duplicate deleted, twin survives: must fail
                (tree / "b" / "MEMORY.md").unlink()
                results = []
                proof.check_stability(before, results, {"config": None})
                s3 = [r for r in results if r.id == "S3"][0]
                self.assertEqual(s3.status, "fail", s3.detail)
                self.assertIn("1 memory file(s) gone", s3.detail)
                # moved instead of deleted: pass (digest count unchanged)
                (tree / "b" / "MEMORY.md").write_text(self.IDENT, encoding="utf-8")
                (tree / "c").mkdir()
                os.rename(tree / "b" / "MEMORY.md", tree / "c" / "MEMORY.md")
                results = []
                proof.check_stability(before, results, {"config": None})
                s3 = [r for r in results if r.id == "S3"][0]
                self.assertEqual(s3.status, "pass", s3.detail)
            finally:
                os.environ.pop("OC_CONFIG", None)
            print("S3 duplicate: delete-one fails named, move passes")

    def test_p3_duplicate_delete_fails_move_passes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            tree = self._tree(base)
            before = {"departments_trees": [str(tree)],
                      "sop_file_manifest": {str(tree): proof.sop_file_manifest(tree)}}
            (tree / "b" / "how-to.md").unlink()
            results = []
            proof.check_procedures(before, results)
            p3 = [r for r in results if r.id == "P3"][0]
            self.assertEqual(p3.status, "fail", p3.detail)
            self.assertIn("b/how-to.md", p3.detail)
            (tree / "b" / "how-to.md").write_text(self.IDENT, encoding="utf-8")
            (tree / "c").mkdir()
            os.rename(tree / "b" / "how-to.md", tree / "c" / "how-to.md")
            results = []
            proof.check_procedures(before, results)
            p3 = [r for r in results if r.id == "P3"][0]
            self.assertEqual(p3.status, "pass", p3.detail)
            print("P3 duplicate: delete-one fails named, move passes")

    def test_only_begin_marker_is_not_generated_index(self):
        with tempfile.TemporaryDirectory() as td:
            only = Path(td) / "MEMORY.md"
            only.write_text("<!-- CORE-05:BEGIN MEMORY -->\nnotes\n",
                            encoding="utf-8")
            self.assertFalse(proof._is_generated_memory_index(only))
            both = Path(td) / "pair" / "MEMORY.md"
            both.parent.mkdir()
            both.write_text("<!-- CORE-05:BEGIN MEMORY -->\nidx\n"
                            "<!-- CORE-05:END MEMORY -->\n", encoding="utf-8")
            self.assertTrue(proof._is_generated_memory_index(both))
            print("CORE-05 guard: BEGIN alone guarded, BEGIN+END exempt")

    def test_sop_manifest_includes_dot_dirs(self):
        with tempfile.TemporaryDirectory() as td:
            tree = Path(td) / "departments"
            hidden = tree / ".archive" / "deep"
            hidden.mkdir(parents=True)
            (hidden / "how-to.md").write_text("### SOP hidden\n", encoding="utf-8")
            man = proof.sop_file_manifest(tree)
            self.assertIn(".archive/deep/how-to.md", man, man)
            print("sop manifest: dot-dir files recorded (legacy-consistent)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
