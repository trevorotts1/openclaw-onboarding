#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest event joins (audit fix 3)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs and the real
# shipped schema. Covers the joins a spec audit found broken:
#   1. A Duo guest has no speaker row until the first guest event.
#      answers_saved and interview_finished create it once through
#      podcast_state.py speaker add, and never for a contact that does not
#      belong to the job.
#   2. A non-empty pronunciation hint sent with answers_saved is saved on that
#      guest's speaker record; a blank hint is not.
#   3. A replaced invitation keeps the guest's saved answers under the new
#      invitation id, and the old link is marked replaced.
#   4. A guest-requested resend (Send it again) is not held back by the 20 hour
#      reminder gap, is limited to one every 5 minutes, and every other resend
#      still waits out the 20 hour gap.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_event_joins.py
# =============================================================================
"""Deterministic tests for the guest event joins (audit fix 3)."""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import timedelta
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
sys.modules.setdefault("podcast_state", PS)
JE = _load("job_events", _SCRIPTS / "job_events.py")
GI = _load("guest_invite", _SCRIPTS / "guest_invite.py")


class _EventCase(unittest.TestCase):
    """Throwaway file DB, its events folder and the real shipped schema."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-guest-event-joins-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "podcast-engine.db")
        self.events = os.path.join(self.dir, "events")
        self.conn = PS.connect(self.db)
        self.addCleanup(self.conn.close)

    def _job(self, job_id="pj_duo", contact_id="guest-contact-01", product="duo"):
        self.conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, show_name, host_name, "
            "status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, "client-1", "loc-1", contact_id, "fp-" + job_id,
             "interview_style_podcast", "vulnerable", product, "Test Show",
             "Test Host", "received"),
        )

    def _invitation(self, invitation_id, job_id="pj_duo",
                    contact_id="guest-contact-01", state="sent"):
        self.conn.execute(
            "INSERT INTO podcast_invitations (invitation_id, job_id, contact_id, "
            "product, purpose, token_hash, token_expires_at, state) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (invitation_id, job_id, contact_id, "duo", "interview",
             "hash-" + invitation_id, "2027-01-08 12:00:00", state),
        )

    def _event_file(self, event_id, event, **fields):
        os.makedirs(self.events, exist_ok=True)
        body = {"source": "podcast-event", "event_id": event_id,
                "event": event, "at": "2027-01-01T12:00:00Z"}
        body.update(fields)
        path = os.path.join(self.events, event_id + ".json")
        Path(path).write_text(json.dumps(body), encoding="utf-8")
        return path

    def _speakers(self, job_id="pj_duo"):
        return self.conn.execute(
            "SELECT * FROM podcast_speakers WHERE job_id = ? ORDER BY speaker_index",
            (job_id,)).fetchall()

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(_SCRIPTS / "podcast_state.py"),
             "--db-path", self.db, "--json", *args],
            capture_output=True, text=True, timeout=60)


class DuoGuestSpeakerTests(_EventCase):
    def test_answers_saved_creates_the_missing_guest_row_once(self):
        self._job()
        result, code = JE.handle_file(
            self.events,
            self._event_file("ev-answers-1", "answers_saved",
                             job_id="pj_duo", contact_id="guest-contact-01"),
            self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        rows = self._speakers()
        self.assertEqual(len(rows), 1, "the Duo guest speaker row must be created")
        self.assertEqual(rows[0]["role"], "guest")
        self.assertEqual(rows[0]["contact_id"], "guest-contact-01")
        self.assertEqual(rows[0]["answers_state"], "saved")
        self.assertEqual(rows[0]["speaker_index"], 1)

        result, code = JE.handle_file(
            self.events,
            self._event_file("ev-answers-2", "answers_saved",
                             job_id="pj_duo", contact_id="guest-contact-01"),
            self.db)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(len(self._speakers()), 1,
                         "the guest speaker row must be created once")

    def test_interview_finished_creates_the_missing_guest_row(self):
        self._job()
        self._invitation("inv_duo_1")
        with mock.patch.object(JE, "_set_contact_voice_state", return_value=None):
            result, code = JE.handle_file(
                self.events,
                self._event_file("ev-finished-1", "interview_finished",
                                 job_id="pj_duo", contact_id="guest-contact-01",
                                 invitation_id="inv_duo_1"),
                self.db)
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "handled", result)
        rows = self._speakers()
        self.assertEqual(len(rows), 1, "the Duo guest speaker row must be created")
        self.assertEqual(rows[0]["answers_state"], "finished")
        inv = self.conn.execute(
            "SELECT state FROM podcast_invitations WHERE invitation_id = 'inv_duo_1'"
        ).fetchone()
        self.assertEqual(inv["state"], "finished")

    def test_a_contact_that_does_not_belong_to_the_job_gets_no_row(self):
        self._job()
        result, _code = JE.handle_file(
            self.events,
            self._event_file("ev-answers-foreign", "answers_saved",
                             job_id="pj_duo", contact_id="some-other-contact"),
            self.db)
        self.assertEqual(result["status"], "failed")
        self.assertIn("does not belong", result["error"])
        self.assertEqual(self._speakers(), [],
                         "no speaker row for a contact outside the job")

    def test_an_invited_guest_contact_belongs_to_the_job(self):
        self._job(contact_id="host-contact-01", product="roundtable")
        self._invitation("inv_rt_guest", contact_id="guest-contact-02")
        result, _code = JE.handle_file(
            self.events,
            self._event_file("ev-answers-rt", "answers_saved",
                             job_id="pj_duo", contact_id="guest-contact-02",
                             invitation_id="inv_rt_guest"),
            self.db)
        self.assertEqual(result["status"], "handled", result)
        rows = self._speakers()
        self.assertEqual([r["contact_id"] for r in rows], ["guest-contact-02"])
        self.assertEqual(rows[0]["answers_state"], "saved")


class PronunciationHintTests(_EventCase):
    def test_answers_saved_saves_a_non_empty_pronunciation_hint(self):
        self._job()
        result, _code = JE.handle_file(
            self.events,
            self._event_file("ev-hint-1", "answers_saved", job_id="pj_duo",
                             contact_id="guest-contact-01",
                             data={"pronunciation_hint": "  Shah-nte  "}),
            self.db)
        self.assertEqual(result["status"], "handled", result)
        rows = self._speakers()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pronunciation_hint"], "Shah-nte")
        self.assertEqual(rows[0]["answers_state"], "saved")

    def test_blank_pronunciation_hint_is_not_saved(self):
        self._job()
        result, _code = JE.handle_file(
            self.events,
            self._event_file("ev-hint-blank", "answers_saved", job_id="pj_duo",
                             contact_id="guest-contact-01",
                             data={"pronunciation_hint": "   "}),
            self.db)
        self.assertEqual(result["status"], "handled", result)
        self.assertIsNone(self._speakers()[0]["pronunciation_hint"])

    def test_pronunciation_hint_updates_an_existing_guest_speaker_row(self):
        self._job(contact_id="host-contact-01", product="roundtable")
        self.conn.execute(
            "INSERT INTO podcast_speakers (speaker_id, job_id, contact_id, "
            "speaker_index, role) VALUES ('spk_rt_guest', 'pj_duo', "
            "'guest-contact-02', 1, 'guest')")
        result, _code = JE.handle_file(
            self.events,
            self._event_file("ev-hint-rt", "answers_saved", job_id="pj_duo",
                             contact_id="guest-contact-02",
                             data={"pronunciation_hint": "Bee-ah-trice"}),
            self.db)
        self.assertEqual(result["status"], "handled", result)
        rows = self._speakers()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["speaker_id"], "spk_rt_guest")
        self.assertEqual(rows[0]["pronunciation_hint"], "Bee-ah-trice")
        self.assertEqual(rows[0]["answers_state"], "saved")


class InvitationReplaceAnswersTests(_EventCase):
    """A replaced or resent link gets a new invitation id; the saved answers
    follow the guest to the new id and the old link is refused."""

    def _answers_bytes(self, invitation_id):
        body = {
            "invitation_id": invitation_id,
            "job_id": "pj_duo",
            "contact_id": "guest-contact-01",
            "product": "duo",
            "total_questions": 3,
            "pronunciation_hint": None,
            "answers": [{"question_id": "q1", "question": "Q one",
                         "answer": "My first saved answer", "saved_at": "2027-01-01T12:00:00Z"}],
            "updated_at": "2027-01-01T12:00:00Z",
        }
        return json.dumps(body, indent=2)

    def _create_invitation(self):
        self._job()
        res = self._cli("invitation", "create", "--job-id", "pj_duo",
                        "--contact-id", "guest-contact-01", "--purpose", "interview")
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_replace_copies_saved_answers_to_the_new_invitation(self):
        created = self._create_invitation()
        old_id = created["invitation_id"]
        folder = os.path.join(self.dir, "guest-answers")
        os.makedirs(folder, exist_ok=True)
        old_file = os.path.join(folder, "%s.json" % old_id)
        text = self._answers_bytes(old_id)
        Path(old_file).write_text(text, encoding="utf-8")

        res = self._cli("invitation", "replace", "--invitation-id", old_id)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        new_id = out["invitation_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(out["replaced_invitation_id"], old_id)
        self.assertTrue(out.get("raw_token_shown_once"),
                        "the fresh link token is shown once to the caller")

        old_row = self.conn.execute(
            "SELECT state FROM podcast_invitations WHERE invitation_id = ?",
            (old_id,)).fetchone()
        self.assertEqual(old_row["state"], "replaced",
                         "the old link must stop working")
        new_row = self.conn.execute(
            "SELECT * FROM podcast_invitations WHERE invitation_id = ?",
            (new_id,)).fetchone()
        self.assertEqual(new_row["state"], "created")
        self.assertEqual(new_row["job_id"], "pj_duo")
        self.assertEqual(new_row["contact_id"], "guest-contact-01")

        new_file = os.path.join(folder, "%s.json" % new_id)
        self.assertTrue(os.path.isfile(new_file),
                        "the new invitation id must carry the saved answers")
        with open(new_file, "rb") as fh:
            self.assertEqual(fh.read(), text.encode("utf-8"),
                             "the saved answers are copied byte for byte")
        self.assertTrue(os.path.isfile(old_file),
                        "the replaced invitation's answers file is left in place")

    def test_replace_without_an_answers_file_writes_nothing(self):
        created = self._create_invitation()
        res = self._cli("invitation", "replace", "--invitation-id",
                        created["invitation_id"])
        self.assertEqual(res.returncode, 0, res.stderr)
        new_id = json.loads(res.stdout)["invitation_id"]
        folder = os.path.join(self.dir, "guest-answers")
        self.assertFalse(os.path.exists(os.path.join(folder, "%s.json" % new_id)))


class GuestRequestedResendTests(_EventCase):
    """Send it again: the 20 hour reminder gap does not block the guest's own
    resend, at most one guest-requested resend every 5 minutes, and every other
    resend still waits out the 20 hour gap."""

    def setUp(self):
        super().setUp()
        self._saved_db_env = os.environ.get("PODCAST_DB_PATH")
        os.environ["PODCAST_DB_PATH"] = self.db
        self.addCleanup(self._restore_db_env)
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

    def _sent_invitation(self, last_sent_at=None):
        self._job()
        out = json.loads(self._cli(
            "invitation", "create", "--job-id", "pj_duo",
            "--contact-id", "guest-contact-01", "--purpose", "interview").stdout)
        inv_id = out["invitation_id"]
        ts = last_sent_at or time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        res = self._cli("invitation", "set", "--invitation-id", inv_id,
                        "--state", "sent", "--last-sent-at", ts)
        self.assertEqual(res.returncode, 0, res.stderr)
        return inv_id

    def _resend(self, invitation_id, guest_requested=False):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = GI.cmd_resend(argparse.Namespace(
                invitation_id=invitation_id, guest_requested=guest_requested))
        text = buf.getvalue().strip()
        return rc, (json.loads(text) if text else {})

    def _invitation_state(self, invitation_id):
        row = self.conn.execute(
            "SELECT state FROM podcast_invitations WHERE invitation_id = ?",
            (invitation_id,)).fetchone()
        return row["state"] if row else None

    def _invitation_count(self):
        return self.conn.execute(
            "SELECT COUNT(*) AS n FROM podcast_invitations").fetchone()["n"]

    def test_guest_requested_resend_skips_the_20_hour_gap(self):
        old_id = self._sent_invitation()
        rc, out = self._resend(old_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.get("status"), "sent")
        self.assertEqual(len(self.posts), 1, "one invitation post went out")
        self.assertEqual(self._invitation_state(old_id), "replaced")
        new_id = self.posts[0]["invitation_id"]
        self.assertNotEqual(new_id, old_id)
        self.assertEqual(self._invitation_state(new_id), "sent")

    def test_automatic_resend_still_waits_for_the_20_hour_gap(self):
        inv_id = self._sent_invitation()
        rc, out = self._resend(inv_id)
        self.assertEqual(rc, 2, out)
        self.assertEqual(out.get("status"), "refused")
        self.assertIn("hours must pass between sends", out.get("reason", ""))
        self.assertEqual(self.posts, [], "nothing may be sent inside the 20 hour gap")
        self.assertEqual(self._invitation_state(inv_id), "sent",
                         "a refused resend changes nothing")

    def test_automatic_resend_goes_out_after_the_20_hour_gap(self):
        old_ts = time.strftime("%Y-%m-%d %H:%M:%S",
                               time.gmtime(time.time() - 21 * 3600))
        inv_id = self._sent_invitation(last_sent_at=old_ts)
        rc, out = self._resend(inv_id)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.posts), 1)

    def test_second_guest_requested_resend_within_5_minutes_is_refused(self):
        old_id = self._sent_invitation()
        rc, out = self._resend(old_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        new_id = self.posts[0]["invitation_id"]
        count_after_first = self._invitation_count()
        rc, out = self._resend(new_id, guest_requested=True)
        self.assertEqual(rc, 2, out)
        self.assertEqual(out.get("status"), "refused")
        self.assertIn("every 5 minutes", out.get("reason", ""))
        self.assertEqual(len(self.posts), 1, "the flood limit blocks the second send")
        self.assertEqual(self._invitation_count(), count_after_first,
                         "a refused resend mints no invitation")

    def test_guest_requested_resend_is_allowed_again_after_5_minutes(self):
        old_id = self._sent_invitation()
        rc, _out = self._resend(old_id, guest_requested=True)
        self.assertEqual(rc, 0)
        new_id = self.posts[0]["invitation_id"]
        self.now[0] = self.base_now + timedelta(minutes=6)
        rc, out = self._resend(new_id, guest_requested=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self.posts), 2)

    def test_job_events_marks_the_guest_resend_request_as_guest_requested(self):
        calls = []

        def fake_run(script, args):
            calls.append((script, list(args)))
            return 0, "", ""

        self._job()
        self._invitation("inv_resend_1")
        path = self._event_file("ev-resend-1", "invite_resend_requested",
                                job_id="pj_duo", contact_id="guest-contact-01",
                                invitation_id="inv_resend_1")
        with mock.patch.object(JE, "_run_capture", side_effect=fake_run):
            result, _code = JE.handle_file(self.events, path, self.db)
        self.assertEqual(result["status"], "handled", result)
        self.assertEqual(calls, [(
            "guest_invite.py",
            ["resend", "--invitation-id", "inv_resend_1", "--guest-requested"])])

    def test_only_the_guest_requested_flag_skips_the_gap(self):
        args = GI._build_parser().parse_args(
            ["resend", "--invitation-id", "inv_any"])
        self.assertFalse(args.guest_requested,
                         "a plain resend stays under the 20 hour gap")
        args = GI._build_parser().parse_args(
            ["resend", "--invitation-id", "inv_any", "--guest-requested"])
        self.assertTrue(args.guest_requested)


class SpeakerAddDedupeTests(unittest.TestCase):
    def test_second_guest_add_returns_the_first_row(self):
        tmp = tempfile.TemporaryDirectory(prefix="podcast-speaker-dedupe-")
        self.addCleanup(tmp.cleanup)
        db = os.path.join(tmp.name, "podcast-engine.db")
        conn = PS.connect(db)
        self.addCleanup(conn.close)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, product, status) "
            "VALUES ('pj_1','client-1','loc-1','guest-contact-01','fp','interview_style_podcast','vulnerable','duo','received')"
        )

        class Args:
            job_id = "pj_1"
            contact_id = "guest-contact-01"
            speaker_index = None
            role = "guest"
            display_name = None
            pronunciation_hint = None
            sample_id = None
            answers_state = None
            sample_state = None
            included = None
            json = True

        with mock.patch.object(PS, "_emit"):
            PS._speaker_add(conn, Args())
            PS._speaker_add(conn, Args())
        rows = conn.execute(
            "SELECT * FROM podcast_speakers WHERE job_id = 'pj_1'").fetchall()
        self.assertEqual(len(rows), 1,
                         "one guest speaker row per job and contact")


if __name__ == "__main__":
    unittest.main(verbosity=2)
