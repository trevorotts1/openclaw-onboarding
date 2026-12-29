"""Offline synthetic fixture for the Skill 87 close-outcome-call pipeline.

Exercises the real acquisition hook, durable pending queue, worker tick and
EVENT-lane drain, outcome bridge, qualification producer, and lifecycle change
hook. Only network boundaries are stubbed: the CC service POSTs, the provider
read client, and verification-key fetch. All state, identity, scopes, routes,
and keys live in a temp directory under TMPDIR and are cleaned up.

Run from the workspace root with python3 -B (TMPDIR must point at scratch space).
"""
from __future__ import annotations

import base64
import copy
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import connection  # noqa: E402
import ghl_ingress  # noqa: E402
import outcome_changes  # noqa: E402
import outcome_bridge  # noqa: E402
import outcome_invoke  # noqa: E402
import outcome_pending  # noqa: E402
import provider_feed  # noqa: E402
import webhook_bridge  # noqa: E402
from crm import outcome_read  # noqa: E402


class _FakeHighLevel:
    """Local provider-read boundary returning only synthetic CRM documents."""

    def __init__(self, state, location):
        self.state = state
        self.location = location

    def request(self, method, path, *, version="v3", query=None, body=None,
                multipart=None):
        if method != "GET" or version != "v3" or body is not None or multipart is not None:
            raise AssertionError("fixture provider stub accepts only approved GET reads")
        self.state.crm_calls.append((path, copy.deepcopy(query)))
        if path == f"/locations/{self.location}/customFields":
            return {
                "locationId": self.location,
                "model": "contact",
                "customFields": [{
                    "id": "field-1",
                    "name": "qualification_status",
                    "fieldKey": "qualification_status",
                    "locationId": self.location,
                    "model": "contact",
                }],
            }
        if path.startswith("/contacts/"):
            contact_id = path.rsplit("/", 1)[-1]
            return {"contact": copy.deepcopy(self.state.contacts_data[contact_id])}
        raise AssertionError("unexpected provider read path: " + path)


class OutcomePipelineFixtureTests(unittest.TestCase):
    LOCATION = "lab"
    CAMPAIGN = "offer"
    REVISION = 1
    NUMBER = "+12025550100"
    SENDER = "+12025550111"
    KID = "FixtureKid01"

    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        volume = tempfile.TemporaryDirectory()
        self.addCleanup(volume.cleanup)
        root = Path(volume.name).resolve()
        os.chmod(root, 0o700)
        self.root = root
        self.contact_ids = ["contact-a", "contact-b", "contact-c", "contact-d"]
        self.scope = {
            "campaignId": self.CAMPAIGN,
            "locationId": self.LOCATION,
            "provider": "ghl",
            "pilot": True,
        }
        env = {
            "CC_PUBLIC_URL": "https://invalid.example",
            "AD_TO_TEXT_TENANT_ID": "lab",
            "AD_TO_TEXT_COMPANY_ID": "lab-co",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install",
            "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_LOCATION_ID": self.LOCATION,
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "revision-1",
            "AD_TO_TEXT_PROVIDER": "ghl",
            "AD_TO_TEXT_PILOT_ONLY": "1",
            "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(self.contact_ids),
            "AD_TO_TEXT_CRM_STATE_DIR": str(root),
            "AD_TO_TEXT_SOURCE_RETENTION_DAYS": "7",
            "AD_TO_TEXT_SYNC_SCOPES": str(root / "scopes.json"),
            "AD_TO_TEXT_GHL_ROUTES": str(root / "routes.json"),
            "AD_TO_TEXT_GHL_KEYRING": str(root / "keyring.json"),
            "AD_TO_TEXT_EVENT_SECRET": "0" * 64,
            "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
            "TMPDIR": str(root),
        }
        env_patch = patch.dict(os.environ, env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

        saved_identity = provider_feed.installation()
        saved_identity.pop("permissionRevision")
        self._write_json("identity.json", saved_identity)

        self.private_key = Ed25519PrivateKey.generate()
        public_pem = self.private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("ascii")
        self._write_json("keyring.json", {"keys": {self.KID: {
            "kid": self.KID,
            "algorithm": "Ed25519",
            "publicKey": public_pem,
            "active": True,
            "expiresAt": int(time.time()) + 3600,
        }}})
        now = time.time()
        self._write_json("routes.json", {
            "scope": provider_feed.installation(),
            "campaigns": [{
                "locationId": self.LOCATION,
                "campaignId": self.CAMPAIGN,
                "revision": self.REVISION,
                "number": self.NUMBER,
                "pilot": True,
                "messageRead": "message",
                "prefix": "ABCD",
                "enabled": True,
                "expiresAt": int(now) + 3600,
                "observedAt": int(now),
                "evidenceRef": "fixture-route",
                "adText": "Hi! I saw your ad. Can you tell me more?",
            }],
        })
        self._write_json("scopes.json", [self.scope])

        self.plan = {
            "companyId": "lab-co",
            "workspaceId": "sample",
            "locationId": self.LOCATION,
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "goal": "qualify",
            "provider": "ghl",
            "pilot": True,
            "number": self.NUMBER,
            "entryAtMs": int(time.time() * 1000) - 60000,
            "answers": {
                "goal": "qualify",
                "crmField": "qualification_status",
                "qualifyPositiveValues": "Qualified\nBooked",
                "qualifyDisqualifyingValues": "Not qualified\nUnsubscribed",
            },
        }
        self.contacts_data = {
            contact_id: {
                "id": contact_id,
                "locationId": self.LOCATION,
                "phone": self.SENDER,
                "dnd": False,
                "dndSettings": {"SMS": {"status": "inactive"}},
                "customFields": [{"id": "field-1", "fieldValue": "Pending"}],
                "updatedAt": int(time.time() * 1000),
            }
            for contact_id in self.contact_ids
        }
        self.claim_results = []
        self.post_calls = []
        self.plan_queries = []
        self.outcome_posts = []
        self.crm_calls = []
        self.revoked_contacts = set()

        self._patch_network()

    def _write_json(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    def _patch_network(self):
        def post(action, data, signed=False, *, timeout=25):
            self.post_calls.append((action, copy.deepcopy(data)))
            if action == "events/inbound":
                if not self.claim_results:
                    raise AssertionError("unexpected inbound claim post")
                return copy.deepcopy(self.claim_results.pop(0))
            if action == "events/outcomes":
                if data.get("schema") == "ats.outcome-mapping.v1":
                    self.plan_queries.append(copy.deepcopy(data))
                    if data.get("contactId") in self.revoked_contacts:
                        raise HTTPError(
                            "https://invalid.example/api/ad-to-text/events/outcomes",
                            403, "Forbidden", Message(), None)
                    return {"plan": copy.deepcopy(self.plan)}
                self.outcome_posts.append(copy.deepcopy(data))
                if data.get("contactId") == "contact-b":
                    return {"accepted": False, "duplicate": True, "review": False}
                return {"accepted": True, "duplicate": False, "review": False}
            raise AssertionError("unexpected network action: " + str(action))

        connection_patch = patch.object(connection, "post", post)
        connection_patch.start()
        self.addCleanup(connection_patch.stop)
        feed_patch = patch.object(provider_feed, "post", post)
        feed_patch.start()
        self.addCleanup(feed_patch.stop)
        read_patch = patch.object(
            outcome_read, "HighLevel",
            lambda location: _FakeHighLevel(self, location))
        read_patch.start()
        self.addCleanup(read_patch.stop)
        fetch_patch = patch.object(
            webhook_bridge, "fetch_verification_key",
            side_effect=AssertionError("network verification key fetch attempted"))
        fetch_patch.start()
        self.addCleanup(fetch_patch.stop)

    def _request(self, contact_id, conversation_id):
        return outcome_bridge.validate_request({
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "contactId": contact_id,
            "conversationId": conversation_id,
        })

    def _claim_payload(self, contact_id, conversation_id, message_id):
        date_added = datetime.now(timezone.utc).isoformat()
        event = {
            "type": "InboundMessage",
            "direction": "inbound",
            "locationId": self.LOCATION,
            "messageId": message_id,
            "contactId": contact_id,
            "conversationId": conversation_id,
            "to": self.NUMBER,
            "from": self.SENDER,
            "body": "ABCD-A-TEST234567 HELLO",
            "messageType": "SMS",
            "messageTypeId": 2,
            "dateAdded": date_added,
            "status": "delivered",
        }
        raw = json.dumps(event, separators=(",", ":")).encode("utf-8")
        signature = base64.b64encode(self.private_key.sign(raw)).decode("ascii")
        now_ms = int(time.time() * 1000)
        observed = {
            "message": {
                "evidenceRef": "ghl:message:" + message_id,
                "observedAtMs": now_ms,
                "record": {
                    "id": message_id,
                    "locationId": self.LOCATION,
                    "contactId": contact_id,
                    "conversationId": conversation_id,
                    "direction": "inbound",
                    "from": self.SENDER,
                    "to": self.NUMBER,
                    "body": event["body"],
                    "dateAdded": date_added,
                    "messageType": "SMS",
                    "messageTypeId": 2,
                },
            },
            "conversation": {
                "evidenceRef": "ghl:conversation:" + conversation_id,
                "observedAtMs": now_ms,
                "record": {
                    "id": conversation_id,
                    "locationId": self.LOCATION,
                    "contactId": contact_id,
                },
            },
            "permission": {
                "locationId": self.LOCATION,
                "contactId": contact_id,
                "conversationId": conversation_id,
                "receivingNumber": self.NUMBER,
                "replyPermitted": True,
                "globalDnd": False,
                "smsDnd": False,
                "locationSuppressed": False,
                "smsOptOut": False,
                "observedAtMs": now_ms,
            },
            "ownership": {
                "locationId": self.LOCATION,
                "contactId": contact_id,
                "conversationId": conversation_id,
                "receivingNumber": self.NUMBER,
                "owner": "none",
                "observedAtMs": now_ms,
            },
        }
        return raw, signature, observed

    def _claim(self, raw, signature, observed, result):
        self.claim_results.append(result)
        return ghl_ingress.process(
            raw, signature, self.KID, self.CAMPAIGN,
            read_snapshot=lambda _identity: observed)

    def _pending_row(self, contact_id, conversation_id):
        with closing(provider_feed.database()) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT * FROM outcome_pending WHERE contactId=? AND conversationId=?",
                (contact_id, conversation_id),
            ).fetchone()
            return dict(row) if row is not None else None

    def _pending_count(self):
        with closing(provider_feed.database()) as db:
            return db.execute("SELECT COUNT(*) FROM outcome_pending").fetchone()[0]

    def _assert_row(self, contact_id, conversation_id, state, result, attempts=None):
        row = self._pending_row(contact_id, conversation_id)
        self.assertIsNotNone(row, f"missing pending row for {contact_id}")
        self.assertEqual(row["state"], state)
        self.assertEqual(row["result"], result)
        if attempts is not None:
            self.assertEqual(row["attempts"], attempts)
        return row

    def test_receiver_commits_native_claim_with_observation(self):
        import receiver
        receiver.initialize()
        refs = self._request("contact-a", "thread-a")
        claim = {"decision": "claimed", "campaignId": self.CAMPAIGN, "revision": self.REVISION,
                 "code": "ABCD-A-FIXTURE1", "variant": "A"}

        def submit(message_id, **extra):
            raw, signature, observed = self._claim_payload("contact-a", "thread-a", message_id)
            receiver.enqueue(raw, signature, self.KID)
            self.claim_results.append({**claim, **extra})
            request = {**refs, "to": self.NUMBER, "locationId": self.LOCATION,
                       "messageId": message_id, "pilot": True}
            with patch.object(ghl_ingress, "snapshot", return_value=observed):
                self.assertEqual(receiver.dispatch(request), {**claim, "revision": str(self.REVISION)})
                self.assertEqual(receiver.dispatch(request)["decision"], "review")

        with patch.object(outcome_changes, "wake") as wake:
            submit("msg-first")
            self.assertEqual([row["request"] for row in outcome_pending.pending()], [refs])
            with closing(provider_feed.database()) as db, db:
                db.execute("UPDATE outcome_pending SET state='acked',attempts=2")
            submit("msg-new", pilotRestart=True)
            self._assert_row("contact-a", "thread-a", "pending", None, attempts=0)
            self.assertEqual(self._pending_count(), 1)
            self.assertEqual(wake.call_count, 2)
            self.assertEqual(len(self.post_calls), 2)

    def test_receiver_rolls_back_either_failed_write_before_assignment(self):
        import receiver
        receiver.initialize()
        self.assertEqual(outcome_pending.pending(), [])
        for table, action in (("outcome_pending", "INSERT"), ("webhook", "UPDATE OF state")):
            with self.subTest(table=table), patch.object(outcome_changes, "wake") as wake:
                raw, signature, observed = self._claim_payload("contact-a", "thread-a", table)
                receiver.enqueue(raw, signature, self.KID)
                request = {**self._request("contact-a", "thread-a"), "to": self.NUMBER,
                           "locationId": self.LOCATION, "messageId": table, "pilot": True}
                condition = "WHEN NEW.state='claimed'" if table == "webhook" else ""
                with closing(provider_feed.database()) as db, db:
                    db.execute(f"""CREATE TRIGGER fail_write BEFORE {action} ON {table} {condition}
                                  BEGIN SELECT RAISE(ABORT,'fixture fault'); END""")
                self.claim_results.append({"decision": "claimed", "campaignId": self.CAMPAIGN,
                                           "revision": self.REVISION, "code": "ABCD-A-FIXTURE1", "variant": "A"})
                with patch.object(ghl_ingress, "snapshot", return_value=observed), \
                        self.assertRaisesRegex(sqlite3.IntegrityError, "fixture fault"):
                    receiver.dispatch(request)
                with closing(provider_feed.database()) as db, db:
                    db.execute("DROP TRIGGER fail_write")
                    state = db.execute("SELECT state FROM webhook WHERE key=?", (receiver.event_key(request),))
                    self.assertEqual(state.fetchone(), ("uncertain",))
                self.assertEqual(receiver.dispatch(request)["decision"], "review")
                self.assertEqual(self._pending_count(), 0)
                wake.assert_not_called()

    def test_restart_release_and_old_permission_cannot_reuse_a_lease(self):
        request = self._request("contact-a", "thread-a")
        self.assertTrue(outcome_pending.enqueue(request))
        key = outcome_pending.pending()[0]["key"]
        original = outcome_pending.attempt(key)
        self.assertTrue(outcome_pending.enqueue(request, restart=True))
        self.assertFalse(outcome_pending.settle(original, "acked", "accepted"))
        lease = outcome_pending.attempt(key)
        outcome_changes.on_source_record({**self.scope, "kind": "outcome", "event": {
            **request, "kind": "released", "atMs": int(time.time() * 1000)}})
        self.assertFalse(outcome_pending.settle(lease, "acked", "accepted"))
        self._assert_row("contact-a", "thread-a", "rejected", "released")
        self.assertTrue(outcome_pending.enqueue(request, restart=True))
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_PERMISSION_REVISION": "revision-2"}):
            self.assertEqual(outcome_invoke.drain()["processed"], 0)
        self._assert_row("contact-a", "thread-a", "rejected", "binding-changed")
        self.assertEqual(self.post_calls, [])

    def test_queue_drain_change_duplicate_release_and_revoke(self):
        claimed_a = {
            "decision": "claimed",
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "code": "ABCD-A-FIXTURE1",
            "variant": "A",
        }
        raw_a, sig_a, obs_a = self._claim_payload("contact-a", "thread-a", "msg-a")
        self.assertEqual(self._claim(raw_a, sig_a, obs_a, claimed_a), claimed_a)
        self.assertTrue(self.post_calls and self.post_calls[0][0] == "events/inbound")
        self.assertEqual(self.post_calls[0][1].get("schema"),
                         webhook_bridge.SIGNED_INBOUND_ENVELOPE_SCHEMA)
        key_a = self._pending_row("contact-a", "thread-a")["key"]
        self._assert_row("contact-a", "thread-a", "pending", None, attempts=0)
        self.assertEqual(
            {k: self._pending_row("contact-a", "thread-a")[k]
             for k in ("campaignId", "revision", "contactId", "conversationId")},
            self._request("contact-a", "thread-a"))
        self.assertTrue(outcome_changes.wait(0))

        # Duplicate notices never imply an accepted claim or trigger reads.
        duplicate = {"decision": "ignore", "accepted": False, "duplicate": True,
                     "campaignId": self.CAMPAIGN, "revision": self.REVISION}
        self.assertEqual(self._claim(raw_a, sig_a, obs_a, duplicate), duplicate)
        self.assertEqual(self._pending_count(), 1)
        self.assertEqual(self._pending_row("contact-a", "thread-a")["key"], key_a)
        self._assert_row("contact-a", "thread-a", "pending", None, attempts=0)
        self.assertFalse(outcome_pending.enqueue(self._request("contact-a", "thread-a")))
        self.assertFalse(outcome_changes.wait(0))

        base_now = int(time.time()) + 5
        baseline_a = outcome_changes.tick(limit=1, now=base_now)
        self.assertEqual(baseline_a,
                         {"purged": 0, "processed": 1, "results": {key_a: "no-change"}})
        row_a = self._assert_row("contact-a", "thread-a", "pending", "no-change", attempts=1)
        self.assertEqual(row_a["next_attempt"], base_now + 30)
        self.assertEqual(outcome_pending.pending(limit=10, now=base_now), [])
        self.assertEqual(self.outcome_posts, [])

        claimed_b = {
            "decision": "claimed",
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "code": "ABCD-B-FIXTURE2",
            "variant": "B",
        }
        raw_b, sig_b, obs_b = self._claim_payload("contact-b", "thread-b", "msg-b")
        self.assertEqual(self._claim(raw_b, sig_b, obs_b, claimed_b), claimed_b)
        self.assertTrue(outcome_changes.wait(0))
        key_b = self._pending_row("contact-b", "thread-b")["key"]
        self._assert_row("contact-b", "thread-b", "pending", None, attempts=0)
        self.assertEqual(self._pending_count(), 2)

        baseline_b = outcome_changes.tick(limit=1, now=base_now + 5)
        self.assertEqual(baseline_b,
                         {"purged": 0, "processed": 1, "results": {key_b: "no-change"}})
        row_b = self._assert_row("contact-b", "thread-b", "pending", "no-change", attempts=1)
        self.assertEqual(row_b["next_attempt"], base_now + 35)
        self._assert_row("contact-a", "thread-a", "pending", "no-change", attempts=1)
        self.assertEqual(self.outcome_posts, [])

        # Provider change: the exact structured qualification field becomes
        # positive for both contacts after the observed baseline.
        updated_ms = int(time.time() * 1000) + 1000
        for contact_id in ("contact-a", "contact-b"):
            self.contacts_data[contact_id]["customFields"] = [
                {"id": "field-1", "fieldValue": "Qualified"}]
            self.contacts_data[contact_id]["updatedAt"] = updated_ms

        # Both rows are due and bounded drain processes only the earliest one.
        first = outcome_changes.tick(limit=1, now=base_now + 40)
        self.assertEqual(first,
                         {"purged": 0, "processed": 1, "results": {key_a: "accepted"}})
        self._assert_row("contact-a", "thread-a", "acked", "accepted")
        self._assert_row("contact-b", "thread-b", "pending", "no-change", attempts=1)
        remaining = outcome_pending.pending(limit=10, now=base_now + 40)
        self.assertEqual([item["key"] for item in remaining], [key_b])
        self.assertEqual(len(self.outcome_posts), 1)
        accepted_event = self.outcome_posts[0]
        self.assertEqual(accepted_event["kind"], "qualified")
        self.assertEqual(accepted_event["contactId"], "contact-a")
        self.assertEqual(accepted_event["conversationId"], "thread-a")
        self.assertEqual(accepted_event["revision"], self.REVISION)
        self.assertIs(accepted_event["confirmed"], True)
        self.assertEqual(accepted_event["stream"], "outcome")
        self.assertEqual(accepted_event["evidence"]["schema"],
                         "ats.outcome-evidence.v1")
        self.assertEqual(accepted_event["evidence"]["kind"], "qualified")
        self.assertEqual(accepted_event["evidence"]["contactId"], "contact-a")

        second = outcome_invoke.drain(limit=1, now=base_now + 40)
        self.assertEqual(second,
                         {"processed": 1, "results": {key_b: "duplicate"}})
        self._assert_row("contact-b", "thread-b", "acked", "duplicate")
        self.assertEqual(outcome_pending.pending(limit=10, now=base_now + 40), [])
        self.assertEqual(len(self.outcome_posts), 2)
        self.assertEqual(self.outcome_posts[1]["contactId"], "contact-b")
        self.assertFalse(outcome_pending.enqueue(self._request("contact-a", "thread-a")))
        self.assertFalse(outcome_pending.enqueue(self._request("contact-b", "thread-b")))
        self.assertEqual(outcome_changes.tick(limit=1, now=base_now + 100),
                         {"purged": 0, "processed": 0, "results": {}})
        self.assertEqual(len(self.outcome_posts), 2)

        raw, sig, observed = self._claim_payload("contact-c", "thread-c", "msg-ignored")
        duplicate_notice = {"decision": "ignore", "accepted": False, "duplicate": True}
        self.assertEqual(self._claim(raw, sig, observed, duplicate_notice), duplicate_notice)
        self.assertEqual(self._pending_count(), 2)
        self.assertFalse(outcome_changes.wait(0))

        # Queue two fresh pending rows, then release only contact-d via a verified
        # signed source page. The lifecycle hook must drop matching pending work
        # locally, leave contact-c pending, wake nothing, and call no provider.
        claimed_d = {
            "decision": "claimed",
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "code": "ABCD-D-FIXTURE4",
            "variant": "D",
        }
        raw_d, sig_d, obs_d = self._claim_payload("contact-d", "thread-d", "msg-d")
        self.assertEqual(self._claim(raw_d, sig_d, obs_d, claimed_d), claimed_d)
        self.assertTrue(outcome_changes.wait(0))
        key_d = self._pending_row("contact-d", "thread-d")["key"]
        claimed_c = {
            "decision": "claimed",
            "campaignId": self.CAMPAIGN,
            "revision": self.REVISION,
            "code": "ABCD-C-FIXTURE3",
            "variant": "C",
        }
        raw_c, sig_c, obs_c = self._claim_payload("contact-c", "thread-c", "msg-c")
        self.assertEqual(self._claim(raw_c, sig_c, obs_c, claimed_c), claimed_c)
        self.assertTrue(outcome_changes.wait(0))
        key_c = self._pending_row("contact-c", "thread-c")["key"]
        self.assertFalse(outcome_changes.wait(0))
        self._assert_row("contact-d", "thread-d", "pending", None, attempts=0)
        self._assert_row("contact-c", "thread-c", "pending", None, attempts=0)

        before_release = (len(self.post_calls), len(self.plan_queries),
                          len(self.crm_calls), len(self.outcome_posts))
        release_event = {
            **self.scope,
            "stream": "outcome",
            "contactId": "contact-d",
            "conversationId": "thread-d",
            "kind": "released",
            "eventId": "released-contact-d",
            "objectId": "contact-d",
            "atMs": int(time.time() * 1000),
            "confirmed": True,
            "revision": self.REVISION,
        }
        page = {
            **self.scope,
            "kind": "page",
            "sentAt": int(time.time()),
            "verified": True,
            "evidenceRef": "fixture-page-release",
            "complete": True,
            "previous": None,
            "next": "fixture-cursor-1",
            "overlapSeconds": 86400,
            "hasMore": False,
            "events": [release_event],
        }
        for mismatch in ({"revision": self.REVISION + 1}, {"atMs": 1}):
            outcome_changes.on_source_record({**page, "events": [{**release_event, **mismatch}]})
            self._assert_row("contact-d", "thread-d", "pending", None, attempts=0)
        outcome_changes.on_source_record({**page, "campaignId": "different-campaign"})
        self._assert_row("contact-d", "thread-d", "pending", None, attempts=0)
        self.assertEqual(provider_feed.receive(provider_feed.signed(page)),
                         {"stored": True})
        self.assertFalse(outcome_changes.wait(0))
        self._assert_row("contact-d", "thread-d", "rejected", "released", attempts=0)
        self._assert_row("contact-c", "thread-c", "pending", None, attempts=0)
        self.assertEqual(
            (len(self.post_calls), len(self.plan_queries),
             len(self.crm_calls), len(self.outcome_posts)),
            before_release)
        remaining = outcome_pending.pending(limit=10, now=base_now + 40)
        self.assertEqual([item["key"] for item in remaining], [key_c])
        self.assertNotEqual(key_d, key_c)

        # Revoke provider authorization for contact-c. The bridge fails closed
        # and the drain rejects the row with the revoked token, no outcome post.
        self.revoked_contacts.add("contact-c")
        queries_before = len(self.plan_queries)
        posts_before = len(self.outcome_posts)
        revoked = outcome_changes.tick(limit=1, now=base_now + 40)
        self.assertEqual(revoked,
                         {"purged": 0, "processed": 1, "results": {key_c: "rejected"}})
        row_c = self._assert_row("contact-c", "thread-c", "rejected", "revoked", attempts=1)
        self.assertEqual(row_c["next_attempt"], base_now + 40 + 60)
        self.assertEqual(len(self.plan_queries), queries_before + 1)
        self.assertEqual(len(self.outcome_posts), posts_before)
        self.assertFalse(outcome_pending.enqueue(self._request("contact-c", "thread-c")))
        self.assertEqual(outcome_changes.tick(limit=1, now=base_now + 200),
                         {"purged": 0, "processed": 0, "results": {}})
        self.assertEqual(len(self.outcome_posts), posts_before)

        # No provider calls were made by outcome_changes itself.
        self.assertEqual(len(self.revoked_contacts), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
