#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: scoped delete temp folders
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database with the real shipped schema and made-up guest data. Proves a
# removal request with --sample-id removes only the temporary voice folders of
# that sample's own invitation, a request without --sample-id keeps removing
# every folder of the contact, and the receipt says exactly what was removed.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_delete_guest_samples_scoped_temp.py
# =============================================================================
"""A scoped delete request removes only its own invitation's temp voice folders."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_STATE = _SCRIPTS / "podcast_state.py"
_TARGET = _SCRIPTS / "delete_guest_samples.py"


class ScopedTempFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="guest-scoped-temp-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.state_dir = self.root / "engine-state"
        self.temp_root = self.root / "guest-voice-tmp"
        self.env = dict(os.environ, PODCAST_DB_PATH=str(self.db),
                        PODCAST_ENGINE_STATE_DIR=str(self.state_dir))
        self.assertEqual(self._state("init").returncode, 0)

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json"]
            + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False)

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _rows(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def _seed_recording(self, tag, contact, show_name):
        payload = self.root / ("payload-%s.json" % tag)
        payload.write_text(json.dumps({"preset": "interview", "_test": True,
                                       "show_name": show_name,
                                       "q1_answer": "fixture answer " + tag}),
                           encoding="utf-8")
        job_id = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", contact,
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", show_name,
            "--product", "duo"))["job_id"]
        invitation_id = self._data(self._state(
            "invitation", "create", "--job-id", job_id,
            "--contact-id", contact, "--show-name", show_name))["invitation_id"]
        permission_id = self._data(self._state(
            "permission", "grant", "--client-id", "fixture-client",
            "--show-name", show_name, "--contact-id", contact,
            "--wording-version", "v1", "--scope", "interview"))["permission_id"]
        sample_id = self._data(self._state(
            "sample", "add", "--permission-id", permission_id,
            "--contact-id", contact, "--state", "stored"))["sample_id"]
        self._data(self._state(
            "speaker", "add", "--job-id", job_id, "--role", "guest",
            "--contact-id", contact, "--display-name", "Guest " + tag,
            "--sample-id", sample_id))
        return {"job_id": job_id, "invitation_id": invitation_id,
                "permission_id": permission_id, "sample_id": sample_id}

    def _temp_folder(self, name, meta):
        folder = self.temp_root / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "voice.webm").write_bytes(b"fixture clip bytes")
        if meta is not None:
            (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return folder

    def _request(self, contact_id, *extra):
        result = subprocess.run(
            [sys.executable, str(_TARGET), "--request", "--contact-id", contact_id,
             "--db-path", str(self.db), "--state-dir", str(self.state_dir)]
            + list(extra),
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_scoped_request_removes_only_its_own_invitation_folders(self):
        one = self._seed_recording("one", "guest-one", "Fixture Show A")
        two = self._seed_recording("two", "guest-one", "Fixture Show B")
        other = self._seed_recording("three", "guest-two", "Fixture Show C")

        own = self._temp_folder(one["invitation_id"],
                                {"invitation_id": one["invitation_id"]})
        named = self._temp_folder(two["invitation_id"], None)
        by_meta = self._temp_folder("folder-for-second-invitation",
                                    {"invitation_id": two["invitation_id"],
                                     "sha256": "fixture-sha-second"})
        other_contact = self._temp_folder(other["invitation_id"],
                                          {"invitation_id": other["invitation_id"]})

        out = self._request("guest-one", "--sample-id", one["sample_id"])
        receipt = out["receipt"]
        self.assertEqual([s["sample_id"] for s in receipt["samples"]],
                         [one["sample_id"]])
        self.assertEqual([p["permission_id"] for p in receipt["permissions_revoked"]],
                         [one["permission_id"]])
        self.assertFalse(own.exists(), "own invitation temp folder is removed")
        self.assertTrue(named.exists(), "other invitation temp folder is kept")
        self.assertTrue(by_meta.exists(), "other invitation meta folder is kept")
        self.assertTrue(other_contact.exists(), "other contact temp folder is kept")
        self.assertEqual([t["invitation_id"] for t in receipt["temp_uploads"]],
                         [one["invitation_id"]])
        self.assertIs(receipt["temp_uploads"][0]["ok"], True)

        perms = {r["permission_id"]: r["state"]
                 for r in self._rows("SELECT permission_id, state FROM podcast_voice_permissions")}
        self.assertEqual(perms[one["permission_id"]], "revoked")
        self.assertEqual(perms[two["permission_id"]], "active")
        samples = {r["sample_id"]: r["state"]
                   for r in self._rows("SELECT sample_id, state FROM podcast_voice_samples")}
        self.assertNotEqual(samples[two["sample_id"]], "delete_requested")

        wide = self._request("guest-one")
        wide_receipt = wide["receipt"]
        self.assertEqual([s["sample_id"] for s in wide_receipt["samples"]],
                         [two["sample_id"]])
        self.assertFalse(named.exists())
        self.assertFalse(by_meta.exists())
        self.assertTrue(other_contact.exists())
        self.assertEqual(sorted(t["invitation_id"] for t in wide_receipt["temp_uploads"]),
                         sorted([two["invitation_id"], "folder-for-second-invitation"]))
        self.assertTrue(all(t["ok"] is True for t in wide_receipt["temp_uploads"]))
        self.assertEqual(sorted(os.listdir(self.temp_root)),
                         [other["invitation_id"]])
        perms = {r["permission_id"]: r["state"]
                 for r in self._rows("SELECT permission_id, state FROM podcast_voice_permissions")}
        self.assertEqual(perms[two["permission_id"]], "revoked")
        self.assertEqual(perms[other["permission_id"]], "active")

    def test_scoped_request_without_linked_invitation_leaves_other_folders_alone(self):
        one = self._seed_recording("one", "guest-one", "Fixture Show A")
        two = self._seed_recording("two", "guest-one", "Fixture Show B")
        self._temp_folder(two["invitation_id"], {"invitation_id": two["invitation_id"]})
        # The sample was never linked to a guest speaker row, so no invitation
        # belongs to it: no folder of the contact is removed.
        conn = sqlite3.connect(str(self.db))
        try:
            conn.execute("DELETE FROM podcast_speakers WHERE sample_id = ?",
                         (one["sample_id"],))
            conn.commit()
        finally:
            conn.close()
        out = self._request("guest-one", "--sample-id", one["sample_id"])
        self.assertEqual(out["receipt"]["temp_uploads"], [])
        self.assertTrue((self.temp_root / two["invitation_id"]).exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
