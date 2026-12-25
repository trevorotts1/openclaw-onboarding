"""Deferred acceptance cases for signed SMS with a labeled destination."""
from datetime import datetime, timezone
import time
import unittest

from crm.journal import InstallationBlocked
from ghl_ingress import lookup_event, confirm_delivery


class IncomingRecipientTests(unittest.TestCase):
    def setUp(self):
        self.route = {"messageRead": "managed", "locationId": "lab", "number": "+12025550100"}
        self.identity = {"locationId": "lab", "conversationId": "thread", "contactId": "contact",
                         "messageId": "msg", "from": "+12025550101", "conversationProviderId": "native",
                         "direction": "inbound", "dateAdded": datetime.now(timezone.utc).isoformat()}
        self.event = {**self.identity, "messageType": "TYPE_CUSTOM_SMS", "to": "Team Inbox"}
        self.record = {**self.event, "id": "msg", "type": 20}
        # channel is the candidate's required per-message delivery binding field.
        self.delivery = {**self.identity, "channel": "SMS",
                         "recipientLabel": "Team Inbox", "to": self.route["number"],
                         "observedAtMs": int(time.time()*1000), "kind": "inbound-sms-destination",
                         "evidenceRef": "incoming-receipt"}
        self.capture = {"delivery": self.delivery, "line": {"evidenceRef": "registered"},
                        "message": {"record": self.record}}

    def resolve(self):
        candidate = lookup_event(self.event, [self.route])
        return confirm_delivery(self.event, candidate, self.capture, self.route)

    def test_exact_inbound_only(self):
        self.assertEqual(self.resolve()["message"]["record"]["to"], self.route["number"])
        self.assertEqual(self.event["to"], "Team Inbox")
        self.assertEqual(self.record["to"], "Team Inbox")
        del self.capture["delivery"]
        with self.assertRaises(InstallationBlocked):
            self.resolve()

    def test_independent_identity_and_freshness(self):
        for field in self.identity:
            with self.subTest(field=field), self.assertRaises((ValueError, InstallationBlocked)):
                self.capture["delivery"] = {**self.delivery, field: "somewhere else"}
                self.resolve()
        for field, other in (("to", "+12025550102"), ("observedAtMs", 0),
                             ("evidenceRef", "registered"), ("recipientLabel", "Another Inbox")):
            with self.subTest(field=field), self.assertRaises((ValueError, InstallationBlocked)):
                self.capture["delivery"] = {**self.delivery, field: other}
                self.resolve()

    def test_no_guessing_from_label_or_number(self):
        # A refusal may be ValueError (evidence validation) or InstallationBlocked
        # (blocked installation); both reject the guess. This matches lines 38/43.
        with self.assertRaises((ValueError, InstallationBlocked)):
            lookup_event(self.event, [self.route, {**self.route, "number": "+12025550103"}])
        self.record["to"] = "+12025550103"
        with self.assertRaises((ValueError, InstallationBlocked)):
            self.resolve()
        self.route["messageRead"] = "conversation"
        with self.assertRaises((ValueError, InstallationBlocked)):
            self.resolve()

    def test_regular_sms_has_no_additional_receipt_requirement(self):
        self.event.update(messageType="SMS", to=self.route["number"])
        self.record.update(messageType="TYPE_SMS", type=2, to=self.route["number"])
        del self.capture["delivery"]
        self.assertIs(self.resolve(), self.capture)
