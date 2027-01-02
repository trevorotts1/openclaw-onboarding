#!/usr/bin/env python3
"""
test_rollout_record_show_channels.py -- hermetic tests for the per-show channel
list in rollout_record.py. Stdlib unittest only; no network, no real env files.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_rollout_record_show_channels.py
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
sys.path.insert(0, str(PARENT))
import rollout_record  # noqa: E402


def _write_destination(state_dir, job_id, show_name, channel_id, checked_at):
    job_dir = Path(state_dir) / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "destination.json").write_text(json.dumps({
        "status": "ok" if channel_id else "missing",
        "channel_id": channel_id,
        "show_name": show_name,
        "checked_at": checked_at,
    }), encoding="utf-8")


class ShowChannelsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = self._tmp.name
        self._orig_settings = rollout_record._channel_settings
        self._orig_box_env = rollout_record._box_env
        _write_destination(self.state_dir, "job-a", "Show A", "chan-a",
                           "2027-01-01T00:00:00Z")
        _write_destination(self.state_dir, "job-b", "Show B", "chan-b",
                           "2027-01-01T00:00:02Z")
        _write_destination(self.state_dir, "job-c", "Show C", "",
                           "2027-01-01T00:00:03Z")
        rollout_record._channel_settings = lambda: {
            "PODBEAN_PODCAST_ID": "chan-default",
            "PODBEAN_PODCAST_ID_SHOW_B": "chan-b",
        }
        rollout_record._box_env = lambda keys: "chan-default"

    def tearDown(self):
        rollout_record._channel_settings = self._orig_settings
        rollout_record._box_env = self._orig_box_env
        self._tmp.cleanup()

    def test_every_show_and_setting_listed_and_missing_marked(self):
        channels = rollout_record._show_channels(self.state_dir)
        self.assertEqual(channels, [
            {"show_name": "", "channel_id": "chan-default",
             "env_key": "PODBEAN_PODCAST_ID", "source": "channel_setting",
             "missing": False},
            {"show_name": "Show A", "channel_id": "chan-a", "env_key": "",
             "source": "destination.json", "missing": False},
            {"show_name": "Show B", "channel_id": "chan-b",
             "env_key": "PODBEAN_PODCAST_ID_SHOW_B", "source": "destination.json",
             "missing": False},
            {"show_name": "Show C", "channel_id": "", "env_key": "",
             "source": "", "missing": True},
        ])

    def test_missing_destination_channel_falls_back_to_matching_setting(self):
        _write_destination(self.state_dir, "job-c", "Show C", "",
                           "2027-01-01T00:00:04Z")
        rollout_record._channel_settings = lambda: {
            "PODBEAN_PODCAST_ID_SHOW_C": "chan-c",
        }
        channels = rollout_record._show_channels(self.state_dir)
        show_c = [e for e in channels if e["show_name"] == "Show C"][0]
        self.assertEqual(show_c, {
            "show_name": "Show C", "channel_id": "chan-c",
            "env_key": "PODBEAN_PODCAST_ID_SHOW_C", "source": "channel_setting",
            "missing": False,
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
