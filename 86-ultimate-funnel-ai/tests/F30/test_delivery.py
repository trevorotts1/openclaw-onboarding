"""F30 return path: one minimal verified event, an authorized integration or n8n, bounds and reconciliation."""
import unittest

from ufa.core.contracts import interfaces, records, stand_ins
from ufa.journeys.payments import common, delivery, ledger, suppression
from f30_kit import INTEGRATION, N8N, World, payment, refund

MINIMAL_KEYS = {
    "event_id", "event_type", "verified", "client_id", "workspace_id", "location_id", "run_id",
    "transaction_ref", "order_ref", "contact_ref", "status", "amount_minor", "currency",
    "paid_minor", "refunded_minor", "net_minor", "occurred_at", "verified_from", "evidence_ref",
    "origin", "loop_key",
}


class TestMinimalVerifiedEvent(unittest.TestCase):
    def test_the_delivered_event_is_minimal_verified_and_carries_no_personal_detail(self):
        world = World()
        world.accept(payment())
        world.accept(refund())
        sale, back = world.sender.calls
        self.assertEqual(MINIMAL_KEYS, set(sale))
        self.assertEqual(("sale", True, "ufa-payments", "n8n"),
                         (sale["event_type"], sale["verified"], sale["origin"],
                          N8N["channel"]))
        self.assertEqual(("txn-1", "order-1", "contact-1", "paid", 5000, 5000, 0, 5000, "USD"),
                         (sale["transaction_ref"], sale["order_ref"], sale["contact_ref"], sale["status"],
                          sale["amount_minor"], sale["paid_minor"], sale["refunded_minor"], sale["net_minor"],
                          sale["currency"]))
        self.assertEqual({"source": "convert_and_flow", "event_id": "evt-1"}, sale["verified_from"])
        self.assertEqual(common.webhook_receipt_id("client-a", "location-a", "convert_and_flow", "evt-1"),
                         sale["evidence_ref"])
        self.assertTrue(sale["event_id"].startswith(common.EVENT_PREFIX))
        self.assertTrue(sale["loop_key"].startswith(common.LOOP_PREFIX))
        self.assertEqual(("refund", 2000, 5000, 2000, 3000, "partially_refunded"),
                         (back["event_type"], back["amount_minor"], back["paid_minor"],
                          back["refunded_minor"], back["net_minor"], back["status"]))
        self.assertEqual({"source": "convert_and_flow", "event_id": "evt-r1"}, back["verified_from"])
        self.assertNotEqual(sale["event_id"], back["event_id"])
        self.assertNotEqual(sale["loop_key"], back["loop_key"])
        forbidden = ("email", "phone", "first_name", "last_name", "name", "address", "secret", "token")
        for event in (sale, back):
            for key in event:
                self.assertNotIn(key, forbidden)
            text = records.canonical(event).lower()
            for personal in ("@", "user@", "first_name", "lastname", "phone_number"):
                self.assertNotIn(personal, text)

    def test_one_event_per_verified_change_and_never_twice(self):
        world = World()
        world.accept(payment())
        world.accept(payment())
        world.accept(refund())
        world.accept(refund())
        self.assertEqual(2, len(world.sender.calls))
        self.assertEqual(["sale", "refund"], [call["event_type"] for call in world.sender.calls])
        self.assertEqual(2, len(world.records(delivery.KIND_DELIVERY)))
        self.assertEqual({"delivered"}, {record["body"]["state"] for record in world.records(delivery.KIND_DELIVERY)})


class TestAuthorizedTransportAndBoundedReceipts(unittest.TestCase):
    def test_delivery_stays_switched_off_until_an_authorized_integration_or_n8n_is_configured(self):
        world = World(transport=None)
        paid = world.accept(payment())
        self.assertEqual(("switched_off", False, 0), (paid["delivery"]["state"], paid["delivery"]["delivered"],
                                                      paid["delivery"]["attempts"]))
        self.assertIn("switched off", paid["delivery"]["reason"])
        self.assertEqual([], world.sender.calls)
        receipt_id = paid["delivery"]["receipt_ref"]
        self.assertEqual("switched_off", world.store.get("client-a", delivery.KIND_DELIVERY, receipt_id)["body"]["state"])
        world.transport = dict(N8N)
        sent = delivery.retry_delivery(world.store, "client-a", receipt_id, now=world.now, sender=world.sender,
                                       authority=world.authority, approval_refs=world.approval_refs,
                                       transport=dict(N8N))
        self.assertEqual(("delivered", True, True, 1),
                         (sent["state"], sent["delivered"], sent["resent"], sent["attempts"]))
        self.assertEqual(1, len(world.sender.calls))
        bad = World(transport={"channel": "n8n", "address": "http://insecure.example.com/hook"})
        self.assertEqual("switched_off", bad.accept(payment())["delivery"]["state"])
        self.assertEqual([], bad.sender.calls)
        odd = World(transport={"channel": "other", "address": "https://hooks.example.com/x"})
        self.assertEqual("switched_off", odd.accept(payment())["delivery"]["state"])

    def test_the_authorized_integration_channel_delivers_the_same_minimal_event(self):
        world = World(transport=dict(INTEGRATION))
        paid = world.accept(payment())
        self.assertEqual(("delivered", "authorized_integration", INTEGRATION["address"]),
                         (paid["delivery"]["state"], paid["delivery"]["channel"], paid["delivery"]["address"]))
        self.assertEqual(1, len(world.sender.calls))
        self.assertEqual("sale", world.sender.calls[0]["event_type"])

    def test_an_owner_approval_is_asked_again_at_the_moment_of_the_send(self):
        world = World(approved=False)
        paid = world.accept(payment())
        self.assertEqual(("not_authorized", False), (paid["delivery"]["state"], paid["delivery"]["delivered"]))
        self.assertEqual([], world.sender.calls)
        self.assertEqual([], world.skill44.handled)
        receipt_id = paid["delivery"]["receipt_ref"]
        world.plant_approval()
        sent = delivery.retry_delivery(world.store, "client-a", receipt_id, now=world.now, sender=world.sender,
                                       authority=world.authority, approval_refs=["approval-1"])
        self.assertEqual(("delivered", True), (sent["state"], sent["delivered"]))
        self.assertEqual(1, len(world.sender.calls))
        expired = World(expires_at="2026-12-22T14:29:00Z")
        self.assertEqual("not_authorized", expired.accept(payment())["delivery"]["state"])
        self.assertEqual([], expired.sender.calls)
        world2 = World(expires_at="2026-12-22T14:40:00Z")
        self.assertEqual("delivered", world2.accept(payment())["delivery"]["state"])
        world2.now.forward(3600)
        later = world2.accept(refund())
        self.assertEqual(("not_authorized",), (later["delivery"]["state"],))
        self.assertEqual(1, len(world2.sender.calls), "the expired approval stops the second send")

    def test_a_failed_send_is_persisted_and_retried_only_within_the_bound(self):
        world = World(sender_answers=[{"state": "failed", "error": "n8n 500"},
                                      {"state": "failed", "error": "n8n 502"},
                                      {"state": "failed", "error": "n8n 503"}])
        paid = world.accept(payment())
        self.assertEqual(("failed", False, 1), (paid["delivery"]["state"], paid["delivery"]["delivered"],
                                                paid["delivery"]["attempts"]))
        receipt_id = paid["delivery"]["receipt_ref"]
        receipt = world.store.get("client-a", delivery.KIND_DELIVERY, receipt_id)["body"]
        self.assertEqual(("failed", 1, 3, "n8n 500", "2026-12-22T14:35:00Z"),
                         (receipt["state"], receipt["attempts"], receipt["max_attempts"], receipt["last_error"],
                          receipt["next_attempt_at"]))
        early = delivery.retry_delivery(world.store, "client-a", receipt_id, now=world.now, sender=world.sender,
                                        authority=world.authority, approval_refs=world.approval_refs)
        self.assertEqual(("failed", False, "not due yet"), (early["state"], early["resent"], early["reason"]))
        self.assertEqual(1, len(world.sender.calls))
        world.now.forward(301)
        second = delivery.retry_due_deliveries(world.store, "client-a", now=world.now, sender=world.sender,
                                               authority=world.authority, approval_refs=world.approval_refs)
        self.assertEqual(1, len(second))
        self.assertEqual(("failed", 2, True), (second[0]["state"], second[0]["attempts"], second[0]["resent"]))
        world.now.forward(601)
        third = delivery.retry_due_deliveries(world.store, "client-a", now=world.now, sender=world.sender,
                                              authority=world.authority, approval_refs=world.approval_refs)
        self.assertEqual(("unreconciled", 3, False, True),
                         (third[0]["state"], third[0]["attempts"], third[0]["delivered"], third[0]["resent"]))
        world.now.forward(1000)
        self.assertEqual([], delivery.retry_due_deliveries(world.store, "client-a", now=world.now,
                                                           sender=world.sender, authority=world.authority,
                                                           approval_refs=world.approval_refs))
        again = delivery.retry_delivery(world.store, "client-a", receipt_id, now=world.now, sender=world.sender,
                                        authority=world.authority, approval_refs=world.approval_refs)
        self.assertEqual(("unreconciled", False), (again["state"], again["resent"]))
        self.assertEqual(3, len(world.sender.calls), "the bound is three attempts in all")

    def test_a_failed_send_that_succeeds_later_is_delivered_once(self):
        world = World(sender_answers=[{"state": "failed", "error": "n8n 500"}, {"state": "sent", "receipt": "n8n-9"}])
        paid = world.accept(payment())
        receipt_id = paid["delivery"]["receipt_ref"]
        self.assertEqual("failed", paid["delivery"]["state"])
        world.now.forward(301)
        sent = delivery.retry_due_deliveries(world.store, "client-a", now=world.now, sender=world.sender,
                                             authority=world.authority, approval_refs=world.approval_refs)
        self.assertEqual(("delivered", 2, True, True),
                         (sent[0]["state"], sent[0]["attempts"], sent[0]["delivered"], sent[0]["resent"]))
        receipt = world.store.get("client-a", delivery.KIND_DELIVERY, receipt_id)["body"]
        self.assertEqual(("delivered", 2, "n8n-9"), (receipt["state"], receipt["attempts"], receipt["provider_receipt"]))
        self.assertEqual([], delivery.retry_due_deliveries(world.store, "client-a", now=world.now, sender=world.sender,
                                                           authority=world.authority,
                                                           approval_refs=world.approval_refs))
        self.assertEqual(2, len(world.sender.calls))

    def test_no_answer_is_unknown_and_is_never_sent_again_without_reconciliation(self):
        for answer in (RuntimeError("timed out"), {"state": "unknown"}, "not a dict", {"state": "maybe"}):
            with self.subTest(answer=answer):
                world = World(sender_answers=[answer])
                paid = world.accept(payment())
                self.assertEqual(("unknown", False, 1, False),
                                 (paid["delivery"]["state"], paid["delivery"]["delivered"],
                                  paid["delivery"]["attempts"], paid["delivery"].get("resent", False)))
                receipt_id = paid["delivery"]["receipt_ref"]
                self.assertEqual("unknown", world.store.get("client-a", delivery.KIND_DELIVERY, receipt_id)["body"]["state"])
                world.now.forward(3600)
                self.assertEqual([], delivery.retry_due_deliveries(world.store, "client-a", now=world.now,
                                                                   sender=world.sender, authority=world.authority,
                                                                   approval_refs=world.approval_refs))
                again = delivery.retry_delivery(world.store, "client-a", receipt_id, now=world.now,
                                                sender=world.sender, authority=world.authority,
                                                approval_refs=world.approval_refs)
                self.assertEqual(("unknown", False), (again["state"], again["resent"]))
                self.assertEqual(1, len(world.sender.calls), "an unanswered send is never repeated blindly")

    def test_an_error_that_looks_like_a_secret_is_hidden_before_it_is_persisted(self):
        world = World(sender_answers=[{"state": "failed", "error": "Bearer supersecretvalue123"}])
        paid = world.accept(payment())
        receipt = world.store.get("client-a", delivery.KIND_DELIVERY, paid["delivery"]["receipt_ref"])["body"]
        self.assertEqual("[hidden]", receipt["last_error"])
        self.assertNotIn("supersecretvalue123", str(receipt))
        self.assertEqual("[hidden]", paid["delivery"]["reason"])

    def test_a_second_different_integration_for_the_source_is_refused(self):
        world = World()
        world.accept(payment())
        other = world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                                     provider_payment_id="pay-2", contact_id="contact-2"),
                             transport=dict(INTEGRATION))
        self.assertEqual(("conflict", False), (other["delivery"]["state"], other["delivery"]["delivered"]))
        self.assertEqual(1, len(world.sender.calls))
        receipt = world.store.get("client-a", delivery.KIND_DELIVERY, other["delivery"]["receipt_ref"])["body"]
        self.assertEqual("conflict", receipt["state"])
        self.assertIn("one integration per source", receipt["last_error"])


class TestReconciliationSource(unittest.TestCase):
    def test_the_payments_source_registers_with_daily_reconciliation(self):
        world = World()
        recon = stand_ins.ReconciliationStandIn()
        self.assertEqual("payments", ledger.register_source(recon, world.store, now=world.now))
        world.accept(payment())
        period = {"start": "2026-12-22T00:00:00Z", "end": "2026-12-23T00:00:00Z"}
        reading = records.check_shape("source_reading", ledger.payment_reading(world.store, "client-a", "run-a",
                                                                              period, now=world.now))
        self.assertEqual(("2026-12-22T14:30:00Z", 1, ["txn-1"], False),
                         (reading["read_at"], reading["total"], reading["ids"], reading["given_by_owner"]))
        self.assertIsNone(reading["spend"])
        answer = records.check_shape("reconciliation", recon.reconcile("client-a", "run-a", period))
        self.assertTrue(answer["trusted"])
        self.assertEqual([{"name": "payments", "state": "fresh", "read_at": "2026-12-22T14:30:00Z",
                           "total": 1, "spend": None, "given_by_owner": False}], answer["sources"])
        self.assertEqual([], answer["gaps"])
        before = {"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z"}
        self.assertIsNone(ledger.payment_reading(world.store, "client-a", "run-a", before, now=world.now))
        self.assertFalse(recon.reconcile("client-a", "run-a", before)["trusted"], "nothing counted is not zero")

    def test_only_live_transactions_count_once_and_refunds_keep_the_count(self):
        world = World()
        recon = stand_ins.ReconciliationStandIn()
        ledger.register_source(recon, world.store, now=world.now)
        world.accept(payment())
        world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                             provider_payment_id="pay-2", contact_id="contact-2"))
        world.accept(payment(event_id="evt-dup", provider_payment_id="pay-1"))
        world.accept(payment(event_id="evt-syn", transaction_id="txn-syn", order_id="order-syn",
                             provider_payment_id="pay-syn", contact_id="synthetic-contact-1",
                             environment="test", synthetic=True))
        world.accept(payment(event_id="evt-3", transaction_id="txn-3", order_id="order-3",
                             provider_payment_id="pay-3", contact_id="contact-3"))
        world.accept(refund())
        period = {"start": "2026-12-22T00:00:00Z", "end": "2026-12-23T00:00:00Z"}
        reading = ledger.payment_reading(world.store, "client-a", "run-a", period, now=world.now)
        self.assertEqual((3, ["txn-1", "txn-2", "txn-3"]), (reading["total"], reading["ids"]))
        answer = recon.reconcile("client-a", "run-a", period)
        self.assertTrue(answer["trusted"])
        self.assertEqual(3, answer["sources"][0]["total"])
        self.assertEqual({"USD": {"transactions": 3, "paid_minor": 15000, "refunded_minor": 2000, "net_minor": 13000}},
                         ledger.totals(world.store, "client-a", "run-a"))


if __name__ == "__main__":
    unittest.main()
