"""Deferred private source cases. Use synthetic state and no network in final acceptance."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import provider_feed as feed
import receiver
import reconcile


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"])
        self.addCleanup(volume.cleanup)
        root = Path(volume.name).resolve()
        self.scope = {"locationId": "lab", "provider": "ghl", "campaignId": "offer", "pilot": True}
        patcher = patch.dict(os.environ, {
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"]),
            "AD_TO_TEXT_LOCATION_ID": "lab", "AD_TO_TEXT_CRM_STATE_DIR": str(root),
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original", "AD_TO_TEXT_PROVIDER": "ghl",
            "AD_TO_TEXT_COMPANY_ID": "lab-co", "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install", "AD_TO_TEXT_TENANT_ID": "lab",
            "CC_PUBLIC_URL": "https://invalid.example", "AD_TO_TEXT_SOURCE_RETENTION_DAYS": "7",
            "AD_TO_TEXT_SYNC_SCOPES": str(root / "scopes.json"),
            "AD_TO_TEXT_EVENT_SECRET": "0" * 64, "AD_TO_TEXT_SOURCE_SECRET": "1" * 64,
        }, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        identity = feed.installation()
        identity.pop("permissionRevision")
        (root / "identity.json").write_text(json.dumps(identity))
        (root / "scopes.json").write_text(json.dumps([self.scope]))
        receiver.initialize()
        self.request = {"locationId": "lab", "messageId": "original", "contactId": "lead",
                        "conversationId": "thread", "to": "+12025550100", "revision": 1,
                        "campaignId": "offer", "pilot": True}
        self.base = {**self.scope, "sentAt": int(time.time()), "verified": True, "evidenceRef": "synthetic"}
        self.page = {**self.base, "kind": "page", "complete": True, "next": "second", "previous": None,
                     "overlapSeconds": 86400, "events": []}

    def queue(self, body="ABCD-A-TEST234567"):
        event = {**self.request, "body": body, "direction": "inbound", "type": "InboundMessage",
                 "messageType": "SMS", "dateAdded": "mock"}
        route = {**self.request, "prefix": "ABCD", "number": self.request["to"]}
        with patch.object(receiver, "verified_event", return_value=(event, "synthetic")), \
                patch.object(receiver, "live_routes", return_value=[route]), \
                patch.object(receiver, "_timestamp", return_value=int(time.time() * 1000)):
            receiver.enqueue(b"synthetic", "signature", "lab")

    def test_single_guard_consumption(self):
        self.queue()
        self.queue()
        with patch.object(receiver, "process", return_value={"decision": "claimed", "campaignId": "offer",
                         "revision": 1, "code": "ABCD-A-TEST234567", "variant": "A"}) as process:
            with self.assertRaises(ValueError):
                receiver.dispatch({**self.request, "revision": 2})
            self.assertEqual(receiver.dispatch(self.request)["decision"], "claimed")
            self.queue()
            self.assertEqual(receiver.dispatch(self.request)["decision"], "review")
            process.assert_called_once()

    def test_conflict_and_unknown_write_never_reopen(self):
        self.queue()
        with patch.object(receiver, "process", side_effect=TimeoutError) as process:
            with self.assertRaises(TimeoutError):
                receiver.dispatch(self.request)
            receiver.initialize()
            self.assertEqual(receiver.dispatch(self.request)["decision"], "review")
            self.queue("changed")
            self.assertEqual(receiver.dispatch(self.request)["decision"], "review")
            process.assert_called_once()
        with closing(feed.database()) as db:
            self.assertEqual(db.execute("SELECT state FROM webhook").fetchone(), ("conflict",))

    def test_source_cannot_claim_or_change_tenant(self):
        with self.assertRaises(ValueError):
            feed.receive(feed.signed({**self.base, "kind": "inbound"}))
        with self.assertRaises(ValueError):
            feed.receive(feed.signed({**self.page, "pilot": 1}))
        with self.assertRaises(ValueError):
            feed.receive(feed.signed({**self.page, "locationId": "foreign"}))
        stale = feed.signed(self.page)
        os.environ["AD_TO_TEXT_CRM_PERMISSION_REVISION"] = "changed"
        with self.assertRaises(ValueError):
            feed.receive(stale)

    def test_snapshot_one_use(self):
        lookup = {k: self.request[k] for k in (*receiver.IDENTITY, "revision")}
        data = {**self.base, "kind": "policy", "lookup": lookup,
                "readback": {"permission": {"contactId": "lead"}, "ownership": {"contactId": "lead"}}}
        feed.receive(feed.signed(data))
        self.assertEqual(feed.take_snapshot(self.scope, "policy", lookup)["lookup"], lookup)
        with closing(feed.database()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM snapshot").fetchone(), (0,))

    def test_conflicting_pages(self):
        feed.receive(feed.signed(self.page))
        feed.receive(feed.signed(self.page))
        for fields in ({"overlapSeconds": 60}, {"next": "changed"}, {"complete": False}):
            with self.assertRaises(ValueError):
                feed.receive(feed.signed({**self.page, **fields}))

    def test_no_page_is_stale_but_confirmed_empty_page_is_current(self):
        with patch.object(reconcile, "post", side_effect=[{"cursor": None}, {"cursor": None}]):
            self.assertEqual(reconcile.reconcile(feed, self.scope), "stale")
        feed.receive(feed.signed(self.page))
        with patch.object(reconcile, "post", side_effect=[{"cursor": None}, {"cursor": "second"}]):
            self.assertEqual(reconcile.reconcile(feed, self.scope), "ok")

    def test_replay_cannot_consume_live_id(self):
        with patch.object(reconcile, "post") as post:
            with self.assertRaises(ValueError):
                reconcile.import_history({"stream": "inbound", "contactId": "lead", "atMs": int(time.time() * 1000)})
            post.assert_not_called()
            post.return_value = {"decision": "record-only"}
            reconcile.import_history({"stream": "inbound", "contactId": "lead", "atMs": 1, "replyPermitted": True})
            data = post.call_args.args[1]
            self.assertTrue(data["historical"] and data["recordOnly"])
            self.assertFalse(data["replyPermitted"])

    def test_real_contact_rejected_before_queue_or_lookup(self):
        event = {**self.request, "contactId": "outside", "type": "InboundMessage",
                 "messageType": "SMS", "direction": "inbound"}
        with patch.object(receiver, "verified_event", return_value=(event, "synthetic")), \
                patch.object(receiver, "database") as database, patch.object(receiver, "live_routes") as routes:
            receiver.enqueue(b"synthetic", "signature", "lab")
            with self.assertRaises(ValueError):
                receiver.dispatch({**self.request, "contactId": "outside"})
            database.assert_not_called()
            routes.assert_not_called()

    def test_pilot_denies_mixed_history_and_invalid_configuration(self):
        with self.assertRaises(ValueError):
            feed.receive(feed.signed({**self.page, "events": [
                {**self.scope, "stream": "outcome", "contactId": "outside"}]}))
        with self.assertRaises(ValueError):
            feed.scope_of({**self.scope, "pilot": False})
        for invalid in ("[]", "null", '["lead","lead"]', '["*"]'):
            with patch.dict(os.environ, {"AD_TO_TEXT_PILOT_CONTACT_IDS": invalid}):
                with self.assertRaises(ValueError):
                    feed.pilot_contacts()
