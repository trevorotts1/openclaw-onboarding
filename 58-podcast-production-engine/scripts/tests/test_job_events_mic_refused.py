#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: mic_refused event and journey evidence
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway job
# database and events folder beside it. Proves the event door accepts
# mic_refused only when screen is voice or answer, job_events.py records the
# refusal as journey evidence with proof mic_permission_refused through
# journey.py record, the same guest, screen and day counts once, and the job
# row (episode state) never changes.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_job_events_mic_refused.py
# =============================================================================
"""mic_refused events become journey evidence and nothing else changes."""

import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
sys.path.insert(0, str(_SCRIPTS / "webhook"))
import intake_handler  # noqa: E402


def _load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(_SCRIPTS / filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


JE = _load_module("job_events", "job_events.py")


class MicRefusedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="job-events-mic-refused-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db_path = os.path.join(self.tmp, "podcast-engine.db")
        self.events_dir = os.path.join(self.tmp, "events")
        os.makedirs(self.events_dir)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "location_id TEXT, contact_id TEXT, invitation_id TEXT, gate TEXT, "
            "submission_fingerprint TEXT, product TEXT, show_name TEXT, "
            "host_name TEXT, status TEXT, resume_stage TEXT, created_at TEXT, "
            "updated_at TEXT)")
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "invitation_id, gate, submission_fingerprint, product, show_name, "
            "host_name, status, created_at, updated_at) VALUES "
            "('job-1', 'client-1', 'loc-1', 'ct-1', 'inv-1', 'waiting_voice', "
            "'pd-test-0001', 'duo', 'Show', 'Host', 'received', "
            "'2027-01-01 10:00:00', '2027-01-01 10:00:00')")
        conn.commit()
        conn.close()

    def _event(self, event_id, event="mic_refused", screen="voice",
               at="2027-01-02T01:00:00.000Z", contact_id="ct-1"):
        body = {
            "source": "podcast-event",
            "event_id": event_id,
            "event": event,
            "at": at,
            "job_id": "job-1",
            "invitation_id": "inv-1",
        }
        if contact_id is not None:
            body["contact_id"] = contact_id
        if screen is not None:
            body["data"] = {"screen": screen}
        path = os.path.join(self.events_dir, event_id + ".json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(body, fh)
        return path

    def _handle(self, path):
        return JE.handle_file(self.events_dir, path, self.db_path)

    def _journey_row(self, handoff=6):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM podcast_journey WHERE journey_id = ? AND handoff = ?",
                ("jrn-pd-test-0001", handoff)).fetchone()
        except sqlite3.OperationalError:
            return None
        finally:
            conn.close()
        return dict(row) if row else None

    def _evidence(self):
        row = self._journey_row()
        return json.loads(row["evidence"]) if row else {}

    def _job_state(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT status, gate FROM podcast_jobs WHERE job_id = 'job-1'"
            ).fetchone()
        finally:
            conn.close()
        return dict(row)

    def test_first_refusal_is_recorded_with_proof(self):
        result, code = self._handle(self._event("ge_mic_1", screen="voice"))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled")
        self.assertEqual(result["moved_to"], "done")
        row = self._journey_row()
        self.assertIsNotNone(row)
        self.assertEqual(row["state"], "waiting_on_person")
        self.assertEqual(row["owner"], "guest")
        ev = self._evidence()
        self.assertEqual(ev["proof"], "mic_permission_refused")
        self.assertTrue(ev["mic_permission_refused"])
        self.assertEqual(ev["contact_id"], "ct-1")
        self.assertEqual(ev["screen"], "voice")
        self.assertEqual(ev["day"], "2027-01-02")
        self.assertEqual(ev["count"], 1)
        self.assertEqual(ev["refusals"], [
            {"contact_id": "ct-1", "screen": "voice", "day": "2027-01-02"}])
        self.assertEqual(self._job_state(),
                         {"status": "received", "gate": "waiting_voice"})

    def test_same_guest_screen_and_day_counts_once(self):
        self._handle(self._event("ge_mic_1", screen="voice"))
        result, code = self._handle(self._event("ge_mic_2", screen="voice"))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled")
        self.assertIs(result["counted"], False)
        ev = self._evidence()
        self.assertEqual(ev["count"], 1)
        self.assertEqual(ev["refusals"], [
            {"contact_id": "ct-1", "screen": "voice", "day": "2027-01-02"}])

    def test_other_screen_other_day_and_other_guest_count_again(self):
        self._handle(self._event("ge_mic_1", screen="voice"))
        self._handle(self._event("ge_mic_2", screen="answer"))
        self._handle(self._event("ge_mic_3", screen="voice",
                                 at="2027-01-03T08:00:00.000Z"))
        self._handle(self._event("ge_mic_4", screen="voice",
                                 contact_id="ct-2"))
        ev = self._evidence()
        self.assertEqual(ev["count"], 4)
        self.assertEqual(ev["refusals"], [
            {"contact_id": "ct-1", "screen": "voice", "day": "2027-01-02"},
            {"contact_id": "ct-1", "screen": "answer", "day": "2027-01-02"},
            {"contact_id": "ct-1", "screen": "voice", "day": "2027-01-03"},
            {"contact_id": "ct-2", "screen": "voice", "day": "2027-01-02"},
        ])
        row = self._journey_row()
        self.assertEqual(row["state"], "waiting_on_person")
        self.assertEqual(row["owner"], "guest")

    def test_missing_contact_is_refused(self):
        result, _code = self._handle(
            self._event("ge_mic_nocontact", contact_id=None))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["moved_to"], "unknown")
        self.assertEqual(result["reasons"], ["contact_id"])
        self.assertIsNone(self._journey_row())

    def test_rerun_keeps_the_journey_state(self):
        self._handle(self._event("ge_mic_1", screen="voice"))
        before = self._journey_row()
        self._handle(self._event("ge_mic_2", screen="answer"))
        after = self._journey_row()
        self.assertEqual(before["state"], after["state"])
        self.assertEqual(before["owner"], after["owner"])
        self.assertEqual(before["happened_at"], after["happened_at"])

    def test_malformed_screen_is_refused(self):
        result, _code = self._handle(self._event("ge_mic_bad", screen="camera"))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["moved_to"], "unknown")
        self.assertEqual(result["reasons"], ["screen"])
        self.assertIsNone(self._journey_row())

    def test_missing_screen_is_refused(self):
        result, _code = self._handle(self._event("ge_mic_missing", screen=None))
        self.assertEqual(result["status"], "invalid")
        self.assertEqual(result["reasons"], ["screen"])

    def test_unknown_event_is_still_refused_as_unknown(self):
        result, _code = self._handle(
            self._event("ge_other", event="other_event", screen=None))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["moved_to"], "unknown")

    def test_existing_handoff_six_state_and_evidence_are_kept(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "CREATE TABLE podcast_journey (journey_id TEXT NOT NULL, client_id TEXT, "
            "show_name TEXT, contact_id TEXT, submission_ref TEXT, invitation_id TEXT, "
            "job_id TEXT, handoff INTEGER NOT NULL, state TEXT NOT NULL, evidence TEXT, "
            "happened_at TEXT, expected_next TEXT, deadline_at TEXT, owner TEXT, "
            "updated_at TEXT NOT NULL, PRIMARY KEY (journey_id, handoff))")
        conn.execute(
            "INSERT INTO podcast_journey (journey_id, job_id, handoff, state, evidence, "
            "owner, updated_at) VALUES ('jrn-pd-test-0001', 'job-1', 6, 'unknown', ?, "
            "'engine', '2027-01-01 10:05:00')",
            (json.dumps({"proof": "in_progress",
                         "guests": {"ready": 1, "waiting": 0}}),))
        conn.commit()
        conn.close()
        result, code = self._handle(self._event("ge_mic_existing", screen="voice"))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled")
        row = self._journey_row()
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(row["owner"], "engine")
        ev = self._evidence()
        self.assertEqual(ev["proof"], "mic_permission_refused")
        self.assertEqual(ev["guests"], {"ready": 1, "waiting": 0})
        self.assertEqual(ev["count"], 1)

    def test_event_door_accepts_and_handles_mic_refused(self):
        body = {
            "source": "podcast-event",
            "event_id": "ge_door_ok",
            "event": "mic_refused",
            "at": "2027-01-02T05:00:00.000Z",
            "job_id": "job-1",
            "contact_id": "ct-1",
            "invitation_id": "inv-1",
            "data": {"screen": "answer"},
        }
        with mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path}):
            verdict = intake_handler.handle(body, {"base": self.tmp})
        self.assertEqual(verdict.get("ack_http"), 200)
        self.assertTrue(verdict.get("ok"))
        self.assertEqual(verdict.get("status"), "handled")
        ev = self._evidence()
        self.assertEqual(ev["proof"], "mic_permission_refused")
        self.assertEqual(ev["screen"], "answer")

    def test_event_door_refuses_bad_screen_without_saving(self):
        body = {
            "source": "podcast-event",
            "event_id": "ge_door_bad",
            "event": "mic_refused",
            "at": "2027-01-02T05:00:00.000Z",
            "job_id": "job-1",
            "contact_id": "ct-1",
            "invitation_id": "inv-1",
            "data": {"screen": "camera"},
        }
        with mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path}):
            verdict = intake_handler.handle(body, {"base": self.tmp})
        self.assertEqual(verdict.get("status"), "rejected")
        self.assertEqual(verdict.get("invalid_field"), "screen")
        self.assertFalse(os.path.exists(
            os.path.join(self.events_dir, "ge_door_bad.json")))
        self.assertIsNone(self._journey_row())


class EventDoorTests(unittest.TestCase):
    def _body(self, **extra):
        body = {"source": "podcast-event", "event_id": "ge_door_1",
                "event": "mic_refused", "at": "2027-01-02T01:00:00Z"}
        body.update(extra)
        return body

    def test_door_accepts_voice_and_answer(self):
        self.assertIsNone(intake_handler._event_validation_error(
            self._body(data={"screen": "voice"})))
        self.assertIsNone(intake_handler._event_validation_error(
            self._body(data={"screen": "answer"})))
        self.assertIsNone(intake_handler._event_validation_error(
            self._body(screen="answer")))

    def test_door_refuses_other_screen_and_missing_screen(self):
        self.assertEqual(intake_handler._event_validation_error(
            self._body(data={"screen": "camera"})), "screen")
        self.assertEqual(intake_handler._event_validation_error(self._body()),
                         "screen")

    def test_door_leaves_other_events_as_before(self):
        body = self._body()
        body["event"] = "answers_saved"
        self.assertIsNone(intake_handler._event_validation_error(body))


if __name__ == "__main__":
    unittest.main()
