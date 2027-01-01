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
    tool_prefixes = tuple(getattr(sop, name, fallback) for name, fallback in (
        ("RECEIPT_NAME", ".sop-files-move.receipt.json"),
        ("MANIFEST_PREFIX", ".sop-files-manifest."),
        ("STASH_PREFIX", ".sop-files-stash.")))
    out = {}
    root = pathlib.Path(root)
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if rel.split("/")[0].startswith(tool_prefixes):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        out[rel] = sha(path)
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


class TestReviewFindings(Base):
    """The five WS12 review findings: each reproduces the reviewer's own probe."""

    def test_r1_a_shipped_specialty_folder_is_never_a_custom_department(self):
        # Findings 1: department_ids() lived on another module, so every folder
        # looked custom. A capitalized shipped name must still be seen.
        self.write("Presentations/deck.md", "### SOP 1\nd\n")
        self.write("Sales/s.md", "### SOP 1\ns\n")
        self.write("social_media/x.md", "### SOP 1\nx\n")
        self.write("creative-media/ok.md", "### SOP 1\nok\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("WOULD MOVE Presentations/deck.md -> creative-media/Presentations/deck.md", out)
        self.assertIn("sales-partnerships/", out)
        self.assertIn("marketing-growth/", out)
        self.assertIn("in_home=1 to_move=3 unknown_home=0", out)

    def test_r2_general_does_not_hide_a_straggler(self):
        # Finding 2: a file under general/ was counted in_home.
        self.write("general/billing-runbook.md", "### SOP 1\nb\n")
        self.write("creative-media/ok.md", "### SOP 1\nok\n")
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("UNKNOWN-HOME general/billing-runbook.md", out)
        rc, out = self.apply()
        self.assertEqual(rc, 1, out)
        self.assertFalse((self.root / "general/billing-runbook.md").is_symlink())

    def test_r3_a_worker_file_at_the_old_path_is_kept(self):
        # Finding 3: _undo overwrote a real file that appeared during the run.
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.write("video/two.md", "### SOP 1\nbeta\n")
        real_move = sop._move_with_link
        state = {"n": 0}

        def move_then_write(src, dst):
            real_move(src, dst)
            state["n"] += 1
            if state["n"] == 1:
                os.unlink(src)
                pathlib.Path(src).write_text("### SOP 1\nworker wrote this\n", encoding="utf-8")

        real_manifest = sop.manifest_rows

        def corrupt_second(tree):
            rows = real_manifest(tree)
            target = self.root / "creative-media/video/two.md"
            if target.is_file():
                target.write_text("### SOP 1\nCORRUPTED\n", encoding="utf-8")
            return rows

        with mock.patch.object(sop, "_move_with_link", side_effect=move_then_write), \
                mock.patch.object(sop, "manifest_rows", side_effect=corrupt_second):
            rc, out = self.apply()
        self.assertEqual(rc, 2, out)
        kept = self.root / "graphics/one.md"
        self.assertTrue(kept.is_file() and not kept.is_symlink(), "the worker's file must be kept")
        self.assertIn("worker wrote this", kept.read_text(encoding="utf-8"))
        self.assertTrue((self.root / "graphics/one.md.restored").is_file(),
                        "the moved original is restored beside it")

    def test_r4_a_byte_changed_mid_move_is_restored_from_the_stash(self):
        # Finding 4: the corrupt bytes were moved back; the original existed nowhere.
        self.write("podcast/three.md", "### SOP 1\noriginal\n")
        before = tree_files(self.root)["podcast/three.md"]
        real_move = sop._move_with_link

        def move_then_corrupt(src, dst):
            real_move(src, dst)
            pathlib.Path(dst).write_text("### SOP 1\nCHANGED\n", encoding="utf-8")

        with mock.patch.object(sop, "_move_with_link", side_effect=move_then_corrupt):
            rc, out = self.apply()
        self.assertEqual(rc, 2, out)
        self.assertEqual(tree_files(self.root)["podcast/three.md"], before,
                         "the pre-run bytes must exist again at the original path")

    def test_r5_rollback_undoes_every_run_not_only_the_last(self):
        # Finding 5: the receipt was replaced on every apply.
        self.write("graphics/one.md", "### SOP 1\na\n")
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.write("video/two.md", "### SOP 1\nb\n")
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(len(receipt["runs"]), 2, "both runs must be in the receipt")
        self.assertEqual(len(receipt["moved"]), 2)

        rc, out = self.run_mode("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / "graphics/one.md").is_symlink(),
                         "run 1's move must be undone too")
        self.assertFalse((self.root / "video/two.md").is_symlink())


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


class TestCarryStore(Base):
    def test_z10_d3_files_inside_carry_store_are_never_moved(self):
        # Z10 D3: step 3 must never read/move inside a carry store; the
        # converter owns the drain and leaves no blocking symlink behind.
        self.write("r1-carry/dept-product-development/how-to.md", "### SOP 9.1\ncarry\n")
        self.write("graphics/keep.md", "### SOP 1\nfine\n")
        before = tree_files(self.root)
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertNotIn("r1-carry/dept-product-development/how-to.md", out.split("MOVED")[-1] if "MOVED" in out else "")
        self.assertFalse((self.root / "r1-carry/dept-product-development/how-to.md").is_symlink())
        self.assertEqual(tree_files(self.root)["r1-carry/dept-product-development/how-to.md"],
                         before["r1-carry/dept-product-development/how-to.md"])

    def test_z10_d4_mixed_case_carry_name_matches_gate_spelling(self):
        # Z10 D4: R1-Carry is the same store (gate folds case); sop must agree.
        self.write("R1-Carry/dept-video/how-to.md", "### SOP 1\ncarry\n")
        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        self.assertFalse((self.root / "R1-Carry/dept-video/how-to.md").is_symlink())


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


class TestShippedSpellings(Base):
    """F1+F2: the checker sees the ten departments, their alias spellings, a
    general tree, and files whose container is not their home. These fail on
    the shipped build (its department_ids is always []), pass after the fix."""

    def test_f1_alias_spellings_of_specialty_folders_move(self):
        for name in ("Presentations/deck.md", "Sales/pitch.md", "social_media/post.md",
                     "dept-sales/rep.md", "misc-docs/notes.md", "creative-media/ok.md"):
            self.write(name, "### SOP 1\nbody of %s\n" % name)
        rc, out = self.check()
        self.assertIn("WOULD MOVE Presentations/deck.md -> creative-media/Presentations/deck.md", out)
        self.assertIn("WOULD MOVE Sales/pitch.md -> sales-partnerships/Sales/pitch.md", out)
        self.assertIn("WOULD MOVE social_media/post.md -> marketing-growth/social_media/post.md", out)
        self.assertIn("WOULD MOVE dept-sales/rep.md -> sales-partnerships/dept-sales/rep.md", out)
        self.assertNotIn("misc-docs", out, "a client's own folder is custom: never moved, never flagged")
        self.assertIn("in_home=2", out)

    def test_f2_general_tree_files_are_seen(self):
        self.write("general/billing-runbook.md", "### SOP 1\nrunbook\n")
        self.write("creative-media/ok.md", "### SOP 1\nfine\n")
        rc, out = self.check()
        self.assertIn("UNKNOWN-HOME general/billing-runbook.md", out)
        self.assertIn("unknown_home=1", out)
        self.assertEqual(rc, 1)

    def test_f2_general_file_of_another_specialty_moves(self):
        self.write("general/graphics/one.md", "### SOP 1\nbody\n")
        rc, out = self.check()
        self.assertIn("WOULD MOVE general/graphics/one.md", out,
                      "the general tree is real, but the file inside it is a straggler")

    def test_f2_file_in_wrong_department_moves(self):
        self.write("quality-reliability/bugs/sop-uptime-graphics.md", "### SOP 1\nbody\n")
        rc, out = self.check()
        self.assertIn("WOULD MOVE quality-reliability/bugs/sop-uptime-graphics.md", out)


class TestUndoKeepsClientWrites(Base):
    """F3+F4: the undo destroys nothing and restores pre-run bytes on disk.

    h2's mock cannot see a real mid-run write; these tests make the real one
    on the real disk (through the very move the tool performs)."""

    def _apply_with(self, after_move, hook_real):
        real_move = sop._move_with_link

        def hooked(src, dst):
            real_move(src, dst)
            after_move(src, dst)

        sop._move_with_link = hooked
        try:
            return self.apply()
        finally:
            sop._move_with_link = real_move

    def test_f3_a_real_file_written_mid_run_is_kept(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.write("video/two.md", "### SOP 1\nbeta\n")
        before = tree_files(self.root)
        moved = {"n": 0}
        real = sop._move_with_link

        def client_write(src, dst):
            moved["n"] += 1
            if moved["n"] == 1:
                pathlib.Path(src).unlink()
                pathlib.Path(src).write_text("### SOP 1\nCLIENT WORK\n", encoding="utf-8")

        rc, out = self._apply_with(client_write, real)
        self.assertEqual(rc, 2, "the proof must refuse; got %d\n%s" % (rc, out))
        new_file = self.root / "graphics/one.md"
        self.assertTrue(new_file.is_file(), "the client's file must survive")
        self.assertIn("CLIENT WORK", new_file.read_text(encoding="utf-8"))
        self.assertTrue((self.root / "graphics/one.md.sop-files-restored").is_file(),
                        "the moved file comes back beside it")
        self.assertEqual(tree_files(self.root)["video/two.md"], before["video/two.md"])
        rc, out = self.check()
        self.assertEqual(rc, 1, "the stragglers are still stragglers after a refusal")

    def test_f4_a_real_byte_change_is_caught_and_the_pre_run_bytes_come_back(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.write("video/two.md", "### SOP 1\nbeta\n")
        self.write("podcast/three.md", "### SOP 1\nbody of podcast/three.md\n")
        before = tree_files(self.root)
        moved = {"n": 0}

        def corrupt(src, dst):
            moved["n"] += 1
            if moved["n"] == 2:
                data = bytearray(pathlib.Path(dst).read_bytes())
                for i, b in enumerate(data):
                    if b == ord("b"):
                        data[i] = ord("B")
                        break
                pathlib.Path(dst).write_bytes(bytes(data))

        rc, out = self._apply_with(corrupt, sop._move_with_link)
        self.assertEqual(rc, 2, out)
        self.assertIn("MISMATCH", out)
        self.assertEqual(tree_files(self.root), before,
                         "every byte is back, the changed new-path file is gone")
        for rel in before:
            self.assertFalse((self.root / rel).is_symlink())

    def test_refused_run_leaves_no_tool_artifacts(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")

        def corrupt(src, dst):
            pathlib.Path(dst).write_text("### SOP 1\nCHANGED\n", encoding="utf-8")

        rc, out = self._apply_with(corrupt, sop._move_with_link)
        self.assertEqual(rc, 2, out)
        self.assertEqual(sorted(p.name for p in self.root.rglob(".sop-files-*")),
                         [], "a refused run leaves nothing of the tool in the tree")


class TestReceiptMerge(Base):
    """F5: a second run carries every still-standing move of the first; the
    rollback of the receipt refuses to exit 0 while any of them stands."""

    def test_f5_second_run_receipt_holds_both_runs(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.apply()
        self.write("video/two.md", "### SOP 1\nbeta\n")
        self.apply()
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        rows = [r["path_before"] for r in receipt["moved"]]
        self.assertIn("graphics/one.md", rows, "run 1's move is still in the receipt")
        self.assertIn("video/two.md", rows)
        self.assertEqual(len(receipt.get("runs") or []), 2)

    def test_f5_rollback_refuses_a_tampered_second_run(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.apply()
        self.write("video/two.md", "### SOP 1\nbeta\n")
        self.apply()
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        tampered = [r["path_after"] for r in receipt["moved"]
                    if r["path_before"] == "video/two.md"][0]
        (self.root / tampered).write_text("### SOP 1\nTAMPERED\n", encoding="utf-8")
        rc, out = self.run_mode("--rollback")
        self.assertEqual(rc, 2, out)

    def test_f5_stale_moves_are_not_carried_after_a_real_rollback(self):
        self.write("graphics/one.md", "### SOP 1\nalpha\n")
        self.apply()
        rc, out = self.run_mode("--rollback")
        self.assertEqual(rc, 0, out)
        self.write("video/two.md", "### SOP 1\nbeta\n")
        self.apply()
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        rows = [r["path_before"] for r in receipt["moved"]]
        self.assertEqual(sorted(rows), ["graphics/one.md", "video/two.md"],
                         "each standing move is in the receipt exactly once")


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


class TestOwnerHomeMap(Base):
    """N7: the owner home map (<tree>/.sop-files-home.json) gives a loose
    client SOP file a home; anything it does not name is still never guessed."""

    def write_map(self, mapping):
        (self.root / sop.HOME_MAP_NAME).write_text(json.dumps(mapping), encoding="utf-8")

    def test_n7_loose_client_library_moves_to_stewardship_home(self):
        self.write("client-library.md", "### SOP 1\nclient library body\n")
        self.write_map({"client-library.md": "stewardship"})
        before = tree_files(self.root)

        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("WOULD MOVE client-library.md -> leadership-planning/client-library.md", out)
        self.assertIn("SOP-FILES: total=1 in_home=0 to_move=1 unknown_home=0", out)

        rc, out = self.apply()
        self.assertEqual(rc, 0, out)
        old = self.root / "client-library.md"
        new = self.root / sop.STEWARDSHIP_HOME / "client-library.md"
        self.assertTrue(old.is_symlink(), "the old path keeps a link")
        self.assertTrue(new.is_file() and not new.is_symlink(), "the real file is in the home")
        self.assertEqual(os.path.realpath(old), os.path.realpath(new))
        self.assertEqual(sha(new), before["client-library.md"], "hash equal")
        receipt = json.loads((self.root / sop.RECEIPT_NAME).read_text(encoding="utf-8"))
        self.assertEqual(receipt["moved"][0]["path_after"], "leadership-planning/client-library.md")

        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("to_move=0 unknown_home=0", out)

    def test_n7_map_names_a_department_and_nothing_else_moves(self):
        self.write("loose-a.md", "### SOP 1\na\n")
        self.write("general/loose-b.md", "### SOP 1\nb\n")
        self.write("unmapped.md", "### SOP 1\nno home\n")
        self.write_map({"loose-a.md": "sales-partnerships",
                        "general/loose-b.md": "customer-success"})
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("WOULD MOVE loose-a.md -> sales-partnerships/loose-a.md", out)
        self.assertIn("WOULD MOVE general/loose-b.md -> customer-success/general/loose-b.md", out)
        self.assertIn("UNKNOWN-HOME unmapped.md", out)
        self.assertIn("to_move=2 unknown_home=1", out)

    def test_n7_bad_or_symlinked_map_never_guesses(self):
        self.write("client-library.md", "### SOP 1\nbody\n")
        self.write_map({"client-library.md": "not-a-department"})
        rc, out = self.check()
        self.assertEqual(rc, 1, out)
        self.assertIn("UNKNOWN-HOME client-library.md", out)
        self.assertIn("HOME-MAP warning: ignored entry 'client-library.md'", out)

        outside = pathlib.Path(self.tmp.name) / "elsewhere.json"
        outside.write_text(json.dumps({"client-library.md": "stewardship"}), encoding="utf-8")
        (self.root / sop.HOME_MAP_NAME).unlink()
        os.symlink(str(outside), str(self.root / sop.HOME_MAP_NAME))
        rc, out = self.check()
        self.assertIn("UNKNOWN-HOME client-library.md", out, "a symlinked map is not followed")
        self.assertEqual(rc, 1)

    def test_n7_map_move_never_overwrites_a_different_file_at_home(self):
        self.write("client-library.md", "### SOP 1\nLOOSE\n")
        self.write("leadership-planning/client-library.md", "### SOP 1\nDIFFERENT\n")
        self.write_map({"client-library.md": "stewardship"})
        loose_before = sha(self.root / "client-library.md")
        rc, out = self.apply()
        self.assertEqual(rc, 2, "a genuine clash at home still refuses\n" + out)
        self.assertFalse((self.root / "client-library.md").is_symlink())
        self.assertEqual(sha(self.root / "client-library.md"), loose_before)
        self.assertIn("DIFFERENT", (self.root / "leadership-planning/client-library.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
