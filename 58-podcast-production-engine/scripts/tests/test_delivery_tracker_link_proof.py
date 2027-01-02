#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: delivery proof link check
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB with the
# real shipped schema and an injected in-memory Convert and Flow reader.
#
# A delivery counts as proven only when the message that was sent carries this
# episode's link. A newer manual message to the same guest on the same channel
# must not be taken as proof, and a message for another episode's link is not
# proof either.
#
# Run:  python3 -m pytest 58-podcast-production-engine/scripts/tests/test_delivery_tracker_link_proof.py
# =============================================================================
"""Deterministic tests for the episode-link requirement of delivery proof."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, str(_SCRIPTS / filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DT = _load("delivery_tracker", "delivery_tracker.py")
PS = _load("podcast_state", "podcast_state.py")

EPISODE_LINK = "https://episode.example.invalid/new-episode"
OTHER_LINK = "https://episode.example.invalid/old-episode"
EVENT_AT = "2027-01-01T12:00:00Z"


class FakeClient:
    """Convert and Flow message reader stand-in: one conversation, fixed messages."""

    def __init__(self, messages):
        self.messages = messages
        self.location_id = "loc-one"

    def get(self, path, version, query=None):
        if path == "/conversations/search":
            return {"conversations": [{"id": "conv-one", "contactId": "guest-1"}]}
        if path.startswith("/conversations/") and path.endswith("/messages"):
            return {"messages": self.messages}
        raise AssertionError("unexpected read: %s" % path)


def _sms(mid, at, body, status="delivered"):
    return {"id": mid, "direction": "outbound", "messageType": "SMS",
            "dateAdded": at, "body": body, "status": status, "contactId": "guest-1"}


class _RecordCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-delivery-proof-")
        self.db = os.path.join(self.tmp, "state.db")
        self._old_db = os.environ.get("PODCAST_DB_PATH")
        os.environ["PODCAST_DB_PATH"] = self.db
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, location_id, contact_id, "
            "submission_fingerprint, mode, style, status, podbean_permalink) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            ("pj_link_proof", "client-one", "loc-one", "guest-1", "fp-link-proof",
             "interview_style_podcast", "vulnerable", "enrolling", EPISODE_LINK),
        )
        conn.commit()
        conn.close()
        self.journey_calls = []
        self._orig_run_journey = DT._run_journey
        self._orig_make_client = DT._make_client
        DT._run_journey = lambda args: (self.journey_calls.append(list(args)) or {"ok": True})

    def tearDown(self):
        DT._run_journey = self._orig_run_journey
        DT._make_client = self._orig_make_client
        if self._old_db is None:
            os.environ.pop("PODCAST_DB_PATH", None)
        else:
            os.environ["PODCAST_DB_PATH"] = self._old_db

    def _record(self, messages):
        DT._make_client = lambda location_id: FakeClient(messages)
        payload = os.path.join(self.tmp, "event.json")
        with open(payload, "w", encoding="utf-8") as handle:
            json.dump({
                "source": "podcast-event", "event": "delivery_sent",
                "event_id": "delivery-guest-1-20270101.120000-sms",
                "at": EVENT_AT, "contact_id": "guest-1",
                "episode_link": EPISODE_LINK, "channel": "sms",
            }, handle)
        args = type("Args", (), {"payload": payload})()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = DT.cmd_record(args)
        self.assertEqual(rc, 0)
        return json.loads(out.getvalue())


class DeliveryProofNeedsEpisodeLinkTests(_RecordCase):
    def test_newer_manual_text_without_the_link_is_not_the_proof(self):
        auto = _sms("m-ready", "2027-01-01T11:58:00Z",
                    "Your episode is ready. Listen to your episode: " + EPISODE_LINK
                    + ". Need help? Reply to this message.")
        manual = _sms("m-manual", "2027-01-01T11:59:00Z", "call me when you get a chance")
        result = self._record([auto, manual])
        self.assertEqual(result["message_ref"], "m-ready",
                         "the newest message must carry this episode's link to count")
        self.assertEqual(result["state"], "delivered")
        self.assertIn("m-ready", self.journey_calls[-1])

    def test_no_message_with_the_episode_link_is_unconfirmed(self):
        manual = _sms("m-manual", "2027-01-01T11:59:00Z", "call me when you get a chance")
        earlier = _sms("m-old", "2027-01-01T11:58:00Z",
                       "Your last episode is ready: " + OTHER_LINK)
        result = self._record([manual, earlier])
        self.assertEqual(result["message_ref"], "")
        self.assertEqual(result["state"], "unconfirmed")

    def test_refresh_rejects_a_stored_message_without_the_episode_link(self):
        now = DT._utcnow()
        row_at = DT._iso(now - timedelta(minutes=1))
        message_at = DT._iso(now - timedelta(minutes=3))
        manual = _sms("m-manual", message_at, "call me when you get a chance")

        def journey(args):
            self.journey_calls.append(list(args))
            if args[:2] == ["delivery", "list"]:
                return {"deliveries": [{
                    "delivery_id": "dlv-manual", "job_id": "pj_link_proof",
                    "contact_id": "guest-1", "channel": "sms",
                    "message_ref": "m-manual", "state": "sent",
                    "at": row_at, "checked_at": row_at,
                }]}
            return {"ok": True}

        DT._run_journey = journey
        DT._make_client = lambda location_id: FakeClient([manual])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = DT.cmd_refresh(object())
        self.assertEqual(rc, 0)
        records = [c for c in self.journey_calls if c[:2] == ["delivery", "record"]]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0][records[0].index("--state") + 1], "unconfirmed")


class FakeVerifyClient:
    """Convert and Flow contact stand-in for the callable link check."""

    def __init__(self, contact_link):
        self.location_id = "loc-one"
        self.contact_link = contact_link
        self.hold = ""

    def get(self, path, version, query=None):
        if path == "/locations/loc-one/customFields":
            return {"customFields": [
                {"id": "field-hold", "fieldKey": "contact.podcast_delivery_hold"},
                {"id": "field-url", "fieldKey": "contact.podcast_survey_episode_url"},
            ]}
        if path == "/contacts/guest-1":
            return {"contact": {"id": "guest-1", "locationId": "loc-one", "customFields": [
                {"id": "field-url", "value": self.contact_link},
                {"id": "field-hold", "value": self.hold},
            ]}}
        raise AssertionError("unexpected read: %s" % path)

    def put(self, path, version, body):
        for entry in body.get("customFields", []):
            if entry.get("id") == "field-hold":
                self.hold = entry.get("value", "")
        return {"ok": True}


class VerifyLinkCallableTests(_RecordCase):
    """The link check is callable on its own and returns a clear result."""

    def test_matching_link_returns_ok_and_releases_the_hold(self):
        client = FakeVerifyClient(EPISODE_LINK)
        DT._make_client = lambda location_id: client
        result = DT.verify_link("pj_link_proof")
        self.assertEqual(result["status"], "ok")
        self.assertIs(result["matched"], True)
        self.assertEqual(result["hold"], "no")
        self.assertEqual(client.hold, "no")

    def test_wrong_link_returns_held_and_sets_the_hold(self):
        client = FakeVerifyClient(OTHER_LINK)
        DT._make_client = lambda location_id: client
        result = DT.verify_link("pj_link_proof")
        self.assertEqual(result["status"], "held")
        self.assertIs(result["matched"], False)
        self.assertEqual(result["hold"], "yes")
        self.assertEqual(client.hold, "yes")
        self.assertTrue(result["reason"])


if __name__ == "__main__":
    unittest.main()
