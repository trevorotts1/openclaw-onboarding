"""STOP-FIX section 4: the link from the signed inbound text and its hold to the CRM switch."""
import time
import unittest
from unittest.mock import patch
from urllib.error import URLError

import receiver
from crm import dnd, inbound
from crm.highlevel import ProviderRejected
from test_stop_enforce import StopBase


class Native(StopBase):
    external = None

    def test_r1_native_holds_and_sets_the_switch(self):
        self.text("STOP")
        receiver.stop_once()
        self.assertEqual((self.held(), self.state(), self.sms()["status"]), (True, ["done"], "active"))
        self.assertFalse(self.dispatch(self.text("ABCD-A-TEST234567 tell me more")))

    def test_a_held_contact_is_blocked_in_the_crm_too(self):
        self.text("please remove me")
        self.assertEqual((self.held(), self.blocked(), self.state()), (False, True, ["pending"]))
        receiver.stop_once()
        self.assertEqual((self.state(), self.sms()["status"]), (["done"], "active"))

    def blocked(self):
        with receiver.closing(receiver.database()) as db:
            return inbound.blocked(db, "lab", "lead")


class External(StopBase):
    blocked = Native.blocked
    def setUp(self):
        super().setUp()
        self.posted, self.reply = [], {"accepted": True}

        def post(action, data, signed=False, **_):
            self.posted.append((action, data))
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

        patcher = patch("provider_feed.post", post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_r2_stop_holds_the_contact_and_turns_the_switch_on(self):
        self.text("STOP")
        self.assertEqual((self.held(), self.state()), (True, ["pending"]))
        receiver.stop_once()
        self.assertEqual((self.state(), self.sms()["status"]), (["done"], "active"))
        self.assertFalse(self.dispatch(self.text("ABCD-A-TEST234567 tell me more")))

    def start(self, contact="lead", word="START"):
        self.text(word, contact, at=time.time() + 1)
        receiver.stop_once()  # the switch
        receiver.stop_once()  # Command Center

    def stopped(self):
        self.text("STOP")
        receiver.stop_once()

    def test_start_and_unstop_release_the_customers_own_stop_after_the_read_back(self):
        for word in ("START", " Unstop "):
            with self.subTest(word=word):
                self.stopped()
                self.text(word, at=time.time() + 1)
                self.assertEqual((self.held(), self.state(), self.sms()["status"]), (True, ["release"], "active"))
                # no reply to the START
                self.assertEqual(self.rows("SELECT state FROM webhook ORDER BY rowid DESC LIMIT 1"), [("record-only",)])
                receiver.stop_once()
                self.assertEqual((self.held(), self.state(), self.sms()["status"]), (False, ["optin"], "inactive"))
                receiver.stop_once()
                self.assertEqual(self.state(), [])
                self.assertTrue(self.dispatch(self.text("ABCD-A-TEST234567 tell me more")))
                self.stopped()  # a later STOP blocks again
                self.assertEqual((self.held(), self.sms()["status"]), (True, "active"))

    def test_other_words_other_people_or_an_old_start_release_nothing(self):
        self.text("START", "other")
        self.assertEqual(self.crm.calls, [])
        self.stopped()
        for body in ("start monday", "can I start?"):
            self.text(body)
        self.start("other")
        self.text("START", at=time.time() - 3600)  # a redelivered old text
        self.assertEqual((self.held(), self.state()), (True, ["done"]))

    def test_a_stop_a_person_made_or_nobody_knows_the_source_of_stays(self):
        def person():
            with receiver.closing(receiver.database()) as db, db:
                inbound.record_opt_out(db, "lab", "lead")

        def older():
            with receiver.closing(receiver.database()) as db, db:
                db.execute("UPDATE opt_out SET source=NULL")

        def crm_status_only():
            event = {"locationId": "lab", "contactId": "lead", "body": "hello", "status": "opt_out",
                     "messageId": "s1", "conversationId": "thread-lead", "to": "+12025550100",
                     "direction": "inbound", "type": "InboundMessage", "messageType": "SMS"}
            with patch.object(receiver, "verified_event", return_value=(event, "synthetic")):
                receiver.enqueue(b"synthetic", "signature", "lab")

        for name, steps in (("person confirmed", (self.stopped, person)), ("older record", (self.stopped, older)),
                            ("CRM status only", (crm_status_only,)), ("person first", (person, self.stopped))):
            with self.subTest(name):
                for step in steps:
                    step()
                receiver.stop_once()
                self.start()
                self.assertEqual((self.held(), self.sms()["status"]), (True, "active"))
                self.crm.contacts.clear()
                with receiver.closing(receiver.database()) as db, db:
                    inbound.clear_opt_out(db, "lab", "lead")
                    db.execute("DELETE FROM stop_enforce")

    def test_start_releases_a_held_contact_only_once_the_switch_reads_off(self):
        self.text("please remove me")
        receiver.stop_once()
        self.assertEqual((self.blocked(), self.state(), self.sms()["status"]), (True, ["done"], "active"))
        self.text("START", at=time.time() + 1)
        self.assertEqual((self.blocked(), self.state()), (True, ["release"]))
        receiver.stop_once()
        receiver.stop_once()
        self.assertEqual((self.blocked(), self.state(), self.sms()["status"]), (False, [], "inactive"))
        self.assertEqual(self.posted, [])  # Command Center never had a stop to lift

    def test_a_switch_somebody_else_set_stays_on_and_the_owner_is_told(self):
        for sms in ({"status": "active", "code": "other"}, {"status": "permanent"}):
            with self.subTest(sms=sms):
                self.crm.contact("lead", dndSettings={"sms": dict(sms)})
                self.stopped()
                self.start()
                self.assertEqual((self.held(), self.state(), self.sms()), (True, ["stuck"], sms))
                self.assertEqual((self.issues(), self.posted), (["start-not-released"], []))
                self.owner()
                receiver.stop_once()
                self.assertEqual(self.issues(), [])
                self.crm.contacts.clear()

    def test_a_switch_that_cannot_be_turned_off_keeps_the_hold_until_it_can(self):
        self.stopped()
        self.crm.fail = ProviderRejected("/contacts/lead", 500)
        self.start()
        self.assertEqual((self.held(), self.state(), self.issues()), (True, ["release"], ["start-not-released"]))
        self.crm.fail = None
        receiver.stop_once(int(time.time()) + 600)
        receiver.stop_once()
        self.assertEqual((self.held(), self.state(), self.issues()), (False, [], []))

    def test_command_center_hears_the_opt_in_and_a_retry_is_the_same_event(self):
        self.stopped()
        self.reply = URLError("down")
        self.start()
        self.assertEqual((self.held(), self.state(), self.issues()), (False, ["optin"], ["start-not-released"]))
        self.reply = {"accepted": True}
        receiver.stop_once(int(time.time()) + 600)
        first, again = self.posted
        self.assertEqual(first, again)
        self.assertEqual([first[1][k] for k in ("kind", "campaignId", "contactId", "conversationId", "pilot")],
                         ["opted-in", "offer", "lead", "thread-lead", True])
        self.assertEqual((first[0], self.state(), self.issues()), ("events/outcomes", [], []))

    def test_command_center_not_lifting_it_is_told_to_the_owner(self):
        self.stopped()
        self.reply = {"accepted": False, "review": True}
        self.start()
        self.assertEqual((self.state(), self.issues()), (["stuck"], ["start-not-released"]))

    def test_b2_a_stop_after_start_wins(self):
        self.text("STOP")
        receiver.stop_once()
        self.text("START", at=time.time() + 1)
        self.text("STOP")
        receiver.stop_once()
        self.assertEqual((self.held(), self.state(), self.sms()["status"]), (True, ["done"], "active"))

    def owner(self, connect=None):
        with receiver.closing(receiver.database()) as db, db:
            return inbound.owner_release(db, "lab", "lead", connect or (lambda _: self.crm))

    def test_b1_a_stop_never_sent_clears_without_the_crm(self):
        self.text("STOP")
        self.assertEqual(self.owner(connect=lambda _: self.fail("asked the CRM")), "cleared")
        receiver.stop_once()
        self.assertEqual((self.held(), self.state(), self.crm.calls), (False, [], []))

    def test_b1_a_repeated_stop_still_releases_the_switch_already_set(self):
        self.text("STOP")
        receiver.stop_once()
        self.text("STOP")  # queued again, not yet sent
        self.assertEqual(self.owner(), "cleared; CRM switch turned off")

    def test_b1_owner_releases_only_our_switch(self):
        self.text("STOP")
        receiver.stop_once()
        self.assertEqual(self.owner(), "cleared; CRM switch turned off")
        self.assertEqual((self.held(), self.state(), self.sms()["status"]), (False, [], "inactive"))

    def test_b1_permanent_or_unmarked_switch_is_left_on(self):
        for sms in ({"status": "permanent", "code": dnd.MARK}, {"status": "active", "code": "other"}):
            with self.subTest(sms=sms):
                self.crm.contacts.clear()
                self.crm.calls.clear()
                self.crm.contact("lead", dndSettings={"sms": dict(sms)})
                self.text("STOP")
                receiver.stop_once()
                self.assertIn("LEFT ON", self.owner())
                self.assertEqual((self.sms(), self.crm.writes()), (sms, []))

    def test_b1_crm_failure_keeps_the_hold(self):
        self.text("STOP")
        receiver.stop_once()
        self.crm.fail = ProviderRejected("/contacts/lead", 500)
        self.assertIn("NOT cleared", self.owner())
        self.assertTrue(self.held())


if __name__ == "__main__":
    unittest.main()
