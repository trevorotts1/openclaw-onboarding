#!/usr/bin/env python3
"""Dec 19 roll blockers (fix 2 and fix 3).

Fix 2: a department IDENTITY.md a legitimate writer already changed after the
converter recorded its digest is healed (digest re-recorded); a hand edit is not.
Fix 3: embedding_health counts live SOPs without a vector even when `sops` has
no deleted_at column, so the updater's missing-only backfill actually runs.

Run: python3 -I tests/unit/dec19-fable-updater-fixes.test.py
"""
import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    spec.loader.exec_module(mod)
    return mod


core_files = load("core_files_dec19", REPO / "23-ai-workforce-blueprint/scripts/core_files.py")
health = load("embedding_health_dec19", REPO / "shared-utils/embedding_health.py")


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


BASE = "Creative head identity.\n"
CARD = ("\n# Creative\n<!-- CORE-FILES:BEGIN ROLE-CARD -->\ncard body\n"
        "<!-- CORE-FILES:END ROLE-CARD -->\n")


class IdentityDigestHeal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.ident = self.tmp / "workspace" / "departments" / "creative" / "IDENTITY.md"
        self.ident.parent.mkdir(parents=True)
        self.receipt = self.tmp / "workspace" / ".core-company-convert.receipt.json"

    def record(self, recorded_text):
        self.receipt.write_text(json.dumps({
            "files_moved": [str(self.ident)],
            "moved_hashes": {"creative/IDENTITY.md": sha(recorded_text)},
        }), encoding="utf-8")

    def sync(self):
        snap = core_files._moved_snapshot(self.tmp, [])
        core_files._sync_convert_digests(snap, [], {})
        return json.loads(self.receipt.read_text())["moved_hashes"]["creative/IDENTITY.md"]

    def test_writer_output_changed_earlier_is_healed(self):
        self.record(BASE)
        self.ident.write_text(BASE + CARD, encoding="utf-8")  # a writer already changed it
        self.assertEqual(self.sync(), sha(BASE + CARD))

    def test_hand_edit_is_not_healed(self):
        self.record(BASE)
        self.ident.write_text(BASE + CARD + "\nsomeone typed this\n", encoding="utf-8")
        self.assertEqual(self.sync(), sha(BASE))

    def test_hand_edit_inside_text_is_not_healed(self):
        self.record(BASE)
        self.ident.write_text("Creative head identity EDITED.\n" + CARD, encoding="utf-8")
        self.assertEqual(self.sync(), sha(BASE))

    def sync_with_edit_during_run(self, edited):
        snap = core_files._moved_snapshot(self.tmp, [])
        self.ident.write_text(edited, encoding="utf-8")  # not this run's write
        core_files._sync_convert_digests(snap, [], {})
        return json.loads(self.receipt.read_text())["moved_hashes"]["creative/IDENTITY.md"]

    def test_hand_edit_during_run_on_unchanged_file_is_not_healed(self):
        self.record(BASE)
        self.ident.write_text(BASE, encoding="utf-8")
        self.assertEqual(self.sync_with_edit_during_run(BASE + "typed mid-run\n"), sha(BASE))

    def test_hand_edit_during_run_on_writer_output_is_not_healed(self):
        self.record(BASE)
        self.ident.write_text(BASE + CARD, encoding="utf-8")
        self.assertEqual(self.sync_with_edit_during_run(BASE + CARD + "typed mid-run\n"), sha(BASE))

    def test_unchanged_file_keeps_digest(self):
        self.record(BASE)
        self.ident.write_text(BASE, encoding="utf-8")
        self.assertEqual(self.sync(), sha(BASE))


class SopGapWithoutDeletedAt(unittest.TestCase):
    def test_gap_counted_without_deleted_at_column(self):
        db = Path(tempfile.mkdtemp()) / "mission-control.db"
        con = sqlite3.connect(db)
        con.executescript(
            "CREATE TABLE sops(id TEXT PRIMARY KEY, name TEXT);"
            "CREATE TABLE sop_embeddings(sop_id TEXT PRIMARY KEY, embedding_model TEXT);"
            "INSERT INTO sops VALUES('a','A'),('b','B'),('c','C');"
            "INSERT INTO sop_embeddings VALUES('a','m');")
        con.commit(); con.close()
        counts = health._read_cc_sop_row_counts(None, db, None, None, None, None)
        self.assertEqual(counts["live_sops_without_vector"], 2)

    def test_gap_with_deleted_at_unchanged(self):
        db = Path(tempfile.mkdtemp()) / "mission-control.db"
        con = sqlite3.connect(db)
        con.executescript(
            "CREATE TABLE sops(id TEXT PRIMARY KEY, name TEXT, deleted_at TEXT);"
            "CREATE TABLE sop_embeddings(sop_id TEXT PRIMARY KEY, embedding_model TEXT);"
            "INSERT INTO sops VALUES('a','A',NULL),('b','B',NULL),('c','C','2026-01-01');"
            "INSERT INTO sop_embeddings VALUES('a','m');")
        con.commit(); con.close()
        counts = health._read_cc_sop_row_counts(None, db, None, None, None, None)
        self.assertEqual(counts["live_sops_without_vector"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
