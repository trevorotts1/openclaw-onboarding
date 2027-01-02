#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: Start a Roundtable host form bridge
# -----------------------------------------------------------------------------
# Stdlib unittest only. Offline: the real podcast_state.py and journey.py
# against a temp database, with the Convert and Flow contact and invite calls
# replaced by fakes. Proves one signed roundtable_start event creates one
# Roundtable job and group, finds or creates each guest contact, makes one
# invitation per guest and sends each through the existing sender, a repeated
# delivery makes no second Roundtable or second invites, a bad form goes to a
# person, the Roundtable switch keeps the request waiting with nothing sent,
# and a guest without okay-to-text is never texted.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_roundtable_start.py
# =============================================================================
"""The host's Start a Roundtable form starts a Roundtable through the event door."""

import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load("podcast_state", _SCRIPTS / "podcast_state.py")
GR = _load("group_record", _SCRIPTS / "group_record.py")
JE = _load("job_events", _SCRIPTS / "job_events.py")
IH = _load("intake_handler", _WEBHOOK / "intake_handler.py")

ROUTE = "podcast-intake-fixture"
LOC = "loc-fixture"
HOST_CONTACT = "host-ct-1"


def _guest(name, email, mobile, text_ok):
    return {"name": name, "email": email, "mobile": mobile, "text_ok": text_ok}


def _form_data(guests, topic="Money and faith", question="What changed your mind?",
               **extra):
    data = {"topic": topic, "main_question": question,
            "show_name": "Fixture Show", "host_name": "Host Person",
            "guests": guests}
    data.update(extra)
    return data


class RoundtableStartFormTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="roundtable-start-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.events = self.root / "events"
        self.events.mkdir()
        self.lock = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": str(self.db),
            "PODCAST_ENGINE_STATE_DIR": str(self.root / "engine-state"),
            "PODCAST_LEDGER_DIR": str(self.root / "intake-ledger"),
            "PODCAST_JOBINDEX_DIR": str(self.root / "job-index"),
            "PODCAST_INTAKE_ROUTE_ID": ROUTE,
            "PODCAST_CLIENT_LOCATION_ID": LOC,
        })
        self.lock.start()
        self.addCleanup(self.lock.stop)
        PS.connect(str(self.db)).close()
        self.upserts = []
        self.invites = []
        self.invitation_rows = {}
        self.phone_contacts = set()
        self.contacts = {}
        patchers = [
            mock.patch.object(GR, "_upsert_contact", side_effect=self._upsert),
            mock.patch.object(GR, "_invite_guest", side_effect=self._invite),
            mock.patch.object(GR, "_contact_has_phone",
                              side_effect=lambda job, cid: cid in self.phone_contacts),
            mock.patch.object(GR, "_roundtable_switch",
                              side_effect=lambda location_id: (True, "")),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _upsert(self, job, display_name, email, phone):
        self.upserts.append({"name": display_name, "email": email, "phone": phone})
        key = (email or display_name).lower()
        if key not in self.contacts:
            self.contacts[key] = "ct-%d" % (len(self.contacts) + 1)
        return self.contacts[key]

    def _invite(self, db_path, job_id, contact_id):
        self.invites.append((job_id, contact_id))
        row = self.invitation_rows.get((job_id, contact_id))
        if row is not None:
            return {"invitation_id": row, "state": "sent", "sent_now": False,
                    "refusal": ""}
        invitation_id = "inv-%d" % (len(self.invitation_rows) + 1)
        self.invitation_rows[(job_id, contact_id)] = invitation_id
        return {"invitation_id": invitation_id, "state": "sent",
                "sent_now": True, "refusal": ""}

    def _event(self, event_id="ev-rt-1", data=None, contact_id=HOST_CONTACT):
        body = {"source": "podcast-event", "event_id": event_id,
                "event": "roundtable_start", "at": "2027-01-01T12:00:00Z",
                "contact_id": contact_id, "data": data if data is not None else _form_data([
                    _guest("Guest One", "guest1@example.test", "+1 301-555-0101", True),
                    _guest("Guest Two", "guest2@example.test", "+1 301-555-0102", True),
                ])}
        path = self.events / (event_id + ".json")
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def _form(self, path):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GR.main(["--db-path", str(self.db), "form", "--payload", str(path)])
        text = buf.getvalue().strip()
        return rc, (json.loads(text) if text else {})

    def _rows(self, sql, params=()):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def test_valid_form_creates_one_job_group_and_one_invite_per_guest(self):
        path = self._event()
        rc, out = self._form(path)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["status"], "started", out)
        self.assertEqual(out["action"], "invites_sent")
        self.assertEqual(len(out["invited"]), 2)
        self.assertTrue(all(e["sent_now"] for e in out["invited"]))

        jobs = self._rows("SELECT * FROM podcast_jobs")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["product"], "roundtable")
        self.assertEqual(jobs[0]["mode"], "interview_style_podcast")
        self.assertEqual(jobs[0]["status"], "received")
        self.assertEqual(jobs[0]["gate"], "waiting_group")
        self.assertEqual(jobs[0]["submission_fingerprint"], "rt-ev-rt-1")
        groups = self._rows("SELECT * FROM podcast_groups")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["state"], "open")
        self.assertEqual(groups[0]["topic"], "Money and faith")
        self.assertEqual(groups[0]["main_question"], "What changed your mind?")
        self.assertEqual(groups[0]["host_contact_id"], HOST_CONTACT)
        self.assertTrue(groups[0]["deadline_at"])
        speakers = self._rows("SELECT * FROM podcast_speakers WHERE role = 'guest'")
        self.assertEqual(len(speakers), 2)
        self.assertEqual([s["display_name"] for s in speakers],
                         ["Guest One", "Guest Two"])
        self.assertEqual(len(self.invites), 2)

        # The same form delivered again: no second Roundtable, no second invites.
        rc, again = self._form(path)
        self.assertEqual(rc, 0, again)
        self.assertEqual(again["action"], "already_invited", again)
        self.assertTrue(all(e["sent_now"] is False for e in again["invited"]))
        self.assertEqual(len(self._rows("SELECT * FROM podcast_jobs")), 1)
        self.assertEqual(len(self._rows("SELECT * FROM podcast_groups")), 1)
        self.assertEqual(
            len(self._rows("SELECT * FROM podcast_speakers WHERE role = 'guest'")), 2)
        self.assertEqual(len(self.invitation_rows), 2)

    def test_a_new_event_id_for_the_same_form_keeps_one_roundtable(self):
        self.assertEqual(self._form(self._event())[0], 0)
        other = self._event(event_id="ev-rt-1-retry",
                            data=_form_data([
                                _guest("Guest One", "guest1@example.test",
                                       "+1 301-555-0101", True),
                                _guest("Guest Two", "guest2@example.test",
                                       "+1 301-555-0102", True),
                            ], form_submission_id="ev-rt-1"))
        rc, out = self._form(other)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["action"], "already_invited")
        self.assertEqual(len(self._rows("SELECT * FROM podcast_jobs")), 1)
        self.assertEqual(len(self.invitation_rows), 2)

    def test_too_few_guests_goes_to_a_person(self):
        path = self._event(data=_form_data([
            _guest("Guest One", "guest1@example.test", "+1 301-555-0101", True)]))
        rc, out = self._form(path)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["status"], "needs_person")
        self.assertIn("too_few_guests", out["reasons"])
        self.assertEqual(out["action"], "case_opened")
        self.assertEqual(self._rows("SELECT * FROM podcast_jobs"), [])
        self.assertEqual(len(self._rows(
            "SELECT * FROM podcast_cases WHERE kind = ?", (GR.ROUNDTABLE_FORM_CASE_KIND,))), 1)

    def test_too_many_guests_goes_to_a_person(self):
        guests = [_guest("Guest %d" % i, "guest%d@example.test" % i,
                         "+1 301-555-01%02d" % i, True) for i in range(1, 6)]
        rc, out = self._form(self._event(data=_form_data(guests)))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["status"], "needs_person")
        self.assertIn("too_many_guests", out["reasons"])
        self.assertEqual(self._rows("SELECT * FROM podcast_jobs"), [])

    def test_missing_topic_goes_to_a_person(self):
        rc, out = self._form(self._event(data=_form_data([
            _guest("Guest One", "guest1@example.test", "+1 301-555-0101", True),
            _guest("Guest Two", "guest2@example.test", "+1 301-555-0102", True),
        ], topic="")))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["status"], "needs_person")
        self.assertIn("missing_topic", out["reasons"])
        self.assertEqual(self._rows("SELECT * FROM podcast_jobs"), [])

    def test_roundtable_off_keeps_the_request_waiting_and_sends_nothing(self):
        with mock.patch.object(GR, "_roundtable_switch",
                               return_value=(False, "Roundtable is off: hook placeholder")):
            rc, out = self._form(self._event())
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["status"], "waiting")
        self.assertEqual(out["action"], "roundtable_off")
        self.assertIn("off", out["reason"])
        jobs = self._rows("SELECT * FROM podcast_jobs")
        self.assertEqual(len(jobs), 1, "the host request is kept")
        self.assertEqual(jobs[0]["product"], "roundtable")
        self.assertEqual(jobs[0]["gate"], "waiting_group")
        groups = self._rows("SELECT * FROM podcast_groups")
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["state"], "open")
        self.assertEqual(self.invites, [], "nothing is sent while Roundtable is off")
        self.assertEqual(self.upserts, [], "no guest contact is touched while off")
        self.assertEqual(self._rows("SELECT * FROM podcast_speakers"), [])

    def test_guest_without_text_ok_never_gets_a_phone_number(self):
        rc, out = self._form(self._event(data=_form_data([
            _guest("Guest One", "guest1@example.test", "+1 301-555-0101", True),
            _guest("Guest Two", "guest2@example.test", "+1 301-555-0102", False),
        ])))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.upserts[0]["phone"], "+13015550101")
        self.assertEqual(self.upserts[1]["phone"], "",
                         "no mobile number reaches the contact without okay-to-text")
        self.assertEqual(len(self.invites), 2, "the invite still goes by email")

    def test_guest_without_text_ok_and_a_phone_on_file_is_not_invited(self):
        self.contacts["guest2@example.test"] = "ct-existing-phone"
        self.phone_contacts.add("ct-existing-phone")
        rc, out = self._form(self._event(data=_form_data([
            _guest("Guest One", "guest1@example.test", "+1 301-555-0101", True),
            _guest("Guest Two", "guest2@example.test", "+1 301-555-0102", False),
        ])))
        self.assertEqual(rc, 0, out)
        statuses = {e["display_name"]: e["status"] for e in out["invited"]}
        self.assertEqual(statuses["Guest One"], "sent")
        self.assertEqual(statuses["Guest Two"], "needs_person")
        self.assertEqual(len(self.invites), 1,
                         "no invite is sent for a guest without okay-to-text")
        cases = self._rows("SELECT * FROM podcast_cases WHERE kind = ?",
                           (GR.ROUNDTABLE_NO_TEXT_CASE_KIND,))
        self.assertEqual(len(cases), 1)


class RoundtableStartEventDoorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="roundtable-event-door-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.events = self.root / "events"
        self.events.mkdir()
        self.lock = mock.patch.dict(os.environ, {"PODCAST_DB_PATH": str(self.db)})
        self.lock.start()
        self.addCleanup(self.lock.stop)
        PS.connect(str(self.db)).close()

    def _event_path(self, event_id="ev_door_rt"):
        return self.events / (event_id + ".json")

    def _write(self):
        path = self._event_path()
        path.write_text(json.dumps({
            "source": "podcast-event", "event_id": "ev_door_rt",
            "event": "roundtable_start", "at": "2027-01-01T12:00:00Z",
            "contact_id": HOST_CONTACT,
            "data": _form_data([_guest("Guest One", "g1@example.test", "", True),
                                _guest("Guest Two", "g2@example.test", "", True)])}),
            encoding="utf-8")
        return path

    def test_event_door_accepts_the_roundtable_start_shape(self):
        self.assertTrue(JE._is_guest_event("roundtable_start"))
        body = {"source": "podcast-event", "event_id": "ev_door_rt",
                "event": "roundtable_start", "at": "2027-01-01T12:00:00Z"}
        self.assertIsNone(IH._event_validation_error(body))

    def test_waiting_result_keeps_the_event_pending_for_the_next_sweep(self):
        path = self._write()
        waiting = json.dumps({"ok": True, "status": "waiting",
                              "action": "roundtable_off", "job_id": "pj_1",
                              "group_id": "grp_1", "reason": "Roundtable is off"})
        with mock.patch.object(JE, "_run_capture", return_value=(0, waiting, "")):
            result, code = JE.handle_file(self.events, str(path), str(self.db))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "deferred", result)
        self.assertEqual(result["reason"], "roundtable_waiting")
        self.assertTrue(path.is_file(), "the host request stays in the events folder")
        self.assertFalse((self.events / "done").exists())
        self.assertFalse((self.events / "failed").exists())

    def test_invites_sent_result_marks_the_event_handled(self):
        path = self._write()
        started = json.dumps({"ok": True, "status": "started",
                              "action": "invites_sent", "job_id": "pj_1",
                              "group_id": "grp_1",
                              "invited": [{"sent_now": True}, {"sent_now": True}]})
        with mock.patch.object(JE, "_run_capture", return_value=(0, started, "")):
            result, code = JE.handle_file(self.events, str(path), str(self.db))
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(result["moved_to"], "done")
        self.assertEqual(result["invited_count"], 2)
        self.assertEqual(result["invited_sent"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
