"""Synthetic regression: JSON null in optional SMS subtype fields is absent; conflicts still fail closed."""
from __future__ import annotations

import copy
import importlib
import unittest
from unittest.mock import patch

crm = importlib.import_module("crm")
inbound = importlib.import_module("crm.inbound")


class SmsNullOptionalSubtypeTests(unittest.TestCase):
    stamp = 1704067200000

    def fixture(self):
        location, contact, thread = "loc-1", "ct-1", "cv-1"
        to, sender = "+12025550126", "+12025550111"
        job = {"locationId": location, "number": to, "pilot": True, "provider": "ghl"}
        source = {"observedAtMs": self.stamp, "evidenceRef": "provider-readback"}
        raw = {"type": "InboundMessage", "locationId": location, "contactId": contact,
               "conversationId": thread, "messageId": "msg-1", "direction": "inbound",
               "messageType": "TYPE_CUSTOM_SMS", "messageTypeId": None, "messageTypeString": None,
               "conversationProviderId": "custom-1", "dateAdded": "2024-01-01T00:00:00Z",
               "body": "hello there", "status": "delivered", "to": to, "from": sender}
        message = {**raw, "id": raw["messageId"], "type": 20}
        route = {"locationId": location, "contactId": contact, "conversationId": thread, "receivingNumber": to}
        readback = {"schema": "ats.ghl.inbound-readback.v1", "providerWebhookVerified": True,
                    "webhookEvidenceRef": "signed-hook", "message": {**source, "record": message},
                    "line": {**source, "locationId": location, "phoneNumber": to, "active": True, "smsCapable": True},
                    "contact": {**source, "locationId": location, "contactId": contact, "verifiedSender": sender},
                    "permission": {**source, **route, "globalDnd": False, "smsDnd": False,
                                   "locationSuppressed": False, "replyPermitted": True, "smsOptOut": False},
                    "ownership": {**source, **route, "owner": "none"}}
        return job, raw, readback

    def test_type20_custom_sms_null_optionals_in_webhook_and_readback(self):
        job, raw, readback = self.fixture()
        result = inbound.highlevel_sms(job, raw, readback, now_ms=self.stamp)
        self.assertIsNotNone(result)
        self.assertEqual(result["messageId"], "msg-1")
        self.assertEqual(result["owner"], "none")
        self.assertEqual(result["to"], job["number"])
        self.assertFalse(result["replyPermitted"] and result["suppressed"])

    def test_null_optionals_with_one_non_null_consistent_value_are_accepted(self):
        for webhook_changes, record_changes in (
                ({"messageTypeId": 20, "messageTypeString": "TYPE_CUSTOM_SMS"}, {}),
                ({"messageTypeId": None, "messageTypeString": "TYPE_CUSTOM_SMS"}, {}),
                ({"messageTypeId": 20, "messageTypeString": None}, {}),
                ({}, {"messageTypeId": 20, "messageTypeString": "TYPE_CUSTOM_SMS"}),
                ({}, {"messageTypeId": None, "messageTypeString": "TYPE_CUSTOM_SMS"}),
                ({}, {"messageTypeId": 20, "messageTypeString": None})):
            job, raw, readback = self.fixture()
            webhook = {**raw, **webhook_changes}
            readback = copy.deepcopy(readback)
            readback["message"]["record"] = {**readback["message"]["record"], **record_changes}
            result = inbound.highlevel_sms(job, webhook, readback, now_ms=self.stamp)
            self.assertIsNotNone(result, (webhook_changes, record_changes))
            self.assertEqual(result["messageId"], "msg-1")

    def test_present_empty_wrong_unknown_or_conflicting_subtype_still_fails_closed(self):
        for changes in ({"messageTypeId": ""}, {"messageTypeString": ""}, {"messageTypeString": "TYPE_OTHER"},
                        {"messageTypeString": "UNKNOWN"}, {"messageTypeId": "20"}, {"messageTypeId": 2},
                        {"messageTypeString": "TYPE_SMS"}, {"messageTypeId": 22}, {"messageTypeId": True}):
            job, raw, readback = self.fixture()
            with self.assertRaises(crm.InstallationBlocked):
                inbound.highlevel_sms(job, {**raw, **changes}, readback, now_ms=self.stamp)
        for changes in ({"type": 2}, {"type": 22}, {"messageTypeId": ""}, {"messageTypeString": "TYPE_SMS"}):
            job, raw, readback = self.fixture()
            readback = copy.deepcopy(readback)
            readback["message"]["record"] = {**readback["message"]["record"], **changes}
            with self.assertRaises(crm.InstallationBlocked):
                inbound.highlevel_sms(job, raw, readback, now_ms=self.stamp)

    def test_missing_all_or_non_sms_type_is_ignored_not_coerced(self):
        for changes in ({"messageType": None}, {"messageType": ""}, {"messageType": "WHATSAPP"}):
            job, raw, _ = self.fixture()
            self.assertIsNone(inbound.highlevel_sms(job, {**raw, **changes}, self.fixture()[2], now_ms=self.stamp))
        job, raw, _ = self.fixture()
        no_type = {k: v for k, v in raw.items() if k != "messageType"}
        self.assertIsNone(inbound.highlevel_sms(job, no_type, self.fixture()[2], now_ms=self.stamp))

    def test_message_id_mismatch_still_fails_closed(self):
        job, raw, readback = self.fixture()
        bad = copy.deepcopy(readback)
        bad["message"]["record"]["id"] = "different-id"
        with self.assertRaises(crm.InstallationBlocked):
            inbound.highlevel_sms(job, raw, bad, now_ms=self.stamp)

    def test_human_owned_record_only_path_is_preserved_for_null_optional_record(self):
        job, raw, readback = self.fixture()
        human = copy.deepcopy(readback)
        human["ownership"]["owner"] = "human"
        result = inbound.highlevel_sms(job, raw, human, now_ms=self.stamp)
        self.assertIsNotNone(result)
        self.assertEqual(result["owner"], "human")
        claim_job = {**job, "campaignId": "cmp-1", "revision": 1, "prefix": "TEST"}
        with patch("connection.post", return_value={"decision": "record-only", "reason": "human-owned"}):
            self.assertEqual(crm.claim_inbound(claim_job, result)["decision"], "record-only")


    def test_explicit_null_primary_type_is_still_rejected(self):
        for label in ("SMS", "TYPE_CUSTOM_SMS"):
            for valid_optionals in ({}, {"messageTypeId": 20, "messageTypeString": "TYPE_CUSTOM_SMS"},
                                    {"messageTypeId": None, "messageTypeString": "TYPE_CUSTOM_SMS"}):
                record = {"messageType": label, "type": None, "messageTypeId": None,
                          "messageTypeString": None, "conversationProviderId": "custom-1", **valid_optionals}
                with self.assertRaises(crm.InstallationBlocked):
                    inbound.sms_kind(record, webhook=False)
            # Conflicting non-null evidence cannot make the null primary type acceptable.
            with self.assertRaises(crm.InstallationBlocked):
                inbound.sms_kind({"messageType": label, "type": None, "messageTypeId": 2,
                                  "messageTypeString": "TYPE_SMS", "conversationProviderId": "custom-1"}, webhook=False)

    def test_missing_primary_type_key_keeps_previous_behavior(self):
        self.assertEqual(inbound.sms_kind({"messageType": "SMS"}, webhook=False), 2)
        self.assertEqual(inbound.sms_kind({"messageType": "TYPE_CUSTOM_SMS",
                                           "conversationProviderId": "custom-1"}, webhook=False), 20)
        self.assertEqual(inbound.sms_kind({"messageType": "TYPE_CUSTOM_SMS",
                                           "conversationProviderId": "custom-1",
                                           "messageTypeId": None, "messageTypeString": None}, webhook=False), 20)

if __name__ == "__main__":
    unittest.main()
