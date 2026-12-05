#!/usr/bin/env python3
"""F-04: repair pass and rollback (I-06, I-23).

Prove line (FABLE-FIX-PLAN-20261205.md)::

    HOME=$(mktemp -d) python3 test_wfc_repair_and_rollback.py

Expected:
  (a) ``sales`` already inside ``sales-partnerships`` with no link ->
      ``--check`` exit 1, ``--apply`` creates the link, and
      ``departments/sales/01-role/SOP.md`` opens.
  (b) migrate then rollback -> ``diff -r`` against a pre-migration copy shows
      nothing, digests equal.
  (c) second rollback exit 0, no change.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = str(HERE / "migrate-departments-to-ten.py")
sys.path.insert(0, str(HERE))

import workforce_completion as wc  # noqa: E402


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class TestRepairAndRollback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        self.receipt = self.base / "receipt.json"
        self.home = self.base / "home"
        self.home.mkdir()
        self.health = self.base / "h.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.health.chmod(0o755)
        self.reindex = self.base / "r.sh"
        self.reindex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        self.reindex.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        return subprocess.run(
            [sys.executable, SCRIPT, "--departments", str(self.root),
             "--reindex-cmd", "sh %s" % self.reindex,
             "--embedding-health-cmd", "sh %s" % self.health,
             "--receipt", str(self.receipt)] + list(args),
            capture_output=True, text=True, env=env)

    # (a) ---------------------------------------------------------------
    def test_a_repair_creates_the_missing_old_path_link(self):
        _write(self.root / "sales-partnerships" / "sales" / "01-role" / "SOP.md", "sales sop\n")
        _write(self.root / "marketing" / "01-role" / "SOP.md", "marketing\n")

        check = self._run("--check")
        self.assertEqual(check.returncode, 1,
                         "check must report the missing link as pending:\n%s%s"
                         % (check.stdout, check.stderr))
        self.assertIn("WOULD REPAIR", check.stdout)
        self.assertFalse((self.root / "sales").exists())

        applied = self._run("--apply")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        link = self.root / "sales"
        self.assertTrue(link.is_symlink(), "the old path was not repaired into a link")
        self.assertEqual(str(link.readlink()), "sales-partnerships/sales",
                         "the repaired link must stay relative")

        # the client's old path opens, end to end
        opened = (self.root / "sales" / "01-role" / "SOP.md").read_text(encoding="utf-8")
        self.assertEqual(opened, "sales sop\n")

        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertEqual([r["specialty"] for r in receipt["repaired"]], ["sales"])

        # and a second check is clean
        again = self._run("--check")
        self.assertEqual(again.returncode, 0, again.stdout + again.stderr)

    # (b) ---------------------------------------------------------------
    def test_b_rollback_restores_the_pre_migration_tree(self):
        for specialty, body in (("marketing", "m\n"), ("video", "v\n"), ("billing", "b\n")):
            _write(self.root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
            _write(self.root / specialty / "sops" / "x.json", '{"k":"%s"}\n' % specialty)
        snapshot = self.base / "before"
        shutil.copytree(self.root, snapshot, symlinks=True)
        digests_before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}

        applied = self._run("--apply")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertTrue((self.root / "marketing").is_symlink())

        rolled = self._run("--rollback")
        self.assertEqual(rolled.returncode, 0, rolled.stdout + rolled.stderr)
        self.assertIn("rolled back", rolled.stdout)

        diff = subprocess.run(["diff", "-r", "--no-dereference", str(snapshot), str(self.root)],
                              capture_output=True, text=True)
        self.assertEqual(diff.returncode, 0,
                         "rollback did not restore the tree:\n%s%s" % (diff.stdout, diff.stderr))
        self.assertEqual({v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}, digests_before)
        for specialty in ("marketing", "video", "billing"):
            self.assertTrue((self.root / specialty).is_dir())
            self.assertFalse((self.root / specialty).is_symlink())

    # (c) ---------------------------------------------------------------
    def test_c_second_rollback_is_a_clean_no_op(self):
        _write(self.root / "marketing" / "01-role" / "SOP.md", "m\n")
        self.assertEqual(self._run("--apply").returncode, 0)
        first = self._run("--rollback")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        state = {p.name: p.is_symlink() for p in self.root.iterdir()}

        second = self._run("--rollback")
        self.assertEqual(second.returncode, 0,
                         "a second rollback must be a no-op, got rc=%s\n%s%s"
                         % (second.returncode, second.stdout, second.stderr))
        self.assertIn("nothing to roll back", second.stdout)
        self.assertEqual({p.name: p.is_symlink() for p in self.root.iterdir()}, state)

    def test_rollback_refuses_when_the_digest_does_not_match(self):
        _write(self.root / "marketing" / "01-role" / "SOP.md", "m\n")
        self.assertEqual(self._run("--apply").returncode, 0)
        # tamper with a file the receipt's before-digest covers
        _write(self.root / "marketing-growth" / "marketing" / "01-role" / "EXTRA.md", "x\n")
        result = self._run("--rollback")
        self.assertEqual(result.returncode, 3,
                         "a rollback that cannot prove the digest must fail:\n%s%s"
                         % (result.stdout, result.stderr))
        self.assertIn("ROLLBACK FAILED", result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
