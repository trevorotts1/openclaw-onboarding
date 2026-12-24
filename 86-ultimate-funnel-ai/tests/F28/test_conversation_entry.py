"""F28 conversation entry: rows F28-A1 and F28-A2 and the journey rules."""
import copy
import json
import subprocess
import sys
import unittest

from f28_kit import (CLIENT, ENGINE, LOCATION, REPOSITORY, RUN, T0, RecordingRoutes, ScriptedSkill38, accept, ask,
                     build, message_payload, ms, open_item, parsed_playbook, payload)
from ufa.core.contracts import interfaces, records
from ufa.journeys.conversation import inbound, referral, rules, skill38, workflows

THREAD = skill38.THREAD_KIND


def kinds(test_store):
    return {kind for (_, kind, _) in test_store._state["records"]}


class TestF28A1IgnoredEvents(unittest.TestCase):
    """Bot echo, delivery notice and read receipt are ignored and stored nowhere."""

    def test_a_bot_echo_is_ignored_and_stores_nothing(self):
        routes = RecordingRoutes()
        module = build(self, routes=routes)
        echoed = message_payload(msg_extra={"is_echo": True})
        own = message_payload("message-2")
        own["entry"][0]["messaging"][0]["sender"]["id"] = "page-1"
        for body in (echoed, own):
            found = accept(module, body)
            self.assertEqual(1, len(found))
            self.assertEqual("echo", found[0]["kind"])
            self.assertEqual((False, False, False), (found[0]["accepted"], found[0]["lead"], found[0]["stored"]))
            self.assertIn("echo", found[0]["reason"])
        self.assertEqual([], routes.calls)
        self.assertEqual(set(), kinds(self.store))
        self.assertFalse(module.is_lead(CLIENT, "conversation-1"))

    def test_a_delivery_notice_and_a_read_receipt_are_ignored(self):
        routes = RecordingRoutes()
        module = build(self, routes=routes)
        delivery = {"sender": {"id": "sender-1"}, "recipient": {"id": "page-1"}, "thread_id": "conversation-1",
                    "timestamp": ms(T0), "delivery": {"mids": ["message-1"], "watermark": ms(T0)}}
        read = {"sender": {"id": "sender-1"}, "recipient": {"id": "page-1"}, "thread_id": "conversation-1",
                "timestamp": ms(T0), "read": {"watermark": ms(T0)}}
        body = {"object": "page", "entry": [{"id": "page-1", "time": ms(T0), "messaging": [delivery, read]}]}
        found = accept(module, body)
        self.assertEqual(["delivery", "read"], [event["kind"] for event in found])
        for event in found:
            self.assertEqual((False, False, False), (event["accepted"], event["lead"], event["stored"]))
        self.assertEqual([], routes.calls)
        self.assertEqual(set(), kinds(self.store))

    def test_webhook_reading_marks_only_a_real_message_as_accepted(self):
        echo = message_payload(msg_extra={"is_echo": True})["entry"][0]["messaging"][0]
        notice = {"sender": {"id": "sender-1"}, "timestamp": ms(T0), "delivery": {"mids": ["m1"]}}
        opening = open_item()
        real = message_payload("message-9")["entry"][0]["messaging"][0]
        found = inbound.read_payload({"object": "page", "entry": [{"id": "page-1", "messaging": [echo, notice, opening, real]}]})
        self.assertEqual(["echo", "delivery", "open", "message"], [event["kind"] for event in found])
        self.assertEqual([False, False, False, True], [event["accepted"] for event in found])
        self.assertEqual([False, False, False, True], [event["lead"] for event in found])

    def test_a_postback_opening_is_an_open_and_another_postback_is_ignored(self):
        block = {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "ad-1"}
        opening = {"sender": {"id": "sender-1"}, "timestamp": ms(T0), "postback": {"title": "Start", "payload": "OPEN_THREAD"},
                   "referral": block}
        other = {"sender": {"id": "sender-1"}, "timestamp": ms(T0), "postback": {"title": "Menu", "payload": "menu-1"}}
        found = inbound.read_payload(payload(opening)) + inbound.read_payload(payload(other))
        self.assertEqual(["open", "ignored"], [event["kind"] for event in found])
        self.assertEqual([False, False], [event["lead"] for event in found])

    def test_a_body_that_is_not_a_messenger_or_instagram_webhook_is_ignored(self):
        for body in ({"object": "whatsapp", "entry": []}, "not a body", None, {"object": "instagram", "entry": []}):
            found = inbound.read_payload(body)
            self.assertEqual([False], [event["accepted"] for event in found])
            self.assertEqual(["ignored"], [event["kind"] for event in found])


class TestF28A1ReferralAndThread(unittest.TestCase):
    """Store referral confidence and thread ID; a missing referral reports the channel only."""

    def test_missing_referral_reports_the_channel_only(self):
        routes = RecordingRoutes()
        module = build(self, routes=routes)
        found = accept(module, message_payload())
        self.assertEqual(1, len(found))
        self.assertEqual(("message", True, True), (found[0]["kind"], found[0]["accepted"], found[0]["lead"]))
        self.assertEqual("unknown", found[0]["source_precision"])
        self.assertIsNone(found[0]["resolved_source"])
        self.assertEqual([], routes.calls, "a missing referral never asks F21 to guess a destination")
        thread = records.check("stored_record", module.thread(CLIENT, "conversation-1"))
        body = thread["body"]
        self.assertEqual((THREAD, "conversation-1", 1), (thread["kind"], thread["record_id"], thread["revision"]))
        self.assertEqual(("conversation-1", "messenger", "message-1"), (body["thread_id"], body["channel"], body["first_inbound_message_id"]))
        self.assertEqual(("unknown", None, True), (body["referral_confidence"], body["resolved_source"], body["channel_only"]))
        self.assertTrue(body["is_lead"])
        result = records.check("result", module.handle(ask(message_id="message-1", source_precision="unknown")))
        self.assertEqual("done", result["state"], result["message"])
        self.assertIn("channel is reported only", result["message"])
        self.assertEqual(result["details"]["responder"], "agent")
        self.assertEqual("unknown", module.thread(CLIENT, "conversation-1")["body"]["referral_confidence"])

    def test_a_referral_resolves_through_f21_routes_and_is_stored(self):
        routes = RecordingRoutes()
        module = build(self, routes=routes)
        block = {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "ad-1", "ads_context_data": {"ad_title": "Free class"}}
        found = accept(module, message_payload(item_extra={"referral": block}))
        self.assertEqual("ad", found[0]["source_precision"])
        self.assertEqual([(CLIENT, RUN, {"ad": "ad-1"})], routes.calls)
        self.assertEqual({"promise_id": "promise-1", "destination_id": "destination-1",
                          "source_precision": "ad", "link_version": 1}, found[0]["resolved_source"])
        body = module.thread(CLIENT, "conversation-1")["body"]
        self.assertEqual(("ad", False), (body["referral_confidence"], body["channel_only"]))
        self.assertEqual("destination-1", body["resolved_source"]["destination_id"])
        result = module.handle(ask())
        self.assertEqual("done", result["state"])
        self.assertIn("Referral confidence is ad.", result["message"])

    def test_referral_confidence_and_labels_cover_the_meta_referral_shapes(self):
        self.assertEqual(("unknown", False), referral.confidence(None)[:2])
        self.assertEqual(("unknown", False), referral.confidence({})[:2])
        self.assertEqual(("ad", True), referral.confidence({"ad_id": "ad-1"})[:2])
        self.assertEqual(("ad", True), referral.confidence({"ads_context_data": {"ad_title": "Free class"}})[:2])
        self.assertEqual(("ad_set", True), referral.confidence({"ad_group_id": "ag-1"})[:2])
        self.assertEqual(("campaign", True), referral.confidence({"ref": "spring-sale"})[:2])
        self.assertEqual(("unknown", False), referral.confidence({"source": "SHORTLINK"})[:2])
        self.assertEqual({"ad": "ad-1", "ad_group": "ag-1", "campaign": "spring"},
                         referral.labels_for({"ad_id": "ad-1", "ad_group_id": "ag-1", "ref": "spring"}))

    def test_an_instagram_direct_message_is_accepted_on_the_instagram_channel(self):
        module = build(self)
        body = message_payload("message-2", "Hi from Instagram", thread_id="conversation-2", object_type="instagram",
                               entry_id="ig-1")
        found = accept(module, body)
        self.assertEqual(("message", "instagram", "conversation-2", "message-2"),
                         (found[0]["kind"], found[0]["channel"], found[0]["thread_id"], found[0]["message_id"]))
        self.assertTrue(found[0]["accepted"])
        result = module.handle(ask(conversation_id="conversation-2", message_id="message-2", channel="instagram"))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("instagram", module.thread(CLIENT, "conversation-2")["body"]["channel"])

    def test_a_repeat_of_the_same_message_is_idempotent(self):
        module = build(self)
        first = records.check("result", module.handle(ask()))
        second = records.check("result", module.handle(ask()))
        self.assertEqual(("done", "done"), (first["state"], second["state"]))
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(1, len(self.child.calls), "the playbook is read once for one message")
        self.assertIsNotNone(module.store.get(CLIENT, THREAD, "conversation-1", revision=1))
        self.assertIsNone(module.store.get(CLIENT, THREAD, "conversation-1", revision=2))
        self.assertEqual("message-1", module.thread(CLIENT, "conversation-1")["body"]["first_inbound_message_id"])


class TestF28A1WindowExpiry(unittest.TestCase):
    """The 24 hour reply window from the person's last message is honoured."""

    def test_the_window_runs_24_hours_from_the_last_message(self):
        last = "2026-12-22T14:30:00Z"
        self.assertEqual("2026-12-23T14:30:00Z", rules.window_expires_at(last))
        self.assertIsNone(rules.window_expires_at(None))
        self.assertTrue(rules.window_open(last, "2026-12-23T14:29:59Z"))
        self.assertFalse(rules.window_open(last, "2026-12-23T14:30:00Z"))
        self.assertFalse(rules.window_open(None, "2026-12-22T14:30:00Z"))

    def test_an_expired_window_assigns_no_responder(self):
        module = build(self)
        accept(module, message_payload())
        self.assertTrue(module.window_open(CLIENT, "conversation-1", "2026-12-23T14:29:59Z"))
        self.clock.forward(rules.WINDOW_SECONDS)
        self.assertFalse(module.window_open(CLIENT, "conversation-1"))
        result = records.check("result", module.handle(ask()))
        self.assertEqual("done", result["state"])
        self.assertEqual({"responder": "none", "next_action": None}, result["details"])
        self.assertIn("window has closed", result["message"])
        self.assertEqual([], self.child.calls, "no playbook or responder work after the window closed")
        self.assertEqual("entered", module.thread(CLIENT, "conversation-1")["body"]["state"])

    def test_inside_the_window_the_approved_responder_is_assigned(self):
        module = build(self)
        accept(module, message_payload())
        self.clock.forward(rules.WINDOW_SECONDS - 1)
        self.assertTrue(module.window_open(CLIENT, "conversation-1"))
        result = module.handle(ask())
        self.assertEqual("done", result["state"])
        self.assertEqual("agent", result["details"]["responder"])

    def test_a_new_message_reopens_the_window(self):
        module = build(self)
        accept(module, message_payload())
        self.clock.forward(rules.WINDOW_SECONDS + 60)
        accept(module, message_payload("message-2", "Are you there?", item_extra={"timestamp": ms(self.clock.time)}))
        self.assertTrue(module.window_open(CLIENT, "conversation-1"))
        result = module.handle(ask(message_id="message-2"))
        self.assertEqual("done", result["state"])
        self.assertEqual("agent", result["details"]["responder"])
        self.assertEqual("message-1", module.thread(CLIENT, "conversation-1")["body"]["first_inbound_message_id"])
        self.assertEqual("message-2", module.thread(CLIENT, "conversation-1")["body"]["last_inbound_message_id"])


class TestF28A1ManualTakeoverAndHandoff(unittest.TestCase):
    """A manual takeover or handoff stops the AI and gives the conversation to a person."""

    def test_manual_takeover_stops_the_ai(self):
        module = build(self)
        accept(module, message_payload())
        first = module.handle(ask())
        self.assertEqual("agent", first["details"]["responder"])
        taken = module.takeover(CLIENT, "conversation-1", by="person-1")
        self.assertEqual(("person", "taken_over", True), (taken["body"]["responder"], taken["body"]["state"], taken["body"]["bot_stopped"]))
        self.assertEqual("person-1", taken["body"]["taken_over_by"])
        self.clock.forward(60)
        accept(module, message_payload("message-2", "Hello?", item_extra={"timestamp": ms(self.clock.time)}))
        result = records.check("result", module.handle(ask(message_id="message-2")))
        self.assertEqual("done", result["state"])
        self.assertEqual({"responder": "person", "next_action": None}, result["details"])
        self.assertIn("AI stops", result["message"])
        self.assertEqual(1, len(self.child.calls), "the AI is not asked to answer after a takeover")

    def test_handoff_stops_the_ai(self):
        module = build(self)
        accept(module, message_payload())
        module.handle(ask())
        handed = module.handoff(CLIENT, "conversation-1", reason="talk-to-human")
        self.assertEqual(("person", "handed_off", "talk-to-human", True),
                         (handed["body"]["responder"], handed["body"]["state"], handed["body"]["handoff_reason"], handed["body"]["bot_stopped"]))
        result = records.check("result", module.handle(ask(message_id="message-2")))
        self.assertEqual({"responder": "person", "next_action": None}, result["details"])

    def test_takeover_needs_a_named_client_and_a_stored_conversation(self):
        module = build(self)
        with self.assertRaises(interfaces.NoClient):
            module.takeover("", "conversation-1")
        with self.assertRaises(interfaces.Refusal):
            module.takeover(CLIENT, "conversation-404")


class TestF28A1CompetingResponder(unittest.TestCase):
    """One responder per conversation; a competing responder never starts."""

    def test_the_first_claim_wins_and_a_second_responder_is_a_conflict(self):
        module = build(self)
        accept(module, message_payload())
        claimed = module.claim(CLIENT, "conversation-1", "agent")
        self.assertEqual(("agent", "assigned"), (claimed["body"]["responder"], claimed["body"]["state"]))
        again = module.claim(CLIENT, "conversation-1", "agent")
        self.assertEqual(claimed["revision"], again["revision"])
        with self.assertRaises(interfaces.Conflict):
            module.claim(CLIENT, "conversation-1", "person")
        self.assertEqual("agent", module.thread(CLIENT, "conversation-1")["body"]["responder"])

    def test_two_configured_responders_are_refused_and_nothing_is_assigned(self):
        module = build(self, conversation_rules={"responders": ["person", "agent"]})
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertIn("competing responder", result["message"])
        self.assertEqual([], self.child.calls)
        self.assertEqual(set(), kinds(self.store))

    def test_a_second_responder_cannot_take_a_conversation_already_claimed(self):
        module = build(self)
        accept(module, message_payload())
        module.claim(CLIENT, "conversation-1", "person")
        result = records.check("result", module.handle(ask(message_id="message-2")))
        self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]))
        self.assertIn("competing responder", result["message"])
        self.assertEqual("person", module.thread(CLIENT, "conversation-1")["body"]["responder"])
        self.assertEqual("assigned", module.thread(CLIENT, "conversation-1")["body"]["state"])

    def test_a_conversation_rule_can_name_a_person_as_its_one_responder(self):
        module = build(self, conversation_rules={"responders": ["person"]})
        result = records.check("result", module.handle(ask()))
        self.assertEqual("done", result["state"])
        self.assertEqual("person", result["details"]["responder"])
        self.assertEqual("Offer the approved next step for this campaign.", result["details"]["next_action"])

    def test_ai_without_an_approved_playbook_never_answers_as_ai(self):
        without_tools = parsed_playbook(declares={"tools-used": [], "exits-used": [], "fields-used": [], "tags-used": [],
                                                  "calendars": [], "pipeline": None, "stage-map": []})
        module = build(self, parsed=without_tools)
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("done", "person"), (result["state"], result["details"]["responder"]))
        self.assertIn("a person", result["message"])
        module = build(self, parsed=parsed_playbook(exit_rules=[]))
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("done", "person"), (result["state"], result["details"]["responder"]))


class TestFlatCustomerRepliedBody(unittest.TestCase):
    """Convert & Flow's flat Customer Replied webhook body reaches the same conversation entry."""

    def flat(self, **changes):
        base = {"channel": "fb", "message_id": "message-1", "conversation_id": "conversation-1",
                "contact_id": "contact-1", "message_body": "Can you send the chapter?", "location_id": LOCATION}
        base.update(changes)
        return base

    def test_an_instagram_flat_body_is_a_real_message(self):
        module = build(self)
        module.handle(ask())  # a first thread for another conversation keeps the store honest
        found = accept(module, self.flat(channel="instagram", message_id="message-2", conversation_id="conversation-2"))
        self.assertEqual(("message", True, True, "instagram"),
                         (found[0]["kind"], found[0]["accepted"], found[0]["lead"], found[0]["channel"]))
        self.assertEqual(("conversation-2", "message-2"), (found[0]["thread_id"], found[0]["message_id"]))
        self.assertTrue(module.is_lead(CLIENT, "conversation-2"))
        result = records.check("result", module.handle(
            ask(conversation_id="conversation-2", message_id="message-2", channel="instagram", source_precision="unknown")))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("instagram", module.thread(CLIENT, "conversation-2")["body"]["channel"])

    def test_a_flat_echo_delivery_and_read_are_ignored(self):
        module = build(self)
        echo = self.flat(direction="outbound", message_id="message-3")
        notice = self.flat(event="delivery", message_id="message-4")
        read = self.flat(message_type="read", message_id="message-5")
        found = accept(module, echo) + accept(module, notice) + accept(module, read)
        self.assertEqual(["echo", "delivery", "read"], [event["kind"] for event in found])
        self.assertEqual([False, False, False], [event["lead"] for event in found])
        self.assertEqual(set(), kinds(self.store))
        self.assertEqual(["ignored"], [event["kind"] for event in accept(module, self.flat(message_id=""))])

    def test_a_flat_body_for_another_channel_is_ignored(self):
        found = inbound.read_payload(self.flat(channel="sms"))
        self.assertEqual(["ignored"], [event["kind"] for event in found])

    def test_a_flat_opt_out_message_stops_messaging(self):
        module = build(self)
        found = accept(module, self.flat(message_body="STOP"))
        self.assertTrue(found[0]["opt_out"])
        self.assertEqual("opted_out", module.thread(CLIENT, "conversation-1")["body"]["state"])
        self.assertEqual("none", module.handle(ask(source_precision="unknown"))["details"]["responder"])


class TestF28A2OpenAloneNoLead(unittest.TestCase):
    """A conversation open alone is no lead."""

    def test_a_conversation_open_alone_stores_no_lead_and_assigns_no_responder(self):
        routes = RecordingRoutes()
        module = build(self, routes=routes)
        found = accept(module, payload(open_item()))
        self.assertEqual(1, len(found))
        self.assertEqual(("open", False, False), (found[0]["kind"], found[0]["accepted"], found[0]["lead"]))
        self.assertEqual(("ad", True), (found[0]["source_precision"], found[0]["stored"]))
        self.assertEqual([(CLIENT, RUN, {"ad": "ad-1"})], routes.calls, "the open's referral details are kept")
        thread = module.thread(CLIENT, "conversation-1")
        body = thread["body"]
        self.assertEqual(("open", False, None, None), (body["state"], body["is_lead"], body["responder"], body["next_action"]))
        self.assertEqual(("conversation-1", "ad"), (body["thread_id"], body["referral_confidence"]))
        self.assertEqual("destination-1", body["resolved_source"]["destination_id"])
        self.assertFalse(module.is_lead(CLIENT, "conversation-1"))
        self.assertEqual({THREAD}, kinds(self.store), "an open alone writes no lead or outcome record")
        self.assertEqual([], module.store.find(CLIENT, "assignment_outcome"))

    def test_the_real_message_after_an_open_is_the_lead_and_gets_the_responder(self):
        module = build(self, routes=RecordingRoutes())
        accept(module, payload(open_item()))
        self.assertFalse(module.is_lead(CLIENT, "conversation-1"))
        found = accept(module, message_payload("message-2", "Yes, send the chapter please"))
        self.assertEqual(("message", True, True), (found[0]["kind"], found[0]["accepted"], found[0]["lead"]))
        self.assertTrue(module.is_lead(CLIENT, "conversation-1"))
        body = module.thread(CLIENT, "conversation-1")["body"]
        self.assertEqual((True, "message-2", None), (body["is_lead"], body["first_inbound_message_id"], body["responder"]))
        self.assertEqual("destination-1", body["resolved_source"]["destination_id"], "the open's referral is kept for the lead")
        result = records.check("result", module.handle(ask(message_id="message-2", source_precision="ad")))
        self.assertEqual(("done", "agent"), (result["state"], result["details"]["responder"]))
        self.assertEqual("agent", module.thread(CLIENT, "conversation-1")["body"]["responder"])

    def test_echo_notice_read_and_open_together_never_become_a_lead(self):
        module = build(self)
        echo = message_payload(msg_extra={"is_echo": True})["entry"][0]["messaging"][0]
        notice = {"sender": {"id": "sender-1"}, "timestamp": ms(T0), "delivery": {"mids": ["m1"]}}
        read = {"sender": {"id": "sender-1"}, "timestamp": ms(T0), "read": {"watermark": ms(T0)}}
        found = accept(module, {"object": "page", "entry": [{"id": "page-1", "messaging": [echo, notice, read, open_item()]}]})
        self.assertEqual([False, False, False, False], [event["lead"] for event in found])
        self.assertFalse(any(event["lead"] for event in found))
        self.assertEqual({THREAD}, kinds(self.store))
        self.assertEqual("open", module.thread(CLIENT, "conversation-1")["body"]["state"])
        self.assertFalse(module.is_lead(CLIENT, "conversation-1"))


class TestOptOutAndNextAction(unittest.TestCase):
    """Honour opt-outs; an opt-out stops the AI; the next action comes only from the playbook."""

    def test_an_opt_out_message_stops_all_messaging(self):
        module = build(self)
        found = accept(module, message_payload(text="Please STOP messaging me"))
        self.assertTrue(found[0]["opt_out"])
        body = module.thread(CLIENT, "conversation-1")["body"]
        self.assertEqual(("opted_out", "none", True, True),
                         (body["state"], body["responder"], body["opted_out"], body["bot_stopped"]))
        result = records.check("result", module.handle(ask()))
        self.assertEqual("done", result["state"])
        self.assertEqual({"responder": "none", "next_action": None}, result["details"])
        self.assertIn("opted out", result["message"])
        self.assertEqual([], self.child.calls)
        accept(module, message_payload("message-2", "Hello again"))
        self.assertEqual("opted_out", module.thread(CLIENT, "conversation-1")["body"]["state"])
        self.assertEqual("none", module.handle(ask(message_id="message-2"))["details"]["responder"])

    def test_opt_out_can_be_recorded_for_a_stored_conversation(self):
        module = build(self)
        accept(module, message_payload())
        module.handle(ask())
        opted = module.opt_out(CLIENT, "conversation-1")
        self.assertEqual(("opted_out", "none", True), (opted["body"]["state"], opted["body"]["responder"], opted["body"]["opted_out"]))
        self.assertEqual({"responder": "none", "next_action": None}, module.handle(ask(message_id="message-2"))["details"])

    def test_opt_out_words(self):
        for text in ("STOP", "unsubscribe", "Please opt out", "take me off the list", "don't message me"):
            self.assertTrue(rules.opt_out_requested(text), text)
        for text in ("Hello there", "I loved the free chapter", "", None):
            self.assertFalse(rules.opt_out_requested(text), text)

    def test_the_next_action_comes_only_from_the_approved_playbook(self):
        module = build(self, parsed=parsed_playbook(win_action=None))
        result = records.check("result", module.handle(ask()))
        self.assertEqual("done", result["state"])
        self.assertEqual({"responder": "agent", "next_action": None}, result["details"])
        self.assertNotIn("next_action", result["message"])
        module = build(self, parsed=parsed_playbook(win_action="  Offer the free chapter.\nNow. "))
        result = records.check("result", module.handle(ask()))
        self.assertEqual("Offer the free chapter. Now.", result["details"]["next_action"])

    def test_missing_or_unreadable_skill38_answers_are_real_failures(self):
        module = build(self, skills=False)
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual(set(), kinds(self.store))
        module = build(self, parsed=parsed_playbook(phases=[]))
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertEqual(set(), kinds(self.store))
        def bad_child(argv, environment, folder, input_text, timeout_seconds):
            return {"exit_code": 0, "output": "not json", "error_output": "", "timed_out": False}
        module = build(self, child=bad_child)
        result = records.check("result", module.handle(ask()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))

    def test_no_client_reads_or_writes_another_clients_thread(self):
        module = build(self)
        accept(module, message_payload())
        self.assertIsNone(module.thread("client-b", "conversation-1"))
        self.assertFalse(module.is_lead("client-b", "conversation-1"))
        self.assertIsNone(module.window_open("client-b", "conversation-1"))
        for call in (lambda: module.thread("", "conversation-1"),
                     lambda: module.claim("", "conversation-1", "agent"),
                     lambda: module.takeover(None, "conversation-1"),
                     lambda: accept(module, message_payload(), client_id="")):
            with self.assertRaises(interfaces.NoClient):
                call()
        other = module.handle(ask(**{"client_id": "client-b"}))
        self.assertEqual("done", other["state"])
        self.assertEqual("client-a", module.thread(CLIENT, "conversation-1")["client_id"])
        self.assertEqual("client-b", module.thread("client-b", "conversation-1")["client_id"])


class TestW03WorkflowAndSkill38Playbook(unittest.TestCase):
    """The W03 workflow definition and the Skill 38 playbook the module parses."""

    def test_w03_definition_checks_clean_and_its_channels_are_the_two(self):
        definition = workflows.load()
        self.assertEqual([], workflows.check(definition))
        self.assertEqual("W03", definition["id"])
        self.assertTrue(workflows.channel_allowed("messenger"))
        self.assertTrue(workflows.channel_allowed("instagram"))
        self.assertFalse(workflows.channel_allowed("sms"))
        for change, expected in (
            (lambda d: d["trigger"].update(title="Tag Added"), "Customer Replied"),
            (lambda d: d["steps"][0]["attributes"].update(url="https://elsewhere.example.com"), "webhook"),
            (lambda d: d["rules"].update(response_window_hours=12), "response_window_hours"),
            (lambda d: d.update(stops=[]), "no stops"),
            (lambda d: d.update(channels=["sms"]), "channels"),
        ):
            broken = copy.deepcopy(definition)
            change(broken)
            self.assertTrue(any(expected in problem for problem in workflows.check(broken)), workflows.check(broken))

    def test_skill38_own_engine_parses_and_validates_the_w03_playbook(self):
        engine = REPOSITORY / "38-conversational-ai-system" / "tools" / "playbook_engine.py"
        playbook = ENGINE / "workflows" / "W03-conversation" / "playbook.md"
        checked = subprocess.run([sys.executable, str(engine), "validate", str(playbook)],
                                 capture_output=True, text=True)
        self.assertEqual(0, checked.returncode, checked.stdout + checked.stderr)
        parsed = subprocess.run([sys.executable, str(engine), "parse", str(playbook)],
                                capture_output=True, text=True, check=True)
        answer = json.loads(parsed.stdout)
        self.assertGreaterEqual(len(answer["phases"]), 3)
        self.assertIn({"tag": "talk-to-human", "action": "handoff"},
                      [{key: rule[key] for key in ("tag", "action")} for rule in answer["exit_rules"]])
        self.assertEqual("Offer the approved next step for this campaign.", answer["win_action"])
        module = build(self, child=ScriptedSkill38(parsed=answer))
        result = records.check("result", module.handle(ask()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"responder": "agent", "next_action": answer["win_action"]}, result["details"])


if __name__ == "__main__":
    unittest.main()
