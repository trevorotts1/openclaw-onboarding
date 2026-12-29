"""Permission and ownership from CRM reads plus one owner statement. Synthetic state, no network."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import provider_feed as feed
import source_reader
from crm import owner_policy
from crm.inbound import highlevel_sms
from crm.journal import InstallationBlocked

TO, SENDER = "+12025550100", "+12025550111"


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat()


class OwnerPolicyTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(volume.cleanup)
        root = Path(volume.name).resolve()
        patcher = patch.dict(os.environ, {
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"]),
            "AD_TO_TEXT_LOCATION_ID": "lab", "AD_TO_TEXT_CRM_STATE_DIR": str(root),
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original", "AD_TO_TEXT_PROVIDER": "ghl",
            "AD_TO_TEXT_COMPANY_ID": "lab-co", "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install", "AD_TO_TEXT_TENANT_ID": "lab",
            "CC_PUBLIC_URL": "https://invalid.example", "AD_TO_TEXT_SYNC_SCOPES": str(root / "scopes.json"),
            "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
        }, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        identity = feed.installation()
        identity.pop("permissionRevision")
        (root / "identity.json").write_text(json.dumps(identity))
        (root / "identity.json").chmod(0o600)
        root.chmod(0o700)
        scope = {"locationId": "lab", "provider": "ghl", "campaignId": "offer", "pilot": True}
        (root / "scopes.json").write_text(json.dumps([scope]))
        (root / "scopes.json").chmod(0o600)
        self.route = {"locationId": "lab", "campaignId": "offer", "revision": 1, "number": TO,
                      "pilot": True, "messageRead": "message"}
        self.identity = {"locationId": "lab", "contactId": "lead", "conversationId": "thread",
                         "messageId": "hello", "to": TO}
        at = time.time() - 2
        self.message = {"id": "hello", "locationId": "lab", "contactId": "lead", "conversationId": "thread",
                        "messageType": "TYPE_SMS", "direction": "inbound", "from": SENDER, "to": TO,
                        "dateAdded": iso(at), "body": "ABCD-A-TEST234567 hi"}
        self.contact = {"id": "lead", "locationId": "lab", "phone": SENDER, "dnd": False, "dndSettings": {}}
        self.conversation = {"id": "thread", "locationId": "lab", "contactId": "lead"}
        self.rows = [self.message]
        self.more = False
        self.paged = False

    def request(self, method, path, query=None):
        assert method == "GET", method
        if path == "/conversations/messages/hello":
            return {"message": self.message}
        if path == "/contacts/lead":
            return {"contact": self.contact}
        if path == "/conversations/thread":
            return {"conversation": self.conversation}
        assert path == "/conversations/thread/messages", path
        if self.paged:  # 100 a page, the cursor is the next page number
            page = int(query.get("lastMessageId", 0))
            return {"messages": {"messages": self.rows[page * 100:(page + 1) * 100],
                                 "nextPage": len(self.rows) > (page + 1) * 100, "lastMessageId": str(page + 1)}}
        return {"messages": {"messages": self.rows, "nextPage": self.more, "lastMessageId": "older"}}

    def active_number(self, number, *, pilot=None):
        return {"phoneNumber": number, "capabilities": {"sms": True}}

    def state(self, days=0, **changes):
        owner_policy.record("offer", 1, TO, "lead", "Owner Name", "approval-1", now=time.time() - days * 86400)
        return {**self.route, **changes}

    def snapshot(self, route):
        with patch.object(source_reader, "HighLevel", return_value=self), \
                patch.object(source_reader, "registered_number", return_value=None):
            return source_reader.snapshot(self.identity, route)

    def facts(self, route):
        read = self.snapshot(route)
        return read["permission"], read["ownership"]

    def test_customer_text_and_statement_make_a_claimable_event(self):
        read = self.snapshot(self.state())
        self.assertIn("+owner-statement:", read["permission"]["evidenceRef"])
        webhook = {"type": "InboundMessage", **{k: self.message[k] for k in
                   ("locationId", "contactId", "conversationId", "direction", "from", "to", "dateAdded", "body")},
                   "messageId": "hello", "messageType": "SMS"}
        capture = {"schema": "ats.ghl.inbound-readback.v1", "providerWebhookVerified": True,
                   "webhookEvidenceRef": "signed", **read}
        with patch("crm.registered_lines.registered_number", return_value=None):
            event = highlevel_sms({"locationId": "lab", "number": TO, "prefix": "ABCD", "pilot": True, "provider": "ghl"},
                                  webhook, capture)
        self.assertEqual((event["replyPermitted"], event["suppressed"], event["owner"]), (True, False, "none"))

    def test_do_not_disturb_and_any_stop_beat_the_statement(self):
        route = self.state()
        self.contact["dnd"] = True
        permission, _ = self.facts(route)
        self.assertEqual((permission["replyPermitted"], permission["globalDnd"]), (False, True))
        self.contact["dnd"] = False
        for stop in ({"direction": "inbound", "body": "STOP"}, {"direction": "inbound", "status": "opt_out"}):
            self.rows = [self.message, {"id": "s", "conversationId": "thread", **stop}]
            permission, _ = self.facts(route)
            self.assertEqual((permission["replyPermitted"], permission["smsOptOut"]), (False, True))

    def test_reply_permission_needs_the_contacts_own_text(self):
        route = self.state()
        self.contact["phone"] = "+12025550122"
        self.assertIs(self.facts(route)[0]["replyPermitted"], False)

    def test_assigned_person_or_a_later_reply_wins(self):
        route = self.state()
        self.conversation["assignedTo"] = "staff"
        self.assertEqual(self.facts(route)[1]["owner"], "human")
        del self.conversation["assignedTo"]
        self.contact["assignedTo"] = "staff"
        self.assertEqual(self.facts(route)[1]["owner"], "human")
        del self.contact["assignedTo"]
        self.rows = [{"id": "b", "conversationId": "thread", "direction": "outbound",
                      "messageType": "TYPE_SMS", "dateAdded": iso(time.time())}, self.message]
        self.assertEqual(self.facts(route)[1]["owner"], "other-bot")

    def test_stale_changed_or_altered_statement_refuses(self):
        for case in ({"days": 31}, {"revision": 2}, {"number": "+12025550133"}):
            route = self.state(**case)
            with self.assertRaises(ValueError):
                owner_policy.load("lab", route, "lead")
        route = self.state()
        with patch.dict(os.environ, {"AD_TO_TEXT_SOURCE_SECRET": "2" * 64}):
            with self.assertRaises(ValueError):
                self.snapshot(route)

    def test_partial_or_missing_reads_refuse(self):
        route = self.state()
        self.rows = []
        with self.assertRaises(ValueError):
            self.snapshot(route)
        self.rows, self.more = [self.message], True  # never reaches the last page
        with self.assertRaises(ValueError):
            self.snapshot(route)
        self.more = False
        del self.contact["dnd"]
        with self.assertRaises(KeyError):
            self.snapshot(route)

    def outcome(self, route):
        """What this text leads to: the source that was asked, or the facts built here."""
        with patch.object(source_reader, "request_read", side_effect=InstallationBlocked("source asked")):
            try:
                permission, ownership = self.facts(route)
            except (ValueError, InstallationBlocked) as exc:
                return str(exc)
        return permission["replyPermitted"], ownership["owner"]

    def test_only_a_one_contact_pilot_uses_the_statement(self):
        self.state()
        self.assertEqual(self.outcome(self.route), (True, "none"))
        for mode, contacts, pilot in (("0", [], False), ("1", ["lead", "other"], True), ("1", ["lead"], False),
                                      ("1", [], True)):
            with self.subTest(mode=mode, contacts=contacts, pilot=pilot), patch.dict(os.environ, {
                    "AD_TO_TEXT_PILOT_ONLY": mode, "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(contacts)}):
                scopes = Path(os.environ["AD_TO_TEXT_SYNC_SCOPES"])
                scopes.write_text(json.dumps([{"locationId": "lab", "provider": "ghl", "campaignId": "offer",
                                               "pilot": mode == "1"}]))
                route = {**self.route, "pilot": pilot}
                stated = self.outcome(route)
                owner_policy.withdraw("offer")  # without a statement: the behaviour before this feature
                self.assertEqual(stated, self.outcome(route))
                self.assertNotEqual(stated, (True, "none"))
                self.state()

    def test_the_statement_names_one_contact_and_location(self):
        route = self.state()
        document = owner_policy.load("lab", route, "lead")
        self.assertEqual((document["statedBy"], document["contactId"], document["locationId"]),
                         ("Owner Name", "lead", "lab"))
        self.assertIs(type(document["statedAt"]), int)
        self.assertIsNone(owner_policy.load("elsewhere", route, "lead"))
        owner_policy.record("offer", 1, TO, "someone", "Owner Name", "approval-1")
        self.assertIsNone(owner_policy.load("lab", route, "lead"))
        self.assertEqual(self.outcome(route), "source asked")

    def test_do_not_disturb_wins_under_either_spelling(self):
        route = self.state()
        for key in ("sms", "SMS"):
            self.contact["dndSettings"] = {key: {"status": "permanent"}}
            with self.subTest(key=key):
                permission, _ = self.facts(route)
                self.assertEqual((permission["replyPermitted"], permission["smsDnd"]), (False, True))

    def test_whatever_main_reads_as_an_opt_out_is_never_claimable(self):
        route = self.state()
        inbound = [{"direction": "inbound", "body": word} for word in
                   ("stop", " Stopall", "UNSUBSCRIBE me", "cancel that", "End.", "quit now")]
        for row in (*inbound, {"body": "END"}, {"direction": "outbound", "status": "opt_out"},
                    {"direction": "inbound", "status": " Opt-Out "}):
            self.rows = [self.message, {"id": "old", "conversationId": "thread", **row}]
            with self.subTest(row=row):
                permission, _ = self.facts(route)
                self.assertEqual((permission["replyPermitted"], permission["smsOptOut"]), (False, True))

    def test_a_stop_only_the_by_id_read_shows_gives_no_claim(self):
        route = self.state()
        self.rows = [dict(self.message)]  # the list row does not say it
        self.message["body"] = "please stop texting me"
        with self.assertRaises(ValueError):
            self.snapshot(route)

    def test_an_earlier_text_that_might_be_a_stop_gives_no_claim(self):
        route = self.state()
        for body in ("Please stop texting me", "I want you to stop", "please unsubscribe me", "I quit",
                     "take me off, remove my number", "blocked you", "this is spam", "I want to opt-out",
                     "no more texts", "do not contact me", "don\u2019t call", "Not interested in messages"):
            self.rows = [self.message, {"id": "old", "conversationId": "thread", "direction": "inbound",
                                        "body": body}]
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.snapshot(route)
        for row in ({"direction": "inbound", "body": "see you Tuesday, no problem"},
                    {"direction": "outbound", "body": "Reply STOP to opt out"}):
            self.rows = [self.message, {"id": "old", "conversationId": "thread", **row}]
            with self.subTest(row=row):
                self.assertIs(self.facts(route)[0]["replyPermitted"], True)

    def earlier(self, **row):
        self.rows = [self.message, {"id": "old", "conversationId": "thread", "direction": "inbound", **row}]

    def test_a_long_history_is_read_up_to_5000_messages(self):
        route, self.paged = self.state(), True
        filler = {"conversationId": "thread", "direction": "outbound", "body": "hi",
                  "dateAdded": iso(time.time() - 86400)}
        for total in (1300, 5000):
            self.rows = [self.message] + [{**filler, "id": str(n)} for n in range(total - 1)]
            with self.subTest(total=total):
                self.assertIs(self.facts(route)[0]["replyPermitted"], True)
        self.rows.append({**filler, "id": "over"})  # 5,001
        with self.assertRaises(ValueError):
            self.snapshot(route)

    def test_a_record_that_clearly_names_another_channel_is_not_word_checked(self):
        route = self.state()
        for kind, label in ((3, "TYPE_EMAIL"), (32, "TYPE_FACEBOOK_COMMENT")):
            self.earlier(type=kind, messageType=label, body="please unsubscribe me")
            with self.subTest(label=label):
                permission, _ = self.facts(route)
                self.assertEqual((permission["replyPermitted"], permission["smsOptOut"]), (True, False))

    def test_a_text_or_an_unclear_record_that_might_be_a_stop_gives_no_claim(self):
        route = self.state()
        for row in ({"type": 2, "messageType": "TYPE_SMS", "body": "please don't text me"},
                    {"body": "remove me"},
                    {"type": 3, "body": "please unsubscribe me"},
                    {"messageType": "TYPE_EMAIL", "body": "remove me"},
                    {"type": "3", "messageType": "TYPE_EMAIL", "body": "remove me"},
                    {"type": 3, "messageType": None, "body": "remove me"},
                    {"type": 2, "messageType": "TYPE_EMAIL", "body": "remove me"},
                    {"type": 20, "messageType": "TYPE_EMAIL", "body": "remove me"},
                    {"type": 20, "messageType": "TYPE_CUSTOM_SMS", "body": "please cancel my texts"},
                    {"type": 19, "messageType": "TYPE_sms_other", "body": "remove me"}):
            self.earlier(**row)
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.snapshot(route)

    def test_a_first_word_stop_on_an_unclear_record_or_a_custom_text_is_never_claimable(self):
        route = self.state()
        for row in ({"type": 3, "body": "unsubscribe"},
                    {"type": 20, "messageType": "TYPE_CUSTOM_SMS", "body": "cancel my texts"}):
            self.earlier(**row)
            with self.subTest(row=row):
                self.assertNotEqual(self.outcome(route)[0], True)

    def test_the_by_id_message_is_word_checked_whatever_it_is_labelled(self):
        route = self.state()
        self.rows = [dict(self.message)]  # the list row does not say it
        self.message.update(type=3, messageType="TYPE_EMAIL", body="please stop texting me")
        with self.assertRaises(ValueError):
            owner_policy.read(self, owner_policy.load("lab", route, "lead"), self.identity, self.contact,
                              self.message, {"globalDnd": False, "smsDnd": False})

    def test_a_first_word_stop_or_opted_out_status_on_another_channel_is_still_an_opt_out(self):
        route = self.state()
        for row in ({"body": "STOP"}, {"body": "unsubscribe"}, {"status": "opt_out"},
                    {"status": "opt_out", "direction": "outbound"}):
            self.earlier(type=3, messageType="TYPE_EMAIL", **row)
            with self.subTest(row=row):
                permission, _ = self.facts(route)
                self.assertEqual((permission["replyPermitted"], permission["smsOptOut"]), (False, True))

    def test_without_a_statement_or_after_withdrawal_the_private_source_is_still_required(self):
        self.state()
        owner_policy.withdraw("offer")
        refusal = InstallationBlocked("no source")
        with patch.object(source_reader, "request_read", side_effect=refusal) as source:
            with self.assertRaises(InstallationBlocked):
                self.snapshot(self.route)
            source.assert_called_once()

    def test_a_configured_private_source_wins_over_the_statement(self):
        route = self.state()
        os.environ["AD_TO_TEXT_READBACK_URL"] = "https://source.invalid/read"
        with patch.object(source_reader, "request_read", side_effect=InstallationBlocked("asked")) as source:
            with self.assertRaises(InstallationBlocked):
                self.snapshot(route)
            source.assert_called_once()


if __name__ == "__main__":
    unittest.main()
