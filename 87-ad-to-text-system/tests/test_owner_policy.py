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
                        "dateAdded": iso(at), "body": "ABCD-hi"}
        self.contact = {"id": "lead", "locationId": "lab", "phone": SENDER, "dnd": False, "dndSettings": {}}
        self.conversation = {"id": "thread", "locationId": "lab", "contactId": "lead"}
        self.rows = [self.message]
        self.more = False

    def request(self, method, path, query=None):
        assert method == "GET", method
        if path == "/conversations/messages/hello":
            return {"message": self.message}
        if path == "/contacts/lead":
            return {"contact": self.contact}
        if path == "/conversations/thread":
            return {"conversation": self.conversation}
        assert path == "/conversations/thread/messages", path
        return {"messages": {"messages": self.rows, "nextPage": self.more, "lastMessageId": "older"}}

    def active_number(self, number, *, pilot=None):
        return {"phoneNumber": number, "capabilities": {"sms": True}}

    def state(self, days=0, **changes):
        owner_policy.record("offer", 1, TO, "Owner Name", "approval-1", now=time.time() - days * 86400)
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
            event = highlevel_sms({"locationId": "lab", "number": TO, "pilot": True, "provider": "ghl"},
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
                owner_policy.load("lab", route)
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
