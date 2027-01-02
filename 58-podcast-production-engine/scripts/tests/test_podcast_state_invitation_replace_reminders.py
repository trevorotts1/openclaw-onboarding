#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: replace keeps reminders (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# A replaced invitation ALWAYS keeps the old row's reminder count and last
# reminder time, however many reminders were counted and however recent the
# last send was, so a replace never restarts the reminder schedule or the
# minimum send gap. guest_invite runs the send-gap check before the replace,
# never on the fresh row.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_invitation_replace_reminders.py
# =============================================================================
"""Deterministic tests for reminder fields carried by invitation replace."""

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
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podcast_state.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()


class InvitationReplaceRemindersTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-replace-reminders-")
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
        created = self._ps("create", "--client-id", "c", "--location-id", "l",
                           "--contact-id", "guest-01", "--mode", "interview_style_podcast",
                           "--style", "vulnerable", "--show-name", "Show Alpha",
                           "--payload-file", self.payload)
        self.assertEqual(created.returncode, 0, created.stderr)
        conn = sqlite3.connect(self.db)
        self.jid = conn.execute("SELECT job_id FROM podcast_jobs").fetchone()[0]
        conn.close()
        inv = self._ps("invitation", "create", "--job-id", self.jid,
                       "--contact-id", "guest-01", "--purpose", "interview")
        self.assertEqual(inv.returncode, 0, inv.stderr)
        self.inv_id = json.loads(inv.stdout)["invitation_id"]

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), "--json", *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _row(self, invitation_id):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM podcast_invitations WHERE invitation_id = ?",
            (invitation_id,)).fetchone()
        conn.close()
        return dict(row) if row else None

    def _stamp(self, hours_ago):
        dt = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def test_replace_keeps_reminder_count_and_last_sent_at(self):
        old_ts = self._stamp(30)
        r = self._ps("invitation", "set", "--invitation-id", self.inv_id,
                     "--reminder-count", "2", "--last-sent-at", old_ts)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = self._ps("invitation", "replace", "--invitation-id", self.inv_id)
        self.assertEqual(rep.returncode, 0, rep.stderr)
        new_id = json.loads(rep.stdout)["invitation_id"]
        self.assertNotEqual(new_id, self.inv_id)
        new_row = self._row(new_id)
        self.assertEqual(new_row["reminder_count"], 2)
        self.assertEqual(new_row["last_sent_at"], old_ts)
        old_row = self._row(self.inv_id)
        self.assertEqual(old_row["state"], "replaced")
        self.assertEqual(old_row["reminder_count"], 2)
        self.assertEqual(old_row["last_sent_at"], old_ts)

    def test_replace_keeps_a_recent_last_sent_at_when_a_reminder_was_counted(self):
        recent = self._stamp(1)
        r = self._ps("invitation", "set", "--invitation-id", self.inv_id,
                     "--reminder-count", "1", "--last-sent-at", recent)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = self._ps("invitation", "replace", "--invitation-id", self.inv_id)
        self.assertEqual(rep.returncode, 0, rep.stderr)
        new_row = self._row(json.loads(rep.stdout)["invitation_id"])
        self.assertEqual(new_row["reminder_count"], 1)
        self.assertEqual(new_row["last_sent_at"], recent)

    def test_replace_keeps_a_recent_last_sent_at_with_no_reminder_counted(self):
        recent = self._stamp(1)
        r = self._ps("invitation", "set", "--invitation-id", self.inv_id,
                     "--last-sent-at", recent)
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = self._ps("invitation", "replace", "--invitation-id", self.inv_id)
        self.assertEqual(rep.returncode, 0, rep.stderr)
        new_row = self._row(json.loads(rep.stdout)["invitation_id"])
        self.assertEqual(new_row["reminder_count"], 0)
        self.assertEqual(new_row["last_sent_at"], recent)


if __name__ == "__main__":
    unittest.main()
