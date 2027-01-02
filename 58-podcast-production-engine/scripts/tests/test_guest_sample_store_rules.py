#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest sample store honesty rules
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no Google Drive, no live database: a
# throwaway job database and temp upload folder plus a fake Drive client.
# Proves a stored sample keeps the true upload time from meta.json (and its
# 14 day never-published expiry), the sound check names the speaker, not the
# job submitter, and the storage folder is refused when any permission is not
# the owner's.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_sample_store_rules.py
# =============================================================================
"""Guest samples keep the true upload time, the speaker's own name and a private folder."""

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

CLIP_BYTES = b"fixture-audio-bytes-not-real"
UPLOADED_AT = "2027-01-01T12:00:00.000Z"


class _FakeDrive:
    def folder_meta(self):
        return {"id": "folder-fixture"}

    def ensure_folder_private(self):
        return None

    def storage_quota(self):
        return {}

    def list_by_name(self, name):
        return []

    def upload(self, name, mime, data):
        return {"id": "file-fixture"}

    def download(self, file_id):
        return CLIP_BYTES

    def get_meta(self, file_id):
        return {"id": file_id, "size": str(len(CLIP_BYTES))}


class UploadTimeKeptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sample-store-time-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "podcast-engine.db")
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
        clip_dir = Path(self.dir, "guest-voice-tmp", "inv_1")
        clip_dir.mkdir(parents=True)
        (clip_dir / "voice.webm").write_bytes(CLIP_BYTES)
        meta = {"uploaded_at": UPLOADED_AT, "wording_version": "v1",
                "sha256": hashlib.sha256(CLIP_BYTES).hexdigest(),
                "consented": True, "invitation_id": "inv_1", "file": "voice.webm",
                "mime": "audio/webm"}
        (clip_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def test_stored_sample_keeps_the_true_upload_time_and_expiry(self):
        rules = GS._load_voice_rules()
        settings = {"folder": "folder-fixture", "account": "account-fixture",
                    "sa": {}, "key_path": "key-fixture", "key_source": "fixture",
                    "configured": True}
        with mock.patch.object(GS, "require_storage_settings", return_value=settings), \
                mock.patch.object(GS, "_make_client", return_value=_FakeDrive()), \
                mock.patch.object(GS, "_run_sound_check",
                                  return_value=({"ok": True, "transcript": "hello there",
                                                 "seconds": 14.0}, None)):
            code, payload = GS.cmd_put(
                argparse.Namespace(invitation_id="inv_1"), self.db, rules)
        self.assertEqual(code, GS.EXIT_OK, payload)
        row = self.conn.execute(
            "SELECT uploaded_at, expires_at FROM podcast_voice_samples WHERE sample_id = ?",
            (payload["sample_id"],)).fetchone()
        self.assertEqual(row["uploaded_at"], "2027-01-01 12:00:00",
                         "the upload time from meta.json is kept, not the storage time")
        self.assertEqual(row["expires_at"], "2027-01-15 12:00:00",
                         "the keep window runs from the true upload time")


class SpeakerNameTests(unittest.TestCase):
    def test_speaker_display_name_beats_the_job_submitter(self):
        job = {"submitter_first_name": "Alice"}
        speaker = {"display_name": "Beatrice Two"}
        self.assertEqual(GS._guest_first_name(job, speaker), "Beatrice")

    def test_job_submitter_is_only_a_fallback(self):
        self.assertEqual(GS._guest_first_name({"submitter_first_name": "Alice"}, {}),
                         "Alice")
        self.assertEqual(GS._guest_first_name({}, {}), "")


class FolderPrivacyTests(unittest.TestCase):
    def _client(self, perms):
        client = GS.DriveClient({}, "account-fixture", "folder-fixture")
        patcher = mock.patch.object(client, "folder_permissions", return_value=perms)
        patcher.start()
        self.addCleanup(patcher.stop)
        return client

    def test_owner_only_folder_is_private(self):
        client = self._client([{"id": "p1", "type": "user", "role": "owner"}])
        client.ensure_folder_private()

    def test_public_anyone_link_is_refused(self):
        client = self._client([{"id": "p1", "type": "user", "role": "owner"},
                               {"id": "p2", "type": "anyone", "role": "reader"}])
        with self.assertRaises(GS.ConfigError) as ctx:
            client.ensure_folder_private()
        self.assertIn("anyone", str(ctx.exception))

    def test_named_group_and_domain_shares_are_refused(self):
        for offending in (
                {"id": "p2", "type": "group", "role": "reader"},
                {"id": "p2", "type": "domain", "role": "writer"},
                {"id": "p2", "type": "user", "role": "writer"},
                {"id": "p2", "type": "user", "role": "reader"},
                {"id": "p2", "type": "user", "role": ""}):
            client = self._client([{"id": "p1", "type": "user", "role": "owner"},
                                   offending])
            with self.assertRaises(GS.ConfigError, msg=offending) as ctx:
                client.ensure_folder_private()
            self.assertIn("not private", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
