#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: returning guest invitations
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# A new invitation is a new episode. The same answers resubmitted under a new
# invitation must create a new job even when the answers hash identically,
# while a repeat of the same submission must still return the first job as a
# duplicate. This must hold with and without the webhook job_key carrying the
# invitation id.
#
# Run:  python3 -m pytest 58-podcast-production-engine/scripts/tests/test_returning_guest_invitation.py
# =============================================================================
"""Deterministic tests for the returning-guest invitation behaviour of create."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podcast_state.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()


class _DbCase(unittest.TestCase):
    """Throwaway file DB carrying the real shipped schema."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-returning-guest-")
        self.db = os.path.join(self.tmp, "state.db")
        self.env = dict(os.environ)
        self.env["PODCAST_DB_PATH"] = self.db
        self.conn = sqlite3.connect(self.db)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(PS.SCHEMA)
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _payload_file(self, body, name="payload.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(body))
        return path

    def _create(self, payload, *extra, contact_id="ReturningGuest01"):
        return self._ps("create", "--client-id", "client-one", "--location-id", "loc-one",
                        "--contact-id", contact_id,
                        "--mode", "interview_style_podcast", "--style", "vulnerable",
                        "--payload-file", payload, *extra)

    def _jobs(self):
        return self.conn.execute(
            "SELECT job_id, contact_id, invitation_id, submission_fingerprint, status "
            "FROM podcast_jobs ORDER BY rowid"
        ).fetchall()


class NewInvitationNewEpisodeTests(_DbCase):
    """Same answers under a new invitation is a new episode; a repeat is not."""

    def test_same_answers_under_a_new_invitation_get_a_new_job(self):
        payload = self._payload_file({"q1_answer": "the very same story"})
        first = self._create(payload, "--invitation-id", "inv-one")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self._create(payload, "--invitation-id", "inv-two")
        self.assertEqual(second.returncode, 0, second.stderr)
        jobs = self._jobs()
        self.assertEqual(len(jobs), 2,
                         "a new invitation must not be swallowed as a duplicate")
        self.assertEqual({row["invitation_id"] for row in jobs},
                         {"inv-one", "inv-two"})

    def test_returning_guest_with_a_published_episode_gets_the_new_one(self):
        payload = self._payload_file({"q1_answer": "same published story"})
        first = self._create(payload, "--invitation-id", "inv-one")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.conn.execute(
            "UPDATE podcast_jobs SET status = 'complete', "
            "podbean_permalink = 'https://episode.example.invalid/one', "
            "publish_timestamp = '2027-01-01T12:00:00Z'")
        self.conn.commit()
        second = self._create(payload, "--invitation-id", "inv-two")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(len(self._jobs()), 2,
                         "a returning guest with a new invitation is a new episode")

    def test_same_submission_delivered_twice_still_gets_one_job(self):
        payload = self._payload_file({"q1_answer": "delivered twice"})
        self.assertEqual(self._create(payload, "--invitation-id", "inv-one").returncode, 0)
        again = self._create(payload, "--invitation-id", "inv-one")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("status=duplicate", again.stdout)
        self.assertEqual(len(self._jobs()), 1,
                         "a repeat of the same submission must return the first job")

    def test_job_key_without_the_invitation_still_scopes_by_invitation(self):
        # Before the webhook job_key hashes the invitation id, the same answers
        # produce the same job_key. The invitation must still scope the episode.
        payload = self._payload_file({"q1_answer": "job_key path"})
        job_key = "pd-ReturningGuest01-0123456789abcdef"
        self.assertEqual(self._create(payload, "--job-key", job_key,
                                      "--invitation-id", "inv-one").returncode, 0)
        second = self._create(payload, "--job-key", job_key, "--invitation-id", "inv-two")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("status=received", second.stdout)
        repeat = self._create(payload, "--job-key", job_key, "--invitation-id", "inv-two")
        self.assertEqual(repeat.returncode, 0, repeat.stderr)
        self.assertIn("status=duplicate", repeat.stdout)
        jobs = self._jobs()
        self.assertEqual(len(jobs), 2)
        self.assertEqual({row["invitation_id"] for row in jobs},
                         {"inv-one", "inv-two"})


class InvitationHolderScopeTests(_DbCase):
    """One guest's invitation is never blocked by, or attached to, another guest."""

    def test_two_guests_sharing_an_invitation_value_both_get_jobs(self):
        # Two Facebook leads invited in the same second carry the same value.
        first_payload = self._payload_file({"q1_answer": "lead one story"}, "one.json")
        second_payload = self._payload_file({"q1_answer": "lead two story"}, "two.json")
        first = self._create(first_payload, "--invitation-id", "inv-same-second",
                             contact_id="LeadGuest01")
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self._create(second_payload, "--invitation-id", "inv-same-second",
                              contact_id="LeadGuest02")
        self.assertEqual(second.returncode, 0, second.stderr)
        rows = self.conn.execute(
            "SELECT contact_id, invitation_id FROM podcast_jobs ORDER BY contact_id"
        ).fetchall()
        self.assertEqual([(row["contact_id"], row["invitation_id"]) for row in rows],
                         [("LeadGuest01", "inv-same-second"),
                          ("LeadGuest02", "inv-same-second")])

    def test_another_guests_holder_does_not_block_a_returning_guest(self):
        payload_one = self._payload_file({"q1_answer": "first episode story"}, "ep1.json")
        payload_two = self._payload_file({"q1_answer": "second episode story"}, "ep2.json")
        first = self._create(payload_one, "--invitation-id", "inv-old",
                             contact_id="ReturningGuestB")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.conn.execute(
            "UPDATE podcast_jobs SET status = 'complete', "
            "podbean_permalink = 'https://episode.example.invalid/old', "
            "publish_timestamp = '2027-01-01T12:00:00Z'")
        self.conn.commit()
        other = self._create(payload_two, "--invitation-id", "inv-same-second",
                             contact_id="OtherGuestA")
        self.assertEqual(other.returncode, 0, other.stderr)
        second = self._create(payload_two, "--invitation-id", "inv-same-second",
                              contact_id="ReturningGuestB")
        self.assertEqual(second.returncode, 0, second.stderr)
        mine = self.conn.execute(
            "SELECT count(*) FROM podcast_jobs WHERE contact_id = 'ReturningGuestB'"
        ).fetchone()[0]
        self.assertEqual(mine, 2,
                         "another guest holding that invitation value must not block this one")

    def test_the_same_guest_reusing_an_invitation_is_still_refused(self):
        payload_one = self._payload_file({"q1_answer": "one story"}, "one.json")
        payload_two = self._payload_file({"q1_answer": "other story"}, "two.json")
        first = self._create(payload_one, "--invitation-id", "inv-one-use",
                             contact_id="SameGuest99")
        self.assertEqual(first.returncode, 0, first.stderr)
        again = self._create(payload_two, "--invitation-id", "inv-one-use",
                             contact_id="SameGuest99")
        self.assertEqual(again.returncode, 4, again.stdout + again.stderr)
        count = self.conn.execute(
            "SELECT count(*) FROM podcast_jobs WHERE contact_id = 'SameGuest99'"
        ).fetchone()[0]
        self.assertEqual(count, 1, "one invitation is one episode for the same guest")


if __name__ == "__main__":
    unittest.main()
