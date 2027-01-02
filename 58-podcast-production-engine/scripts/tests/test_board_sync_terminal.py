#!/usr/bin/env python3
"""
test_board_sync_terminal.py -- hermetic tests for terminal job cards in
board_sync.py. Stdlib unittest only; no network and no live board.

Covers:
  * a complete job whose card is left in a working lane is corrected to done
    and its Podbean permalink is registered as completion evidence;
  * a failed job whose card is left in a working lane is corrected to blocked
    with the fail triad;
  * a terminal job already on its final lane is left alone;
  * a terminal job with no card mapped never gets a late card created;
  * an unfinished job with no card is still restored.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_board_sync_terminal.py
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
sys.path.insert(0, str(PARENT))
import board_sync  # noqa: E402
import cc_board  # noqa: E402

PERMALINK = "https://pod.example.test/episode/1"


def _make_jobs_db(path, rows):
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT, status TEXT, created_at TEXT, "
            "speech_script_url TEXT, episode_package_url TEXT, episode_title TEXT, "
            "client_id TEXT, show_name TEXT, podbean_permalink TEXT, hold_reason TEXT)"
        )
        conn.executemany(
            "INSERT INTO podcast_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


class BoardSyncTerminalTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "podcast.db")
        _make_jobs_db(self.db_path, [
            ("job-done", "complete", "2027-01-01T00:00:00Z", None, None,
             "Finished episode", "client-a", "Show A", PERMALINK, None),
            ("job-failed", "failed", "2027-01-01T00:00:01Z", None, None,
             "Failed episode", "client-a", "Show A", None, None),
            ("job-done-ok", "complete", "2027-01-01T00:00:02Z", None, None,
             "Closed episode", "client-a", "Show A", None, None),
            ("job-done-nocard", "complete", "2027-01-01T00:00:03Z", None, None,
             "No card episode", "client-a", "Show A", None, None),
        ])
        self.statuses = {
            "task-done": "in_progress",
            "task-failed": "in_progress",
            "task-done-ok": "done",
        }
        self.patches = []
        self.deliverables = []
        self._orig = (cc_board.board_config, cc_board._load_map,
                      cc_board.get_card_status, cc_board.patch_board_card,
                      cc_board.register_deliverable, cc_board.create_board_card)
        cc_board.board_config = lambda env=None: {
            "base_url": "https://cc.example.test", "token": "", "secret": "", "timeout": 5}
        cc_board._load_map = lambda: {
            "job-done": "task-done",
            "job-failed": "task-failed",
            "job-done-ok": "task-done-ok",
        }
        cc_board.get_card_status = lambda task_id, env=None: self.statuses.get(task_id)
        cc_board.patch_board_card = lambda job_id, **kwargs: self.patches.append(
            (job_id, kwargs)) or True
        cc_board.register_deliverable = lambda job_id, **kwargs: self.deliverables.append(
            (job_id, kwargs)) or True
        cc_board.create_board_card = lambda *a, **k: self.fail("no card restore expected")

    def tearDown(self):
        (cc_board.board_config, cc_board._load_map, cc_board.get_card_status,
         cc_board.patch_board_card, cc_board.register_deliverable,
         cc_board.create_board_card) = self._orig
        self._tmp.cleanup()

    def test_terminal_cards_are_corrected_and_missing_terminal_card_is_not_restored(self):
        result = board_sync.sync(self.db_path)
        self.assertEqual(result, {"synced": 0, "restored": 0, "corrected": 2, "behind": False})
        self.assertEqual(self.deliverables, [
            ("job-done", {"permalink": PERMALINK}),
        ])
        self.assertEqual(self.patches, [
            ("job-done", {"phase": "complete", "status": "done", "deliverable_url": None}),
            ("job-failed", {
                "status": "blocked",
                "blocked_reason": "approval",
                "blocked_on_human": "operator",
                "ask": "Podcast episode run failed - operator review needed",
            }),
        ])

    def test_unfinished_missing_card_still_restored(self):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "INSERT INTO podcast_jobs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("job-new", "received", "2027-01-01T00:00:09Z", None, None,
                 "New episode", "client-a", "Show A", None, None))
            conn.commit()
        finally:
            conn.close()
        self.statuses["task-new"] = "in_progress"
        cc_board.create_board_card = lambda *a, **k: "task-new"
        result = board_sync.sync(self.db_path)
        self.assertEqual(result["restored"], 1)
        self.assertEqual(result["corrected"], 2)
        self.assertFalse(result["behind"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
