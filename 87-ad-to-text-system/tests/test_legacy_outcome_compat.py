"""Old signed qualified/assisted events stay review-only and never self-accept.

Focused regression coverage for direct signed legacy kind=outcome events and
the local worker outcome entry. Also checks that four-key authoritative reads
still reach the outcome bridge unchanged. Uses temporary local state only.
"""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

import outcome_bridge
import outcome_changes
import provider_feed as feed
import worker


class _Stdin:
    def __init__(self, raw):
        self.buffer = io.BytesIO(raw)


class LegacyOutcomeCompatibilityTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory()
        self.addCleanup(volume.cleanup)
        self.root = Path(volume.name).resolve()
        os.chmod(self.root, 0o700)
        self.scope = dict(campaignId="camp", locationId="local", provider="ghl", pilot=False)
        self._write_scopes([self.scope])
        self.env = {
            "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
            "AD_TO_TEXT_EVENT_SECRET": "0" * 64,
            "AD_TO_TEXT_HISTORY_SECRET": "2" * 64,
            "AD_TO_TEXT_GUARD_SECRET": "3" * 64,
            "AD_TO_TEXT_LOCATION_ID": "local",
            "AD_TO_TEXT_PILOT_ONLY": "0",
            "AD_TO_TEXT_PILOT_CONTACT_IDS": "[]",
            "AD_TO_TEXT_SOURCE_RETENTION_DAYS": "7",
            "AD_TO_TEXT_SYNC_SCOPES": str(self.root / "scopes.json"),
        }
        env_patch = patch.dict(os.environ, self.env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        install_patch = patch.object(feed, "installation", return_value={"companyId": "demo"})
        install_patch.start()
        self.addCleanup(install_patch.stop)

    def _write_scopes(self, scopes):
        path = self.root / "scopes.json"
        path.write_text(json.dumps(scopes), encoding="utf-8")
        os.chmod(path, 0o600)

    def _legacy_payload(self, kind, *, contact="lead", event_extra=None):
        now = int(time.time())
        event = {
            "kind": kind,
            "objectId": "person",
            "eventId": "legacy-" + kind,
            "contactId": contact,
            "conversationId": "thread",
            "atMs": now * 1000,
            "confirmed": True,
            "eventVersion": "1",
        }
        if event_extra:
            event.update(event_extra)
        return {
            **self.scope,
            "kind": "outcome",
            "sentAt": now,
            "verified": True,
            "evidenceRef": "legacy-evidence",
            "event": event,
        }

    def _run_worker_outcome(self, request):
        out = io.StringIO()
        with patch.object(sys, "argv", ["worker.py", "outcome"]), \
                patch.object(sys, "stdin", _Stdin(json.dumps(request).encode("utf-8"))), \
                redirect_stdout(out):
            worker.main()
        return json.loads(out.getvalue())

    def test_settlement_request_is_signed_identifiers_only(self):
        ids = dict(campaignId="camp", revision=3, contactId="lead",
                   conversationId="thread", transactionId="trans", orderId="order")
        source = dict(self.scope, **ids, kind="settlement-read", sentAt=int(time.time()),
                      verified=True, evidenceRef="readback")
        with patch("settlement.handle_settlement", return_value={"accepted": True}) as read:
            self.assertEqual(feed.receive(feed.signed(source)), {"accepted": True})
            with self.assertRaises(ValueError):
                feed.receive(feed.signed(dict(source, amount=100)))
            envelope = feed.signed(source)
            envelope["payload"] = envelope["payload"].replace("trans", "wrong")
            with self.assertRaises(ValueError):
                feed.receive(envelope)
            read.assert_called_once_with(ids)

    def test_signed_payment_assertion_cannot_manufacture_a_sale(self):
        with patch.object(feed, "post") as post, patch.object(worker, "post") as direct:
            for kind in ("paid", "refunded"):
                args = dict(amount=100, currency="USD", settlement={"schema": "ats.settlement.v1"})
                if kind == "refunded":
                    args["relatedObjectId"] = "payment"
                payload = self._legacy_payload(kind, event_extra=args)
                self.assertEqual(feed.receive(feed.signed(payload)), {"review": True})
                self.assertEqual(self._run_worker_outcome(payload["event"]), {"review": True})
                history = dict(payload["event"], stream="outcome")
                self.assertNotIn("settlement", feed.history_event(history))
            post.assert_not_called()
            direct.assert_not_called()

    def test_signed_legacy_qualified_and_assisted_return_review_without_post(self):
        with patch.object(feed, "post",
                          side_effect=AssertionError("legacy outcome must not post")) as post, \
                patch.object(outcome_changes, "on_source_record") as changed:
            for kind in ("qualified", "assisted"):
                with self.subTest(kind=kind):
                    payload = self._legacy_payload(
                        kind, event_extra={"evidence": {"asserted": "untrusted"}})
                    result = feed.receive(feed.signed(payload))
                    self.assertEqual(result, {"review": True})
                    self.assertIsNot(result.get("accepted"), True)
            post.assert_not_called()
            changed.assert_not_called()

    def test_signed_legacy_qualified_still_enforces_pilot_contact_scope(self):
        with patch.dict(os.environ, {
                "AD_TO_TEXT_PILOT_ONLY": "1",
                "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"])}):
            pilot_scope = dict(self.scope, pilot=True)
            self._write_scopes([pilot_scope])
            payload = self._legacy_payload("qualified", contact="outside")
            payload["pilot"] = True
            with patch.object(feed, "post") as post:
                with self.assertRaises(ValueError):
                    feed.receive(feed.signed(payload))
                post.assert_not_called()

    def test_signed_outcome_read_still_uses_authoritative_bridge(self):
        payload = {
            **self.scope,
            "kind": "outcome-read",
            "revision": 2,
            "contactId": "lead",
            "conversationId": "thread",
            "sentAt": int(time.time()),
            "verified": True,
            "evidenceRef": "read-evidence",
        }
        with patch.object(outcome_bridge, "handle_request",
                          return_value={"review": True}) as bridge:
            self.assertEqual(feed.receive(feed.signed(payload)), {"review": True})
        bridge.assert_called_once_with({
            "campaignId": "camp", "revision": 2,
            "contactId": "lead", "conversationId": "thread",
        })

    def test_worker_legacy_qualified_and_assisted_review_without_bridge_or_post(self):
        request = {
            "kind": "qualified",
            "campaignId": "camp",
            "locationId": "local",
            "revision": 2,
            "contactId": "lead",
            "conversationId": "thread",
            "eventId": "legacy-qualified",
            "objectId": "person",
            "atMs": int(time.time() * 1000),
            "confirmed": True,
        }
        for kind in ("qualified", "assisted"):
            with self.subTest(kind=kind):
                case = dict(request, kind=kind, eventId="legacy-" + kind)
                with patch.object(worker, "post",
                                  side_effect=AssertionError("legacy event must not post")) as post, \
                        patch.object(outcome_bridge, "handle_request",
                                     side_effect=AssertionError("legacy event is not a read")) as bridge:
                    result = self._run_worker_outcome(case)
                self.assertEqual(result, {"review": True})
                post.assert_not_called()
                bridge.assert_not_called()

    def test_worker_four_key_request_still_requires_authoritative_bridge(self):
        request = {
            "campaignId": "camp",
            "revision": 2,
            "contactId": "lead",
            "conversationId": "thread",
        }
        bridge_result = {"accepted": True, "duplicate": False, "review": False}
        with patch.object(outcome_bridge, "handle_request",
                          return_value=bridge_result) as bridge, \
                patch.object(worker, "post",
                             side_effect=AssertionError("read must not post directly")):
            result = self._run_worker_outcome(request)
        self.assertEqual(result, bridge_result)
        bridge.assert_called_once_with(request)

    def test_worker_other_outcome_kinds_still_post_unchanged(self):
        request = {"kind": "booked", "campaignId": "camp", "contactId": "lead",
                   "conversationId": "thread", "eventId": "booked-1",
                   "objectId": "appointment-1", "atMs": int(time.time() * 1000),
                   "confirmed": True}
        with patch.object(worker, "post",
                          return_value={"accepted": True}) as post, \
                patch.object(outcome_bridge, "handle_request",
                             side_effect=AssertionError("non-legacy kind must post")):
            result = self._run_worker_outcome(request)
        self.assertEqual(result, {"accepted": True})
        post.assert_called_once_with("events/outcomes", request, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
