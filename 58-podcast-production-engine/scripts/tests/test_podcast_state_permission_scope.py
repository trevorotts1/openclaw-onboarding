#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: permission scope on reserve (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# A voice permission may be used only for the same client, show and guest.
# _permission_reserve now refuses a permission granted for another client,
# another show, or another guest than the job's own contact / guest speakers.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_permission_scope.py
# =============================================================================
"""Deterministic tests for the permission scope check in permission reserve."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podcast_state.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()


class PermissionScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-permission-scope-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.env = dict(os.environ)
        self.env["PODCAST_DB_PATH"] = self.db
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()
        self.payload = os.path.join(self.tmp, "payload.json")
        with open(self.payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview"}))
        created = self._ps("create", "--client-id", "client-one",
                           "--location-id", "loc-one", "--contact-id", "guest-01",
                           "--mode", "interview_style_podcast", "--style", "vulnerable",
                           "--show-name", "Show Alpha", "--payload-file", self.payload)
        self.assertEqual(created.returncode, 0, created.stderr)
        conn = sqlite3.connect(self.db)
        self.jid = conn.execute("SELECT job_id FROM podcast_jobs").fetchone()[0]
        conn.close()

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), "--json", *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _permission(self, client="client-one", show="Show Alpha", guest="guest-01"):
        r = self._ps("permission", "grant", "--client-id", client,
                     "--show-name", show, "--contact-id", guest,
                     "--wording-version", "wv1", "--scope", "guest voice")
        self.assertEqual(r.returncode, 0, r.stderr)
        pid = json.loads(r.stdout)["permission_id"]
        uploaded = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        r = self._ps("sample", "add", "--permission-id", pid, "--contact-id", guest,
                     "--store", "drive", "--file-ref", "ref-" + guest,
                     "--state", "stored", "--uploaded-at", uploaded)
        self.assertEqual(r.returncode, 0, r.stderr)
        return pid

    def _reserve(self, pid):
        return self._ps("permission", "reserve", "--permission-id", pid,
                        "--job-id", self.jid)

    def test_same_client_show_and_guest_is_reserved(self):
        r = self._reserve(self._permission())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")

    def test_other_client_is_refused(self):
        r = self._reserve(self._permission(client="client-two"))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different client", r.stderr)

    def test_other_show_is_refused(self):
        r = self._reserve(self._permission(show="Show Beta"))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different show", r.stderr)

    def test_other_guest_is_refused(self):
        r = self._reserve(self._permission(guest="guest-02"))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("different guest", r.stderr)

    def test_guest_speaker_row_on_the_job_is_same_guest(self):
        conn = sqlite3.connect(self.db)
        conn.execute(
            "INSERT INTO podcast_speakers (speaker_id, job_id, contact_id, "
            "speaker_index, role) VALUES (?,?,?,?,?)",
            ("spk_guest_02", self.jid, "guest-02", 1, "guest"))
        conn.commit()
        conn.close()
        r = self._reserve(self._permission(guest="guest-02"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["state"], "reserved")


if __name__ == "__main__":
    unittest.main()
