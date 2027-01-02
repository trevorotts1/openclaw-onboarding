#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: resend after replace (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DB with the real
# shipped schema and the Convert and Flow calls mocked out in guest_invite.
#
# A resend replaces the invitation (fresh link token) and the fresh row keeps
# the old row's reminder_count and last_sent_at. The time check therefore runs
# BEFORE the replace, never on the fresh row: a guest's own Send it again
# follows the 5 minute guest limit whatever the reminder count is, and a host
# resend follows the 20 hour reminder gap. Every case is checked with zero,
# one and two earlier reminders, inside and outside the limit.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_resend_after_replace.py
# =============================================================================
"""End-to-end guest_invite resend tests across reminder counts."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta, timezone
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
GI = _load("guest_invite", _SCRIPTS / "guest_invite.py")

REMINDER_COUNTS = (0, 1, 2)


class GuestInviteResendAfterReplaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-guest-resend-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "podcast-engine.db")
        self._saved_db_env = os.environ.get("PODCAST_DB_PATH")
        os.environ["PODCAST_DB_PATH"] = self.db
        self.addCleanup(self._restore_db_env)
        self.conn = PS.connect(self.db)
        self.addCleanup(self.conn.close)
        self.job_id = "pj_resend"
        self.conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, show_name, host_name, status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.job_id, "client-1", "loc-1", "guest-host", "fp-resend",
             "interview_style_podcast", "vulnerable", "duo", "Show Alpha", "Host One",
             "received"))
        self.conn.commit()
        self.base_now = GI._utcnow()
        self.now = [self.base_now]
        self.posts = []
        for target, value in (
                ("_make_client", lambda location_id: object()),
                ("_invite_hook_url",
                 lambda client, product: "https://hook.example.invalid/invite"),
                ("_contact_opted_out", lambda client, contact_id: ""),
                ("_post_invitation",
                 lambda hook_url, body, custom_value: self.posts.append(body)),
                ("_public_base_url", lambda: "https://center.example.invalid"),
                ("_utcnow", lambda: self.now[0])):
            patcher = mock.patch.object(GI, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _restore_db_env(self):
        if self._saved_db_env is None:
            os.environ.pop("PODCAST_DB_PATH", None)
        else:
            os.environ["PODCAST_DB_PATH"] = self._saved_db_env

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(_SCRIPTS / "podcast_state.py"),
             "--db-path", self.db, "--json", *args],
            capture_output=True, text=True, timeout=60)

    def _stamp(self, hours_ago):
        return (self.base_now - timedelta(hours=hours_ago)).astimezone(timezone.utc) \
            .strftime("%Y-%m-%d %H:%M:%S")

    def _invitation(self, contact_id, reminder_count, hours_ago):
        created = self._cli("invitation", "create", "--job-id", self.job_id,
                            "--contact-id", contact_id, "--purpose", "interview")
        self.assertEqual(created.returncode, 0, created.stderr)
        inv_id = json.loads(created.stdout)["invitation_id"]
        res = self._cli("invitation", "set", "--invitation-id", inv_id,
                        "--state", "sent", "--reminder-count", str(reminder_count),
                        "--last-sent-at", self._stamp(hours_ago))
        self.assertEqual(res.returncode, 0, res.stderr)
        return inv_id

    def _row(self, invitation_id):
        row = self.conn.execute(
            "SELECT * FROM podcast_invitations WHERE invitation_id = ?",
            (invitation_id,)).fetchone()
        return dict(row) if row else None

    def _count(self):
        return self.conn.execute(
            "SELECT COUNT(*) AS n FROM podcast_invitations").fetchone()["n"]

    def _resend(self, invitation_id, guest_requested=False):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GI.cmd_resend(argparse.Namespace(
                invitation_id=invitation_id, guest_requested=guest_requested))
        text = buf.getvalue().strip()
        return rc, (json.loads(text) if text else {})

    # -- the guest's own Send it again: 5 minute limit, whatever the count ----

    def test_guest_requested_resend_sends_inside_the_reminder_gap_for_any_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                inv_id = self._invitation("guest-own-%d" % count, count, 1)
                rc, out = self._resend(inv_id, guest_requested=True)
                self.assertEqual(rc, 0, out)
                self.assertEqual(out.get("status"), "sent")
                self.assertEqual(len(self.posts), 1, "the guest's own link went out")
                self.assertEqual(self._row(inv_id)["state"], "replaced")
                new_row = self._row(self.posts[0]["invitation_id"])
                self.assertEqual(new_row["state"], "sent")
                self.assertEqual(new_row["reminder_count"], count,
                                 "the replaced invitation keeps its reminder count")
                self.assertEqual(new_row["last_sent_at"], GI._iso(self.now[0]))

    def test_second_guest_requested_resend_within_5_minutes_is_refused_for_any_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                inv_id = self._invitation("guest-five-%d" % count, count, 1)
                rc, out = self._resend(inv_id, guest_requested=True)
                self.assertEqual(rc, 0, out)
                new_id = self.posts[0]["invitation_id"]
                before = self._count()
                rc, out = self._resend(new_id, guest_requested=True)
                self.assertEqual(rc, 2, out)
                self.assertEqual(out.get("status"), "refused")
                self.assertIn("every 5 minutes", out.get("reason", ""))
                self.assertEqual(len(self.posts), 1, "the flood limit blocks the second send")
                self.assertEqual(self._count(), before, "a refused resend mints no invitation")
                self.assertEqual(self._row(new_id)["state"], "sent",
                                 "the working link is untouched by a refused resend")

    def test_guest_requested_resend_is_allowed_again_after_5_minutes_for_any_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                self.now[0] = self.base_now
                inv_id = self._invitation("guest-after-%d" % count, count, 1)
                rc, out = self._resend(inv_id, guest_requested=True)
                self.assertEqual(rc, 0, out)
                new_id = self.posts[0]["invitation_id"]
                self.now[0] = self.base_now + timedelta(minutes=6)
                rc, out = self._resend(new_id, guest_requested=True)
                self.assertEqual(rc, 0, out)
                self.assertEqual(len(self.posts), 2)
                self.assertEqual(self._row(new_id)["state"], "replaced")
                self.assertEqual(
                    self._row(self.posts[1]["invitation_id"])["reminder_count"], count)

    # -- the host's resend: the 20 hour gap, whatever the count ---------------

    def test_host_resend_inside_the_20_hour_gap_is_refused_for_any_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                inv_id = self._invitation("host-inside-%d" % count, count, 1)
                before = self._count()
                rc, out = self._resend(inv_id)
                self.assertEqual(rc, 2, out)
                self.assertEqual(out.get("status"), "refused")
                self.assertIn("hours must pass between sends", out.get("reason", ""))
                self.assertEqual(self.posts, [], "nothing may be sent inside the 20 hour gap")
                self.assertEqual(self._count(), before, "a refused resend changes nothing")
                self.assertEqual(self._row(inv_id)["state"], "sent",
                                 "the old link stays the guest's working link")

    def test_host_resend_after_the_20_hour_gap_sends_for_any_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                inv_id = self._invitation("host-outside-%d" % count, count, 21)
                rc, out = self._resend(inv_id)
                self.assertEqual(rc, 0, out)
                self.assertEqual(out.get("status"), "sent")
                self.assertEqual(len(self.posts), 1)
                self.assertEqual(self._row(inv_id)["state"], "replaced")
                new_row = self._row(self.posts[0]["invitation_id"])
                self.assertEqual(new_row["state"], "sent")
                self.assertEqual(new_row["reminder_count"], count)


if __name__ == "__main__":
    unittest.main()
