"""F30-A1: amount, currency, refund updates, duplicate payment, opt-out priority, webhook replay and loop prevention."""
import json
import unittest

from ufa.core.contracts import interfaces, records
from ufa.journeys.payments import common, ledger
from f30_kit import ALLOWED, INTEGRATION, N8N, World, opt_out, payment, refund


def txn_record(client="client-a", location="location-a", transaction="txn-1"):
    return common.transaction_record_id(client, location, transaction)


class TestAmountAndCurrency(unittest.TestCase):
    def test_a_successful_payment_is_reconciled_by_transaction_with_amount_and_currency(self):
        world = World()
        outcome = world.accept(payment(), expected_amount={"amount_minor": 5000, "currency": "USD"},
                               expected_currency="USD")
        self.assertEqual(("paid", 5000, 0, 5000, "USD"),
                         (outcome["state"], outcome["paid_minor"], outcome["refunded_minor"],
                          outcome["net_minor"], outcome["currency"]))
        record = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual(("txn-1", "USD", 5000, 0, 5000, "paid", "evt-1"),
                         (record["body"]["transaction_id"], record["body"]["currency"], record["body"]["paid_minor"],
                          record["body"]["refunded_minor"], record["body"]["net_minor"], record["body"]["status"],
                          record["body"]["verified_by"]["event_id"]))
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 0, "net_minor": 5000}},
                         ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual(["evt-1"], [call["verified_from"]["event_id"] for call in world.sender.calls])
        self.assertTrue(world.sender.calls[0]["verified"])

    def test_money_must_be_whole_positive_minor_units_in_a_real_currency(self):
        bad_amounts = [0, -1, 5000.5, "5000", True, None, {"amount_minor": 5000},
                       {"amount_minor": 0, "currency": "USD"}, {"amount_minor": -1, "currency": "USD"},
                       {"amount_minor": 5000, "currency": "usd"}, {"amount_minor": 5000, "currency": "US"},
                       {"amount_minor": 5000, "currency": "USD", "note": "extra"}]
        for bad in bad_amounts:
            with self.subTest(amount=bad):
                world = World()
                with self.assertRaises(common.PaymentRefused):
                    world.accept(payment(amount=bad))
                self.assertEqual([], world.records(ledger.KIND_TRANSACTION))
                self.assertEqual({}, ledger.totals(world.store, "client-a", "run-a"))
                self.assertEqual([], world.sender.calls)
        world = World()
        for bad in (payment(status="failed"), payment(event_type="thank_you_view"),
                    payment(event_type="payment", amount=None)):
            with self.subTest(event=bad.get("event_type"), status=bad.get("status")):
                with self.assertRaises(common.PaymentRefused):
                    world.accept(bad)
        self.assertEqual([], world.records(ledger.KIND_TRANSACTION))

    def test_a_mismatched_expected_amount_is_held_for_reconciliation_not_counted(self):
        world = World()
        outcome = world.accept(payment(), expected_amount={"amount_minor": 4000, "currency": "USD"})
        self.assertEqual(("held", "amount_mismatch"), (outcome["state"], outcome["hold_reason"]))
        self.assertEqual([], world.records(ledger.KIND_TRANSACTION))
        self.assertEqual({}, ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual([], world.sender.calls)
        failed = world.records(ledger.KIND_FAILED)[0]["body"]
        self.assertEqual(("open", "amount_mismatch", 1, 3),
                         (failed["state"], failed["reason"], failed["attempts"], failed["max_attempts"]))
        self.assertEqual("2026-12-22T14:35:00Z", failed["next_attempt_at"])

    def test_currency_is_confirmed_and_never_converted(self):
        world = World()
        outcome = world.accept(payment(), expected_currency="EUR")
        self.assertEqual(("held", "currency_mismatch"), (outcome["state"], outcome["hold_reason"]))
        self.assertEqual([], world.records(ledger.KIND_TRANSACTION))
        self.assertEqual("currency_mismatch", world.records(ledger.KIND_FAILED)[0]["body"]["reason"])
        with self.assertRaises(common.PaymentRefused):
            world.accept(payment(event_id="evt-x"), expected_currency="dollars")
        other = World()
        other.accept(payment())
        mismatch = other.accept(refund(event_id="evt-r-eur", amount={"amount_minor": 2000, "currency": "EUR"}))
        self.assertEqual(("held", "currency_mismatch"), (mismatch["state"], mismatch["hold_reason"]))
        body = other.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())["body"]
        self.assertEqual((5000, 0, 5000, 1), (body["paid_minor"], body["refunded_minor"], body["net_minor"],
                                              other.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())["revision"]))
        self.assertEqual(1, len(other.sender.calls), "only the verified sale was delivered")

    def test_a_held_receipt_is_bounded_to_three_attempts_and_then_unresolved(self):
        world = World()
        world.accept(payment(), expected_amount={"amount_minor": 4000, "currency": "USD"})

        def reconcile():
            return ledger.reconcile_failed(world.store, "client-a", now=world.now, suppression=world.suppression,
                                           skill44=world.skill44, authority=world.authority,
                                           approval_refs=world.approval_refs, sender=world.sender,
                                           transport=world.transport)
        self.assertEqual("not due yet", reconcile()[0]["reason"])
        world.now.forward(301)
        second = reconcile()[0]
        self.assertEqual(("open", 2, False), (second["state"], second["attempts"], second["resolved"]))
        world.now.forward(601)
        third = reconcile()[0]
        self.assertEqual(("unresolved", 3, False), (third["state"], third["attempts"], third["resolved"]))
        world.now.forward(1000)
        self.assertEqual([], reconcile(), "an unresolved receipt is never tried again")
        failed = world.records(ledger.KIND_FAILED)[0]["body"]
        self.assertEqual(("unresolved", 3), (failed["state"], failed["attempts"]))
        self.assertEqual([], world.records(ledger.KIND_TRANSACTION))
        self.assertEqual([], world.sender.calls)


class TestRefunds(unittest.TestCase):
    def test_partial_and_full_refunds_update_the_one_transaction_and_keep_old_revisions(self):
        world = World()
        world.accept(payment())
        partial = world.accept(refund())
        self.assertEqual(("partially_refunded", 2000, 3000, 2),
                         (partial["state"], partial["refunded_minor"], partial["net_minor"],
                          partial["transaction_revision"]))
        first = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(), revision=1)["body"]
        self.assertEqual(("paid", 0, 5000), (first["status"], first["refunded_minor"], first["net_minor"]))
        rest = world.accept(refund(event_id="evt-r2", provider_refund_id="ref-2",
                                   amount={"amount_minor": 3000, "currency": "USD"},
                                   occurred_at="2026-12-23T11:00:00Z"))
        self.assertEqual(("refunded", 5000, 0, 3),
                         (rest["state"], rest["refunded_minor"], rest["net_minor"], rest["transaction_revision"]))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual(("refunded", 5000, 5000, 0), (latest["body"]["status"], latest["body"]["refunded_minor"],
                                                       latest["body"]["paid_minor"], latest["body"]["net_minor"]))
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 5000, "net_minor": 0}},
                         ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual(["sale", "refund", "refund"], [call["event_type"] for call in world.sender.calls])

    def test_a_refund_cannot_exceed_what_was_paid_or_repeat(self):
        world = World()
        world.accept(payment())
        too_big = world.accept(refund(event_id="evt-r-big", amount={"amount_minor": 6000, "currency": "USD"}))
        self.assertEqual(("held", "refund_exceeds_paid"), (too_big["state"], too_big["hold_reason"]))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((0, 5000, 1), (latest["body"]["refunded_minor"], latest["body"]["net_minor"], latest["revision"]))
        self.assertEqual("refund_exceeds_paid", world.records(ledger.KIND_FAILED)[0]["body"]["reason"])
        first = world.accept(refund(event_id="evt-r1", provider_refund_id="ref-1",
                                    amount={"amount_minor": 1000, "currency": "USD"}))
        self.assertEqual("partially_refunded", first["state"])
        repeat = world.accept(refund(event_id="evt-r-repeat", provider_refund_id="ref-1",
                                     amount={"amount_minor": 1000, "currency": "USD"}))
        self.assertEqual(("duplicate_refund_held", False), (repeat["state"], repeat["counted"]))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((1000, 4000, 2), (latest["body"]["refunded_minor"], latest["body"]["net_minor"], latest["revision"]))
        self.assertIsNone(world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(), revision=3))
        self.assertEqual(["sale", "refund"], [call["event_type"] for call in world.sender.calls])

    def test_a_refund_before_its_payment_is_kept_as_a_failed_receipt_and_applied_when_the_payment_arrives(self):
        world = World()
        early = world.accept(refund(event_id="evt-r1"))
        self.assertEqual(("unmatched", "unmatched_refund"), (early["state"], early["hold_reason"]))
        self.assertEqual([], world.records(ledger.KIND_TRANSACTION))
        self.assertEqual("unmatched_refund", world.records(ledger.KIND_FAILED)[0]["body"]["reason"])
        world.accept(payment())
        world.now.forward(301)
        results = ledger.reconcile_failed(world.store, "client-a", now=world.now, suppression=world.suppression,
                                          skill44=world.skill44, authority=world.authority,
                                          approval_refs=world.approval_refs, sender=world.sender,
                                          transport=world.transport)
        self.assertEqual(1, len(results))
        self.assertTrue(results[0]["resolved"])
        self.assertEqual(("partially_refunded", 2000, 3000),
                         (results[0]["outcome"]["state"], results[0]["outcome"]["refunded_minor"],
                          results[0]["outcome"]["net_minor"]))
        failed = world.records(ledger.KIND_FAILED)[0]["body"]
        self.assertEqual(("resolved", 2), (failed["state"], failed["attempts"]))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())["body"]
        self.assertEqual(("partially_refunded", 2000, 3000), (latest["status"], latest["refunded_minor"], latest["net_minor"]))
        receipt_id = common.webhook_receipt_id("client-a", "location-a", "convert_and_flow", "evt-r1")
        self.assertEqual("partially_refunded", world.store.get("client-a", ledger.KIND_WEBHOOK, receipt_id)["body"]["state"])
        self.assertEqual([("sale", 5000), ("refund", 2000)],
                         [(call["event_type"], call["amount_minor"]) for call in world.sender.calls])

    def test_a_late_refund_updates_history_and_a_replayed_payment_answers_its_first_outcome(self):
        world = World()
        first = world.accept(payment())
        world.accept(refund())
        replay = world.accept(payment())
        self.assertEqual(first, replay)
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual(("partially_refunded", 2000, 3000, 2),
                         (latest["body"]["status"], latest["body"]["refunded_minor"],
                          latest["body"]["net_minor"], latest["revision"]))
        self.assertEqual(["sale", "refund"], [call["event_type"] for call in world.sender.calls])


class TestDuplicatePayment(unittest.TestCase):
    def test_a_duplicate_payment_is_held_and_counted_once(self):
        world = World()
        world.accept(payment())
        twice = world.accept(payment(event_id="evt-dup", provider_payment_id="pay-1"))
        self.assertEqual(("duplicate_held", False, "txn-1", "evt-1"),
                         (twice["state"], twice["counted"], twice["transaction_ref"], twice["duplicate_of_event"]))
        self.assertEqual("this transaction is already paid; the duplicate payment is held and counted once",
                         twice["reason"])
        self.assertEqual(1, len(world.records(ledger.KIND_DUPLICATE)))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((5000, 0, 5000, 1, 2),
                         (latest["body"]["paid_minor"], latest["body"]["refunded_minor"], latest["body"]["net_minor"],
                          latest["body"]["held_duplicate_count"], latest["revision"]))
        self.assertEqual(0, world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(), revision=1)["body"]["held_duplicate_count"])
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 0, "net_minor": 5000}},
                         ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual(1, len(world.sender.calls))
        self.assertEqual(1, len(world.skill44.handled))

    def test_a_second_transaction_for_the_same_order_is_held_as_a_duplicate_payment(self):
        world = World()
        world.accept(payment())
        other = world.accept(payment(event_id="evt-2", transaction_id="txn-2", provider_payment_id="pay-2"))
        self.assertEqual(("duplicate_held", "txn-1", False),
                         (other["state"], other["transaction_ref"], other["counted"]))
        self.assertIsNone(world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(transaction="txn-2")))
        self.assertEqual(1, ledger.totals(world.store, "client-a", "run-a")["USD"]["transactions"])
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 0, "net_minor": 5000}},
                         ledger.totals(world.store, "client-a", "run-a"))
        self.assertEqual(1, len(world.sender.calls))

    def test_a_second_transaction_with_the_same_provider_payment_is_held_as_a_duplicate_payment(self):
        world = World()
        world.accept(payment())
        other = world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                                     provider_payment_id="pay-1"))
        self.assertEqual(("duplicate_held", "txn-1", False),
                         (other["state"], other["transaction_ref"], other["counted"]))
        self.assertIsNone(world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(transaction="txn-2")))
        self.assertEqual(1, ledger.totals(world.store, "client-a", "run-a")["USD"]["transactions"])
        self.assertEqual(1, len(world.sender.calls))


class TestOptOutPriority(unittest.TestCase):
    def test_opt_out_priority_beats_a_completed_payment_and_blocks_the_customer_message(self):
        world = World()
        opted = world.accept(opt_out())
        self.assertEqual(("opted_out", False, False), (opted["state"], opted["customer_message"], opted["delivered"]))
        self.assertEqual("contact-1", world.records(ledger.KIND_OPT_OUT)[0]["body"]["contact_ref"])
        self.assertEqual(opted, world.accept(opt_out()), "a replayed opt-out is answered once")
        with self.assertRaises(interfaces.Conflict):
            world.accept(opt_out(reason="changed content"))
        self.assertEqual([], world.sender.calls)
        paid = world.accept(payment())
        self.assertEqual(("opt_out", True, False, "already_opted_out"),
                         (paid["follow_up"]["priority"], paid["follow_up"]["suppressed"],
                          paid["follow_up"]["applied"], paid["follow_up"]["application"]))
        self.assertFalse(paid["follow_up"]["customer_contact_allowed"])
        self.assertEqual(("blocked", False, "opt_out"),
                         (paid["delivery"]["state"], paid["delivery"]["delivered"], paid["delivery"]["priority"]))
        self.assertEqual(([], []), (world.skill44.handled, world.sender.calls))
        follow = world.records("payment_followup")
        self.assertEqual(1, len(follow))
        self.assertEqual(("opt_out", True, False, "already_opted_out"),
                         (follow[0]["body"]["priority"], follow[0]["body"]["suppressed"],
                          follow[0]["body"]["applied"], follow[0]["body"]["application"]))
        self.assertFalse(paid["delivered"])
        self.assertEqual({"USD": {"transactions": 1, "paid_minor": 5000, "refunded_minor": 0, "net_minor": 5000}},
                         ledger.totals(world.store, "client-a", "run-a"), "the payment itself is still reconciled")

    def test_a_suppression_exclusion_comes_after_opt_out_and_before_completion(self):
        world = World(suppression_answer={"excluded": True, "reason": "No consent for messages."})
        paid = world.accept(payment())
        self.assertEqual(("suppression", True, False, "already_suppressed"),
                         (paid["follow_up"]["priority"], paid["follow_up"]["excluded"],
                          paid["follow_up"]["applied"], paid["follow_up"]["application"]))
        self.assertEqual("blocked", paid["delivery"]["state"])
        self.assertEqual([], world.sender.calls)
        world.accept(opt_out())
        world.now.forward(60)
        second = world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                                      provider_payment_id="pay-2", contact_id="contact-2"))
        self.assertEqual("suppression", second["follow_up"]["priority"])
        world.accept(opt_out(event_id="evt-o2", contact_id="contact-2"))
        third = world.accept(payment(event_id="evt-3", transaction_id="txn-3", order_id="order-3",
                                     provider_payment_id="pay-3", contact_id="contact-2"))
        self.assertEqual("opt_out", third["follow_up"]["priority"])

    def test_unknown_consent_stops_everything_without_a_tag_or_a_delivery(self):
        for answer in (None, {"excluded": None, "reason": "Consent is not known."},
                       {"excluded": "maybe"}, {"excluded": False}, RuntimeError("suppression down")):
            with self.subTest(answer=answer):
                world = World(suppression_answer=answer)
                paid = world.accept(payment())
                self.assertEqual(("unknown_consent", None, True, False, "do_not_send"),
                                 (paid["follow_up"]["priority"], paid["follow_up"]["excluded"],
                                  paid["follow_up"]["stop_sending"], paid["follow_up"]["applied"],
                                  paid["follow_up"]["application"]))
                self.assertEqual(("blocked", False), (paid["delivery"]["state"], paid["delivery"]["delivered"]))
                self.assertEqual([], world.skill44.handled)
                self.assertEqual([], world.sender.calls)

    def test_only_allowed_consent_with_a_completed_payment_suppresses_and_tags_the_contact(self):
        world = World()
        paid = world.accept(payment())
        self.assertEqual(("complete", True, True, "tagged", common.SUPPRESSION_TAG),
                         (paid["follow_up"]["priority"], paid["follow_up"]["suppressed"],
                          paid["follow_up"]["applied"], paid["follow_up"]["application"], paid["follow_up"]["tag"]))
        self.assertEqual(1, len(world.skill44.handled))
        command = world.skill44.handled[0]
        self.assertEqual(("records.write", "contact_tag", "contact-1", [common.SUPPRESSION_TAG]),
                         (command["action"], command["inputs"]["what"], command["inputs"]["values"]["contact_id"],
                          command["inputs"]["values"]["tags"]))
        self.assertEqual(("complete", True, "tagged"),
                         (world.records("payment_followup")[0]["body"]["priority"],
                          world.records("payment_followup")[0]["body"]["applied"],
                          world.records("payment_followup")[0]["body"]["application"]))
        self.assertEqual(("delivered", True), (paid["delivery"]["state"], paid["delivery"]["delivered"]))
        self.assertEqual(1, len(world.sender.calls))


class TestWebhookReplayAndLoop(unittest.TestCase):
    def test_a_replayed_webhook_answers_the_first_outcome_and_never_applies_twice(self):
        world = World()
        first = world.accept(payment())
        again = world.accept(payment())
        self.assertEqual(first, again)
        self.assertEqual((1, 1, 1), (len(world.records(ledger.KIND_TRANSACTION)), len(world.sender.calls),
                                     len(world.skill44.handled)))
        self.assertIsNone(world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record(), revision=2))
        r_first = world.accept(refund())
        r_again = world.accept(refund())
        self.assertEqual(r_first, r_again)
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((2000, 3000, 2), (latest["body"]["refunded_minor"], latest["body"]["net_minor"], latest["revision"]))
        self.assertEqual(["sale", "refund"], [call["event_type"] for call in world.sender.calls])

    def test_the_same_event_id_with_changed_content_is_a_conflict(self):
        world = World()
        world.accept(payment())
        with self.assertRaises(interfaces.Conflict):
            world.accept(payment(amount={"amount_minor": 6000, "currency": "USD"}))
        latest = world.store.get("client-a", ledger.KIND_TRANSACTION, txn_record())
        self.assertEqual((5000, 5000), (latest["body"]["paid_minor"], latest["body"]["net_minor"]))
        self.assertEqual(1, len(world.sender.calls))

    def test_the_engines_own_delivery_echoing_back_is_ignored_and_never_loops(self):
        world = World()
        world.accept(payment())
        delivered = world.sender.calls[0]
        echo = world.accept(delivered)
        self.assertEqual(("ignored_loop", False, False),
                         (echo["state"], echo["delivered"], echo["customer_message"]))
        self.assertEqual((1, 1, 1), (len(world.sender.calls), len(world.skill44.handled),
                                     len(world.records(ledger.KIND_TRANSACTION))))
        self.assertEqual(echo, world.accept(delivered), "a replay of the echo is the same ignored answer")
        changed_id = dict(delivered, event_id="ufa-pay-another")
        self.assertEqual("ignored_loop", world.accept(changed_id)["state"])
        stripped = dict(delivered, origin=None, event_id="evt-new")
        stripped.pop("origin")
        self.assertEqual("ignored_loop", world.accept(stripped)["state"], "the loop key alone marks it")
        self.assertEqual(1, len(world.sender.calls))
        self.assertEqual(1, len(world.skill44.handled))
        receipt = world.records(ledger.KIND_WEBHOOK)
        self.assertTrue(any(record["body"]["state"] == "ignored_loop" for record in receipt))

    def test_only_one_integration_delivers_for_the_source(self):
        world = World()
        world.accept(payment())
        other = world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                                     provider_payment_id="pay-2", contact_id="contact-2"),
                             transport=dict(INTEGRATION))
        self.assertEqual(("conflict", False), (other["delivery"]["state"], other["delivery"]["delivered"]))
        self.assertEqual(1, len(world.sender.calls), "the second integration never sends")
        third = world.accept(payment(event_id="evt-3", transaction_id="txn-3", order_id="order-3",
                                     provider_payment_id="pay-3", contact_id="contact-3"))
        self.assertEqual(("delivered", True), (third["delivery"]["state"], third["delivery"]["delivered"]))
        self.assertEqual(2, len(world.sender.calls))


class TestClientScope(unittest.TestCase):
    def test_every_read_and_write_names_its_client_and_stays_inside_it(self):
        world = World()
        for call in (
                lambda: world.accept(payment(client_id="")),
                lambda: world.accept(payment(client_id=None)),
                lambda: ledger.totals(world.store, "", "run-a"),
                lambda: ledger.payment_reading(world.store, "", "run-a", None, now=world.now),
                lambda: ledger.reconcile_failed(world.store, "", now=world.now),
                lambda: ledger.record_opt_out(world.store, client_id="", workspace_id="workspace-a",
                                              location_id="location-a", run_id="run-a", contact_id="contact-1", now=world.now)):
            with self.assertRaises(interfaces.NoClient):
                call()
        world.accept(payment())
        world.plant_approval(approval_id="approval-b", client_id="client-b", run_id="run-b")
        theirs = world.accept(
            payment(client_id="client-b", run_id="run-b"), approval_refs=["approval-b"])
        self.assertEqual("paid", theirs["state"])
        self.assertEqual(["txn-1"], ledger.payment_reading(world.store, "client-a", "run-a", None, now=world.now)["ids"])
        self.assertEqual(["txn-1"], ledger.payment_reading(world.store, "client-b", "run-b", None, now=world.now)["ids"])
        self.assertEqual({}, ledger.totals(world.store, "client-a", "run-b"))
        self.assertEqual(1, ledger.totals(world.store, "client-a", "run-a")["USD"]["transactions"])


if __name__ == "__main__":
    unittest.main()
