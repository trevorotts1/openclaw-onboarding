"""F30 suppression: opt-out priority, F20's answer, the tag write through Skill 44 and the owner's yes."""
import unittest

from ufa.core.contracts import interfaces, records, stand_ins
from ufa.journeys.payments import common, delivery, ledger, suppression
from f30_kit import ALLOWED, World, opt_out, payment, refund

DECISION_FIELDS = ("excluded", "stop_sending", "priority", "customer_contact_allowed")


def decision(world, **more):
    args = dict(client_id="client-a", location_id="location-a", contact_id="contact-1", complete=True)
    args.update(more)
    return suppression.decide_follow_up(world.store, world.suppression, **args)


class TestPrecedence(unittest.TestCase):
    def test_opt_out_then_suppression_then_unknown_then_complete_then_none(self):
        allowed = World()
        complete = decision(allowed)
        self.assertEqual((True, True, "complete", True),
                         tuple(complete[field] for field in DECISION_FIELDS))
        self.assertEqual((False, False, "none", True),
                         tuple(decision(allowed, complete=False)[field] for field in DECISION_FIELDS))
        excluded = World(suppression_answer={"excluded": True, "reason": "No consent for messages."})
        found = decision(excluded)
        self.assertEqual((True, True, "suppression", False), tuple(found[field] for field in DECISION_FIELDS))
        self.assertEqual("No consent for messages.", found["reason"])
        for answer in (None, {"excluded": None, "reason": "Consent is unknown."}, {"excluded": "maybe"},
                       {"excluded": False}, RuntimeError("suppression down")):
            with self.subTest(answer=answer):
                unknown = decision(World(suppression_answer=answer))
                self.assertEqual((None, True, "unknown_consent", False),
                                 tuple(unknown[field] for field in DECISION_FIELDS))
        for answer in (ALLOWED, {"excluded": True, "reason": "Suppressed."}, None):
            with self.subTest(opt_out_beats=answer):
                world = World(suppression_answer=answer)
                world.accept(opt_out())
                for complete in (True, False):
                    found = decision(world, complete=complete)
                    self.assertEqual((True, True, "opt_out", False),
                                     tuple(found[field] for field in DECISION_FIELDS))
                    self.assertIn("opt-out outranks", found["reason"])

    def test_f20s_frozen_suppression_stand_in_answers_the_interface(self):
        world = World()
        module = stand_ins.ModuleStandIn("suppression", now=world.now)
        found = suppression.decide_follow_up(world.store, module, client_id="client-a", location_id="location-a",
                                             contact_id="contact-1", complete=True)
        self.assertEqual(("complete", True, "the payment is complete, so the follow-up is suppressed"),
                         (found["priority"], found["excluded"], found["reason"]))
        theirs = suppression.decide_follow_up(world.store, module, client_id="client-b", location_id="location-a",
                                              contact_id="contact-1", complete=True)
        self.assertEqual("unknown_consent", theirs["priority"], "another client's consent is not this client's")
        with self.assertRaises(interfaces.NoClient):
            suppression.decide_follow_up(world.store, module, client_id="", location_id="location-a",
                                         contact_id="contact-1", complete=True)


class TestApplyTag(unittest.TestCase):
    def test_a_completed_live_payment_tags_the_contact_through_a_valid_records_write_command(self):
        world = World()
        paid = world.accept(payment())
        self.assertEqual(1, len(world.skill44.handled))
        command = world.skill44.handled[0]
        self.assertEqual(command, records.check("command", command))
        self.assertEqual(("records.write", "campaign", "run-a", "ufa-payments", ["approval-1"]),
                         (command["action"], command["target"]["kind"], command["target"]["id"],
                          command["principal"]["id"], command["approval_refs"]))
        self.assertEqual({"what": "contact_tag",
                          "values": {"contact_id": "contact-1", "tags": [common.SUPPRESSION_TAG]}},
                         command["inputs"])
        follow = world.records("payment_followup")
        self.assertEqual(1, len(follow))
        self.assertEqual(("complete", True, True, "tagged", common.SUPPRESSION_TAG, "txn-1", 1),
                         (follow[0]["body"]["priority"], follow[0]["body"]["suppressed"],
                          follow[0]["body"]["applied"], follow[0]["body"]["application"], follow[0]["body"]["tag"],
                          follow[0]["body"]["transaction_ref"], follow[0]["revision"]))
        self.assertEqual({"state": "done", "failure_code": None}, follow[0]["body"]["skill44"])
        self.assertTrue(paid["follow_up"]["applied"])

    def test_a_second_completed_payment_keeps_the_follow_up_history_on_a_new_revision(self):
        world = World()
        world.accept(payment())
        world.accept(payment(event_id="evt-2", transaction_id="txn-2", order_id="order-2",
                             provider_payment_id="pay-2", contact_id="contact-1"))
        record_id = common.follow_up_record_id("client-a", "location-a", "run-a", "contact-1")
        self.assertEqual(2, world.store.get("client-a", "payment_followup", record_id)["revision"])
        self.assertEqual("txn-1", world.store.get("client-a", "payment_followup", record_id, revision=1)["body"]["transaction_ref"])
        self.assertEqual(2, len(world.skill44.handled))

    def test_without_the_owners_current_yes_no_tag_is_written_and_follow_up_says_so(self):
        for world, said in ((World(approved=False), "no approval"), (World(expires_at="2026-12-22T14:29:00Z"), "run out")):
            with self.subTest(said=said):
                paid = world.accept(payment())
                self.assertEqual(("complete", True, False, "not_authorized"),
                                 (paid["follow_up"]["priority"], paid["follow_up"]["suppressed"],
                                  paid["follow_up"]["applied"], paid["follow_up"]["application"]))
                self.assertIn(said, paid["follow_up"]["reason"])
                self.assertEqual([], world.skill44.handled)
                self.assertEqual("not_authorized", paid["delivery"]["state"])
                self.assertEqual([], world.sender.calls)
        changed = World()
        changed.plant_approval(status="changes_requested")
        paid = changed.accept(payment())
        self.assertEqual(("not_authorized", False), (paid["follow_up"]["application"], paid["follow_up"]["applied"]))
        self.assertEqual([], changed.skill44.handled)

    def test_skill44_refusing_or_not_answering_leaves_the_tag_unapplied_and_the_suppression_recorded(self):
        for world_name, applied_as in (("refuses", "provider_refused"), ("no_answer", "unknown_outcome")):
            with self.subTest(world=world_name):
                world = World()
                world.skill44 = stand_ins.ModuleStandIn("skill44", now=world.now, world=world_name)
                paid = world.accept(payment())
                self.assertEqual(("complete", True, False, applied_as),
                                 (paid["follow_up"]["priority"], paid["follow_up"]["suppressed"],
                                  paid["follow_up"]["applied"], paid["follow_up"]["application"]))
                follow = world.records("payment_followup")[0]["body"]
                self.assertEqual((False, applied_as), (follow["applied"], follow["application"]))
                self.assertEqual({"refuses": "failed", "no_answer": "unknown"}[world_name], follow["skill44"]["state"])

    def test_an_opt_out_or_exclusion_writes_no_tag_and_a_later_refund_honours_the_opt_out(self):
        world = World()
        world.accept(payment())
        self.assertEqual(1, len(world.skill44.handled))
        world.accept(opt_out())
        back = world.accept(refund())
        self.assertEqual(("opt_out", True, False), (back["follow_up"]["priority"], back["follow_up"]["excluded"],
                                                    back["follow_up"]["customer_contact_allowed"]))
        self.assertEqual((True, "tagged"), (back["follow_up"]["applied"], back["follow_up"]["application"]),
                         "the tag applied on the sale is remembered")
        self.assertEqual(("blocked", "opt_out"), (back["delivery"]["state"], back["delivery"]["priority"]))
        self.assertEqual(1, len(world.skill44.handled), "a refund never tags the contact again")
        self.assertEqual(1, len(world.sender.calls), "an opted-out contact gets no outbound delivery")
        self.assertEqual(("partially_refunded", 2000, 3000),
                         (back["state"], back["refunded_minor"], back["net_minor"]))


if __name__ == "__main__":
    unittest.main()
