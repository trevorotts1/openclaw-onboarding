#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: first guest sample on a bridged job (audit fix 29)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB, no Google Drive: throwaway file
# DBs with the real shipped schema, jobs made the real way through the survey
# bridge (webhook/intake_handler.py), a fake Drive client and a fake sound check.
#
# A bridged job keeps its show name in the stored canonical payload and leaves
# the job row empty. guest_sample_store put learns the show with the same one
# lookup the permission check uses (podcast_state _job_show_name: stored
# payload, then job row, then this guest's own invitation), so the sample, the
# permission it grants and the later permission check agree on one show.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_sample_store_show_lookup.py
# =============================================================================
"""A first guest sample on a bridged job uses the same show lookup as the permission check."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"
if str(_WEBHOOK) not in sys.path:
    sys.path.insert(0, str(_WEBHOOK))
import intake_handler  # noqa: E402
import ledger  # noqa: E402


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


class SampleShowLookupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guest-sample-show-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.base = Path(self.tmp) / "state"
        self.base.mkdir(mode=0o700)
        self.jobindex = str(Path(self.tmp) / "job-index")
        os.makedirs(self.jobindex, mode=0o700, exist_ok=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.env = dict(os.environ)
        self.env.update({
            "PODCAST_DB_PATH": self.db,
            "PODCAST_JOBINDEX_DIR": self.jobindex,
            "PODCAST_ENGINE_STATE_DIR": str(self.base),
            "PODCAST_LEDGER_DIR": str(self.base / "intake-ledger"),
        })
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()
        patcher = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": self.db,
            "PODCAST_JOBINDEX_DIR": self.jobindex,
            "PODCAST_ENGINE_STATE_DIR": str(self.base),
            "PODCAST_LEDGER_DIR": str(self.base / "intake-ledger"),
        }, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for var in ("CC_BASE_URL", "PODCAST_TEST_CONTACT_ID", "PODCAST_INTAKE_ROUTE_ID"):
            os.environ.pop(var, None)
        self._jobs = 0
        self.sound_calls = []

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPTS / "podcast_state.py"), "--json", *args],
                              capture_output=True, text=True, timeout=60, env=self.env)

    def _bridge_job(self, product, show_name=None, contact_id="guest-01",
                    client_id="client-one", mode="interview_style_podcast"):
        """Make a job the real way: the survey webhook bridges its canonical
        payload into SQLite and passes no --show-name, so the row stays NULL."""
        canonical = {
            "mode": mode,
            "style": "vulnerable",
            "contact_id": contact_id,
            "location_id": "loc-0001",
            "product": product,
            "host_name": "Host One",
            "first_name": "Guest",
        }
        if show_name is not None:
            canonical["show_name"] = show_name
        self._jobs += 1
        job_key = "pd-%s-%016d" % (contact_id.replace(" ", ""), self._jobs)
        claimed, _rec = ledger.claim(job_key, canonical, state="received", base=str(self.base))
        self.assertTrue(claimed, "ledger claim must create the record")
        verdict = {}
        intake_handler._bridge_and_record(
            job_key, canonical, str(self.base),
            {"route_id": "podcast-intake-" + client_id, "base": str(self.base),
             "mode": "no-flow"},
            verdict, None)
        self.assertEqual(verdict.get("bridge"), "ok", verdict)
        return verdict["job_id"]

    def _invitation(self, job_id, contact_id="guest-01"):
        created = self._ps("invitation", "create", "--job-id", job_id,
                           "--contact-id", contact_id, "--purpose", "interview")
        self.assertEqual(created.returncode, 0, created.stderr)
        inv_id = json.loads(created.stdout)["invitation_id"]
        self._speaker(job_id, contact_id)
        return inv_id

    def _speaker(self, job_id, contact_id="guest-01"):
        r = self._ps("speaker", "add", "--job-id", job_id,
                     "--contact-id", contact_id, "--role", "guest",
                     "--display-name", "Guest One")
        self.assertEqual(r.returncode, 0, r.stderr)

    def _clip(self, invitation_id):
        clip_dir = Path(self.tmp, "guest-voice-tmp", invitation_id)
        clip_dir.mkdir(parents=True, exist_ok=True)
        (clip_dir / "voice.webm").write_bytes(CLIP_BYTES)
        meta = {"uploaded_at": UPLOADED_AT, "wording_version": "v1",
                "sha256": hashlib.sha256(CLIP_BYTES).hexdigest(),
                "consented": True, "invitation_id": invitation_id,
                "file": "voice.webm", "mime": "audio/webm"}
        (clip_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def _put(self, invitation_id):
        rules = GS._load_voice_rules()
        settings = {"folder": "folder-fixture", "account": "account-fixture",
                    "sa": {}, "key_path": "key-fixture", "key_source": "fixture",
                    "configured": True}

        def fake_sound(clip_path, first_name, show_name):
            self.sound_calls.append((first_name, show_name))
            return {"ok": True, "transcript": "hello there", "seconds": 12.0}, None

        with mock.patch.object(GS, "require_storage_settings", return_value=settings), \
                mock.patch.object(GS, "_make_client", return_value=_FakeDrive()), \
                mock.patch.object(GS, "_run_sound_check", side_effect=fake_sound):
            return GS.cmd_put(
                argparse.Namespace(invitation_id=invitation_id), self.db, rules)

    def _row(self, sql, params=()):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        try:
            return dict(conn.execute(sql, params).fetchone())
        finally:
            conn.close()

    def test_bridged_job_payload_show_is_used_for_sample_permission_and_reserve(self):
        job_id = self._bridge_job("basic", "Show Alpha")
        inv_id = self._invitation(job_id)
        self.assertIsNone(self._row(
            "SELECT show_name FROM podcast_jobs WHERE job_id = ?", (job_id,))["show_name"])
        self.assertIsNone(self._row(
            "SELECT show_name FROM podcast_invitations WHERE invitation_id = ?",
            (inv_id,))["show_name"])
        payload = json.loads(self._row(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,))["payload_json"])
        self.assertEqual(payload["show_name"], "Show Alpha")
        self._clip(inv_id)

        code, out = self._put(inv_id)
        self.assertEqual(code, GS.EXIT_OK, out)
        self.assertEqual(self.sound_calls, [("Guest", "Show Alpha")],
                         "the sound check gets the payload show")
        perm = self._row(
            "SELECT * FROM podcast_voice_permissions WHERE contact_id = ?", ("guest-01",))
        self.assertEqual(perm["client_id"], "client-one")
        self.assertEqual(perm["show_name"], "Show Alpha",
                         "the permission is granted for the same show")
        self.assertEqual(perm["state"], "active")
        sample = self._row(
            "SELECT * FROM podcast_voice_samples WHERE sample_id = ?", (out["sample_id"],))
        self.assertEqual(sample["permission_id"], perm["permission_id"])
        self.assertEqual(sample["state"], "stored")

        reserved = self._ps("permission", "reserve", "--permission-id",
                            perm["permission_id"], "--job-id", job_id)
        self.assertEqual(reserved.returncode, 0, reserved.stderr)
        self.assertEqual(json.loads(reserved.stdout)["state"], "reserved",
                         "the later permission check agrees with the granted show")

    def test_guest_invitation_show_is_used_when_payload_and_row_have_none(self):
        job_id = self._bridge_job("duo", show_name=None)
        inv_id = self._invitation(job_id)
        upd = self._ps("invitation", "set", "--invitation-id", inv_id,
                       "--show-name", "Invitation Show")
        self.assertEqual(upd.returncode, 0, upd.stderr)
        self.assertIsNone(self._row(
            "SELECT show_name FROM podcast_jobs WHERE job_id = ?", (job_id,))["show_name"])
        self._clip(inv_id)

        code, out = self._put(inv_id)
        self.assertEqual(code, GS.EXIT_OK, out)
        self.assertEqual(self.sound_calls, [("Guest", "Invitation Show")])
        perm = self._row(
            "SELECT * FROM podcast_voice_permissions WHERE contact_id = ?", ("guest-01",))
        self.assertEqual(perm["show_name"], "Invitation Show")

    def test_job_with_no_show_anywhere_is_refused_naming_the_missing_show(self):
        job_id = self._bridge_job("basic", show_name=None, mode="personal_podcast_style")
        inv_id = self._invitation(job_id)
        self.assertIsNone(self._row(
            "SELECT show_name FROM podcast_jobs WHERE job_id = ?", (job_id,))["show_name"])
        payload = json.loads(self._row(
            "SELECT payload_json FROM podcast_job_payloads WHERE job_id = ?",
            (job_id,))["payload_json"])
        self.assertNotIn("show_name", payload)
        self._clip(inv_id)
        with self.assertRaises(GS.Refused) as ctx:
            self._put(inv_id)
        self.assertIn("show name", str(ctx.exception))
        self.assertFalse(self.sound_calls, "no sound check runs without a show name")

    def test_other_client_show_or_guest_permission_stays_refused(self):
        job_id = self._bridge_job("basic", "Show Alpha")
        inv_id = self._invitation(job_id)
        self._clip(inv_id)
        code, _out = self._put(inv_id)
        self.assertEqual(code, GS.EXIT_OK)
        perm_id = self._row(
            "SELECT permission_id FROM podcast_voice_permissions "
            "WHERE contact_id = ?", ("guest-01",))["permission_id"]

        other_client = self._bridge_job("basic", "Show Alpha", client_id="client-two")
        r = self._ps("permission", "reserve", "--permission-id", perm_id,
                     "--job-id", other_client)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different client", r.stderr)

        other_show = self._bridge_job("basic", "Show Beta")
        r = self._ps("permission", "reserve", "--permission-id", perm_id,
                     "--job-id", other_show)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different show", r.stderr)

        other_guest = self._bridge_job("duo", "Show Alpha", contact_id="guest-02")
        r = self._ps("permission", "reserve", "--permission-id", perm_id,
                     "--job-id", other_guest)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different guest", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
