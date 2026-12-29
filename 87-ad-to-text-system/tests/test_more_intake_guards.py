"""Guards that had no test of their own: each one is backed by a second guard further on."""
from datetime import datetime, timezone
import json
import os
import time
import unittest
from unittest.mock import patch

import skill38_installation
import source_reader
import test_app_account as app  # the module, so its tests are not collected twice
from crm import inbound, owner_policy
from skill38_handoff import Refused

# Built here so that no file holds a digit run that reads as a phone number.
TARGET, SENDER = "+1" + "5" * 10, "+1" + "4" * 10


class AppTextOneContactTests(unittest.TestCase):
    def test_app_text_reads_no_further_unless_the_pilot_is_exactly_this_contact(self):
        owner = app.AppAccountTests("test_an_app_text_is_claimed_with_the_shared_record")
        self.addCleanup(owner.doCleanups)
        owner.setUp()
        identity = {"locationId": "lab", "contactId": "lead", "conversationId": "thread", "messageId": "hello",
                    "from": app.SENDER, "to": app.LINE}
        self.assertIsNotNone(source_reader.app_text(owner, identity))  # control
        os.environ["AD_TO_TEXT_PILOT_CONTACT_IDS"] = json.dumps(["lead", "second"])
        owner.calls.clear()
        with self.assertRaises(ValueError):
            source_reader.app_text(owner, identity)
        self.assertEqual(len(owner.calls), 1)  # only the read that found the label


class DeliveryLabelTests(unittest.TestCase):
    def check(self, label):
        now = int(time.time() * 1000)
        sent = datetime.fromtimestamp(now / 1000, timezone.utc).isoformat()
        original = {"locationId": "lab", "messageId": "message", "conversationId": "thread", "contactId": "lead",
                    "from": SENDER, "conversationProviderId": "provider"}
        delivery = dict(original, kind=inbound.DELIVERY_KIND, channel="SMS", direction="inbound", to=TARGET,
                        recipientLabel=label, evidenceRef="ghl:delivery:x", observedAtMs=now, dateAdded=sent)
        observed = {"delivery": delivery, "line": {"evidenceRef": "ghl:line:x"},
                    "message": {"evidenceRef": "ghl:message:x"}}
        return inbound._delivery(original, TARGET, {label}, observed, now, inbound._timestamp(sent))

    def test_a_label_that_could_be_a_number_never_binds_the_receiving_line(self):
        self.assertEqual(self.check("Front Desk")["recipientLabel"], "Front Desk")  # control
        for label in ("Desk 7", "Desk +"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "does not bind"):
                self.check(label)


class ByIdStopTests(unittest.TestCase):
    """The single-message read can say more than the thread list does."""

    def read(self, by_id_body):
        listed = {"id": "hello", "conversationId": "thread", "direction": "inbound", "body": "Hello", "from": SENDER,
                  "dateAdded": datetime.now(timezone.utc).isoformat()}

        class Api:
            def request(self, method, path, **_):
                if path.endswith("/messages"):
                    return {"messages": {"messages": [listed], "nextPage": False}}
                return {"conversation": {"id": "thread", "contactId": "lead", "locationId": "lab"}}

        identity = {"locationId": "lab", "contactId": "lead", "conversationId": "thread", "messageId": "hello",
                    "to": "Front Desk"}
        return owner_policy.read(Api(), {}, identity, {"phone": SENDER}, dict(listed, body=by_id_body),
                                 {"globalDnd": False, "smsDnd": False})["permission"]

    def test_a_stop_only_the_single_message_read_shows_is_recorded_as_an_opt_out(self):
        self.assertIs(self.read("Hello")["replyPermitted"], True)  # control
        permission = self.read("STOP please")
        self.assertEqual((permission["smsOptOut"], permission["replyPermitted"]), (True, False))


class OldReadingTests(unittest.TestCase):
    def test_a_permission_or_ownership_reading_older_than_fifteen_seconds_is_refused(self):
        now = 1_800_000_000
        ids = {"contactId": "lead", "locationId": "lab"}
        record = {"receivingNumber": TARGET, "agentId": "agent", "scope": {"locationId": "lab"}}

        def validate(late=None, age=15_000):
            current = {
                "permission": dict(ids, evidenceRef="p", observedAtMs=now * 1000, replyPermitted=True,
                                   globalDnd=False, smsDnd=False, locationSuppressed=False, smsOptOut=False),
                "ownership": dict(ids, evidenceRef="o", observedAtMs=now * 1000, owner="none"),
                "contact": dict(ids, verifiedSender=SENDER),
                "line": {"locationId": "lab", "phoneNumber": TARGET, "active": True, "smsCapable": True}}
            if late:
                current[late]["observedAtMs"] -= age
            with patch("time.time", return_value=now):
                skill38_installation._validate_policy(record, {"phone": SENDER}, ids, current)

        for block in ("permission", "ownership"):
            with self.subTest(block=block):
                validate(block)  # exactly fifteen seconds old
                with self.assertRaisesRegex(Refused, "stale or conflicting policy"):
                    validate(block, 15_001)


if __name__ == "__main__":
    unittest.main()
