#!/usr/bin/env python3
"""WF-05: migrate-departments-to-ten.py — check mode, apply, receipt, refusal."""
import importlib.util
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SCRIPT = str(HERE / "migrate-departments-to-ten.py")


def _load_migrate():
    spec = importlib.util.spec_from_file_location("migrate_departments_to_ten", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["migrate_departments_to_ten"] = module
    spec.loader.exec_module(module)
    return module


migrate = _load_migrate()


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestMigrateDepartmentsToTen(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        _write(self.root / "marketing" / "roles" / "cmo.md", "cmo\n")
        _write(self.root / "video" / "sops" / "editor.json", '{"a":1}\n')
        _write(self.root / "billing" / "roles" / "controller.md", "cf\n")
        self.log = self.base / "reindexed.log"
        self.reindex = self.base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n', encoding="utf-8")
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.receipt = self.base / "receipt.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                       shlex.quote(str(self.log))),
               "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health)),
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_default_receipt_does_not_change_the_completion_digest(self):
        # R5-MIGRATE regression: a .json receipt inside the departments root is
        # hashed by artifact_digest and would un-verify the finished build.
        import workforce_completion as wc
        before = wc.artifact_digest(self.root)
        out = subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root), "--apply",
             "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                   shlex.quote(str(self.log))),
             "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health))],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(wc.artifact_digest(self.root), before,
                         "the migration must not un-verify the build")
        self.assertTrue((self.root / ".migrate-departments-to-ten.receipt").is_file())

    def test_hashed_receipt_inside_departments_is_refused(self):
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        out = subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root), "--apply",
             "--reindex-cmd", "true {path}", "--embedding-health-cmd", "true",
             "--receipt", str(self.root / "receipt.json")],
            capture_output=True, text=True)
        self.assertEqual(out.returncode, 3, out.stdout + out.stderr)
        self.assertIn("digest", out.stderr)
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot)


    def test_check_mode_is_default_and_touches_nothing(self):
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        out = self._run()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("marketing", out.stdout)
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot)
        self.assertFalse(self.receipt.exists(), "check mode writes no receipt")

    def test_apply_moves_links_reindexes_health_and_receipts(self):
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((self.root / "marketing-growth" / "marketing" / "roles" / "cmo.md").is_file())
        self.assertTrue((self.root / "creative-media" / "video" / "sops" / "editor.json").is_file())
        self.assertTrue((self.root / "finance-legal" / "billing" / "roles" / "controller.md").is_file())
        for name, target in (("marketing", "marketing-growth/marketing"),
                             ("video", "creative-media/video"),
                             ("billing", "finance-legal/billing")):
            link = self.root / name
            self.assertTrue(link.is_symlink(), name)
            self.assertEqual(str(link.readlink()), target, "link must stay relative")
        self.assertEqual((self.root / "marketing" / "roles" / "cmo.md").read_text(), "cmo\n")

        # F-03 (I-05): the re-index runs ONCE for the whole store, not once per
        # moved folder. This fixture passes an explicit --reindex-cmd, which the
        # migration takes at its word (no probe) and runs exactly once.
        reindexed = [l for l in self.log.read_text().splitlines() if l]
        self.assertEqual(len(reindexed), 1, "the re-index must run exactly once")
        self.assertIn("departments", reindexed[0],
                      "the single re-index call did not name the tree: %s" % reindexed[0])

        receipt = json.loads(self.receipt.read_text())
        self.assertTrue(receipt["ok"])
        self.assertEqual(receipt["mode"], "apply")
        self.assertEqual(sorted(m["specialty"] for m in receipt["moves"]),
                         ["billing", "marketing", "video"])
        self.assertEqual(receipt["embeddingHealth"]["returnCode"], 0)
        self.assertEqual(len(receipt["digests"]["before"]), len(set(migrate.DIGEST_VERSIONS)))
        self.assertEqual(receipt["digests"]["before"], receipt["digests"]["after"])

    def test_second_apply_is_a_no_op(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot)

    def test_refuses_and_changes_nothing_when_digests_differ(self):
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*"))
        original = migrate._apply_moves_to_copy

        def broken(copy_root, moves):
            original(copy_root, moves)
            (pathlib.Path(copy_root) / "injected-after-move.md").write_text("x\n")

        with mock.patch.object(migrate, "_apply_moves_to_copy", side_effect=broken):
            rc = migrate.migrate(self.root, apply=True,
                                 reindex_cmd="sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                      shlex.quote(str(self.log))),
                                 health_cmd="sh %s" % shlex.quote(str(self.health)),
                                 receipt_path=self.receipt)
        self.assertEqual(rc, 2, "a digest change on the dry copy must refuse")
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")),
                         snapshot, "refusal must not move anything")
        self.assertFalse(self.log.exists(), "refusal must not re-index")
        receipt = json.loads(self.receipt.read_text())
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["refused"])

class TestHalfMovedTreeReconcile(unittest.TestCase):
    """A tree where the old folder and the new folder BOTH exist (a move that
    stopped half way) is finished when identical and left alone when not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        for top in (self.root / "marketing", self.root / "marketing-growth" / "marketing"):
            _write(top / "roles" / "cmo.md", "cmo\n")
            _write(top / "sops" / "plan.json", '{"a":1}\n')
            (top / "empty-dir").mkdir()
        # a normal, not-yet-moved specialty alongside the half-moved one
        _write(self.root / "video" / "sops" / "editor.json", '{"v":1}\n')
        self.log = self.base / "reindexed.log"
        self.reindex = self.base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n', encoding="utf-8")
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.receipt = self.base / "receipt.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                       shlex.quote(str(self.log))),
               "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health)),
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def _snapshot(self):
        return sorted((str(p.relative_to(self.root)), p.is_symlink(),
                       p.read_bytes() if p.is_file() and not p.is_symlink() else None)
                      for p in self.root.rglob("*"))

    def test_identical_half_moved_folder_is_finished(self):
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        link = self.root / "marketing"
        self.assertTrue(link.is_symlink(), "old name must become a link")
        self.assertEqual(str(link.readlink()), "marketing-growth/marketing", "link must stay relative")
        self.assertEqual((link / "roles" / "cmo.md").read_text(), "cmo\n")
        self.assertTrue((self.root / "marketing-growth" / "marketing" / "empty-dir").is_dir())
        # the plain move in the same tree still happened, and nothing is left aside
        self.assertTrue((self.root / "video").is_symlink())
        self.assertEqual([p.name for p in self.root.iterdir() if "reconcile" in p.name], [])
        receipt = json.loads(self.receipt.read_text())
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual([m["specialty"] for m in receipt["reconciled"]], ["marketing"])
        self.assertEqual(receipt["notConsolidated"], [])

    def test_reconcile_is_idempotent(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        snapshot = self._snapshot()
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self._snapshot(), snapshot)

    def test_check_mode_reports_reconcile_and_touches_nothing(self):
        snapshot = self._snapshot()
        out = self._run()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("WOULD RECONCILE", out.stdout)
        self.assertEqual(self._snapshot(), snapshot)
        self.assertFalse(self.receipt.exists())

    def test_differing_file_keeps_both_and_names_the_path(self):
        _write(self.root / "marketing" / "roles" / "cmo.md", "edited by the client\n")
        snapshot = self._snapshot()
        out = self._run("--apply")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("NOT CONSOLIDATED", out.stderr)
        self.assertIn(str(pathlib.Path("roles") / "cmo.md"), out.stderr)
        self.assertEqual(self._snapshot(), snapshot, "both folders must stay untouched, nothing moved")
        receipt = json.loads(self.receipt.read_text())
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["notConsolidated"][0]["specialty"], "marketing")
        self.assertIn("roles/cmo.md (differs)", receipt["notConsolidated"][0]["differing"])

    def test_extra_file_on_either_side_is_a_difference(self):
        _write(self.root / "marketing" / "notes" / "only-old.md", "old\n")
        _write(self.root / "marketing-growth" / "marketing" / "only-new.md", "new\n")
        snapshot = self._snapshot()
        out = self._run("--apply")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        differing = json.loads(self.receipt.read_text())["notConsolidated"][0]["differing"]
        self.assertIn("only-new.md (only in the new folder)", differing)
        self.assertIn("notes (only in the old folder)", differing)
        self.assertEqual(self._snapshot(), snapshot)

    def test_check_mode_reports_not_consolidated_paths(self):
        _write(self.root / "marketing" / "sops" / "plan.json", '{"a":2}\n')
        snapshot = self._snapshot()
        out = self._run()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        self.assertIn("NOT CONSOLIDATED", out.stdout)
        self.assertIn("sops/plan.json (differs)", out.stdout)
        self.assertEqual(self._snapshot(), snapshot)

    def test_link_targets_are_compared_not_followed(self):
        os.symlink("roles/cmo.md", str(self.root / "marketing" / "alias"))
        os.symlink("sops/plan.json", str(self.root / "marketing-growth" / "marketing" / "alias"))
        self.assertEqual(migrate.compare_trees(self.root / "marketing",
                                               self.root / "marketing-growth" / "marketing"),
                         ["alias (differs)"])

    def test_a_file_edited_after_the_plan_blocks_the_reconcile(self):
        plain, reconciles, blocked = migrate.split_moves(migrate.plan_moves(self.root))
        self.assertEqual([m["specialty"] for m in reconciles], ["marketing"])
        _write(self.root / "marketing" / "roles" / "cmo.md", "edited after the plan\n")
        done, late = migrate._apply_reconciles(self.root, reconciles)
        self.assertEqual(done, [])
        self.assertEqual([m["specialty"] for m in late], ["marketing"])
        self.assertEqual(late[0]["differing"], ["roles/cmo.md (differs)"])
        self.assertTrue((self.root / "marketing").is_dir())
        self.assertFalse((self.root / "marketing").is_symlink())

    def test_a_file_edited_inside_the_rename_window_is_put_back(self):
        """b1/b3: a client write landing between the check and the rename."""
        plain, reconciles, blocked = migrate.split_moves(migrate.plan_moves(self.root))
        self.assertEqual([m["specialty"] for m in reconciles], ["marketing"])
        old = self.root / "marketing"
        original_rename = migrate.os.rename
        state = {"done": False}

        def rename_then_client_writes(src, dst):
            original_rename(src, dst)
            if state["done"] or pathlib.Path(src) != old:
                return
            state["done"] = True
            # the client writes into the folder in the window the reviewer
            # proved was unguarded: after the rename, before the comparison
            (pathlib.Path(dst) / "notes").mkdir(exist_ok=True)
            (pathlib.Path(dst) / "notes" / "written.txt").write_text("client\n")

        with mock.patch.object(migrate.os, "rename", side_effect=rename_then_client_writes):
            rc = migrate.migrate(self.root, apply=True, reindex_cmd="true {path}",
                                 health_cmd="true", receipt_path=self.receipt)
        self.assertEqual(rc, 2, "a write in the rename window must refuse the tree")
        receipt = json.loads(self.receipt.read_text())
        differing = [item for m in receipt["notConsolidated"] for item in m["differing"]]
        self.assertIn("notes (only in the old folder)", differing)
        self.assertIn("notes/written.txt (only in the old folder)", differing)
        self.assertTrue(old.is_dir() and not old.is_symlink(), "the old folder must be put back")
        self.assertEqual((old / "notes" / "written.txt").read_text(), "client\n",
                         "the client's write must still be there")
        self.assertEqual([p.name for p in self.root.iterdir() if "reconcile" in p.name], [],
                         "no aside copy is left behind")

    def test_a_kill_between_rename_and_link_is_healed_on_the_next_run(self):
        """b6: a kill after the rename, before the link, must not lose the folder."""
        old = self.root / "marketing"
        aside = self.root / (".marketing.reconcile-%d" % os.getpid())
        original_rename = migrate.os.rename
        state = {"killed": False}

        def rename_then_die(src, dst):
            original_rename(src, dst)
            if pathlib.Path(src) == old and not state["killed"]:
                state["killed"] = True
                raise KeyboardInterrupt("simulated kill between rename and link")

        with mock.patch.object(migrate.os, "rename", side_effect=rename_then_die):
            with self.assertRaises(KeyboardInterrupt):
                migrate.migrate(self.root, apply=True, reindex_cmd="true {path}",
                                health_cmd="true", receipt_path=self.receipt)
        self.assertFalse(old.exists(), "the simulated kill left the old path missing")
        self.assertTrue(aside.is_dir(), "the aside copy holds the only copy at that path")

        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue(old.is_symlink(), "the next run must restore and finish the folder")
        self.assertEqual(str(old.readlink()), "marketing-growth/marketing")
        self.assertEqual((old / "roles" / "cmo.md").read_text(), "cmo\n")
        self.assertEqual([p.name for p in self.root.iterdir() if "reconcile" in p.name], [],
                         "the aside folder must be gone")
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["recovered"], [{"old": str(old), "action": "restored"}])
        self.assertTrue(receipt["ok"], receipt)
        # and the completion digest the finished build is judged by is now the
        # same as a never-interrupted tree's: no stray aside folder changes it
        import workforce_completion as wc
        clean = self.base / "clean"
        for top in (clean / "marketing-growth" / "marketing",):
            _write(top / "roles" / "cmo.md", "cmo\n")
            _write(top / "sops" / "plan.json", '{"a":1}\n')
            (top / "empty-dir").mkdir()
        _write(clean / "creative-media" / "video" / "sops" / "editor.json", '{"v":1}\n')
        for name, target in (("marketing", "marketing-growth/marketing"),
                             ("video", "creative-media/video")):
            (clean / name).symlink_to(target, target_is_directory=True)
        self.assertEqual(wc.artifact_digest(self.root), wc.artifact_digest(clean))

    def test_a_kill_after_the_link_leaves_a_duplicate_that_is_removed(self):
        """b6 second half: the aside left after the link is a duplicate, not a break."""
        old = self.root / "marketing"
        original_symlink = migrate.os.symlink

        def link_then_die(target, path, **kwargs):
            original_symlink(target, path, **kwargs)
            if pathlib.Path(path) == old:
                raise KeyboardInterrupt("simulated kill after the link, before the rmtree")

        with mock.patch.object(migrate.os, "symlink", side_effect=link_then_die):
            with self.assertRaises(KeyboardInterrupt):
                migrate.migrate(self.root, apply=True, reindex_cmd="true {path}",
                                health_cmd="true", receipt_path=self.receipt)
        asides = [p for p in self.root.iterdir() if "reconcile" in p.name]
        self.assertEqual(len(asides), 1, "the simulated kill left the aside copy")
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual([p.name for p in self.root.iterdir() if "reconcile" in p.name], [])
        self.assertTrue(old.is_symlink())
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["recovered"], [{"old": str(old), "action": "duplicate-removed"}])

    def test_a_differing_leftover_aside_is_reported_and_untouched(self):
        """Only a verified identical duplicate is ever removed."""
        old = self.root / "marketing"
        aside = self.root / ".marketing.reconcile-424242"
        shutil.copytree(str(old), str(aside))
        _write(aside / "roles" / "cmo.md", "the client's later edit\n")
        (self.root / migrate.ASIDE_JOURNAL).write_text(json.dumps([aside.name]))
        before = self._snapshot()
        out = self._run("--apply")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn(".marketing.reconcile-424242", out.stderr)
        self.assertTrue(aside.is_dir())
        self.assertEqual((aside / "roles" / "cmo.md").read_text(), "the client's later edit\n")
        self.assertEqual(self._snapshot(), before, "nothing may be moved or deleted")

    def test_a_client_backup_that_looks_like_an_aside_is_never_deleted(self):
        """B1: shape alone is not ownership; only journaled asides are this tool's."""
        for name in (".marketing.reconcile-5", ".Zzz.reconcile-5"):
            decoy = self.root / name
            shutil.copytree(str(self.root / "marketing"), str(decoy))
        # a byte-identical copy whose file mode differs is a different copy too
        os.chmod(str(self.root / ".marketing.reconcile-5" / "roles" / "cmo.md"), 0o600)
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        for name in (".marketing.reconcile-5", ".Zzz.reconcile-5"):
            self.assertTrue((self.root / name / "roles" / "cmo.md").is_file(), name)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt.get("recovered", []), [])

    def test_compare_trees_sees_a_mode_difference(self):
        a, b = self.base / "ma", self.base / "mb"
        for top in (a, b):
            _write(top / "f.txt", "same\n")
        os.chmod(str(a / "f.txt"), 0o644)
        os.chmod(str(b / "f.txt"), 0o600)
        self.assertEqual(migrate.compare_trees(a, b), ["f.txt (differs)"])

class TestOneReceiptPerTree(unittest.TestCase):
    """WS4-a: a per-tree receipt that an applied run never overwrites."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _tree(self, name, specialty):
        root = self.base / name / "departments"
        _write(root / specialty / "roles" / "one.md", "%s\n" % specialty)
        return root

    def _run(self, root, *args):
        cmd = [sys.executable, SCRIPT, "--departments", str(root),
               "--reindex-cmd", "true {path}", "--embedding-health-cmd",
               "sh %s" % shlex.quote(str(self.health))] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def _default(self, root):
        return root / ".migrate-departments-to-ten.receipt"

    def _stamped(self, root):
        base = self._default(root).name
        return sorted(p for p in root.iterdir()
                      if p.name.startswith(base + ".") and p.is_file())

    def test_a_second_run_does_not_replace_the_first_applied_receipt(self):
        root = self._tree("one", "marketing")
        self.assertEqual(self._run(root, "--apply").returncode, 0)
        first_bytes = self._default(root).read_bytes()
        first = json.loads(first_bytes)
        self.assertEqual(self._run(root, "--apply").returncode, 0)
        self.assertEqual(self._default(root).read_bytes(), first_bytes,
                         "an applied receipt is never overwritten")
        stamped = self._stamped(root)
        self.assertEqual(len(stamped), 1, "the second run writes <name>.<stamp> beside it")
        second = json.loads(stamped[0].read_text())
        self.assertEqual(second["departmentsRoot"], str(root))
        self.assertEqual(second["mode"], "apply")
        # the receipt still rolls the tree back on its own, oldest applied first
        out = self._run(root, "--rollback")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((root / "marketing" / "roles" / "one.md").is_file())
        self.assertFalse((root / "marketing").is_symlink())
        self.assertEqual(json.loads(self._default(root).read_text())["startedAt"],
                         first["startedAt"], "the first receipt is still the one on disk")

    def test_two_trees_on_one_box_keep_two_receipts_and_each_rolls_back_its_own(self):
        first = self._tree("client-a", "marketing")
        second = self._tree("client-b", "video")
        # one shared --receipt would make the second tree share the first's file
        # (main's only option for a caller that names one); no --receipt per tree
        # is the shape the updater uses, and each tree must keep its own
        self.assertEqual(self._run(first, "--apply").returncode, 0)
        self.assertEqual(self._run(second, "--apply").returncode, 0)
        self.assertEqual(json.loads(self._default(first).read_text())["departmentsRoot"], str(first))
        self.assertEqual(json.loads(self._default(second).read_text())["departmentsRoot"], str(second))

        out = self._run(first, "--rollback")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((first / "marketing" / "roles" / "one.md").is_file(),
                        "tree one rolls back to its own pre-migration layout")
        self.assertFalse((first / "marketing").is_symlink())
        self.assertTrue((second / "creative-media" / "video" / "roles" / "one.md").is_file(),
                        "tree two is untouched by tree one's rollback")

        out = self._run(second, "--rollback")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((second / "video" / "roles" / "one.md").is_file())

    def test_rollback_with_no_receipt_reads_the_oldest_applied_one(self):
        root = self._tree("one", "marketing")
        self.assertEqual(self._run(root, "--apply").returncode, 0)
        self.assertEqual(self._run(root, "--apply").returncode, 0)
        self.assertEqual(len(self._stamped(root)), 1)
        out = self._run(root, "--rollback")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(str(self._default(root)), out.stderr,
                      "rollback reads the oldest applied receipt and names it")
        self.assertTrue((root / "marketing" / "roles" / "one.md").is_file())

    def test_a_refused_receipt_is_not_an_applied_run_and_may_be_replaced(self):
        root = self._tree("one", "marketing")
        original = migrate._apply_moves_to_copy

        def broken(copy_root, moves):
            original(copy_root, moves)
            (pathlib.Path(copy_root) / "injected-after-move.md").write_text("x\n")

        with mock.patch.object(migrate, "_apply_moves_to_copy", side_effect=broken):
            rc = migrate.migrate(root, apply=True, reindex_cmd="true {path}",
                                 health_cmd="sh %s" % shlex.quote(str(self.health)))
        self.assertEqual(rc, 2)
        refused = json.loads(self._default(root).read_text())
        self.assertTrue(refused["refused"])
        self.assertFalse(migrate._is_applied_receipt(refused),
                         "a refused run never protects its receipt from being replaced")
        out = self._run(root, "--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        applied = json.loads(self._default(root).read_text())
        self.assertEqual(applied["mode"], "apply")
        self.assertTrue(migrate._is_applied_receipt(applied))
        self.assertEqual(self._stamped(root), [],
                         "a refused run left no applied receipt to preserve")

class TestGeneralFolderAndLister(unittest.TestCase):
    """WS4 Part B items 1 to 4: General is a real folder, and the one lister."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        # a ten-layout tree WITHOUT general: every container carries the marker
        # the ten children earn, and General Task sits at its old spelling.
        for department, specialty in (("marketing-growth", "marketing"),
                                      ("operations-delivery", "ops")):
            _write(self.root / department / specialty / "sops" / "one.md", "body\n")
            (self.root / department / ".department-container").write_text("", encoding="utf-8")
        _write(self.root / "operations-delivery" / "general-task" / "sops" / "task.md", "task\n")
        # a client's own department, and a compat link, and a loose file
        _write(self.root / "my-own-team" / "whatever" / "notes.md", "mine\n")
        (self.root / "marketing").symlink_to("marketing-growth/marketing", target_is_directory=True)
        (self.root / "governing-personas.md").write_text("governs\n", encoding="utf-8")
        self.log = self.base / "reindexed.log"
        self.reindex = self.base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n', encoding="utf-8")
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.receipt = self.base / "receipt.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                       shlex.quote(str(self.log))),
               "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health)),
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_f1_general_folder_is_created_with_the_link_and_the_verdict_holds(self):
        import workforce_completion as wc
        before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        general = self.root / "general"
        self.assertTrue(general.is_dir() and not general.is_symlink(),
                        "General must be a real department folder")
        self.assertTrue((general / ".department-container").is_file(),
                        "General must stay recognisable as a department")
        link = general / "general-task"
        self.assertTrue(link.is_symlink(), "General holds the path to General Task")
        self.assertEqual(str(link.readlink()), "../operations-delivery/general-task")
        self.assertTrue((link / "sops" / "task.md").is_file())
        # General Task's PHYSICAL folder never moves (the committed map says so)
        real = self.root / "operations-delivery" / "general-task"
        self.assertTrue(real.is_dir() and not real.is_symlink())
        self.assertEqual((real / "sops" / "task.md").read_text(), "task\n")
        self.assertEqual({v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}, before,
                         "the completion verdict must be identical before and after")

    def test_f2_second_run_moves_nothing(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        snapshot = sorted((str(p.relative_to(self.root)), p.is_symlink()) for p in self.root.rglob("*"))
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(sorted((str(p.relative_to(self.root)), p.is_symlink())
                                for p in self.root.rglob("*")), snapshot)

    def test_f3_rollback_removes_the_general_link_and_folder(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        out = subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root), "--rollback",
             "--receipt", str(self.receipt)], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((self.root / "operations-delivery" / "general-task" / "sops" / "task.md").is_file())
        self.assertFalse((self.root / "general").exists(),
                         "the General folder and link this tool made are gone")

    def test_f4_list_departments_prints_only_real_departments_never_links(self):
        out = subprocess.run([sys.executable, SCRIPT, "--departments", str(self.root),
                              "--list-departments"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        departments = {line.split("\t")[0] for line in out.stdout.splitlines() if line.strip()}
        self.assertEqual(departments, {"marketing-growth", "operations-delivery", "custom"},
                         "the compat link marketing is never a department")
        self.assertNotIn("marketing\t", out.stdout)
        out = subprocess.run([sys.executable, SCRIPT, "--departments", str(self.root),
                              "--list-departments", "--json"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        rows = json.loads(out.stdout)
        self.assertEqual(rows, [{"department": "custom", "specialties": ["my-own-team"]},
                                {"department": "marketing-growth", "specialties": ["marketing"]},
                                {"department": "operations-delivery", "specialties": ["general-task", "ops"]}])

    def test_f4b_the_spec_call_form_is_a_positional_tree(self):
        """--list-departments <tree> [--json], exactly as WS3/WS8/WS11/WS19 call it."""
        out = subprocess.run([sys.executable, SCRIPT, "--list-departments", str(self.root)],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("marketing-growth\tmarketing", out.stdout)
        out = subprocess.run([sys.executable, SCRIPT, "--list-departments", str(self.root), "--json"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("marketing-growth", out.stdout)

    def test_f5_a_custom_folder_is_listed_and_never_moved(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        self.assertTrue((self.root / "my-own-team" / "whatever" / "notes.md").is_file())
        self.assertFalse((self.root / "my-own-team").is_symlink(), "a custom folder is never moved")

    def test_f6_a_kill_while_linking_loses_nothing_and_the_next_run_finishes(self):
        """A kill between the folder creation and the link loses nothing."""
        original = migrate.apply_general_links

        def die_midway(root, links):
            (Path(root) / "general").mkdir(parents=True, exist_ok=True)
            raise KeyboardInterrupt("simulated kill inside the General link step")

        with mock.patch.object(migrate, "apply_general_links", side_effect=die_midway):
            with self.assertRaises(KeyboardInterrupt):
                migrate.migrate(self.root, apply=True, reindex_cmd="true {path}",
                                health_cmd="true", receipt_path=self.receipt)
        self.assertTrue((self.root / "operations-delivery" / "general-task" / "sops" / "task.md").is_file(),
                        "the client's General Task files are untouched")
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue((self.root / "general" / "general-task").is_symlink())
        self.assertTrue((self.root / "general" / "general-task" / "sops" / "task.md").is_file())
        # and a third run changes nothing
        snapshot = sorted((str(p.relative_to(self.root)), p.is_symlink()) for p in self.root.rglob("*"))
        self.assertEqual(self._run("--apply").returncode, 0)
        self.assertEqual(sorted((str(p.relative_to(self.root)), p.is_symlink())
                                for p in self.root.rglob("*")), snapshot)

    def test_check_last_line_is_dept_folders_and_exits_one_when_general_is_missing(self):
        out = self._run()
        self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
        last = out.stdout.strip().splitlines()[-1]
        self.assertTrue(last.startswith("DEPT-FOLDERS: "), last)
        self.assertIn("real=3 expected=4", last, "General is missing, and the line says so")
        self.assertIn("broken_links=0", last)
        self.assertIn("loose=1", last)
        self.assertIn("LOOSE FILE", out.stdout)
        self.assertIn("governing-personas.md", out.stdout)

    def test_loose_file_is_never_moved_or_deleted(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        loose = self.root / "governing-personas.md"
        self.assertTrue(loose.is_file() and not loose.is_symlink())
        self.assertEqual(loose.read_text(), "governs\n")
class TestMemorySubstrateNotFolded(unittest.TestCase):
    """memory-core dreaming substrate (memory/.dreams, memory/dreaming) is agent
    data: never a specialty to fold, list or count as a department."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name) / "departments"
        _write(self.root / "memory" / ".dreams" / "session-corpus" / "x.txt")
        _write(self.root / "memory" / "dreaming" / "rem" / "y.md")
        _write(self.root / "marketing" / "roles" / "cmo.md")

    def tearDown(self):
        self.tmp.cleanup()

    def test_top_level_memory_substrate_is_never_folded(self):
        preserved = []
        moves = migrate.plan_moves(self.root, preserved)
        self.assertEqual([m["specialty"] for m in moves], ["marketing"])
        self.assertIn({"name": "memory", "path": str(self.root / "memory"),
                       "reason": "memory-substrate"}, preserved)
        listed = [s for ss in migrate.list_departments(self.root).values() for s in ss]
        self.assertNotIn("memory", listed)

    def test_container_memory_substrate_is_not_listed_or_counted(self):
        c = self.root / "marketing-growth"
        (c / "marketing").mkdir(parents=True)
        (c / ".department-container").write_text("")
        _write(c / "memory" / ".dreams" / "session-corpus" / "x.txt")
        self.assertEqual(migrate.list_departments(self.root)["marketing-growth"], ["marketing"])
        rep = migrate.folder_report(self.root)
        self.assertEqual((rep["real"], rep["expected"]), (1, 1), rep)


class TestH9MergeDiffering(unittest.TestCase):
    """H9: --merge-differing zero-loss merge of differing old/new pairs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        old = self.root / "marketing"
        new = self.root / "marketing-growth" / "marketing"
        _write(old / "same.md", "same\n")
        _write(old / "only-old.md", "old only\n")
        _write(old / "clash.md", "old version\n")
        _write(old / "roles" / "cmo.md", "old cmo\n")
        _write(new / "same.md", "same\n")
        _write(new / "only-new.md", "new only\n")
        _write(new / "clash.md", "new version\n")
        _write(new / "roles" / "cmo.md", "new cmo\n")
        os.symlink(pathlib.Path("..", "..", "marketing-growth", "marketing", "roles", "alias.md"),
                   str(old / "roles" / "alias.md"))
        _write(new / "roles" / "alias.md", "new cmo\n")
        (old / "empty-old").mkdir(parents=True, exist_ok=True)
        self.log = self.base / "reindexed.log"
        self.reindex = self.base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n', encoding="utf-8")
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.receipt = self.base / "receipt.json"

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--merge-differing",
               "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                       shlex.quote(str(self.log))),
               "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health)),
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_merge_keeps_both_clash_contents_hash_verifiable(self):
        import hashlib
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        new = self.root / "marketing-growth" / "marketing"
        self.assertEqual((new / "clash.md").read_text(), "new version\n")
        old_hash = hashlib.sha256(b"old version\n").hexdigest()
        renamed = new / ("clash.from-old-%s.md" % old_hash[:12])
        self.assertTrue(renamed.is_file(), "deterministic clash name missing: %s" % list(new.iterdir()))
        self.assertEqual(hashlib.sha256(renamed.read_bytes()).hexdigest(), old_hash)
        self.assertEqual(hashlib.sha256((new / "roles" / "cmo.md").read_bytes()).hexdigest(),
                         hashlib.sha256(b"new cmo\n").hexdigest())
        cmo_hash = hashlib.sha256(b"old cmo\n").hexdigest()
        self.assertEqual((new / "roles" / ("cmo.from-old-%s.md" % cmo_hash[:12])).read_text(), "old cmo\n")
        self.assertEqual((new / "only-old.md").read_text(), "old only\n")
        self.assertEqual((new / "only-new.md").read_text(), "new only\n")
        self.assertEqual((new / "same.md").read_text(), "same\n")
        self.assertTrue((new / "empty-old").is_dir())
        self.assertTrue((self.root / "marketing").is_symlink())
        receipt = json.loads(self.receipt.read_text())
        self.assertTrue(receipt["mergeProof"]["ok"], receipt.get("mergeProof"))
        self.assertEqual(receipt["notConsolidated"], [])

    def test_merge_rerun_is_idempotent(self):
        self.assertEqual(self._run("--apply").returncode, 0)
        snapshot = sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if not p.is_symlink())
        out = self._run("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if not p.is_symlink()),
                         snapshot)

    def test_without_flag_differing_pair_still_refused(self):
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "true {path}", "--embedding-health-cmd", "true",
               "--receipt", str(self.base / "r2.json"), "--apply"]
        out = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertTrue((self.root / "marketing" / "clash.md").is_file())

    def test_unclassifiable_link_refuses_all_before_touching(self):
        os.symlink("same.md", str(self.root / "marketing" / "bad-link"))
        (self.root / "marketing-growth" / "marketing" / "bad-link").write_text("file\n")
        before = (self.root / "marketing" / "only-old.md").read_text()
        out = self._run("--apply")
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertEqual((self.root / "marketing" / "only-old.md").read_text(), before)
        self.assertFalse((self.root / "marketing").is_symlink())


if __name__ == "__main__":
    unittest.main()
