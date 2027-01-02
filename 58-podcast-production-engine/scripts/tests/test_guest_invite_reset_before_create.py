#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: ready state clears before the invite
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database with the real shipped schema and a fake Convert and Flow call.
# Proves the ready state reset happens BEFORE the invitation row is created, so
# a failed clearing leaves no created invitation for a retry to resend with the
# old ready mark still on the contact. The retry clears again; it still cannot
# send while the contact reads back ready, and sends once the clearing works.
# A finished invitation's resend refuses and never clears the guest's state.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_reset_before_create.py
# =============================================================================
"""The ready-state reset runs before the invitation row is created."""

import argparse
import contextlib
import importlib.util
import io
import json
import os
import sys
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
GI = _load("guest_invite", _SCRIPTS / "guest_invite.py")
JE = _load("job_events", _SCRIPTS / "job_events.py")

FIELD_ID = "fld_voice_state"
CUSTOM_FIELDS = {"customFields": [
    {"id": FIELD_ID, "fieldKey": "contact.podcast_guest_voice_state"}]}


class _FakeClient:
    location_id = "loc-1"
    _pit = "fixture-token"


class ResetBeforeCreateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="guest-invite-order-")
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.env = mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db})
        self.env.start()
        self.addCleanup(self.env.stop)
        conn = PS.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
                "submission_fingerprint, mode, style, product, show_name, host_name, "
                "status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                ("pj_1", "client-1", "loc-1", "guest-contact-01", "fp-1",
                 "interview_style_podcast", "vulnerable", "duo", "Test Show",
                 "Test Host", "received"))
            conn.commit()
        finally:
            conn.close()
        self.calls = []
        self.put_status = 200
        self.readback = ""

        def fake_ghl_call(method, path, pit, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/customFields"):
                return 200, dict(CUSTOM_FIELDS)
            if method == "PUT":
                if self.put_status != 200:
                    return self.put_status, {}
                return 200, {}
            if method == "GET" and path.startswith("/contacts/"):
                return 200, {"contact": {
                    "id": "guest-contact-01", "locationId": "loc-1",
                    "customFields": [{"id": FIELD_ID, "value": self.readback}]}}
            return 404, {}

        for target, value in (
                ("_make_client", lambda location_id: _FakeClient()),
                ("_invite_hook_url", lambda client, product: "https://hook.example.invalid/invite"),
                ("_contact_opted_out", lambda client, contact_id: ""),
                ("_public_base_url", lambda: "https://center.example.invalid"),
                ("_post_invitation",
                 lambda hook_url, body, custom_value: self.calls.append(("POST", hook_url, None)))):
            patcher = mock.patch.object(GI, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        ghl = mock.patch.object(JE, "_ghl_call", side_effect=fake_ghl_call)
        ghl.start()
        self.addCleanup(ghl.stop)
        reg = mock.patch.dict(sys.modules, {"job_events": JE})
        reg.start()
        self.addCleanup(reg.stop)

    def _create(self, purpose="interview"):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GI.cmd_create(argparse.Namespace(
                job_id="pj_1", contact_id="guest-contact-01", purpose=purpose))
        text = buf.getvalue().strip()
        return rc, (json.loads(text) if text else {})

    def _invitation_count(self):
        conn = PS.connect(self.db)
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM podcast_invitations").fetchone()[0]
        finally:
            conn.close()

    def test_failed_first_clearing_leaves_no_invitation_and_retry_clears_again(self):
        # First attempt: the clearing PUT fails. No invitation may be created.
        self.put_status = 500
        with self.assertRaises(GI.InviteError) as first:
            self._create()
        self.assertIn("reset failed", str(first.exception))
        self.assertEqual(self._invitation_count(), 0,
                         "a failed clearing must not leave a created invitation row")
        self.assertFalse([c for c in self.calls if c[0] == "POST"],
                         "no invite is posted when the clearing failed")

        # Retry while the contact still reads back ready: still cannot send.
        self.put_status = 200
        self.readback = "ready"
        with self.assertRaises(GI.InviteError) as second:
            self._create()
        self.assertIn("still says ready", str(second.exception))
        self.assertEqual(self._invitation_count(), 0)
        self.assertFalse([c for c in self.calls if c[0] == "POST"],
                         "the retry must not send while the old ready mark remains")

        # Retry with the clearing working: it clears again, creates, then sends.
        self.readback = ""
        rc, out = self._create()
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.get("status"), "sent")
        self.assertEqual(self._invitation_count(), 1)
        puts = [c for c in self.calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 3, self.calls)
        self.assertEqual(puts[-1][2], {"customFields": [{"id": FIELD_ID, "value": ""}]})
        post = [i for i, c in enumerate(self.calls) if c[0] == "POST"]
        self.assertEqual(len(post), 1, self.calls)
        self.assertLess(max(i for i, c in enumerate(self.calls) if c[0] == "PUT"),
                        post[0], "the clearing runs before the invite post")

    def test_finished_invitation_resend_refuses_and_never_clears_the_guest_state(self):
        conn = PS.connect(self.db)
        try:
            conn.execute(
                "INSERT INTO podcast_invitations (invitation_id, job_id, contact_id, "
                "show_name, product, purpose, token_hash, token_expires_at, state) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("inv_finished", "pj_1", "guest-contact-01", "Test Show", "duo",
                 "interview", "hash-finished", "2099-01-01T00:00:00Z", "finished"))
            conn.commit()
        finally:
            conn.close()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GI.cmd_resend(argparse.Namespace(
                invitation_id="inv_finished", guest_requested=False))
        out = json.loads(buf.getvalue().strip())
        self.assertEqual(rc, 2, out)
        self.assertEqual(out.get("status"), "refused")
        self.assertIn("finished", out.get("reason", ""))
        self.assertFalse([c for c in self.calls if c[0] in ("PUT", "POST")],
                         "a guest who finished this invitation is never cleared or messaged")


if __name__ == "__main__":
    unittest.main(verbosity=2)
