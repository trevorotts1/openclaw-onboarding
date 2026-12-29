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


class CallbackStatusTests(unittest.TestCase):
    def test_transient_lookup_or_storage_outage_requests_redelivery(self):
        from http.client import HTTPMessage
        from io import BytesIO
        from webhook_bridge import BridgeRefused

        handler = receiver.Handler.__new__(receiver.Handler)
        handler.path = "/v1/webhook"
        handler.requestline = "POST /v1/webhook HTTP/1.1"
        handler.headers = HTTPMessage()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Content-Length"] = "2"
        handler.headers["X-GHL-Signature"] = "fixture"
        handler.headers["X-GHL-Signature-Kid"] = "fixture"
        cases = {"private-state-volume-unavailable": 503, "verification-key-lookup-unavailable": 503,
                 "webhook-signature-invalid": 400, "verification-key-inactive": 400}
        for code in (403, 404, 408, 425, 429, 500, 503, 599):
            cases["verification-key-lookup-http-" + str(code)] = 400 if code in (403, 404) else 503
        for reason, status in cases.items():
            handler.rfile = BytesIO(b"{}")
            with self.subTest(reason=reason), patch.object(handler, "reply") as reply, \
                    patch.object(receiver, "accept_webhook", side_effect=BridgeRefused(reason)):
                handler.do_POST()
                reply.assert_called_once_with(status, {"decision": "review",
                    "reason": "source-unavailable" if status == 503 else "invalid-proof"})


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

    def test_existing_crm_sender_owner_observes_followup_and_stop(self):
        import ghl_ingress as ingress
        from datetime import datetime, timezone
        from crm.journal import InstallationBlocked

        line = self.request["to"]
        route = {**self.scope, "prefix": "ABCD", "number": line, "revision": 1}
        proof = {"observedAtMs": int(time.time() * 1000), "evidenceRef": "fixture"}
        who = dict(proof, locationId="lab", contactId="lead", conversationId="thread", receivingNumber=line)
        owner = dict(who, owner="crm_sender_pro")
        event = {**self.request, "type": "InboundMessage", "direction": "inbound",
                 "messageType": "TYPE_CUSTOM_SMS", "conversationProviderId": "fixture",
                 "from": "+12025550111", "dateAdded": datetime.now(timezone.utc).isoformat()}
        capture = dict(ownership=owner, permission=dict(who, replyPermitted=True, globalDnd=False,
                       smsDnd=False, locationSuppressed=False, smsOptOut=False),
                       line=dict(proof, locationId="lab", phoneNumber=line, active=True, smsCapable=True),
                       contact=dict(proof, locationId="lab", contactId="lead", verifiedSender=event["from"]))
        with patch.object(ingress, "live_routes", return_value=[route]), \
             patch.object(ingress, "verified_event", return_value=(event, "proof")), \
             patch("crm.registered_lines.registered_number"), \
             patch("connection.post", return_value={"decision": "record-only"}) as post:
            for body in ("tell me more", "STOP"):
                event.update(body=body, messageId="second" if body != "STOP" else "third")
                capture["message"] = dict(proof, record=dict(event, id=event["messageId"], type=20))
                self.assertEqual(ingress.classify(event, [route]), ("observe", route))
                result = ingress.process(b"fixture", "sig", "kid", "offer", lambda _: capture, observe=True)
                self.assertEqual(result, {"decision": "record-only"})
                action, sent = post.call_args.args
                self.assertEqual(action, "events/inbound")
                self.assertEqual(sent["owner"], "crm_sender_pro")
                self.assertTrue(sent["observationOnly"])
                self.assertFalse(sent["replyPermitted"])
                self.assertEqual((sent["suppressed"], sent["optOut"]), (body == "STOP",) * 2)
            for invalid in ({"owner": "unknown"}, {"receivingNumber": "+12025550158"}):
                with patch.dict(owner, invalid), self.assertRaises(InstallationBlocked):
                    ingress.process(b"fixture", "sig", "kid", "offer", lambda _: capture, observe=True)
            self.assertEqual(post.call_count, 2)

    def test_a_held_contact_gets_no_reply_from_the_provider_feed_until_released(self):
        import ghl_ingress as ingress
        from datetime import datetime, timezone
        from crm.inbound import release, stop_source

        line = self.request["to"]
        route = {**self.scope, "prefix": "ABCD", "number": line, "revision": 1}
        proof = {"observedAtMs": int(time.time() * 1000), "evidenceRef": "fixture"}
        who = dict(proof, locationId="lab", contactId="lead", conversationId="thread", receivingNumber=line)
        event = {**self.request, "type": "InboundMessage", "direction": "inbound", "messageType": "SMS",
                 "from": "+12025550111", "dateAdded": datetime.now(timezone.utc).isoformat()}
        capture = dict(ownership=dict(who, owner="none"), permission=dict(who, replyPermitted=True, globalDnd=False,
                       smsDnd=False, locationSuppressed=False, smsOptOut=False),
                       line=dict(proof, locationId="lab", phoneNumber=line, active=True, smsCapable=True),
                       contact=dict(proof, locationId="lab", contactId="lead", verifiedSender=event["from"]))

        def send(body, message, decision="record-only"):
            """The receiver's own signed payload, as Command Center gets it from a claimable text."""
            event.update(body=body, messageId=message)
            capture["message"] = dict(proof, record=dict(event, id=message, type=2))
            payloads = []
            with patch.object(ingress, "verified_event", return_value=(event, "proof")), \
                 patch.object(ingress, "signed", side_effect=lambda p: payloads.append(p)), \
                 patch.object(ingress, "receive"):
                ingress.process(b"fixture", "sig", "kid", "offer", lambda _: capture, observe=True)
            result = {"decision": decision, "campaignId": payloads[0]["campaignId"], "revision": 1}
            with patch.object(feed, "claim_inbound", return_value=result) as claim:
                feed.receive(ingress.signed(dict(payloads[0], observationOnly=False)), allow_inbound=True)
            sent = claim.call_args.args[1]
            return sent["replyPermitted"], sent["suppressed"], sent["optOut"]

        with patch.object(ingress, "live_routes", return_value=[route]), \
             patch("crm.registered_lines.registered_number"):
            self.assertEqual(send("what time?", "a"), (True, False, False))
            self.assertEqual(send("please remove me", "b"), (False, False, False))
            receiver.initialize()  # restart
            self.assertEqual(send("what time?", "c"), (False, False, False))
            with closing(feed.database()) as db, db:
                self.assertIsNone(stop_source(db, "lab", "lead"))
                self.assertTrue(release(db, "lab", "lead"))
            self.assertEqual(send("what time?", "d"), (True, False, False))
            self.assertEqual(send("ABCD-A-TEST234567. STOP", "e"), (False, True, True))

            # A stop that arrives on this path is recorded; after a claim the owner is told as well.
            def told():
                with closing(feed.database()) as db:
                    return [r[0] for r in db.execute("SELECT reason FROM inbound_issue")]

            with closing(feed.database()) as db, db:
                self.assertEqual(stop_source(db, "lab", "lead"), "customer")
                self.assertTrue(release(db, "lab", "lead"))
                db.execute("DELETE FROM inbound_issue")
            send("what time?", "f", "claimed")
            self.assertEqual(told(), [])
            send("stop texting me", "g")
            self.assertEqual(told(), ["stop-unclear"])

    def test_a_stop_reaches_the_crm_without_the_poll_and_ahead_of_waiting_rows(self):
        from crm.inbound import queue_stop
        now, asked = int(time.time()), []
        with closing(feed.database()) as db, db:
            for contact, state, at in (("back", "release", now), ("older", "pending", now - 60),
                                       ("newer", "pending", now - 30)):
                queue_stop(db, "lab", contact)
                db.execute("UPDATE stop_enforce SET state=?,at=? WHERE contact=?", (state, at, contact))

        def ask(_, contact):
            asked.append(contact)
            if contact == "newer":
                self.queue("STOP")  # arrives while the pass is running
            if contact == "back":
                raise SystemExit  # ends the endless loop

        started = time.monotonic()
        with patch("crm.highlevel.HighLevel"), patch("crm.dnd.enforce", side_effect=ask), \
                patch("crm.dnd.release", side_effect=ask), self.assertRaises(SystemExit):
            receiver.stop_loop()
        self.assertEqual(asked, ["newer", "lead", "older", "back"])
        self.assertLess(time.monotonic() - started, 4)  # the poll is 5 seconds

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

    def test_claim_reply_matches_the_saved_yes_no_step(self):
        # The saved step compares text; how HighLevel treats a number against text is not proven.
        from crm.skill44 import _as_stored
        values = {"$ATS.DECISION_FIELD": "1.response.decision", "$ATS.CLAIMED": "claimed",
                  "$ATS.RESPONSE_CAMPAIGN_FIELD": "1.response.campaignId", "$ATS.CAMPAIGN_ID": "offer",
                  "$ATS.RESPONSE_REVISION_FIELD": "1.response.revision", "$ATS.REVISION": 1}
        template = json.loads((Path(receiver.__file__).parent / "crm/templates/workflow.json").read_text())
        step = template["nodes"]["eligible"]["attributes"]
        conditions = step["branches"][0]["segments"][0]["conditions"]
        for condition in conditions:
            condition.update({key: values[condition[key]] for key in ("conditionSubType", "conditionValue")})
        _as_stored("eligible", step, values["$ATS.RESPONSE_REVISION_FIELD"])
        self.queue()
        with patch.object(receiver, "process", return_value={"decision": "claimed", "campaignId": "offer",
                         "revision": 1, "code": "ABCD-A-TEST234567", "variant": "A"}):
            reply = receiver.dispatch(self.request)
        self.assertEqual(len(conditions), 3)
        for condition in conditions:
            self.assertEqual(reply[condition["conditionSubType"].rsplit(".", 1)[1]], condition["conditionValue"])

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
