#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: invite payload carries contact keys
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database and a fake Convert and Flow client. Proves the invite payload sent
# to the client's own configured invite workflow address carries the guest's
# email and phone under the keys email and phone when the contact has them,
# omits them when the contact does not, and never prints them.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_payload_contact.py
# =============================================================================
"""The invite payload carries the guest's email and phone, never in a log."""

import argparse
import contextlib
import importlib.util
import io
import json
import os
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

HOOK = "https://hook.example.invalid/invite"
GUEST_EMAIL = "guest@example.test"
GUEST_PHONE = "+13015550100"


class _FakeClient:
    location_id = "loc-1"
    _pit = "fixture-token"

    def __init__(self, contacts):
        self.contacts = contacts
        self.paths = []

    def get(self, path, version):
        self.paths.append(path)
        contact_id = path.rsplit("/", 1)[-1]
        return {"contact": dict(self.contacts[contact_id], locationId="loc-1")}


class InvitePayloadContactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="guest-invite-payload-")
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
                ("pj_1", "client-1", "loc-1", "host-contact-01", "fp-1",
                 "interview_style_podcast", "vulnerable", "duo", "Test Show",
                 "Test Host", "received"))
            conn.commit()
        finally:
            conn.close()
        self.posts = []
        self.client = _FakeClient({
            "guest-contact-01": {"id": "guest-contact-01",
                                 "email": GUEST_EMAIL, "phone": GUEST_PHONE},
            "guest-contact-02": {"id": "guest-contact-02"},
        })
        for target, value in (
                ("_make_client", lambda location_id: self.client),
                ("_invite_hook_url", lambda client, product: HOOK),
                ("_public_base_url", lambda: "https://center.example.invalid"),
                ("_post_invitation",
                 lambda hook_url, body, custom_value: self.posts.append(
                     (hook_url, body, custom_value)))):
            patcher = mock.patch.object(GI, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _create(self, contact_id):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = GI.cmd_create(argparse.Namespace(
                job_id="pj_1", contact_id=contact_id, purpose="progress"))
        return rc, out.getvalue(), err.getvalue()

    def test_payload_carries_contact_email_and_phone_only_to_the_client_hook(self):
        rc, out, err = self._create("guest-contact-01")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.posts), 1)
        hook_url, body, custom_value = self.posts[0]
        self.assertEqual(hook_url, HOOK)
        self.assertEqual(custom_value, "podcast_guest_invite_hook_url")
        self.assertEqual(body.get("email"), GUEST_EMAIL)
        self.assertEqual(body.get("phone"), GUEST_PHONE)
        self.assertEqual(body.get("contact_id"), "guest-contact-01")
        self.assertNotIn(GUEST_EMAIL, out + err, "the email is never printed")
        self.assertNotIn(GUEST_PHONE, out + err, "the phone is never printed")
        self.assertNotIn("301-555-0100", out + err)
        self.assertEqual(self.client.paths, ["/contacts/guest-contact-01"])

    def test_contact_without_email_or_phone_omits_the_keys(self):
        rc, out, err = self._create("guest-contact-02")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(len(self.posts), 1)
        body = self.posts[0][1]
        self.assertNotIn("email", body)
        self.assertNotIn("phone", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
