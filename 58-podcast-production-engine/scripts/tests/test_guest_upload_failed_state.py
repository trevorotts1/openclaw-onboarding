#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: failed cloud upload clear state
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no Google Drive, no live database: a
# throwaway job database and temp upload folder. Proves a cloud outage during
# guest_sample_store.py put leaves the speaker uploaded, returns upload_failed,
# keeps the temp clip for retry, and job_events saves the upload_failed voice
# status the guest page can show and retry.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_upload_failed_state.py
# =============================================================================
"""A failed cloud upload is stored as a clear upload_failed state the guest page can show."""

import argparse
import hashlib
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load("podcast_state", _SCRIPTS / "podcast_state.py")
GS = _load("guest_sample_store", _SCRIPTS / "guest_sample_store.py")
JE = _load("job_events", _SCRIPTS / "job_events.py")

CLIP_BYTES = b"fixture-audio-bytes-not-real"


class _FakeDrive:
    def folder_meta(self):
        raise GS.DriveError("Google API host unreachable after 3 attempts (gaierror)")


class UploadFailedStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="guest-upload-failed-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "podcast-engine.db")
        self.events = os.path.join(self.dir, "events")
        self.conn = PS.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, show_name, host_name, status) "
            "VALUES ('pj_1','fixture-client','loc-1','guest-one','fp-1',"
            "'interview_style_podcast','provocative','duo','Fixture Show','Host','received')")
        self.conn.execute(
            "INSERT INTO podcast_invitations (invitation_id, job_id, contact_id, "
            "show_name, product, purpose, token_hash, token_expires_at, state) "
            "VALUES ('inv_1','pj_1','guest-one','Fixture Show','duo','interview',"
            "'hash-inv-1','2027-01-08 12:00:00','sent')")
        self.conn.execute(
            "INSERT INTO podcast_speakers (speaker_id, job_id, contact_id, speaker_index, "
            "role, display_name) VALUES ('spk_1','pj_1','guest-one',1,'guest','Guest One')")
        self.conn.commit()
        self.clip_dir = Path(self.dir, "guest-voice-tmp", "inv_1")
        self.clip_dir.mkdir(parents=True)
        (self.clip_dir / "voice.webm").write_bytes(CLIP_BYTES)
        meta = {"uploaded_at": "2027-01-01T12:00:00.000Z", "wording_version": "v1",
                "sha256": hashlib.sha256(CLIP_BYTES).hexdigest(),
                "consented": True, "invitation_id": "inv_1", "file": "voice.webm",
                "mime": "audio/webm"}
        (self.clip_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def _put(self):
        rules = GS._load_voice_rules()
        settings = {"folder": "folder-fixture", "account": "account-fixture",
                    "sa": {}, "key_path": "key-fixture", "key_source": "fixture",
                    "configured": True}
        with mock.patch.object(GS, "require_storage_settings", return_value=settings), \
                mock.patch.object(GS, "_make_client", return_value=_FakeDrive()), \
                mock.patch.object(GS, "_run_sound_check",
                                  return_value=({"ok": True, "transcript": "hello there",
                                                 "seconds": 14.0}, None)):
            return GS.cmd_put(argparse.Namespace(invitation_id="inv_1"), self.db, rules)

    def _sample_state(self):
        row = sqlite3.connect(self.db).execute(
            "SELECT sample_state FROM podcast_speakers WHERE speaker_id = 'spk_1'").fetchone()
        return row[0]

    def test_put_cloud_outage_returns_upload_failed_and_keeps_the_clip(self):
        code, payload = self._put()
        self.assertEqual(code, GS.EXIT_ERROR)
        self.assertIs(payload.get("upload_failed"), True, payload)
        self.assertEqual(payload.get("speaker_state"), "uploaded")
        self.assertEqual(self._sample_state(), "uploaded",
                         "the speaker stays uploaded for Retry upload")
        self.assertTrue((self.clip_dir / "voice.webm").is_file(),
                        "the temp clip survives for a retry")
        self.assertIn("upload_failed", json.dumps(payload))

    def test_job_events_saves_the_upload_failed_guest_state(self):
        _code, payload = self._put()
        os.makedirs(self.events, exist_ok=True)
        event = {"source": "podcast-event", "event_id": "ev_upload_1",
                 "event": "voice_uploaded", "at": "2027-01-02T01:00:00Z",
                 "job_id": "pj_1", "contact_id": "guest-one",
                 "invitation_id": "inv_1"}
        path = os.path.join(self.events, "ev_upload_1.json")
        Path(path).write_text(json.dumps(event), encoding="utf-8")
        with mock.patch.object(JE, "_run_capture",
                               return_value=(1, json.dumps(payload), "")):
            result, code = JE.handle_file(self.events, path, self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(result["sample_state"], "upload_failed")
        status_path = Path(self.dir, "guest-voice-status", "inv_1.json")
        self.assertTrue(status_path.is_file())
        saved = json.loads(status_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["sample_state"], "upload_failed")
        self.assertIn("unreachable", saved["reason"])
        self.assertEqual(self._sample_state(), "uploaded")


if __name__ == "__main__":
    unittest.main(verbosity=2)
