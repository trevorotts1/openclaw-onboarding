"""Synthetic regression: close assistance uses the approved checkout URL, not nextStep."""
from __future__ import annotations

import unittest

from crm.journal import InstallationBlocked
from crm.outcome_assist import produce_assistance


class _SyntheticRead:
    def __init__(self, contact, messages):
        self._contact = contact
        self._messages = messages

    def contact(self, contact_id):
        return self._contact

    def conversation_messages(self, conversation_id):
        return list(self._messages)


class CloseAssistanceTests(unittest.TestCase):
    NOW = 1_750_000_000_000
    COMPANY = "company-one"
    WORKSPACE = "workspace-one"
    LOCATION = "location-one"
    CAMPAIGN = "campaign-one"
    CONTACT = "contact-one"
    CONVERSATION = "conversation-one"
    NUMBER = "+12025550100"
    PHONE = "+12025550111"
    URL = "https://checkout.example.test/offer"

    def scope(self):
        return {
            "campaignId": self.CAMPAIGN,
            "locationId": self.LOCATION,
            "provider": "ghl",
            "pilot": True,
        }

    def close_plan(self, *, extra=None):
        answers = {
            "goal": "close",
            "destination": self.URL,
            "paymentSource": "Convert and Flow Go High Level orders",
            "successEvent": "Order paid",
            "price": "$49 one time",
            "terms": "One-time payment. No renewals or refunds after delivery.",
        }
        if extra:
            answers.update(extra)
        return {
            "companyId": self.COMPANY,
            "workspaceId": self.WORKSPACE,
            "locationId": self.LOCATION,
            "campaignId": self.CAMPAIGN,
            "revision": 1,
            "goal": "close",
            "provider": "ghl",
            "pilot": True,
            "number": self.NUMBER,
            "answers": answers,
        }

    def guide_plan(self, *, include_next_step):
        answers = {
            "goal": "guide",
            "destination": self.URL,
            "price": "$49 one time",
        }
        if include_next_step:
            answers["nextStep"] = "Offer the approved checkout link."
        return {
            "companyId": self.COMPANY,
            "workspaceId": self.WORKSPACE,
            "locationId": self.LOCATION,
            "campaignId": self.CAMPAIGN,
            "revision": 1,
            "goal": "guide",
            "provider": "ghl",
            "pilot": True,
            "number": self.NUMBER,
            "answers": answers,
        }

    def read(self, body):
        contact = {
            "id": self.CONTACT,
            "locationId": self.LOCATION,
            "phone": self.PHONE,
            "dnd": False,
            "dndSettings": {"SMS": {"status": "inactive"}},
        }
        message = {
            "id": "message-one",
            "locationId": self.LOCATION,
            "contactId": self.CONTACT,
            "conversationId": self.CONVERSATION,
            "direction": "outbound",
            "messageType": "SMS",
            "status": "sent",
            "to": self.PHONE,
            "from": self.NUMBER,
            "body": body,
            "dateAdded": self.NOW - 1_000,
        }
        return _SyntheticRead(contact, [message])

    def produce(self, plan, body):
        return produce_assistance(
            self.read(body), self.scope(), plan,
            contact_id=self.CONTACT, conversation_id=self.CONVERSATION,
            now_ms=self.NOW)

    def test_real_close_shape_without_next_step_assists(self):
        event = self.produce(self.close_plan(), f"Checkout securely: {self.URL}")
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "assisted")
        self.assertIs(event["confirmed"], True)
        self.assertEqual(event["objectId"], "message-one")
        self.assertEqual(event["evidence"]["kind"], "assisted")

    def test_close_with_legacy_extra_next_step_is_preserved(self):
        plan = self.close_plan(extra={"nextStep": "Legacy extra close step"})
        event = self.produce(plan, f"Checkout securely: {self.URL}")
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "assisted")

    def test_guide_without_next_step_is_rejected(self):
        with self.assertRaises(InstallationBlocked):
            self.produce(self.guide_plan(include_next_step=False),
                         f"See the offer: {self.URL}")

    def test_close_without_required_approved_fields_is_rejected(self):
        for field in ("price", "terms", "paymentSource", "successEvent"):
            plan = self.close_plan()
            del plan["answers"][field]
            with self.subTest(field=field), self.assertRaises(InstallationBlocked):
                self.produce(plan, f"Checkout securely: {self.URL}")

    def test_guide_with_next_step_still_assists(self):
        event = self.produce(self.guide_plan(include_next_step=True),
                             f"See the offer: {self.URL}")
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "assisted")

    def test_wrong_checkout_url_is_not_assistance(self):
        wrong = "https://checkout.example.test/other-offer"
        self.assertIsNone(self.produce(self.close_plan(), f"Checkout securely: {wrong}"))
        self.assertIsNone(self.produce(
            self.close_plan(), f"Checkout securely: {self.URL}?coupon=other"))

    def test_checkout_message_is_assisted_and_never_a_payment(self):
        event = self.produce(self.close_plan(), f"Complete checkout: {self.URL}")
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"], "assisted")
        self.assertEqual(event["evidence"]["kind"], "assisted")
        self.assertFalse({"sale", "paid", "payment", "amount", "settled"}
                         & set(event))
        self.assertNotIn("payment", event["evidence"])


if __name__ == "__main__":
    unittest.main()
