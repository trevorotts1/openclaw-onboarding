#!/usr/bin/env python3
"""WF-05: migrate-departments-to-ten.py — check mode, apply, receipt, refusal."""
import importlib.util
import json
import pathlib
import shlex
import subprocess
import sys
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
