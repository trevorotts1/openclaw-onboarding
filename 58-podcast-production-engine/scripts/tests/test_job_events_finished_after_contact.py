#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: finished state waits for the contact
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database with the real shipped schema. Proves the guest's finished state is
# recorded only after the Convert and Flow contact update worked, a failed
# update leaves no finished state and retries, and the contact update runs
# before either finished write.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_job_events_finished_after_contact.py
# =============================================================================
"""interview_finished records the finished state only after the contact update worked."""

import importlib.util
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
JE = _load("job_events", _SCRIPTS / "job_events.py")


class InterviewFinishedContactFirstTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-finished-contact-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "podcast-engine.db")
        self.events = os.path.join(self.dir, "events")
        self.conn = PS.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, show_name, host_name, "
            "status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("pj_duo", "client-1", "loc-1", "guest-contact-01", "fp-pj",
             "interview_style_podcast", "vulnerable", "duo", "Test Show",
             "Test Host", "received"))
        self.conn.execute(
            "INSERT INTO podcast_invitations (invitation_id, job_id, contact_id, "
            "product, purpose, token_hash, token_expires_at, state) "
            "VALUES ('inv_1','pj_duo','guest-contact-01','duo','interview',"
            "'hash-inv-1','2027-01-08 12:00:00','sent')")

    def _event_file(self, event_id):
        os.makedirs(self.events, exist_ok=True)
        body = {"source": "podcast-event", "event_id": event_id,
                "event": "interview_finished", "at": "2027-01-02T12:00:00Z",
                "job_id": "pj_duo", "contact_id": "guest-contact-01",
                "invitation_id": "inv_1"}
        path = os.path.join(self.events, event_id + ".json")
        Path(path).write_text(json.dumps(body), encoding="utf-8")
        return path

    def _speaker_answers_state(self):
        rows = self.conn.execute(
            "SELECT answers_state FROM podcast_speakers WHERE job_id = 'pj_duo'").fetchall()
        return rows[0]["answers_state"] if rows else None

    def _invitation_state(self):
        return self.conn.execute(
            "SELECT state FROM podcast_invitations WHERE invitation_id = 'inv_1'"
        ).fetchone()["state"]

    def test_failed_contact_update_records_no_finished_state_and_retries(self):
        with mock.patch.object(JE, "_set_contact_voice_state",
                               return_value="Convert and Flow contact field write failed (HTTP 502)"):
            result, code = JE.handle_file(self.events, self._event_file("ev_fin_1"), self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["tries"], 1)
        self.assertNotEqual(self._speaker_answers_state(), "finished",
                            "no finished state before the contact update worked")
        self.assertEqual(self._invitation_state(), "sent",
                         "the invitation is not finished before the contact update worked")

        # The retry after the contact update works finishes the guest once.
        with mock.patch.object(JE, "_set_contact_voice_state", return_value=None):
            result, code = JE.handle_file(self.events, self._event_file("ev_fin_1"), self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(self._speaker_answers_state(), "finished")
        self.assertEqual(self._invitation_state(), "finished")

    def test_contact_update_runs_before_the_finished_writes(self):
        calls = []
        original_speaker = JE._set_speaker_state
        original_invitation = JE._set_invitation_state

        def contact(*args, **kwargs):
            calls.append("contact")
            return None

        def speaker(*args, **kwargs):
            calls.append("speaker")
            return original_speaker(*args, **kwargs)

        def invitation(*args, **kwargs):
            calls.append("invitation")
            return original_invitation(*args, **kwargs)

        with mock.patch.object(JE, "_set_contact_voice_state", side_effect=contact), \
                mock.patch.object(JE, "_set_speaker_state", side_effect=speaker), \
                mock.patch.object(JE, "_set_invitation_state", side_effect=invitation):
            result, code = JE.handle_file(self.events, self._event_file("ev_fin_2"), self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(calls[0], "contact", calls)
        self.assertEqual(sorted(calls), ["contact", "invitation", "speaker"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
