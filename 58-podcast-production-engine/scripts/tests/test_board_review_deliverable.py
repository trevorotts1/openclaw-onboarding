#!/usr/bin/env python3
"""
test_board_review_deliverable.py -- hermetic tests for the review-move
completion evidence across cc_board.py, board_sync.py and podcast_state.py.
Stdlib unittest only; no network and no live board.

Covers:
  * patch_board_card sends deliverable_url with a review move only.
  * _expected_lane maps in_qc to review only when the job has a link.
  * board_sync corrects an in_qc card to review with the job link, and keeps a
    link-less in_qc job in progress without reporting the board behind.
  * _board_patch_phase sends --deliverable-url for review, else in_progress.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_board_review_deliverable.py
"""

import json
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
import podcast_state  # noqa: E402

ENV = {"CC_BASE_URL": "https://cc.example.test"}
SCRIPT_URL = "https://docs.example.test/episode/script"
PACKAGE_URL = "https://docs.example.test/episode/package"


class _FakeResp:
    def __init__(self, status, payload):
        self._status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def getcode(self):
        return self._status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Recorder:
    def __init__(self):
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append({
            "method": req.get_method(),
            "url": req.full_url,
            "body": req.data.decode("utf-8") if req.data else "",
        })
        return _FakeResp(200, {"id": "task-review", "status": "review"})


class ReviewPatchPayloadTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_dir = cc_board._STATE_DIR
        self._orig_file = cc_board._STATE_FILE
        self._orig_open = cc_board._open_keyed
        cc_board._STATE_DIR = Path(self._tmp.name)
        cc_board._STATE_FILE = cc_board._STATE_DIR / "board-map.json"
        cc_board._STATE_FILE.write_text(json.dumps({"job-review": "task-review"}))
        self.rec = _Recorder()
        cc_board._open_keyed = self.rec

    def tearDown(self):
        cc_board._STATE_DIR = self._orig_dir
        cc_board._STATE_FILE = self._orig_file
        cc_board._open_keyed = self._orig_open
        self._tmp.cleanup()

    def test_review_patch_carries_deliverable_url(self):
        ok = cc_board.patch_board_card("job-review", phase="in_qc", status="review",
                                       deliverable_url=SCRIPT_URL, env=ENV)
        self.assertTrue(ok)
        body = json.loads(self.rec.requests[-1]["body"])
        self.assertEqual(body["status"], "review")
        self.assertEqual(body["phase_id"], "in_qc")
        self.assertEqual(body["deliverable_url"], SCRIPT_URL)

    def test_review_patch_without_link_omits_deliverable_url(self):
        ok = cc_board.patch_board_card("job-review", phase="in_qc", status="review", env=ENV)
        self.assertTrue(ok)
        body = json.loads(self.rec.requests[-1]["body"])
        self.assertNotIn("deliverable_url", body)

    def test_non_review_patch_omits_deliverable_url(self):
        ok = cc_board.patch_board_card("job-review", phase="writing", status="in_progress",
                                       deliverable_url=SCRIPT_URL, env=ENV)
        self.assertTrue(ok)
        body = json.loads(self.rec.requests[-1]["body"])
        self.assertNotIn("deliverable_url", body)


def _make_jobs_db(path, rows):
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT, status TEXT, created_at TEXT, "
            "speech_script_url TEXT, episode_package_url TEXT)"
        )
        conn.executemany("INSERT INTO podcast_jobs VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
    finally:
        conn.close()


class BoardSyncReviewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "podcast.db")
        _make_jobs_db(self.db_path, [
            ("job-link", "in_qc", "2027-01-01T00:00:00Z", SCRIPT_URL, None),
            ("job-nolink", "in_qc", "2027-01-01T00:00:01Z", None, None),
        ])
        self.patches = []
        self._orig = (cc_board.board_config, cc_board._load_map,
                      cc_board.get_card_status, cc_board.patch_board_card,
                      cc_board.create_board_card)
        cc_board.board_config = lambda env=None: {
            "base_url": "https://cc.example.test", "token": "", "secret": "", "timeout": 5}
        cc_board._load_map = lambda: {"job-link": "task-link", "job-nolink": "task-nolink"}
        cc_board.get_card_status = lambda task_id, env=None: "in_progress"

        def _patch(job_id, **kwargs):
            self.patches.append((job_id, kwargs))
            return True

        cc_board.patch_board_card = _patch
        cc_board.create_board_card = lambda *a, **k: self.fail("no card restore expected")

    def tearDown(self):
        (cc_board.board_config, cc_board._load_map, cc_board.get_card_status,
         cc_board.patch_board_card, cc_board.create_board_card) = self._orig
        self._tmp.cleanup()

    def test_expected_lane_uses_link_for_in_qc(self):
        self.assertEqual(board_sync._expected_lane("in_qc", True), "review")
        self.assertEqual(board_sync._expected_lane("in_qc", False), "in_progress")
        self.assertEqual(board_sync._expected_lane("writing", True), "in_progress")

    def test_job_deliverable_url_prefers_script_then_package(self):
        self.assertEqual(
            board_sync._job_deliverable_url(
                {"speech_script_url": SCRIPT_URL, "episode_package_url": PACKAGE_URL}),
            SCRIPT_URL)
        self.assertEqual(
            board_sync._job_deliverable_url(
                {"speech_script_url": None, "episode_package_url": PACKAGE_URL}),
            PACKAGE_URL)
        self.assertEqual(
            board_sync._job_deliverable_url(
                {"speech_script_url": "not-a-url", "episode_package_url": ""}),
            "")

    def test_in_qc_with_link_corrects_to_review_and_linkless_stays_in_progress(self):
        result = board_sync.sync(self.db_path)
        self.assertEqual(result, {"synced": 1, "restored": 0, "corrected": 1, "behind": False})
        self.assertEqual(self.patches, [
            ("job-link", {"phase": "in_qc", "status": "review", "deliverable_url": SCRIPT_URL}),
        ])

    def test_linkless_review_card_is_returned_to_in_progress(self):
        cc_board.get_card_status = lambda task_id, env=None: (
            "review" if task_id == "task-link" else "review")
        result = board_sync.sync(self.db_path)
        self.assertEqual(result, {"synced": 1, "restored": 0, "corrected": 1, "behind": False})
        self.assertEqual(self.patches, [
            ("job-nolink", {"phase": "in_qc", "status": "in_progress", "deliverable_url": None}),
        ])


class PodcastStatePatchPhaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "podcast.db")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "CREATE TABLE podcast_jobs (job_id TEXT, speech_script_url TEXT, "
                "episode_package_url TEXT)"
            )
            conn.executemany("INSERT INTO podcast_jobs VALUES (?, ?, ?)", [
                ("job-script", SCRIPT_URL, None),
                ("job-package", None, PACKAGE_URL),
                ("job-none", None, None),
            ])
            conn.commit()
        finally:
            conn.close()
        self.calls = []
        self._orig_resolve = podcast_state.resolve_db_path
        self._orig_call = podcast_state._board_call
        podcast_state.resolve_db_path = lambda explicit=None: self.db_path
        podcast_state._board_call = lambda cmd, ctx: self.calls.append((cmd, ctx))

    def tearDown(self):
        podcast_state.resolve_db_path = self._orig_resolve
        podcast_state._board_call = self._orig_call
        self._tmp.cleanup()

    @staticmethod
    def _flag(cmd, flag):
        return cmd[cmd.index(flag) + 1] if flag in cmd else None

    def test_review_move_sends_script_link_as_deliverable(self):
        podcast_state._board_patch_phase("job-script", "in_qc", "review")
        cmd = self.calls[-1][0]
        self.assertEqual(self._flag(cmd, "--status"), "review")
        self.assertEqual(self._flag(cmd, "--deliverable-url"), SCRIPT_URL)
        self.assertIsNone(self._flag(cmd, "--permalink"))

    def test_review_move_falls_back_to_package_link(self):
        podcast_state._board_patch_phase("job-package", "in_qc", "review")
        cmd = self.calls[-1][0]
        self.assertEqual(self._flag(cmd, "--status"), "review")
        self.assertEqual(self._flag(cmd, "--deliverable-url"), PACKAGE_URL)

    def test_review_move_without_link_stays_in_progress(self):
        podcast_state._board_patch_phase("job-none", "in_qc", "review")
        cmd = self.calls[-1][0]
        self.assertEqual(self._flag(cmd, "--status"), "in_progress")
        self.assertIsNone(self._flag(cmd, "--deliverable-url"))

    def test_non_review_move_is_unchanged(self):
        podcast_state._board_patch_phase("job-none", "writing", "in_progress")
        cmd = self.calls[-1][0]
        self.assertEqual(self._flag(cmd, "--phase"), "writing")
        self.assertEqual(self._flag(cmd, "--status"), "in_progress")
        self.assertIsNone(self._flag(cmd, "--deliverable-url"))

    def test_review_move_missing_database_stays_in_progress_without_creating_it(self):
        missing = os.path.join(self._tmp.name, "absent.db")
        podcast_state.resolve_db_path = lambda explicit=None: missing
        podcast_state._board_patch_phase("job-script", "in_qc", "review")
        cmd = self.calls[-1][0]
        self.assertEqual(self._flag(cmd, "--status"), "in_progress")
        self.assertFalse(os.path.exists(missing))


if __name__ == "__main__":
    unittest.main(verbosity=2)
