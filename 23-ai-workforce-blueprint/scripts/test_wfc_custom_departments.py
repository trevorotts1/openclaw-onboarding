#!/usr/bin/env python3
"""F-01: custom and unknown folders stay exactly where they are.

Prove line (FABLE-FIX-PLAN-20261205.md)::

    HOME=$(mktemp -d) python3 test_wfc_custom_departments.py

Cases:
  (a) 30 standard + acme-widgets + Presentations + sales-dept + x.bak +
      _archive + .hidden -> --apply exit 0, the 30 standard move, acme-widgets
      byte-identical at its original path, completion digest equal for
      versions 1, 2 and 3, second --apply moves nothing and --check exits 0.
  (b) a folder named ``custom`` -> no crash, exit 0.
  (c) builder fixture with one custom department -> folder not moved, digest
      equal.

Negative control: revert change 2 (plan_moves no longer skipping preserved
entries) and case (a) must fail with "REFUSED".
"""
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SCRIPT = str(HERE / "migrate-departments-to-ten.py")

import department_groups  # noqa: E402
import department_layout  # noqa: E402
import workforce_completion as wc  # noqa: E402

# The 30 standard specialties, read from the committed naming map so the test
# can never drift from the ten departments it is supposed to exercise.
STANDARD = sorted(s for dept in
                  json.loads(department_groups.OUTPUT.read_text(encoding="utf-8"))["departments"].values()
                  for s in dept["specialties"])

PRESERVED = ("acme-widgets", "x.bak", "_archive", ".hidden")


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _tree_digest(root):
    """sha256 of every file path+bytes under root, sorted: byte identity, not mtime."""
    h = hashlib.sha256()
    for path in sorted(pathlib.Path(root).rglob("*"), key=lambda p: str(p)):
        if path.is_file() and not path.is_symlink():
            h.update(str(path.relative_to(root)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()


def _make_fake_commands(base):
    """A reindex command and an embedding-health command that both succeed."""
    reindex = base / "fake_reindex.sh"
    reindex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    reindex.chmod(0o755)
    health = base / "fake_health.sh"
    health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    health.chmod(0o755)
    return reindex, health


class TestCustomDepartmentsStay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        self.receipt = self.base / "receipt.json"
        self.reindex, self.health = _make_fake_commands(self.base)
        self.old_home = os.environ.get("HOME")
        self.home = self.base / "home"
        self.home.mkdir()

    def tearDown(self):
        if self.old_home is not None:
            os.environ["HOME"] = self.old_home
        self.tmp.cleanup()

    def _run(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        cmd = [sys.executable, SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "sh %s" % self.reindex,
               "--embedding-health-cmd", "sh %s" % self.health,
               "--receipt", str(self.receipt)] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True, env=env)

    # (a) ---------------------------------------------------------------
    def test_a_standard_and_unknown_folders(self):
        for specialty in STANDARD:
            _write(self.root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
        _write(self.root / "acme-widgets" / "01-role" / "SOP.md", "acme\n")
        _write(self.root / "Presentations" / "01-role" / "SOP.md", "pres\n")
        _write(self.root / "sales-dept" / "01-role" / "SOP.md", "sales\n")
        _write(self.root / "x.bak" / "01-role" / "SOP.md", "bak\n")
        _write(self.root / "_archive" / "01-role" / "SOP.md", "archive\n")
        _write(self.root / ".hidden" / "01-role" / "SOP.md", "hidden\n")

        acme_before = _tree_digest(self.root / "acme-widgets")
        digests_before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}

        result = self._run("--apply")
        self.assertEqual(result.returncode, 0,
                         "apply failed rc=%s\n%s\n%s" % (result.returncode,
                                                         result.stdout, result.stderr))

        # the 30 standard specialties now live inside the ten departments;
        # WS4 Part B item 1 (Dec 8 orders) homes General Task in `general`
        for specialty in STANDARD:
            dept = "general" if specialty == "general-task" else department_groups.department_of(specialty)
            self.assertTrue((self.root / dept / specialty / "01-role" / "SOP.md").is_file(),
                            "%s did not move under %s" % (specialty, dept))

        # acme-widgets is byte-identical at its original path
        self.assertEqual(_tree_digest(self.root / "acme-widgets"), acme_before)
        self.assertFalse((self.root / "custom" / "acme-widgets").exists())
        for kept in PRESERVED:
            self.assertTrue((self.root / kept).is_dir(), "%s was moved" % kept)

        # the completion digest is unchanged in all three versions
        digests_after = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}
        self.assertEqual(digests_before, digests_after,
                         "digest changed: %s -> %s" % (digests_before, digests_after))

        # the receipt names each preserved folder
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        names = {row["name"] for row in receipt.get("preservedInPlace", [])}
        for kept in PRESERVED:
            self.assertIn(kept, names, "receipt missing preservedInPlace %s" % kept)
        # Presentations and sales-dept are REAL departments, so they MOVE.
        self.assertNotIn("Presentations", names)
        self.assertNotIn("sales-dept", names)

        # a second apply moves nothing; --check exits 0
        second = self._run("--apply")
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        third_receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertEqual(third_receipt["moves"], [])
        check = self._run("--check")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    # (b) ---------------------------------------------------------------
    def test_b_folder_named_custom_does_not_crash(self):
        for specialty in STANDARD:
            _write(self.root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
        _write(self.root / "custom" / "01-role" / "SOP.md", "custom\n")
        before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}

        result = self._run("--apply")
        self.assertEqual(result.returncode, 0,
                         "rc=%s\n%s\n%s" % (result.returncode, result.stdout, result.stderr))
        self.assertNotIn("Traceback", result.stderr)
        self.assertTrue((self.root / "custom" / "01-role" / "SOP.md").is_file())
        self.assertFalse((self.root / "custom" / "custom").exists())
        self.assertEqual(before, {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)})

    # (c) ---------------------------------------------------------------
    def test_c_builder_fixture_with_one_custom_department(self):
        """department_layout.ensure_specialty_dirs (the builder's path) leaves
        a custom department exactly where it is."""
        for specialty in STANDARD[:3]:
            _write(self.root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
        _write(self.root / "acme-widgets" / "01-role" / "SOP.md", "acme\n")
        before = {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)}
        acme_before = _tree_digest(self.root / "acme-widgets")

        # the build's call, exactly as build-workforce.py makes it
        returned = department_layout.ensure_specialty_dirs(self.root, "acme-widgets")

        self.assertEqual(str(returned), str(self.root / "acme-widgets"))
        self.assertTrue((self.root / "acme-widgets" / "01-role" / "SOP.md").is_file())
        self.assertFalse((self.root / "custom").exists(),
                         "the builder created a custom/ container")
        self.assertEqual(_tree_digest(self.root / "acme-widgets"), acme_before)
        self.assertEqual(before, {v: wc.artifact_digest(self.root, v) for v in (1, 2, 3)})

        # and a real department still moves through the same call
        department_layout.ensure_specialty_dirs(self.root, "marketing")
        self.assertTrue((self.root / "marketing-growth" / "marketing").is_dir())


class TestNegativeControl(unittest.TestCase):
    """Revert change 2 and case (a) must fail with REFUSED."""

    def test_revert_preservation_refuses(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("migrate_under_test", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        sys.modules["migrate_under_test"] = module
        spec.loader.exec_module(module)

        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            root = base / "departments"
            for specialty in STANDARD:
                _write(root / specialty / "01-role" / "SOP.md", "sop %s\n" % specialty)
            _write(root / "acme-widgets" / "01-role" / "SOP.md", "acme\n")
            digest_before = wc.artifact_digest(root)

            # Revert change 2: every unknown folder is a move again, including
            # acme-widgets, which would be renamed into custom/acme-widgets.
            def old_plan_moves(departments_root, preserved=None, refused=None):
                r = pathlib.Path(departments_root)
                ids = set(department_layout.department_ids())
                moves = []
                for entry in sorted(r.iterdir(), key=lambda p: p.name):
                    if entry.is_symlink() or not entry.is_dir():
                        continue
                    if entry.name in ids:
                        continue
                    dept = department_layout.department_of(entry.name)
                    moves.append({"specialty": entry.name, "department": dept,
                                  "from": str(entry), "to": str(r / dept / entry.name),
                                  "relative_target": "%s/%s" % (dept, entry.name)})
                return moves

            module.plan_moves = old_plan_moves
            reindex = base / "r.sh"
            reindex.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            health = base / "h.sh"
            health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

            import contextlib
            import io
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = module.migrate(root, apply=True,
                                    reindex_cmd="sh %s" % reindex,
                                    health_cmd="sh %s" % health,
                                    receipt_path=base / "receipt.json")

            self.assertEqual(rc, 2, "reverted plan_moves did not refuse (rc=%s)" % rc)
            self.assertIn("REFUSED", err.getvalue())
            self.assertEqual(wc.artifact_digest(root), digest_before,
                             "a refused run changed the tree")
            self.assertTrue((root / "acme-widgets" / "01-role" / "SOP.md").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
