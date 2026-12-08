#!/usr/bin/env python3
"""WS12: sop_files_home.py and the sop-files-home guard, h1 to h7.

Runs on sandbox departments trees built in a TemporaryDirectory; nothing here
touches a real box, a real gateway or a client tree.

    python3 -B 23-ai-workforce-blueprint/scripts/test_sop_files_home.py

h1  three stragglers end with zero, three links, three receipt rows, equal hashes
h2  one byte changed during the move is caught and every move is undone
h3  a file in a custom department is never moved
h4  a file with no known home is reported and left untouched
h5  a second run moves nothing
h6  rollback restores the before manifest exactly
h7  the guard fails on a checkout with one shipped procedure outside
    department-groups/ and passes on a checkout where every one is inside
"""
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "sop_files_home.py"
GUARD = HERE.parent.parent / "scripts" / "ci" / "fast-guards.d" / "sop-files-home.sh"

spec = importlib.util.spec_from_file_location("sop_files_home_under_test", str(SCRIPT))
sop = importlib.util.module_from_spec(spec)
sys.modules["sop_files_home_under_test"] = sop
spec.loader.exec_module(sop)


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def tree_files(root):
    """{tree-relative real path: sha256} for every real file (links skipped)."""
    out = {}
    root = pathlib.Path(root)
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name == sop.RECEIPT_NAME or path.name.startswith(sop.MANIFEST_PREFIX):
            continue
        out[str(path.relative_to(root))] = sha(path)
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "departments"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_mode(self, *args):
        """(rc, output) for one in-process run of the tool."""
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = sop.main(["--departments", str(self.root)] + list(args))
        return rc, buf.getvalue()

    def apply(self):
        return self.run_mode("--apply")

    def check(self):
        return self.run_mode("--check")


class TestStragglersMove(Base):
    def test_h1_three_stragglers_become_links_with_receipt_rows(self):
        for name in ("graphics/one.md", "video/two.md", "podcast/three.md"):
            self.write(name, "### SOP 1\nbody of %s\n" % name)
        before = tree_files(self.root)

        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertEqual(out.count("WOULD MOVE "), 3, out)
        self.assertIn("SOP-FILES: total=3 in_home=0 to_move=3 unknown_home=0", out)

        rc, out = self.apply()
        self.assertEqual(rc, 0, out)

        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        moved = receipt["moved"]
        self.assertEqual(len(moved), 3, receipt)
        for row in moved:
            old = self.root / row["path_before"]
            new = self.root / row["path_after"]
            self.assertTrue(old.is_symlink(), "%s must be a link" % old)
            self.assertTrue(new.is_file() and not new.is_symlink(), "%s must be real" % new)
            self.assertEqual(os.path.realpath(old), os.path.realpath(new))
            self.assertEqual(row["sha256"], before[row["path_before"]])
            self.assertEqual(sha(new), before[row["path_before"]])
            self.assertIn(row["path_after"], ("creative-media/graphics/one.md",
                                              "creative-media/video/two.md",
                                              "creative-media/podcast/three.md"))

        # the check now has nothing to move
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("to_move=0 unknown_home=0", out)


class TestByteChangeCaught(Base):
    def test_h2_a_changed_byte_is_caught_and_every_move_is_undone(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.write("video/two.md", "### SOP 1\nbeta\n")
        before = tree_files(self.root)

        real_sha = sop.sha256_file
        calls = {"n": 0}

        def lying(path):
            """Return a wrong digest for the SECOND post-move proof read."""
            calls["n"] += 1
            if calls["n"] == 2:
                return "0" * 64
            return real_sha(path)

        with mock.patch.object(sop, "sha256_file", side_effect=lying):
            rc, out = self.apply()

        self.assertEqual(rc, 2, "a changed byte must refuse; got rc=%d\n%s" % (rc, out))
        self.assertIn("MISMATCH", out)
        self.assertIn("put back", out)
        # every move of the run is undone: real files back where they were
        self.assertEqual(tree_files(self.root), before)
        for rel in before:
            self.assertFalse((self.root / rel).is_symlink(), "%s must be real again" % rel)
        self.assertFalse((self.root / sop.RECEIPT_NAME).exists(),
                         "a refused run writes no receipt")


class TestCustomDepartment(Base):
    def test_h3_a_custom_departments_file_is_never_moved(self):
        self.write("clientco/roles/our-SOP-thing.md", "### SOP 1\nclient text\n")
        self.write("clientco/plain.md", "client text, no heading\n")
        before = tree_files(self.root)

        rc, out = self.check()
        self.assertEqual(rc, 0, "a custom department alone means nothing to move\n" + out)
        self.assertIn("SOP-FILES: total=1 in_home=1 to_move=0 unknown_home=0", out)

        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertEqual(tree_files(self.root), before)
        self.assertFalse((self.root / sop.RECEIPT_NAME).exists())

    def test_h3_owner_procedures_are_never_moved(self):
        self.write(sop.OWNER_PROCEDURE, "### SOP 1\nowner procedure\n")
        self.write("graphics/keep.md", "### SOP 1\nfine to move\n")
        before = tree_files(self.root)
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertIn(sop.OWNER_PROCEDURE, tree_files(self.root),
                      "the owner procedure stays at the top of the tree")
        self.assertFalse((self.root / sop.OWNER_PROCEDURE).is_symlink())
        self.assertEqual(tree_files(self.root)[sop.OWNER_PROCEDURE],
                         before[sop.OWNER_PROCEDURE])


class TestUnknownHome(Base):
    def test_h4_a_file_with_no_known_home_is_reported_and_untouched(self):
        self.write("mystery-thing.md", "### SOP 1\nnobody knows where this goes\n")
        self.write("graphics/one.md", "### SOP 1\nknown\n")
        before = tree_files(self.root)

        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("UNKNOWN-HOME mystery-thing.md", out)
        self.assertIn("to_move=1 unknown_home=1", out)

        rc, out = self.apply()
        self.assertEqual(rc, 1, "unknown homes remain after apply\n" + out)
        self.assertIn("UNKNOWN-HOME mystery-thing.md", out)
        self.assertFalse((self.root / "mystery-thing.md").is_symlink())
        self.assertEqual(sha(self.root / "mystery-thing.md"),
                         before["mystery-thing.md"])


class TestSecondRun(Base):
    def test_h5_a_second_run_moves_nothing(self):
        self.write("graphics/one.md", "### SOP 1\nbody\n")
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        after_first = tree_files(self.root)

        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertIn("moved=0", out)
        self.assertEqual(tree_files(self.root), after_first)


class TestRollback(Base):
    def test_h6_rollback_restores_the_before_manifest_exactly(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.write("video/two.md", "### SOP 1\nbeta\n")
        self.write("clientco/mine.md", "### SOP 1\ncustom\n")
        before = tree_files(self.root)

        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertNotEqual(tree_files(self.root), before, "the run must have moved something")

        rc, out = self.run_mode("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertEqual(tree_files(self.root), before,
                         "rollback must restore every byte to the before manifest")
        for rel in before:
            self.assertFalse((self.root / rel).is_symlink(), "%s must be real again" % rel)

    def test_h6_rollback_refuses_a_tampered_tree(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        moved_to = self.root / receipt["moved"][0]["path_after"]
        moved_to.write_text("### SOP 1\nTAMPERED\n", encoding="utf-8")

        rc, out = self.run_mode("--rollback")
        self.assertEqual(rc, 2, "a tampered tree must refuse a rollback\n" + out)
        self.assertIn("BYTES", out)


class TestPlacement(unittest.TestCase):
    """h7: a shipped procedure outside department-groups/ is named and fails."""

    SHIPPED = "23-ai-workforce-blueprint/department-groups/creative-media/one.md"
    LOOSE = "23-ai-workforce-blueprint/templates/role-library/creative-media/one.md"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name) / "repo"
        dg = self.repo / "23-ai-workforce-blueprint/department-groups/creative-media"
        dg.mkdir(parents=True)
        (dg / "one.md").write_text("### SOP 1\nbody\n", encoding="utf-8")
        # A file reached through a link in a shipped scope, as the real checkout
        # has: the old path is a relative link onto the department-groups file.
        template = self.repo / "23-ai-workforce-blueprint/templates/role-library/creative-media"
        template.mkdir(parents=True)
        (template / "one.md").symlink_to(
            "../../../department-groups/creative-media/one.md")

    def tearDown(self):
        self.tmp.cleanup()

    def run_placement(self):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = sop.main(["--placement-check", "--repo", str(self.repo)])
        return rc, buf.getvalue()

    def test_h7_a_misplaced_shipped_procedure_is_named_and_fails(self):
        rc, out = self.run_placement()
        self.assertEqual(rc, 0, "a checkout whose old path is a link must pass:\n" + out)
        self.assertIn("checked=1 outside=0", out,
                      "the link is counted once, at its real path inside department-groups")

        # The real bytes move to the OLD path: now nothing is under department-groups.
        (self.repo / self.SHIPPED).unlink()
        loose = self.repo / self.LOOSE
        if loose.is_symlink():
            loose.unlink()
        loose.write_text("### SOP 1\nbody\n", encoding="utf-8")

        rc, out = self.run_placement()
        self.assertEqual(rc, 1, "a misplaced procedure file must fail:\n" + out)
        self.assertIn("OUTSIDE-DEPARTMENT-GROUPS " + self.LOOSE, out)
        self.assertIn("checked=1 outside=1", out)

    def test_h7_the_guard_itself_fails_on_the_misplaced_file(self):
        # The guard runs the zero-loss gate, the alias check and this rule; here
        # only the rule is proved, through the very command the guard calls.
        (self.repo / self.SHIPPED).unlink()
        loose = self.repo / self.LOOSE
        if loose.is_symlink():
            loose.unlink()
        loose.write_text("### SOP 1\nbody\n", encoding="utf-8")
        proc = subprocess.run([sys.executable, "-I", str(SCRIPT), "--placement-check",
                               "--repo", str(self.repo)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn("OUTSIDE-DEPARTMENT-GROUPS", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
