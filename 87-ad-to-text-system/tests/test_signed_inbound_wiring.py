"""Offline wiring tests for the signed-callback -> CC events/inbound marked envelope.

Covers the actual onboarding runtime seam (SWARM-1415 item 12 finish-1431):
receiver /v1/webhook -> capture_callback -> bridge_capture -> receiver.enqueue,
and ghl_ingress.process -> join_handoff -> connection.post(events/inbound, envelope).
All state is synthetic and under TMPDIR; no network is used.
"""
import base64
import hashlib
import hmac
import importlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import connection
import ghl_ingress
import source_reader
import webhook_bridge as bridge
import receiver
from isolation import ACTIONS

KID = "SyntheticKid0002"
LOCATION = "loc-wiring"
CONTACT = "contact-wiring"
THREAD = "thread-wiring"
MESSAGE = "message-wiring"
TO = "+12025550100"
SENDER = "+12025550111"


def keypair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")
    return private, public


def signed_payload(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    private, _ = keypair()
    return raw, base64.b64encode(private.sign(raw)).decode("ascii"), private


class FakeResponse:
    def __init__(self, data):
        self.data = data
        self.headers = __import__("email.message").message.Message()
        self.headers.set_type("application/json")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=-1):
        return self.data if limit < 0 else self.data[:limit]


class Opener:
    def __init__(self, data):
        self.data = data
        self.request = None
        self.timeout = None

    def open(self, request, timeout=None):
        self.request = request
        self.timeout = timeout
        return FakeResponse(self.data)


class SignedInboundConnectionTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "CC_PUBLIC_URL": "https://cc.example",
            "AD_TO_TEXT_TENANT_ID": "tenant", "AD_TO_TEXT_COMPANY_ID": "company",
            "AD_TO_TEXT_INSTALLATION_ID": "installation",
            "AD_TO_TEXT_WORKSPACE_ID": "workspace", "AD_TO_TEXT_LOCATION_ID": LOCATION,
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "revision-1",
            "AD_TO_TEXT_EVENT_SECRET": "a" * 64,
        }
        p = patch.dict(os.environ, self.env, clear=True)
        p.start(); self.addCleanup(p.stop)

    def test_events_inbound_marked_envelope_signed_for_actual_action(self):
        opener = Opener(b'{"decision":"claimed"}')
        envelope = {"schema": bridge.SIGNED_INBOUND_ENVELOPE_SCHEMA,
                    "signedInbound": {"rawBody": "{}", "kid": KID}}
        with patch.object(connection.urllib.request, "build_opener", return_value=opener):
            answer = connection.post("events/inbound", envelope)
        self.assertEqual(answer, {"decision": "claimed"})
        req = opener.request
        self.assertEqual(req.full_url, "https://cc.example/api/ad-to-text/events/inbound")
        hdrs = {k.lower(): v for k, v in req.header_items()}
        stamp = hdrs["x-ats-time"]
        self.assertRegex(stamp, r"^[0-9]{10}$")
        self.assertEqual(hdrs["x-ats-signature"],
                         hmac.new(b"a" * 64,
                                  b"\n".join((b"ats.v2", b"events/inbound", stamp.encode(), req.data)),
                                  hashlib.sha256).hexdigest())
        body = json.loads(req.data)
        self.assertEqual(set(body), {"schema", "signedInbound", "serviceScope", "requestNonce"})
        self.assertEqual(body["schema"], "ats.ghl.signed-inbound-envelope.v1")
        self.assertEqual(body["signedInbound"], envelope["signedInbound"])
        self.assertRegex(body["requestNonce"], r"^[0-9a-f]{32}$")
        self.assertEqual(body["serviceScope"]["locationId"], LOCATION)
        self.assertEqual(hdrs["content-type"], "application/json")
        self.assertEqual(hdrs["user-agent"], "openclaw-onboarding/87-ad-to-text-system connection")
        # no new lane/action and no legacy signed-inbound URL helper remains.
        self.assertNotIn("signed-inbound", [a for acts in ACTIONS.values() for a in acts])
        self.assertFalse(hasattr(connection, "post_signed_inbound"))

    def test_signed_inbound_action_is_not_in_actions(self):
        with self.assertRaises(ValueError):
            connection.post("signed-inbound", {})


class SignedInboundPayloadTests(unittest.TestCase):
    def setUp(self):
        self.message = {
            "evidenceRef": "ghl:message:abc", "observedAtMs": 1000,
            "record": {"id": MESSAGE, "locationId": LOCATION, "contactId": CONTACT,
                       "conversationId": THREAD, "direction": "inbound",
                       "from": SENDER, "to": TO, "body": "ABCD-hi",
                       "dateAdded": "2026-12-26T19:00:00.000Z",
                       "messageType": "SMS", "messageTypeId": 2,
                       "messageTypeString": None, "type": "InboundMessage",
                       "conversationProviderId": None, "status": "delivered"}}
        self.observed = {
            "message": self.message,
            "conversation": {"evidenceRef": "ghl:conversation:abc", "observedAtMs": 1000,
                             "record": {"id": THREAD, "locationId": LOCATION, "contactId": CONTACT}},
            "permission": {"locationId": LOCATION, "contactId": CONTACT,
                           "conversationId": THREAD, "receivingNumber": TO,
                           "replyPermitted": True, "globalDnd": False, "smsDnd": False,
                           "locationSuppressed": False, "smsOptOut": False,
                           "observedAtMs": 1000, "evidenceRef": "provider:permission"},
            "ownership": {"locationId": LOCATION, "contactId": CONTACT,
                          "conversationId": THREAD, "receivingNumber": TO,
                          "owner": "none", "observedAtMs": 1000,
                          "evidenceRef": "provider:ownership"},
        }
        self.handoff = {"schema": bridge.JOIN_HANDOFF_SCHEMA, "rawBody": "{}",
                        "signature": "sig", "kid": KID}
        self.original = {"messageType": "SMS", "messageTypeId": 2}

    def test_payload_has_contract_fields_and_cleans_null_optional_fields(self):
        body = bridge.signed_inbound_payload(self.handoff, self.observed, now_ms=5000,
                                             original=self.original)
        self.assertEqual(set(body), {"rawBody", "signature", "kid", "message",
                                     "conversation", "permission", "ownership", "nowMs"})
        record = body["message"]["record"]
        self.assertNotIn("type", record)
        self.assertNotIn("messageTypeString", record)
        self.assertNotIn("conversationProviderId", record)
        self.assertEqual(record["messageTypeId"], 2)
        self.assertEqual(record["body"], "ABCD-hi")
        self.assertEqual(body["conversation"]["record"],
                         {"id": THREAD, "locationId": LOCATION, "contactId": CONTACT})
        self.assertEqual(body["nowMs"], 5000)
        self.assertNotIn("delivery", body)

    def test_payload_omits_nowMs_by_default_so_cc_uses_server_time(self):
        body = bridge.signed_inbound_payload(self.handoff, self.observed)
        self.assertNotIn("nowMs", body)
        injected = bridge.signed_inbound_payload(self.handoff, self.observed, now_ms=5000)
        self.assertEqual(injected["nowMs"], 5000)

    def test_payload_keeps_null_that_original_also_has(self):
        original = {**self.original, "conversationProviderId": None}
        body = bridge.signed_inbound_payload(self.handoff, self.observed, original=original)
        self.assertIsNone(body["message"]["record"]["conversationProviderId"])

    def test_payload_includes_delivery_only_when_observed(self):
        observed = dict(self.observed)
        observed["delivery"] = {"kind": "inbound-sms-destination", "channel": "SMS",
                                "direction": "inbound", "evidenceRef": "ghl:delivery:x",
                                "observedAtMs": 1000, "dateAdded": "2026-12-26T19:00:00.000Z",
                                "locationId": LOCATION, "messageId": MESSAGE,
                                "conversationId": THREAD, "contactId": CONTACT,
                                "conversationProviderId": "p", "from": SENDER,
                                "recipientLabel": "Front Desk", "to": TO}
        body = bridge.signed_inbound_payload(self.handoff, observed)
        self.assertEqual(body["delivery"], observed["delivery"])

    def test_payload_rejects_reused_evidence_refs(self):
        observed = dict(self.observed)
        observed["conversation"] = {**observed["conversation"],
                                    "evidenceRef": self.message["evidenceRef"]}
        with self.assertRaises(bridge.BridgeRefused):
            bridge.signed_inbound_payload(self.handoff, observed)

    def test_payload_rejects_missing_permission_field(self):
        observed = dict(self.observed)
        observed["permission"] = {k: v for k, v in observed["permission"].items()
                                  if k != "smsDnd"}
        with self.assertRaises(bridge.BridgeRefused):
            bridge.signed_inbound_payload(self.handoff, observed)


class SignedInboundEnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.inner = {"rawBody": "{}", "signature": "sig", "kid": KID,
                      "message": {}, "conversation": {}, "permission": {}, "ownership": {}}

    def test_envelope_has_exact_schema_and_nested_payload(self):
        out = bridge.signed_inbound_envelope(self.inner)
        self.assertEqual(set(out), {"schema", "signedInbound"})
        self.assertEqual(out["schema"], bridge.SIGNED_INBOUND_ENVELOPE_SCHEMA)
        self.assertEqual(out["schema"], "ats.ghl.signed-inbound-envelope.v1")
        self.assertIs(out["signedInbound"], self.inner)

    def test_envelope_rejects_unknown_or_missing_payload_fields(self):
        with self.assertRaises(bridge.BridgeRefused):
            bridge.signed_inbound_envelope({**self.inner, "route": {}})
        with self.assertRaises(bridge.BridgeRefused):
            bridge.signed_inbound_envelope({k: v for k, v in self.inner.items() if k != "conversation"})
        self.assertNotIn("schema", self.inner)


class ConversationReadTests(unittest.TestCase):
    def setUp(self):
        self.identity = {"locationId": LOCATION, "contactId": CONTACT,
                         "conversationId": THREAD, "messageId": MESSAGE,
                         "to": TO, "revision": 4}

    def test_conversation_read_is_independent_exact_observation(self):
        class API:
            def request(self, method, path):
                self.seen = (method, path)
                return {"conversation": {"id": THREAD, "locationId": LOCATION,
                                         "contactId": CONTACT, "deleted": False, "extra": 1}}
        api = API()
        with patch.object(source_reader, "allowed_contact", return_value=True):
            obs = source_reader.conversation_read(api, self.identity)
        self.assertEqual(api.seen, ("GET", "/conversations/" + THREAD))
        self.assertEqual(obs["record"], {"id": THREAD, "locationId": LOCATION,
                                         "contactId": CONTACT})
        self.assertTrue(obs["evidenceRef"].startswith("ghl:conversation:"))
        self.assertIsInstance(obs["observedAtMs"], int)

    def test_conversation_read_refuses_mismatch_or_deleted(self):
        bad = ({"id": "other", "locationId": LOCATION, "contactId": CONTACT},
               {"id": THREAD, "locationId": "other", "contactId": CONTACT},
               {"id": THREAD, "locationId": LOCATION, "contactId": "other"},
               {"id": THREAD, "locationId": LOCATION, "contactId": CONTACT, "deleted": True})
        for record in bad:
            class API:
                def request(self, method, path, record=record):
                    return {"conversation": record}
            with patch.object(source_reader, "allowed_contact", return_value=True):
                with self.assertRaises(ValueError):
                    source_reader.conversation_read(API(), self.identity)

    def test_snapshot_message_mode_includes_the_conversation_observation(self):
        route = {"locationId": LOCATION, "campaignId": "camp-a", "revision": 4,
                 "number": TO, "pilot": True, "messageRead": "message"}
        message_obs = {"evidenceRef": "ghl:message:m", "observedAtMs": 1234,
                       "record": {"id": MESSAGE, "locationId": LOCATION,
                                  "contactId": CONTACT, "conversationId": THREAD}}

        class API:
            def request(self, method, path):
                if path == "/contacts/" + CONTACT:
                    return {"contact": {"id": CONTACT, "locationId": LOCATION,
                                        "phone": SENDER, "dnd": False, "dndSettings": {}}}
                if path == "/conversations/" + THREAD:
                    return {"conversation": {"id": THREAD, "locationId": LOCATION,
                                             "contactId": CONTACT}}
                raise AssertionError(path)

            def active_number(self, number, *, pilot=None):
                return {"phoneNumber": number, "capabilities": {"sms": True}}

        scope = {"locationId": LOCATION, "campaignId": "camp-a", "revision": 4,
                 "number": TO, "pilot": True, "provider": "ghl"}
        answer = {"lookup": {**self.identity, "revision": 4},
                  "readback": {"permission": {"locationId": LOCATION, "contactId": CONTACT,
                                               "conversationId": THREAD, "receivingNumber": TO,
                                               "replyPermitted": True, "globalDnd": False,
                                               "smsDnd": False, "locationSuppressed": False,
                                               "smsOptOut": False, "observedAtMs": 1234},
                               "ownership": {"locationId": LOCATION, "contactId": CONTACT,
                                             "conversationId": THREAD, "receivingNumber": TO,
                                             "owner": "none", "observedAtMs": 1234}}}
        with patch.object(source_reader, "allowed_contact", return_value=True), \
                patch.object(source_reader, "scope_of", return_value=scope), \
                patch.object(source_reader, "registered_number", return_value=None), \
                patch.object(source_reader, "HighLevel", return_value=API()), \
                patch.object(source_reader, "message_read", return_value=message_obs), \
                patch.object(source_reader, "request_read", return_value=answer):
            result = source_reader.snapshot(self.identity, route)
        self.assertIn("conversation", result)
        self.assertEqual(result["conversation"]["record"]["id"], THREAD)

    def test_managed_snapshot_without_conversation_fails_closed(self):
        route = {"locationId": LOCATION, "campaignId": "camp-a", "revision": 4,
                 "number": TO, "pilot": True, "messageRead": "managed"}
        readback = {"permission": {"locationId": LOCATION, "contactId": CONTACT,
                                   "conversationId": THREAD, "receivingNumber": TO,
                                   "replyPermitted": True, "globalDnd": False,
                                   "smsDnd": False, "locationSuppressed": False,
                                   "smsOptOut": False, "observedAtMs": 1234},
                    "ownership": {"locationId": LOCATION, "contactId": CONTACT,
                                  "conversationId": THREAD, "receivingNumber": TO,
                                  "owner": "none", "observedAtMs": 1234}}
        old = os.environ.pop("GOHIGHLEVEL_API_KEY", None)
        old_caf = os.environ.pop("CAF_API_KEY", None)
        self.addCleanup(lambda: None)
        try:
            with patch.object(source_reader, "allowed_contact", return_value=True), \
                    patch.object(source_reader, "scope_of", return_value={
                        "locationId": LOCATION, "campaignId": "camp-a", "revision": 4,
                        "number": TO, "pilot": True, "provider": "ghl"}), \
                    patch.object(source_reader, "registered_number", return_value=None), \
                    patch.object(source_reader, "request_read", return_value={
                        "lookup": {**self.identity, "revision": 4}, "readback": readback}):
                with self.assertRaises(Exception):
                    source_reader.snapshot(self.identity, route)
        finally:
            if old is not None: os.environ["GOHIGHLEVEL_API_KEY"] = old
            if old_caf is not None: os.environ["CAF_API_KEY"] = old_caf



class ManagedContactSuppressionTests(unittest.TestCase):
    """A labeled line forces managed reads; the contact's DND must still apply."""

    def snapshot(self, contact):
        identity = {"locationId": LOCATION, "contactId": CONTACT, "conversationId": THREAD,
                    "messageId": MESSAGE, "to": TO}
        route = {"locationId": LOCATION, "campaignId": "camp-a", "revision": 4,
                 "number": TO, "pilot": True, "messageRead": "managed"}
        permission = {"replyPermitted": True, "globalDnd": False, "smsDnd": False,
                      "locationSuppressed": False, "smsOptOut": False}
        answer = {"lookup": {**identity, "revision": 4}, "readback": {
            "permission": permission, "conversation": {
                "evidenceRef": "c", "observedAtMs": 1,
                "record": {"id": THREAD, "locationId": LOCATION, "contactId": CONTACT}}}}

        class API:
            def request(self, method, path):
                assert (method, path) == ("GET", "/contacts/" + CONTACT), path
                return {"contact": contact}

        with patch.object(source_reader, "allowed_contact", return_value=True), \
                patch.object(source_reader, "scope_of", return_value={**route, "provider": "ghl"}), \
                patch.object(source_reader, "registered_number", return_value=None), \
                patch.object(source_reader, "HighLevel", return_value=API()), \
                patch.object(source_reader, "request_read", return_value=answer), \
                patch.dict(os.environ, {"GOHIGHLEVEL_API_KEY": "test-key"}):
            return source_reader.snapshot(identity, route)["permission"]

    def test_contact_dnd_adds_suppression(self):
        contact = {"id": CONTACT, "locationId": LOCATION, "dnd": True,
                   "dndSettings": {"SMS": {"status": "permanent"}}}
        permission = self.snapshot(contact)
        self.assertEqual((permission["globalDnd"], permission["smsDnd"]), (True, True))

    def test_clear_contact_never_lifts_source_suppression(self):
        contact = {"id": CONTACT, "locationId": LOCATION, "dnd": False, "dndSettings": {}}
        self.assertIs(self.snapshot(contact)["globalDnd"], False)
        source = {"globalDnd": True, "smsDnd": True}
        self.assertEqual(source_reader.contact_suppression(
            {**contact, "dndSettings": {"SMS": {"status": "inactive"}}}, source), source)

    def test_another_contact_blocks_the_claim(self):
        with self.assertRaises(ValueError):
            self.snapshot({"id": "other", "locationId": LOCATION, "dnd": False})

    def sms_dnd(self, settings):
        return self.snapshot({"id": CONTACT, "locationId": LOCATION, "dnd": False,
                              "dndSettings": settings})["smsDnd"]

    def test_lowercase_sms_key_is_read(self):
        for status, blocked in (("active", True), ("permanent", True), ("inactive", False)):
            with self.subTest(status=status):
                self.assertIs(self.sms_dnd({"sms": {"status": status}}), blocked)

    def test_either_spelling_being_on_blocks(self):
        for lower, upper in (("active", "inactive"), ("inactive", "permanent")):
            with self.subTest(sms=lower, SMS=upper):
                self.assertIs(self.sms_dnd({"sms": {"status": lower}, "SMS": {"status": upper}}), True)

    def test_unreadable_sms_status_refuses(self):
        for settings in ({"sms": {"status": "maybe"}}, {"sms": {}}, {"sms": None},
                         {"sms": {"status": "inactive"}, "SMS": {"status": None}}, None, []):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                self.sms_dnd(settings)


class ReceiverWiringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.capdir = self.root / "captures"
        self.keyring = self.root / "keyring.json"
        self.private, self.pem = keypair()
        payload = {"type": "InboundMessage", "direction": "inbound", "locationId": LOCATION,
                   "messageId": MESSAGE, "contactId": CONTACT, "conversationId": THREAD,
                   "to": TO, "from": SENDER, "body": "ABCD-hi", "messageType": "SMS",
                   "dateAdded": "2026-12-26T19:00:00.000Z"}
        self.raw = json.dumps(payload, separators=(",", ":")).encode()
        self.sig = base64.b64encode(self.private.sign(self.raw)).decode("ascii")

    def test_accept_webhook_captures_discovers_key_then_enqueues(self):
        fetch_calls = []
        queued = []

        def fake_fetch(kid, api_key=None):
            fetch_calls.append((kid, api_key))
            return {"kid": kid, "algorithm": "Ed25519", "publicKey": self.pem}

        env = {"AD_TO_TEXT_WEBHOOK_CAPTURE_DIR": str(self.capdir),
               "AD_TO_TEXT_GHL_KEYRING": str(self.keyring)}
        receiver.ROUTE_REPORT_WAKE.clear()
        with patch.dict(os.environ, env, clear=False), \
                patch.object(bridge, "fetch_verification_key", side_effect=fake_fetch), \
                patch.object(receiver, "enqueue", side_effect=lambda *a: queued.append(a)):
            out = receiver.accept_webhook(self.raw, self.sig, KID)
            self.assertTrue(receiver.ROUTE_REPORT_WAKE.is_set())
            # second delivery: key present, no second discovery fetch
            receiver.accept_webhook(self.raw, self.sig, KID)
        receiver.ROUTE_REPORT_WAKE.clear()
        capture = bridge.capture_path(self.capdir, self.raw)
        self.assertTrue(capture.is_file())
        self.assertEqual(out["keyState"], "added")
        self.assertEqual(len(fetch_calls), 1)
        self.assertEqual(fetch_calls[0][0], KID)
        self.assertEqual(len(queued), 2)
        self.assertEqual(queued[0], (self.raw, self.sig, KID))
        self.assertEqual(json.loads(self.keyring.read_text())["keys"][KID]["publicKey"], self.pem)

    def test_accept_webhook_wrong_signature_keeps_capture_and_never_enqueues(self):
        other_private, _ = keypair()
        wrong = base64.b64encode(other_private.sign(self.raw)).decode("ascii")
        queued = []

        def fake_fetch(kid, api_key=None):
            return {"kid": kid, "algorithm": "Ed25519", "publicKey": self.pem}

        env = {"AD_TO_TEXT_WEBHOOK_CAPTURE_DIR": str(self.capdir),
               "AD_TO_TEXT_GHL_KEYRING": str(self.keyring)}
        with patch.dict(os.environ, env, clear=False), \
                patch.object(bridge, "fetch_verification_key", side_effect=fake_fetch), \
                patch.object(receiver, "enqueue", side_effect=lambda *a: queued.append(a)):
            with self.assertRaises(bridge.BridgeRefused):
                receiver.accept_webhook(self.raw, wrong, KID)
        self.assertTrue(bridge.capture_path(self.capdir, self.raw).is_file())
        self.assertFalse(self.keyring.exists())
        self.assertEqual(queued, [])


class SubmitSignedInboundTests(unittest.TestCase):
    @staticmethod
    def http_error(code, message):
        return HTTPError("https://cc.example/api/ad-to-text/events/inbound", code,
                         "error", None, io.BytesIO(json.dumps({"error": message}).encode()))

    def test_retries_registration_pending_with_fresh_post_then_claimed(self):
        calls, sleeps = [], []
        answers = iter([{"decision": "review", "reason": "registration-pending", "retryAfter": 1},
                        {"decision": "claimed", "campaignId": "camp", "revision": 1,
                         "code": "ABCD-A-123", "variant": "A"}])
        envelope = {"schema": bridge.SIGNED_INBOUND_ENVELOPE_SCHEMA, "signedInbound": {}}
        def post(action, payload, timeout=None):
            calls.append((action, payload))
            return next(answers)
        out = ghl_ingress.submit_signed_inbound(envelope, timeout=5,
                                                 sleep=sleeps.append, post=post)
        self.assertEqual(out["decision"], "claimed")
        self.assertEqual(len(calls), 2)
        self.assertEqual([x[0] for x in calls], ["events/inbound", "events/inbound"])
        self.assertIs(calls[0][1], envelope)
        self.assertEqual(sleeps, [1])

    def test_retries_route_not_current_409_then_claimed(self):
        calls, sleeps = [], []
        def post(action, payload, timeout=None):
            calls.append(action)
            if len(calls) == 1:
                raise self.http_error(409, "Waiting for a current private receiver and matching SMS route.")
            return {"decision": "claimed", "campaignId": "camp", "revision": 1}
        out = ghl_ingress.submit_signed_inbound({}, timeout=5, sleep=sleeps.append, post=post)
        self.assertEqual(out["decision"], "claimed")
        self.assertEqual(calls, ["events/inbound", "events/inbound"])
        self.assertEqual(sleeps, [1.0])

    def test_403_join_refused_is_fail_closed_without_retry(self):
        calls, sleeps = [], []
        def post(action, payload, timeout=None):
            calls.append(action)
            raise self.http_error(403, "Signed inbound join refused: message-content-mismatch")
        with self.assertRaises(Exception):
            ghl_ingress.submit_signed_inbound({}, timeout=5, sleep=sleeps.append, post=post)
        self.assertEqual(calls, ["events/inbound"])
        self.assertEqual(sleeps, [])

    def test_unknown_decision_is_refused(self):
        with self.assertRaises(Exception):
            ghl_ingress.submit_signed_inbound({}, timeout=2, sleep=lambda x: None,
                                               post=lambda action, payload, timeout=None: {"nope": True})


class ProcessSignedInboundWiringTests(unittest.TestCase):
    def test_process_claim_calls_signed_inbound_with_contract_body(self):
        from time import time
        date = "2026-12-26T19:00:00.000Z"
        event = {"type": "InboundMessage", "direction": "inbound", "locationId": LOCATION,
                 "messageId": MESSAGE, "contactId": CONTACT, "conversationId": THREAD,
                 "messageId": MESSAGE, "to": TO, "from": SENDER, "body": "ABCD-hi",
                 "messageType": "SMS", "messageTypeId": 2, "dateAdded": date, "status": "delivered"}
        route = {"locationId": LOCATION, "campaignId": "camp-a", "revision": 4, "number": TO,
                 "pilot": True, "messageRead": "message", "prefix": "ABCD",
                 "expiresAt": time() + 100, "observedAt": time()}
        identity = {"locationId": LOCATION, "messageId": MESSAGE, "conversationId": THREAD,
                    "contactId": CONTACT, "to": TO}
        observed = {
            "message": {"evidenceRef": "ghl:message:x", "observedAtMs": 1000,
                        "record": {"id": MESSAGE, "locationId": LOCATION, "contactId": CONTACT,
                                   "conversationId": THREAD, "direction": "inbound",
                                   "from": SENDER, "to": TO, "body": "ABCD-hi",
                                   "dateAdded": date, "messageType": "SMS", "messageTypeId": 2}},
            "conversation": {"evidenceRef": "ghl:conversation:y", "observedAtMs": 1000,
                             "record": {"id": THREAD, "locationId": LOCATION, "contactId": CONTACT}},
            "permission": {"locationId": LOCATION, "contactId": CONTACT,
                           "conversationId": THREAD, "receivingNumber": TO,
                           "replyPermitted": True, "globalDnd": False, "smsDnd": False,
                           "locationSuppressed": False, "smsOptOut": False, "observedAtMs": 1000},
            "ownership": {"locationId": LOCATION, "contactId": CONTACT,
                          "conversationId": THREAD, "receivingNumber": TO,
                          "owner": "none", "observedAtMs": 1000},
        }
        raw = json.dumps(event, separators=(",", ":")).encode()
        handoff = {"schema": bridge.JOIN_HANDOFF_SCHEMA, "rawBody": raw.decode(),
                   "signature": "sig", "kid": KID, "key": {"kid": KID},
                   "webhookEvidenceRef": "ghl:" + KID + ":" + hashlib.sha256(raw).hexdigest()}
        got = []
        with patch.dict(os.environ, {"AD_TO_TEXT_GHL_KEYRING": "/unused/keyring.json"}), \
                patch.object(ghl_ingress, "verified_event", return_value=(event, "evidence")), \
                patch.object(ghl_ingress, "allowed_contact", return_value=True), \
                patch.object(ghl_ingress, "live_routes", return_value=[route]), \
                patch.object(ghl_ingress, "lookup_event", return_value=event), \
                patch.object(ghl_ingress, "select_route", return_value=route), \
                patch.object(ghl_ingress, "identity_of", return_value=identity), \
                patch.object(ghl_ingress, "confirm_delivery", return_value=observed), \
                patch.object(ghl_ingress, "receive", side_effect=AssertionError("old path called")), \
                patch.object(bridge, "capture_directory", return_value=Path("/unused")), \
                patch.object(bridge, "capture_callback", return_value=Path("/unused/capture.json")), \
                patch.object(bridge, "join_handoff", return_value=handoff), \
                patch("outcome_pending.enqueue") as enqueue, \
                patch.object(ghl_ingress, "submit_signed_inbound",
                             side_effect=lambda body: got.append(body) or {
                                 "decision": "claimed", "campaignId": "camp-a", "revision": 4,
                                 "code": "ABCD-A-123", "variant": "A"}):
            out = ghl_ingress.process(raw, "sig", KID, "camp-a",
                                      read_snapshot=lambda unused_identity: observed)
        enqueue.assert_called_once_with({"campaignId": "camp-a", "revision": 4,
                                         "contactId": CONTACT, "conversationId": THREAD}, restart=False)
        self.assertEqual(out["decision"], "claimed")
        self.assertEqual(len(got), 1)
        envelope = got[0]
        self.assertEqual(set(envelope), {"schema", "signedInbound"})
        self.assertEqual(envelope["schema"], bridge.SIGNED_INBOUND_ENVELOPE_SCHEMA)
        body = envelope["signedInbound"]
        self.assertEqual(body["rawBody"], raw.decode())
        self.assertEqual(body["kid"], KID)
        self.assertEqual(body["message"]["record"]["messageTypeId"], 2)
        self.assertNotIn("type", body["message"]["record"])
        self.assertEqual(body["conversation"]["record"]["id"], THREAD)
        self.assertNotIn("nowMs", body)
        self.assertIn("permission", body)
        self.assertNotIn("campaignId", body)
        self.assertNotIn("route", body)


if __name__ == "__main__":
    unittest.main()
