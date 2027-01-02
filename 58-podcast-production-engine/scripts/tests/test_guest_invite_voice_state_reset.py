#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: ready state starts fresh per invitation
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database with the real shipped schema and a fake Convert and Flow call.
# Proves a new interview invitation clears podcast_guest_voice_state on the
# guest's contact before the invite is posted, a progress invitation never
# clears it, and a contact field that still reads ready stops the send.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_voice_state_reset.py
# =============================================================================
"""A new interview invitation starts the guest's ready state fresh."""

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


class VoiceStateResetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="guest-invite-reset-")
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

        def fake_ghl_call(method, path, pit, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/customFields"):
                return 200, dict(CUSTOM_FIELDS)
            if method == "PUT":
                return 200, {}
            if method == "GET" and path.startswith("/contacts/"):
                return 200, {"contact": {
                    "id": "guest-contact-01", "locationId": "loc-1",
                    "customFields": [{"id": FIELD_ID, "value": ""}]}}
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
        # guest_invite imports job_events lazily; point it at the mocked module.
        reg = mock.patch.dict(sys.modules, {"job_events": JE})
        reg.start()
        self.addCleanup(reg.stop)

    def _create(self, purpose):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GI.cmd_create(argparse.Namespace(
                job_id="pj_1", contact_id="guest-contact-01", purpose=purpose))
        text = buf.getvalue().strip()
        return rc, (json.loads(text) if text else {})

    def test_new_interview_invitation_clears_ready_before_the_post(self):
        rc, out = self._create("interview")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.get("status"), "sent")
        methods = [(m, p) for m, p, _b in self.calls]
        self.assertEqual(methods[0], ("GET", "/locations/loc-1/customFields"))
        put = [c for c in self.calls if c[0] == "PUT"]
        self.assertEqual(len(put), 1, self.calls)
        self.assertEqual(put[0][1], "/contacts/guest-contact-01")
        self.assertEqual(put[0][2], {"customFields": [{"id": FIELD_ID, "value": ""}]})
        readback = [i for i, c in enumerate(self.calls) if c[0] == "GET"
                    and c[1] == "/contacts/guest-contact-01"]
        post = [i for i, c in enumerate(self.calls) if c[0] == "POST"]
        self.assertTrue(readback and post and readback[0] < post[0],
                        "the contact state is reset before the invite post")

    def test_progress_invitation_never_clears_the_voice_state(self):
        rc, out = self._create("progress")
        self.assertEqual(rc, 0, out)
        self.assertFalse([c for c in self.calls if c[0] == "PUT"],
                         "a progress link must not clear a finished interview")

    def test_readback_still_ready_refuses_the_send(self):
        def stuck_ready(method, path, pit, body=None):
            self.calls.append((method, path, body))
            if method == "GET" and path.endswith("/customFields"):
                return 200, dict(CUSTOM_FIELDS)
            if method == "PUT":
                return 200, {}
            return 200, {"contact": {
                "id": "guest-contact-01", "locationId": "loc-1",
                "customFields": [{"id": FIELD_ID, "value": "ready"}]}}

        with mock.patch.object(JE, "_ghl_call", side_effect=stuck_ready):
            with self.assertRaises(GI.InviteError) as ctx:
                self._create("interview")
        self.assertIn("still says ready", str(ctx.exception))
        self.assertFalse([c for c in self.calls if c[0] == "POST"],
                         "no invite is posted while the old ready state remains")


if __name__ == "__main__":
    unittest.main(verbosity=2)
