"""F30-A2: no customer messages to synthetic records."""
import unittest

from ufa.core.contracts import interfaces
from ufa.journeys.payments import common, delivery, ledger, suppression, workflows
from f30_kit import ALLOWED, World, payment, refund


def txn_record(transaction="txn-1"):
    return common.transaction_record_id("client-a", "location-a", transaction)


class TestNoCustomerMessagesToSyntheticRecords(unittest.TestCase):
    def assert_no_customer_contact(self, world, outcome):
        self.assertEqual(("synthetic", True, False, False),
                         (outcome["state"], outcome["synthetic"], outcome["customer_message"],
                          outcome["delivered"]))
        self.assertEqual(common.SYNTHETIC_REASON, outcome["reason"])
        self.assertEqual(("synthetic", False), (outcome["follow_up"]["priority"], outcome["follow_up"]["applied"]))
        self.assertEqual(("not_delivered", False), (outcome["delivery"]["state"], outcome["delivery"]["delivered"]))
        self.assertEqual([], world.sender.calls, "no outbound customer-facing event")
        self.assertEqual([], world.skill44.handled, "no contact tag write")
        self.assertEqual([], world.records("payment_followup"), "no follow-up suppression write")
        self.assertEqual([], world.records(delivery.KIND_DELIVERY), "no delivery receipt: nothing was attempted")
        self.assertEqual({}, ledger.totals(world.store, "client-a", "run-a"), "not counted as revenue")
        self.assertIsNone(ledger.payment_reading(world.store, "client-a", "run-a", None, now=world.now))

    def test_a_synthetic_flag_record_is_kept_for_audit_and_never_messaged_or_tagged(self):
        world = World()
        outcome = world.accept(payment(synthetic=True))
        self.assert_no_customer_contact(world, outcome)
        record = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((True, 5000, 5000, "paid"),
                         (record["body"]["synthetic"], record["body"]["paid_minor"], record["body"]["net_minor"],
                          record["body"]["status"]))
        receipt_id = common.webhook_receipt_id("client-a", "location-a", "convert_and_flow", "evt-1")
        self.assertEqual("synthetic", world.store.get("client-a", ledger.KIND_WEBHOOK, receipt_id)["body"]["state"])

    def test_a_test_environment_or_fixture_contact_is_synthetic_too(self):
        cases = (
            {"environment": "test"},
            {"contact_id": "synthetic-contact-1"},
            {"contact_id": "test-contact-9"},
            {"contact_id": "synthetic_2"},
        )
        for changes in cases:
            with self.subTest(changes=changes):
                world = World()
                outcome = world.accept(payment(**changes))
                self.assert_no_customer_contact(world, outcome)

    def test_a_synthetic_refund_updates_only_the_audit_transaction(self):
        world = World()
        first = world.accept(payment(synthetic=True))
        self.assertEqual("synthetic", first["state"])
        back = world.accept(refund(amount={"amount_minor": 1000, "currency": "USD"}))
        self.assertEqual(("synthetic", True, 1000, 4000, "partially_refunded"),
                         (back["state"], back["synthetic"], back["refunded_minor"], back["net_minor"],
                          back["change"]["status"]))
        self.assertEqual([], world.sender.calls)
        self.assertEqual([], world.skill44.handled)
        self.assertEqual({}, ledger.totals(world.store, "client-a", "run-a"))
        record = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())["body"]
        self.assertEqual((True, 1000, 4000), (record["synthetic"], record["refunded_minor"], record["net_minor"]))

    def test_a_refund_naming_a_synthetic_contact_on_a_live_transaction_sends_nothing(self):
        world = World()
        world.accept(payment())
        self.assertEqual((1, 1), (len(world.sender.calls), len(world.skill44.handled)))
        back = world.accept(refund(contact_id="synthetic-contact-1"))
        self.assertEqual(("synthetic", True), (back["state"], back["synthetic"]))
        self.assertEqual(("not_delivered", False), (back["delivery"]["state"], back["delivery"]["delivered"]))
        self.assertEqual((1, 1), (len(world.sender.calls), len(world.skill44.handled)),
                         "the synthetic contact is never messaged or tagged")

    def test_the_guard_refuses_a_direct_customer_message_or_tag_to_a_synthetic_record(self):
        for contact in ("synthetic-contact-1", "test-contact-9"):
            with self.subTest(contact=contact), self.assertRaises(common.PaymentRefused) as caught:
                common.guard_customer_message(contact)
            self.assertEqual("synthetic_record", caught.exception.code)
        for changes in ({"environment": "test"}, {"synthetic": True}):
            with self.subTest(changes=changes), self.assertRaises(common.PaymentRefused):
                common.guard_customer_message("contact-1", **changes)
        self.assertTrue(common.guard_customer_message("contact-1"))
        world = World()
        decision = {"excluded": True, "stop_sending": True, "priority": "complete",
                    "customer_contact_allowed": True, "reason": "the payment is complete"}
        with self.assertRaises(common.PaymentRefused):
            suppression.apply_follow_up(world.store, decision, client_id="client-a", workspace_id="workspace-a",
                                        location_id="location-a", run_id="run-a", contact_id="synthetic-contact-1",
                                        transaction_ref="txn-1", authority=world.authority, skill44=world.skill44,
                                        approval_refs=world.approval_refs, now=world.now)
        self.assertEqual([], world.skill44.handled)
        audit = world.accept(payment(synthetic=True))
        transaction = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        blocked = delivery.deliver_change(world.store, transaction=transaction, change=audit["change"],
                                          decision=decision, now=world.now, source="convert_and_flow",
                                          sender=world.sender, transport=world.transport, authority=world.authority,
                                          approval_refs=world.approval_refs)
        self.assertEqual(("blocked_synthetic", False, common.SYNTHETIC_REASON),
                         (blocked["state"], blocked["delivered"], blocked["reason"]))
        self.assertEqual([], world.sender.calls)

    def test_a_live_record_still_gets_its_tag_and_one_event(self):
        world = World()
        outcome = world.accept(payment())
        self.assertEqual(("paid", True, "delivered", "complete", True, "tagged"),
                         (outcome["state"], outcome["delivered"], outcome["delivery"]["state"],
                          outcome["follow_up"]["priority"], outcome["follow_up"]["applied"],
                          outcome["follow_up"]["application"]))
        self.assertEqual(1, len(world.sender.calls))
        self.assertEqual(1, len(world.skill44.handled))
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 0, "net_minor": 5000}},
                         ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual(1, ledger.payment_reading(world.store, "client-a", "run-a", None, now=world.now)["total"])

    def test_the_workflow_definitions_refuse_synthetic_and_test_contacts(self):
        for definition in workflows.load_all().values():
            joined = " ".join(definition["stops"]).lower()
            self.assertIn("synthetic", joined)
            self.assertIn("test", joined)
        w07 = workflows.load("W07")
        self.assertTrue(any("never add a tag to a synthetic or test contact" in line.lower() for line in w07["stops"]))
        self.assertTrue(any("never route a test or synthetic contact" in line.lower()
                            for line in workflows.load("W06")["stops"]))
        self.assertTrue(any("synthetic or test record" in line.lower()
                            for line in workflows.load("W08")["stops"]))


if __name__ == "__main__":
    unittest.main()
