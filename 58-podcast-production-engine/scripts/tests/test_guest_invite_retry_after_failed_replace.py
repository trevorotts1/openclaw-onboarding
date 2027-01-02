#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: retry after a failed send (audit fix 29)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DB with the real
# shipped schema and the Convert and Flow calls mocked out in guest_invite.
#
# A resend replaces the old link row (state replaced) and mints a fresh row in
# state created; _deliver marks it sent only after the invite webhook accepts
# the post. When that post fails the old link is dead and the new one never
# arrived. The fresh row is still created (never delivered): retrying it at
# once, on the fresh row or on the row it replaced, sends one link with no
# wait and keeps the reminder count. Every time limit and the finished and
# opt-out checks still hold.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_retry_after_failed_replace.py
# =============================================================================
"""A failed send after a replace is retried at once and counts as never delivered."""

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


class RetryAfterFailedReplaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-guest-retry-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "podcast-engine.db")
        self._saved_db_env = os.environ.get("PODCAST_DB_PATH")
        os.environ["PODCAST_DB_PATH"] = self.db
        self.addCleanup(self._restore_db_env)
        self.conn = PS.connect(self.db)
        self.addCleanup(self.conn.close)
        self.job_id = "pj_retry"
        self.conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, show_name, host_name, status) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (self.job_id, "client-1", "loc-1", "guest-host", "fp-retry",
             "interview_style_podcast", "vulnerable", "duo", "Show Alpha", "Host One",
             "received"))
        self.conn.commit()
        self.base_now = GI._utcnow()
        self.now = [self.base_now]
        self.posts = []
        self.fail_posts = False
        self.opt_out = ""

        def fake_post(hook_url, body, custom_value):
            if self.fail_posts:
                raise GI.InviteError("Convert and Flow invite webhook post failed: URLError")
            self.posts.append(body)

        for target, value in (
                ("_make_client", lambda location_id: object()),
                ("_invite_hook_url",
                 lambda client, product: "https://hook.example.invalid/invite"),
                ("_contact_opted_out", lambda client, contact_id: self.opt_out),
                ("_post_invitation", fake_post),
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

    def _rows(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM podcast_invitations ORDER BY created_at, invitation_id").fetchall()]

    def _created_rows(self):
        return [r for r in self._rows() if r["state"] == "created"]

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

    def _failed_then_pending(self, contact_id, reminder_count):
        """One guest-requested resend whose invite post fails; returns the old
        and the still-created fresh invitation ids."""
        inv_id = self._invitation(contact_id, reminder_count, 1)
        self.fail_posts = True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(GI.InviteError):
                GI.cmd_resend(argparse.Namespace(
                    invitation_id=inv_id, guest_requested=True))
        self.fail_posts = False
        created = self._created_rows()
        self.assertEqual(len(created), 1, self._rows())
        fresh_id = created[0]["invitation_id"]
        self.assertNotEqual(fresh_id, inv_id)
        self.assertEqual(self._row(inv_id)["state"], "replaced")
        self.assertEqual(created[0]["reminder_count"], reminder_count)
        self.assertEqual(self.posts, [], "the failed post delivered nothing")
        return inv_id, fresh_id

    # -- the next retry sends at once and keeps the reminder count -----------

    def test_retry_on_the_fresh_row_sends_at_once_and_keeps_the_reminder_count(self):
        for count in REMINDER_COUNTS:
            with self.subTest(reminder_count=count):
                self.posts.clear()
                self.now[0] = self.base_now
                _old_id, fresh_id = self._failed_then_pending("guest-fresh-%d" % count, count)
                rc, out = self._resend(fresh_id, guest_requested=True)
                self.assertEqual(rc, 0, out)
                self.assertEqual(out.get("status"), "sent")
                self.assertEqual(len(self.posts), 1, "the retry sends exactly one link")
                new_id = self.posts[0]["invitation_id"]
                self.assertNotEqual(new_id, fresh_id)
                new_row = self._row(new_id)
                self.assertEqual(new_row["state"], "sent")
                self.assertEqual(new_row["reminder_count"], count,
                                 "the failed attempt never advanced the count")
                self.assertEqual(new_row["last_sent_at"], GI._iso(self.now[0]))
                self.assertEqual(self._row(fresh_id)["state"], "replaced")
                self.assertEqual(self._created_rows(), [],
                                 "no undelivered row is left behind")

    def test_plain_retry_on_the_fresh_row_sends_at_once(self):
        self.posts.clear()
        _old_id, fresh_id = self._failed_then_pending("guest-plain", 2)
        rc, out = self._resend(fresh_id)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.get("status"), "sent")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self._row(self.posts[0]["invitation_id"])["reminder_count"], 2)
        self.assertEqual(self._created_rows(), [])

    def test_retry_naming_the_old_row_sends_the_undelivered_replacement_at_once(self):
        self.posts.clear()
        old_id, fresh_id = self._failed_then_pending("guest-old", 1)
        rc, out = self._resend(old_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.get("status"), "sent")
        self.assertEqual(len(self.posts), 1)
        new_id = self.posts[0]["invitation_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertNotEqual(new_id, fresh_id)
        self.assertEqual(self._row(new_id)["state"], "sent")
        self.assertEqual(self._row(new_id)["reminder_count"], 1)
        self.assertEqual(self._row(old_id)["state"], "replaced")
        self.assertEqual(self._row(fresh_id)["state"], "replaced",
                         "the undelivered row is the one replaced by the retry")
        self.assertEqual(self._created_rows(), [])
        self.assertEqual(self._count(), 3, "one chain of rows, no extra branch")

    # -- time limits, finished and opt-out checks still hold -----------------

    def test_time_limits_still_hold_after_the_retry_delivers(self):
        self.posts.clear()
        _old_id, fresh_id = self._failed_then_pending("guest-limits", 1)
        rc, out = self._resend(fresh_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        new_id = self.posts[0]["invitation_id"]

        before = self._count()
        rc, out = self._resend(new_id, guest_requested=True)
        self.assertEqual(rc, 2, out)
        self.assertIn("every 5 minutes", out.get("reason", ""))
        self.assertEqual(self._count(), before, "a refused retry mints no row")

        rc, out = self._resend(new_id)
        self.assertEqual(rc, 2, out)
        self.assertIn("hours must pass between sends", out.get("reason", ""))

        self.now[0] = self.base_now + timedelta(minutes=6)
        rc, out = self._resend(new_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.posts), 2)

    def test_opt_out_check_still_refuses_the_retry(self):
        _old_id, fresh_id = self._failed_then_pending("guest-optout", 0)
        self.opt_out = "the contact has opted out in Convert and Flow (Do Not Disturb is on)"
        before = self._count()
        rc, out = self._resend(fresh_id, guest_requested=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(out.get("status"), "refused")
        self.assertIn("opted out", out.get("reason", ""))
        self.assertEqual(self.posts, [])
        self.assertEqual(self._count(), before, "the refusal changes nothing")
        self.assertEqual(self._row(fresh_id)["state"], "created")

    def test_finished_check_still_refuses_the_retry(self):
        _old_id, fresh_id = self._failed_then_pending("guest-finished", 0)
        res = self._cli("invitation", "set", "--invitation-id", fresh_id,
                        "--state", "finished")
        self.assertEqual(res.returncode, 0, res.stderr)
        before = self._count()
        rc, out = self._resend(fresh_id, guest_requested=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(out.get("status"), "refused")
        self.assertIn("finished", out.get("reason", ""))
        self.assertEqual(self.posts, [])
        self.assertEqual(self._count(), before)


if __name__ == "__main__":
    unittest.main()
