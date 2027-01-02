#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: group_record.py rule tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: the real podcast_state.py against a temp
# database. No network, no Convert and Flow call, no home database.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_group_record_rules.py
# =============================================================================
"""Preview and Start now use the same ready-guest minimum."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_STATE = _SCRIPTS / "podcast_state.py"
_GROUP_RECORD = _SCRIPTS / "group_record.py"


def _stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class GroupRecordPreviewFloorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="group-record-rules-")
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.state_dir = self.root / "engine-state"
        self.env = dict(
            os.environ,
            PODCAST_DB_PATH=str(self.db),
            PODCAST_ENGINE_STATE_DIR=str(self.state_dir),
        )
        self._saved_env = {k: os.environ.get(k)
                           for k in ("PODCAST_DB_PATH", "PODCAST_ENGINE_STATE_DIR")}
        os.environ["PODCAST_DB_PATH"] = str(self.db)
        os.environ["PODCAST_ENGINE_STATE_DIR"] = str(self.state_dir)
        self.assertEqual(self._state("init").returncode, 0)

    def tearDown(self):
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json"]
            + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _run(self, *args):
        return subprocess.run(
            [sys.executable, str(_GROUP_RECORD), *[str(a) for a in args]],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _make_group(self, deadline, min_guests=None, max_guests=None):
        payload = self.root / "payload.json"
        payload.write_text(
            json.dumps({"preset": "interview", "_test": True,
                        "show_name": "Fixture Show"}),
            encoding="utf-8",
        )
        job_id = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", "host-one",
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", "Fixture Show",
            "--product", "roundtable"))["job_id"]
        args = ["group", "create", "--job-id", job_id, "--deadline-at", deadline]
        if min_guests is not None:
            args += ["--min-guests", min_guests]
        if max_guests is not None:
            args += ["--max-guests", max_guests]
        self._data(self._state(*args))
        return job_id

    def _add_guest(self, job_id, contact_id, ready):
        args = ["speaker", "add", "--job-id", job_id, "--role", "guest",
                "--contact-id", contact_id, "--display-name", "Guest " + contact_id]
        if ready:
            args += ["--answers-state", "finished", "--sample-state", "ready"]
        self._data(self._state(*args))

    def _group_start(self, job_id):
        payload = self.root / "group_start.json"
        payload.write_text(
            json.dumps({"event": "group_start", "job_id": job_id, "data": {}}),
            encoding="utf-8",
        )
        result = self._run("--db-path", self.db, "event", "--payload", payload)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_preview_and_start_use_the_same_ready_guest_minimum(self):
        now = datetime.now(timezone.utc)
        # A row below the launch minimum of 2 (voice-rules.json) must not make
        # the preview say Start now is ready when the start command refuses.
        job_id = self._make_group(_stamp(now + timedelta(hours=72)),
                                  min_guests=1, max_guests=4)
        self._add_guest(job_id, "guest-one", ready=True)

        preview = self._run("--db-path", self.db, "preview", "--job-id", job_id)
        self.assertEqual(preview.returncode, 0, preview.stderr or preview.stdout)
        out = json.loads(preview.stdout)
        self.assertEqual(out["min_guests"], 2)
        self.assertIs(out["can_start"], False)
        refused = self._group_start(job_id)
        self.assertEqual(refused["action"], "refused")
        self.assertEqual(refused["min_guests"], 2)
        self.assertIs(refused["started"], False)

        # With two ready guests both the preview and Start now agree.
        self._add_guest(job_id, "guest-two", ready=True)
        preview = self._run("--db-path", self.db, "preview", "--job-id", job_id)
        self.assertEqual(preview.returncode, 0, preview.stderr or preview.stdout)
        out = json.loads(preview.stdout)
        self.assertEqual(out["min_guests"], 2)
        self.assertIs(out["can_start"], True)
        started = self._group_start(job_id)
        self.assertEqual(started["action"], "started")
        self.assertIs(started["started"], True)


if __name__ == "__main__":
    unittest.main()
