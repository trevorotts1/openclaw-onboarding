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
import threading
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import webhook_bridge as bridge

KID = "SyntheticKid0001"
T0 = 1_800_000_000
DAY = 86400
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

    # --- expiry and renewal ---------------------------------------------------
    def stored(self, *, expires=T0 + 30 * DAY, active=True, pem=None):
        self.keyring.write_text(json.dumps({"keys": {KID: {
            **record_for(KID, pem or self.pem), "active": active, "expiresAt": int(expires)}}}))
        return self.keyring.read_bytes()

    def key(self):
        return json.loads(self.keyring.read_text())["keys"][KID]

    def ring(self, day, fetch):
        return bridge.VerifiedKeyring(self.keyring, fetch=fetch, now=lambda: T0 + day * DAY)

    def test_expired_key_is_fetched_again_and_renewed(self):
        for day, state in ((29, "present"), (30, "refreshed"), (31, "refreshed"), (365, "refreshed")):
            with self.subTest(day=day):
                self.stored()
                fetch, calls = self.fetch_ok()
                out = self.ring(day, fetch).ensure(KID, self.signature, self.raw)
                self.assertEqual(out["state"], state)
                self.assertEqual(len(calls), 0 if state == "present" else 1)
                self.assertEqual(self.key()["expiresAt"], T0 + (30 if state == "present" else day + 30) * DAY)

    def test_revoked_key_stays_refused_after_expiry(self):
        before = self.stored(active=False)
        fetch, calls = self.fetch_ok()
        with self.assertRaisesRegex(bridge.BridgeRefused, "verification-key-inactive"):
            self.ring(31, fetch).ensure(KID, self.signature, self.raw)
        self.assertEqual((calls, self.keyring.read_bytes()), ([], before))

    def test_changed_key_is_stored_only_if_the_signature_verifies_with_it(self):
        def changed(kid, api_key):
            return record_for(KID, self.other_pem)

        before = self.stored()
        with self.assertRaisesRegex(bridge.BridgeRefused, "webhook-signature-invalid"):
            self.ring(31, changed).ensure(KID, self.signature, self.raw)
        self.assertEqual(self.keyring.read_bytes(), before)
        signature = make_signed(self.other_private)[2]
        self.assertEqual(self.ring(31, changed).ensure(KID, signature, self.raw)["state"], "refreshed")
        self.assertEqual(self.key()["publicKey"], self.other_pem)

    def test_failed_or_wrong_fetch_keeps_the_expired_record(self):
        def down(kid, api_key):
            raise bridge.BridgeRefused("verification-key-lookup-unavailable")

        for name, fetch in (("down", down), ("other kid", lambda *a: record_for("OtherKid", self.pem)),
                            ("empty", lambda *a: {}), ("not a key", lambda *a: record_for(KID, "text"))):
            with self.subTest(name):
                before = self.stored()
                with self.assertRaises(bridge.BridgeRefused):
                    self.ring(31, fetch).ensure(KID, self.signature, self.raw)
                self.assertEqual(self.keyring.read_bytes(), before)

    def together(self, call):
        errors = []

        def run():
            try:
                call()
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=run) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])

    def test_two_callbacks_renew_an_expired_key_once(self):
        self.stored()
        fetch, calls = self.fetch_ok()

        def slow(kid, api_key):
            time.sleep(0.2)
            return fetch(kid, api_key)

        self.together(lambda: self.ring(31, slow).ensure(KID, self.signature, self.raw))
        self.assertEqual((len(calls), self.key()["expiresAt"]), (1, T0 + 61 * DAY))

    def test_refresh_renews_only_an_unchanged_key_that_is_about_to_expire(self):
        changed = lambda *a: record_for(KID, self.other_pem)
        fetch, calls = self.fetch_ok()
        for name, day, kwargs, source in (("too early", 22, {}, fetch), ("expired", 30, {}, fetch),
                                          ("revoked", 29, {"active": False}, fetch),
                                          ("changed key", 29, {}, changed)):
            with self.subTest(name):
                before = self.stored(**kwargs)
                self.ring(day, source).refresh({})
                self.assertEqual(self.keyring.read_bytes(), before)
        self.assertEqual(calls, [])
        for day in (23, 29):
            with self.subTest(day=day):
                self.stored()
                self.ring(day, fetch).refresh({})
                self.assertEqual(self.key()["expiresAt"], T0 + (day + 30) * DAY)

    def test_failed_refresh_keeps_the_record_and_retries_hourly(self):
        calls, attempts = [], {}

        def down(kid, api_key):
            calls.append(kid)
            raise bridge.BridgeRefused("verification-key-lookup-unavailable")

        before = self.stored()
        for seconds in (0, 25, 3599, 3600):
            self.ring(29 + seconds / DAY, down).refresh(attempts)
        self.assertEqual((len(calls), self.keyring.read_bytes()), (2, before))

    def test_two_refreshes_at_once_leave_one_renewed_record(self):
        self.stored()
        both = threading.Barrier(2, timeout=5)

        def fetch(kid, api_key):
            both.wait()
            return record_for(KID, self.pem)

        with patch.object(bridge.VerifiedKeyring, "_write", autospec=True,
                          side_effect=bridge.VerifiedKeyring._write) as write:
            self.together(lambda: self.ring(29, fetch).refresh({}))
        self.assertEqual((write.call_count, self.key()["expiresAt"]), (1, T0 + 59 * DAY))

    def test_route_report_renews_the_key_of_an_install_without_traffic(self):
        import connection
        import receiver

        class Stop(BaseException):
            pass

        start = time.time()
        self.stored(expires=start + DAY)
        fetch, calls = self.fetch_ok()
        with patch.dict(os.environ, {"AD_TO_TEXT_GHL_KEYRING": str(self.keyring)}), \
                patch.object(bridge, "fetch_verification_key", fetch), \
                patch.object(connection, "post"), \
                patch.object(receiver.ROUTE_REPORT_WAKE, "wait", side_effect=Stop), \
                self.assertRaises(Stop):
            receiver.route_reports()
        self.assertEqual(len(calls), 1)
        self.assertGreaterEqual(self.key()["expiresAt"], int(start) + 30 * DAY)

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
