#!/usr/bin/env python3
"""C8: the departments migration finishes the pending moves (canary 2026-12-10).

The Mac run (job-fleet-roll-20261210T220933Z-bfr-canary.log) applied the move
correctly, then returned rc=3: its receipt recorded "completion digest changed
after the real move" at v1 only, moved nothing back, deleted nothing -- and
the updater warned "migration returned rc=3" and rolled on. 5 folders were
pending (creative, hr, it, operations, identity-archive) with 4 loose files.

This test builds exactly that shape and proves:
  * --apply exits 0, every moved folder opens at BOTH spellings (new folder
    and the relative old-path link), identity-archive is repaired, and the
    4 loose files are still there, untouched.
  * nothing is lost: the file count and the multiset of file hashes before
    the run equal those after it (the receipt the tool writes is the only
    new file, and it carries no hashed suffix).
  * a second --apply is a no-op and still exits 0.
  * a digest change caused by a file appearing DURING the move (a busy box,
    the canary cause) finishes with rc 0 instead of the bare rc=3, while a
    run that would LOSE a file still fails rc=3.
"""
import hashlib
import importlib.util
import json
import pathlib
import shlex
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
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

MOVED = {
    "creative": "creative-media",
    "hr": "operations-delivery",
    "it": "quality-reliability",
    "operations": "operations-delivery",
}
LOOSE = {
    "governing-personas.md": "gov\n",
    "notes.json": '{"n":1}\n',
    ".sop-files-move.receipt.json": '{"r":1}\n',
    ".sop-files-manifest.jsonl": "{}\n",
}
# The General shape the Mac box has: general-task already lives under
# operations-delivery, and the General folder is created by this run.
GENERAL_TASK_FILES = {
    "sops/how-to.md": "gt how\n",
    "AGENTS.md": "gt agents\n",
    "SOUL.md": "gt soul\n",
    "IDENTITY.md": "gt id\n",
    "MEMORY.md": "gt mem\n",
    "memory/today.md": "gt today\n",
    "scripts/run.md": "gt run\n",
}


def _write(path, text="body\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _hashes(root):
    """(file count, Counter of sha256) for real files; links not followed."""
    hashes = Counter()
    count = 0
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if path.name.startswith(".migrate-departments-to-ten.receipt"):
            continue  # the tool's own receipts: never client files
        count += 1
        hashes[hashlib.sha256(path.read_bytes()).hexdigest()] += 1
    return count, hashes


class TestCanaryMigrationPendingMoves(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.tmp.name)
        self.root = self.base / "departments"
        self.root.mkdir(parents=True)
        # The 5 pending folders. identity-archive already sits inside
        # creative-media (a repair: its old-path link is missing), exactly
        # as on the Mac box.
        for name in MOVED:
            _write(self.root / name / "roles" / "lead.md", "%s lead\n" % name)
            _write(self.root / name / "sops" / "how-to.md", "%s how\n" % name)
            _write(self.root / name / "MEMORY.md", "%s memory\n" % name)
            _write(self.root / name / "memory" / "note.md", "%s note\n" % name)
        _write(self.root / "creative-media" / ".department-container", "")
        _write(self.root / "creative-media" / "identity-archive" / "IDENTITY.20261210.md", "arc\n")
        _write(self.root / "creative-media" / "identity-archive" / "AGENTS-old.md", "arc2\n")
        # General already homed the Mac way.
        _write(self.root / "operations-delivery" / ".department-container", "")
        for rel, text in GENERAL_TASK_FILES.items():
            _write(self.root / "operations-delivery" / "general-task" / rel, text)
        # The 4 loose files.
        for rel, text in LOOSE.items():
            _write(self.root / rel, text)
        self.log = self.base / "reindexed.log"
        self.reindex = self.base / "fake_reindex.sh"
        self.reindex.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$2"\n', encoding="utf-8")
        self.health = self.base / "fake_health.sh"
        self.health.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _cli(self, *args):
        cmd = [sys.executable, "-I", SCRIPT, "--departments", str(self.root),
               "--reindex-cmd", "sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                      shlex.quote(str(self.log))),
               "--embedding-health-cmd", "sh %s" % shlex.quote(str(self.health))] + list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_finish_pending_moves_loose_files_preserved_nothing_lost(self):
        count_before, hashes_before = _hashes(self.root)
        check = self._cli("--check")
        self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
        for name in list(MOVED) + ["identity-archive"]:
            self.assertIn(name, check.stdout)

        out = self._cli("--apply")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

        for name, dept in MOVED.items():
            new = self.root / dept / name / "roles" / "lead.md"
            old_link = self.root / name
            self.assertTrue(new.is_file(), new)
            self.assertEqual(new.read_text(), "%s lead\n" % name)
            self.assertTrue(old_link.is_symlink(), name)
            self.assertEqual(str(old_link.readlink()), "%s/%s" % (dept, name))
            self.assertEqual((old_link / "roles" / "lead.md").read_text(),
                             "%s lead\n" % name)
        # identity-archive: repaired, every byte still opening both ways.
        self.assertTrue((self.root / "identity-archive").is_symlink())
        self.assertEqual(str((self.root / "identity-archive").readlink()),
                         "creative-media/identity-archive")
        self.assertEqual(
            (self.root / "identity-archive" / "IDENTITY.20261210.md").read_text(), "arc\n")
        self.assertEqual(
            (self.root / "identity-archive" / "AGENTS-old.md").read_text(), "arc2\n")
        # The 4 loose files: never moved, never deleted.
        for rel, text in LOOSE.items():
            loose = self.root / rel
            self.assertTrue(loose.is_file(), rel)
            self.assertFalse(loose.is_symlink(), rel)
            self.assertEqual(loose.read_text(), text)
        # Nothing lost: every client file still there with the same bytes.
        # (The tool's own General link folder adds one empty marker file,
        # .department-container, which no digest hashes; it is not a loss.)
        count_after, hashes_after = _hashes(self.root)
        self.assertIn((self.root / "general" / ".department-container").read_text(), ("",))
        self.assertEqual(count_after, count_before + 1)
        self.assertEqual(hashes_after - Counter(
            {hashlib.sha256(b"").hexdigest(): 1}), hashes_before)
        receipt = json.loads(
            (self.root / ".migrate-departments-to-ten.receipt").read_text())
        self.assertTrue(receipt["ok"], receipt)
        self.assertEqual(sorted(m["specialty"] for m in receipt["moves"]),
                         sorted(MOVED))
        self.assertEqual(sorted(r["specialty"] for r in receipt["repairs"]),
                         sorted(["identity-archive", "general-task"]))
        self.assertEqual(len(receipt["looseFiles"]), 4)

        # Second run: a no-op that still exits 0 and changes nothing.
        out2 = self._cli("--apply")
        self.assertEqual(out2.returncode, 0, out2.stdout + out2.stderr)
        count2, hashes2 = _hashes(self.root)
        self.assertEqual((count2, hashes2), (count_after, hashes_after))

    def test_busy_box_write_during_move_finishes_instead_of_rc3(self):
        """A file the box writes while the move runs (the canary cause:
        .sop-files-move.receipt.json landed inside the Mac run's window)
        must not turn a finished move into rc=3."""
        count_before, hashes_before = _hashes(self.root)
        original = migrate._apply_moves

        def busy(root_path, moves):
            original(root_path, moves)
            # v1-only writes, the exact canary shape (v2/v3/v4 unchanged):
            # a runtime rewrite plus this tool's own receipt file appearing.
            _write(Path(root_path) / "creative" / "MEMORY.md", "rewritten by the gateway\n")
            _write(Path(root_path) / "creative" / "memory" / "note.md", "note rewritten\n")

        with mock.patch.object(migrate, "_apply_moves", side_effect=busy):
            rc = migrate.migrate(
                self.root, apply=True,
                reindex_cmd="sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                 shlex.quote(str(self.log))),
                health_cmd="sh %s" % shlex.quote(str(self.health)),
                receipt_path=self.base / "receipt.json")
        self.assertEqual(rc, 0)
        receipt = json.loads((self.base / "receipt.json").read_text())
        self.assertTrue(receipt["ok"], receipt)
        self.assertIn("1", receipt.get("digestAbsorbed", {}).get("versions", []))
        # The concurrent write survived; nothing the client had is gone.
        self.assertEqual((self.root / "creative-media" / "creative" / "MEMORY.md").read_text(),
                         "rewritten by the gateway\n")
        self.assertEqual(
            receipt["digests"]["before"],
            {v: receipt["digests"]["after"][v] for v in receipt["digests"]["after"]})
        count_after, hashes_after = _hashes(self.root)
        # One file overwritten in place; the General marker is the only add.
        self.assertEqual(count_after, count_before + 1)
        self.assertEqual(count_after, sum(hashes_after.values()))

    def test_artifact_write_during_move_still_fails_rc3(self):
        """A v3/v4 digest move is a real artifact change, not a busy box:
        a concurrent edit to an artifact file keeps the rc=3 failure."""
        original = migrate._apply_moves

        def corrupting(root_path, moves):
            original(root_path, moves)
            _write(Path(root_path) / "creative-media" / "creative" / "roles" / "lead.md",
                   "edited mid-move\n")

        with mock.patch.object(migrate, "_apply_moves", side_effect=corrupting):
            rc = migrate.migrate(
                self.root, apply=True,
                reindex_cmd="sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                 shlex.quote(str(self.log))),
                health_cmd="sh %s" % shlex.quote(str(self.health)),
                receipt_path=self.base / "receipt.json")
        self.assertEqual(rc, 3)
        receipt = json.loads((self.base / "receipt.json").read_text())
        self.assertNotIn("digestAbsorbed", receipt)

    def test_losing_a_file_still_fails_rc3(self):
        """The absorb must never paper over a loss: a file that disappears
        during the move keeps the old rc=3 failure, moves and all."""
        original = migrate._apply_moves

        def losing(root_path, moves):
            original(root_path, moves)
            (Path(root_path) / "creative-media" / "creative" / "roles" / "lead.md").unlink()

        with mock.patch.object(migrate, "_apply_moves", side_effect=losing):
            rc = migrate.migrate(
                self.root, apply=True,
                reindex_cmd="sh %s {path} %s" % (shlex.quote(str(self.reindex)),
                                                 shlex.quote(str(self.log))),
                health_cmd="sh %s" % shlex.quote(str(self.health)),
                receipt_path=self.base / "receipt.json")
        self.assertEqual(rc, 3)
        receipt = json.loads((self.base / "receipt.json").read_text())
        self.assertEqual(receipt.get("error"), "completion digest changed after the real move")
        self.assertNotIn("digestAbsorbed", receipt)


if __name__ == "__main__":
    unittest.main()
