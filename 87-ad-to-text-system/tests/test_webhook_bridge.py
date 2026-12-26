"""Synthetic, offline tests for the signed-callback routing bridge (item 12).

Run with TMPDIR on the portable volume:
    cd worktree/87-ad-to-text-system
    TMPDIR=<...>/tmp/portable-tmp python3 -B -m unittest tests/test_webhook_bridge.py -v
"""
import base64
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import webhook_bridge as bridge

KID = "SyntheticKid0001"
PAYLOAD = {
    "locationId": "lab", "messageId": "m-1", "contactId": "c-1",
    "conversationId": "t-1", "to": "+12025550100", "from": "+12025550111",
    "body": "hi", "direction": "inbound", "messageType": "SMS",
    "dateAdded": "2026-12-26T00:00:00Z",
}


def keypair():
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode("ascii")
    return private, public


def make_signed(private=None, payload=PAYLOAD):
    private = private or Ed25519PrivateKey.generate()
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    signature = base64.b64encode(private.sign(raw)).decode("ascii")
    return private, raw, signature


def record_for(kid, pem):
    return {"kid": kid, "algorithm": "Ed25519", "publicKey": pem}


class Response:
    status = 200

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        return self.body[:limit]


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.keyring = self.root / "keyring.json"
        self.capture_dir = self.root / "captures"
        self.private, self.pem = keypair()
        self.raw, self.signature = make_signed(self.private)[1:]
        self.other_private, self.other_pem = keypair()

    def fetch_ok(self):
        calls = []

        def fetch(kid, api_key):
            calls.append((kid, api_key))
            return record_for(kid, self.pem)

        return fetch, calls

    # --- key discovery -------------------------------------------------------
    def test_discovery_adds_only_after_signature_verifies(self):
        fetch, calls = self.fetch_ok()
        out = bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(
            KID, self.signature, self.raw)
        self.assertEqual(out["state"], "added")
        self.assertEqual(calls, [(KID, None)])
        doc = json.loads(self.keyring.read_text())
        self.assertEqual(doc["keys"][KID]["publicKey"], self.pem)
        self.assertEqual(doc["keys"][KID]["algorithm"], "Ed25519")
        self.assertTrue(doc["keys"][KID]["active"])
        self.assertEqual(stat.S_IMODE(self.keyring.stat().st_mode), 0o600)
        self.assertEqual(out["evidenceRef"],
                         "ghl:" + KID + ":" + __import__("hashlib").sha256(self.raw).hexdigest())

    def test_wrong_signature_never_adds_key(self):
        fetch, _ = self.fetch_ok()
        wrong = base64.b64encode(self.other_private.sign(self.raw)).decode("ascii")
        with self.assertRaises(bridge.BridgeRefused) as caught:
            bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, wrong, self.raw)
        self.assertEqual(str(caught.exception), "webhook-signature-invalid")
        self.assertFalse(self.keyring.exists())

    def test_lookup_failure_never_adds_key(self):
        def fail(kid, api_key):
            raise bridge.BridgeRefused("verification-key-lookup-unavailable")

        with self.assertRaises(bridge.BridgeRefused):
            bridge.VerifiedKeyring(self.keyring, fetch=fail).ensure(KID, self.signature, self.raw)
        self.assertFalse(self.keyring.exists())

    def test_mismatched_fetched_kid_is_refused(self):
        def wrong_kid(kid, api_key):
            return record_for(KID, self.pem)

        with self.assertRaises(bridge.BridgeRefused):
            bridge.VerifiedKeyring(self.keyring, fetch=wrong_kid).ensure(
                "DifferentKid", self.signature, self.raw)
        self.assertFalse(self.keyring.exists())

    def test_existing_key_path_does_not_fetch_again(self):
        fetch, calls = self.fetch_ok()
        bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, self.signature, self.raw)
        calls.clear()
        again = bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, self.signature, self.raw)
        self.assertEqual(again["state"], "present")
        self.assertEqual(calls, [])

    def test_inactive_or_expired_key_is_never_reactivated(self):
        self.keyring.write_text(json.dumps({"keys": {KID: {
            **record_for(KID, self.pem), "active": False, "expiresAt": 9999999999}
        }}))
        fetch, calls = self.fetch_ok()
        with self.assertRaises(bridge.BridgeRefused) as caught:
            bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, self.signature, self.raw)
        self.assertEqual(str(caught.exception), "verification-key-inactive")
        self.assertEqual(calls, [])
        self.assertFalse(json.loads(self.keyring.read_text())["keys"][KID]["active"])

    def test_existing_keys_are_preserved_when_adding_another(self):
        doc = {"keys": {"OtherKid": {**record_for("OtherKid", self.other_pem),
                                       "active": True, "expiresAt": 9999999999}}}
        self.keyring.write_text(json.dumps(doc))
        fetch, _ = self.fetch_ok()
        bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, self.signature, self.raw)
        after = json.loads(self.keyring.read_text())["keys"]
        self.assertEqual(set(after), {"OtherKid", KID})

    def test_invalid_headers_are_refused_before_any_lookup(self):
        fetch, calls = self.fetch_ok()
        for kid, sig in (("bad kid", self.signature), (KID, "not-base64!"),
                         (KID, base64.b64encode(b"x").decode())):
            with self.assertRaises(bridge.BridgeRefused):
                bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(kid, sig, self.raw)
        self.assertEqual(calls, [])
        self.assertFalse(self.keyring.exists())

    # --- documented key endpoint --------------------------------------------
    def test_fetch_url_and_bearer(self):
        jwt = "synthetic-api-key"

        def opener(request, timeout):
            self.assertEqual(request.full_url,
                             bridge.KEY_API + "/" + KID)
            self.assertEqual(request.get_header("Authorization"), "Bearer " + jwt)
            self.assertEqual(timeout, 7)
            return Response(json.dumps(record_for(KID, self.pem)).encode())

        got = bridge.fetch_verification_key(KID, jwt, timeout=7, opener=opener)
        self.assertEqual(got["kid"], KID)
        self.assertEqual(got["algorithm"], "Ed25519")

    def test_fetch_accepts_documented_data_wrapper(self):
        def opener(request, timeout):
            return Response(json.dumps({"data": record_for(KID, self.pem)}).encode())

        got = bridge.fetch_verification_key(KID, opener=opener)
        self.assertEqual(got["publicKey"], self.pem)

    def test_fetch_refuses_wrong_shape(self):
        for body in ({"kid": KID, "algorithm": "RSA", "publicKey": self.pem},
                     {"kid": "other", "algorithm": "Ed25519", "publicKey": self.pem},
                     {"kid": KID, "algorithm": "Ed25519", "publicKey": "not-a-pem"},
                     []):
            with self.assertRaises(bridge.BridgeRefused):
                bridge.fetch_verification_key(
                    KID, opener=lambda request, timeout, b=body: Response(json.dumps(b).encode()))

    # --- durable capture -----------------------------------------------------
    def test_capture_is_durable_private_and_idempotent(self):
        first = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID, now=123)
        second = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID, now=456)
        self.assertEqual(first, second)
        self.assertEqual(stat.S_IMODE(self.capture_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(first.stat().st_mode), 0o600)
        doc, raw = bridge.read_capture(first)
        self.assertEqual(raw, self.raw)
        self.assertEqual(doc["rawSha256"], __import__("hashlib").sha256(self.raw).hexdigest())
        self.assertEqual(doc["schema"], bridge.CAPTURE_SCHEMA)
        self.assertEqual(doc["receivedAt"], 123)

    def test_capture_tamper_is_refused(self):
        path = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID)
        doc = json.loads(path.read_text())
        doc["rawSha256"] = "0" * 64
        path.write_text(json.dumps(doc))
        with self.assertRaises(bridge.BridgeRefused):
            bridge.read_capture(path)

    def test_unsigned_capture_is_refused(self):
        for sig in ("", "not-base64", base64.b64encode(b"short").decode()):
            with self.assertRaises(bridge.BridgeRefused):
                bridge.capture_callback(self.capture_dir, self.raw, sig, KID)

    # --- bridge: capture -> verified key -> existing receiver.enqueue ---------
    def test_bridge_enqueues_exact_bytes_after_verified_discovery(self):
        path = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID)
        fetch, _ = self.fetch_ok()
        queued = []
        out = bridge.bridge_capture(path, self.keyring, fetch=fetch,
                                    enqueue=lambda raw, sig, kid: queued.append((raw, sig, kid)))
        self.assertEqual(out["status"], "enqueued")
        self.assertEqual(out["keyState"], "added")
        self.assertEqual(queued, [(self.raw, self.signature, KID)])
        self.assertEqual(out["evidenceRef"], bridge.evidence_ref(KID, self.raw))

    def test_bridge_never_enqueues_when_signature_is_wrong(self):
        path = bridge.capture_callback(self.capture_dir, self.raw,
                                       base64.b64encode(self.other_private.sign(self.raw)).decode(), KID)
        fetch, _ = self.fetch_ok()
        queued = []
        with self.assertRaises(bridge.BridgeRefused):
            bridge.bridge_capture(path, self.keyring, fetch=fetch,
                                  enqueue=lambda *args: queued.append(args))
        self.assertEqual(queued, [])
        self.assertFalse(self.keyring.exists())
        self.assertTrue(path.exists())

    def test_bridge_keeps_capture_on_lookup_failure(self):
        path = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID)

        def fail(kid, api_key):
            raise bridge.BridgeRefused("verification-key-lookup-unavailable")

        queued = []
        with self.assertRaises(bridge.BridgeRefused):
            bridge.bridge_capture(path, self.keyring, fetch=fail,
                                  enqueue=lambda *args: queued.append(args))
        self.assertTrue(path.exists())
        self.assertEqual(queued, [])

    def test_join_handoff_carries_only_verified_callback_material(self):
        path = bridge.capture_callback(self.capture_dir, self.raw, self.signature, KID)
        fetch, _ = self.fetch_ok()
        out = bridge.join_handoff(path, self.keyring, fetch=fetch)
        self.assertEqual(out["schema"], bridge.JOIN_HANDOFF_SCHEMA)
        self.assertEqual(out["rawBody"], self.raw.decode("utf-8"))
        self.assertEqual(out["signature"], self.signature)
        self.assertEqual(out["kid"], KID)
        self.assertTrue(out["key"]["active"])
        self.assertEqual(out["webhookEvidenceRef"], bridge.evidence_ref(KID, self.raw))
        self.assertNotIn("message", out)
        self.assertNotIn("conversation", out)

    def test_verified_event_accepts_the_new_key_on_the_same_keyring(self):
        import ghl_ingress
        from unittest.mock import patch
        fetch, _ = self.fetch_ok()
        bridge.VerifiedKeyring(self.keyring, fetch=fetch).ensure(KID, self.signature, self.raw)
        with patch.dict(os.environ, {"AD_TO_TEXT_GHL_KEYRING": str(self.keyring),
                                     "AD_TO_TEXT_LOCATION_ID": "lab"}):
            event, evidence = ghl_ingress.verified_event(self.raw, self.signature, KID)
        self.assertEqual(event["messageId"], "m-1")
        self.assertEqual(evidence, bridge.evidence_ref(KID, self.raw))


if __name__ == "__main__":
    unittest.main()
