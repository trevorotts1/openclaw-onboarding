"""F49-A1 and F49-A2: the scenarios behind client delivery and corrections.

F49-A1: trace cross-client links and recipient changes, send timeout, replay, opt-out, revoked approval
and duplicate schedule.
F49-A2: sent is not proof of receipt or reading.
"""
import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import delivery_fixtures as fx  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402


class DeliveryCase(unittest.TestCase):
    def world(self, channel=fx.DEFAULT, **more):
        return fx.World(self, channel=channel, **more)

    def delivery(self, world, delivery_key="report-1:owner-1", client_id="client-a"):
        return world.store.get(client_id, "report_delivery", delivery_key)


class TestA1SendSavesAndReplays(DeliveryCase):
    def test_a_send_saves_rendered_copy_permission_and_durable_key(self):
        w = self.world()
        w.approve("owner-1", channel="email")
        w.report("report-1", html="<h1>Week 51</h1>")
        answer = w.module.handle(w.command())
        self.assertEqual("done", answer["state"], answer["message"])
        self.assertEqual({"report_id": "report-1", "provider_status": "sent", "provider_message_id": "message-1"},
                         answer["details"])
        self.assertIn("not proof of receipt or reading", answer["message"])
        self.assertEqual(1, len(w.channel.sent))
        request = w.channel.sent[0]
        self.assertEqual("ufa-report:client-a:report-1:owner-1", request["request_key"])
        self.assertEqual(("owner-1", "email", "report", None),
                         (request["recipient_ref"], request["channel"], request["label"], request["corrects_report_id"]))
        self.assertEqual("<h1>Week 51</h1>", request["html"])
        body = self.delivery(w)["body"]
        self.assertEqual(("sent", "sent", 1), (body["state"], body["provider_status"], body["attempts"]))
        self.assertEqual(("approval-1", "grant:approval-1"), (body["approval_id"], body["grant_id"]))
        self.assertEqual((1, ["run-a"], w.store.get("client-a", "report", "report-1")["period"]),
                         (body["report_revision"], body["run_ids"], body["period"]))
        self.assertEqual(request["request_key"], body["provider_request_key"])
        self.assertEqual("message-1", body["provider_message_id"])
        self.assertEqual(hashlib.sha256(b"<h1>Week 51</h1>").hexdigest(), body["rendered_sha256"])
        self.assertEqual(b"<h1>Week 51</h1>", w.host.fetch_file("client-a", "run-a", body["rendered_file"]))
        self.assertEqual(body["rendered_file"], answer["evidence"])
        current = w.store.get("client-a", "report", "report-1")
        self.assertEqual((2, "sent"), (current["revision"], current["provider_status"]))
        self.assertEqual("not_sent", w.store.get("client-a", "report", "report-1", revision=1)["provider_status"])

    def test_replay_and_duplicate_schedule_never_send_twice(self):
        w = self.world()
        w.approve("owner-1")
        w.report("report-1")
        first = w.module.handle(w.command())
        self.assertEqual("done", first["state"])
        self.assertEqual(1, len(w.channel.sent))
        again = w.module.handle(w.command())
        self.assertEqual("done", again["state"])
        self.assertEqual(first["details"], again["details"])
        scheduled = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual("done", scheduled["state"])
        self.assertEqual(first["details"], scheduled["details"])
        self.assertEqual(1, len(w.channel.sent), "a replay or a second schedule tick sends nothing")
        stored = self.delivery(w)
        self.assertEqual((1, 2), (stored["body"]["attempts"], stored["revision"]))
        self.assertEqual(2, w.store.get("client-a", "report", "report-1")["revision"])
        # a second report may never take over a delivery key that belongs to another report
        w.report("report-9", delivery_key="report-1:owner-1")
        clash = w.module.handle(w.command(report_id="report-9", command_id="command-9", request_key="request-9"))
        self.assertEqual(("refused", "conflict"), (clash["state"], clash["failure_code"]))
        self.assertEqual(1, len(w.channel.sent))

    def test_recipient_and_channel_changes_block_the_old_report(self):
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-1"},
                                 {"status": "sent", "message_id": "message-2"})
        w = self.world(channel)
        w.approve("owner-1", channel="email")
        w.report("report-1")
        self.assertEqual("done", w.module.handle(w.command())["state"])
        w.approve("owner-2", channel="email")
        profile = w.store.get("client-a", "report_delivery_profile", "report-delivery-profile")
        self.assertEqual(("owner-2", 2), (profile["body"]["recipient_ref"], profile["revision"]))
        self.assertEqual("owner-1",
                         w.store.get("client-a", "report_delivery_profile", "report-delivery-profile", revision=1)["body"]["recipient_ref"])
        w.report("report-3", recipient_ref="owner-1", delivery_key="report-3:owner-1")
        w.plant_approval(approval_id="approval-3", object_id="report-3")
        stale = w.module.handle(w.command(report_id="report-3", command_id="command-3", request_key="request-3",
                                          approval_refs=["approval-3"]))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                         (stale["state"], stale["failure_code"], stale["retry"]))
        self.assertIn("owner-2", stale["message"])
        self.assertEqual(1, len(channel.sent))
        w.report("report-2", recipient_ref="owner-2")
        w.plant_approval(approval_id="approval-2", object_id="report-2")
        sent = w.module.handle(w.command(report_id="report-2", command_id="command-2", request_key="request-2",
                                         approval_refs=["approval-2"]))
        self.assertEqual(("done", "message-2"), (sent["state"], sent["details"]["provider_message_id"]))
        self.assertEqual("owner-2", channel.sent[1]["recipient_ref"])
        # a changed channel is refused the same way
        w.approve("owner-2", channel="telegram")
        w.report("report-4", recipient_ref="owner-2", channel="email")
        w.plant_approval(approval_id="approval-4", object_id="report-4")
        refused = w.module.handle(w.command(report_id="report-4", command_id="command-4", request_key="request-4",
                                            approval_refs=["approval-4"]))
        self.assertEqual(("refused", "stale_revision"), (refused["state"], refused["failure_code"]))
        self.assertIn("telegram", refused["message"])
        self.assertEqual(2, len(channel.sent))
        # a report for the new recipient under the old recipient's durable key conflicts, never re-sends
        w.report("report-5", recipient_ref="owner-2", channel="telegram", delivery_key="report-1:owner-1")
        clash = w.module.handle(w.command(report_id="report-5", command_id="command-5", request_key="request-5"))
        self.assertEqual(("refused", "conflict"), (clash["state"], clash["failure_code"]))
        self.assertEqual(2, len(channel.sent))


class TestA1CrossClient(DeliveryCase):
    def test_cross_client_report_approval_and_receipt_never_cross(self):
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-b1"},
                                 {"status": "sent", "message_id": "message-a1"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        foreign_client = w.module.handle(w.command(client_id="client-b"))
        self.assertEqual(("refused", "missing_prerequisite"),
                         (foreign_client["state"], foreign_client["failure_code"]))
        self.assertEqual(0, len(channel.sent))
        # client-b has its own report-1, but client-a's approval does not cover it
        w.report("report-1", client_id="client-b")
        crossed = w.module.handle(w.command(client_id="client-b"))
        self.assertEqual(("refused", "not_authorized"), (crossed["state"], crossed["failure_code"]))
        self.assertEqual(0, len(channel.sent))
        w.plant_approval(approval_id="approval-b", client_id="client-b", object_id="report-1")
        w.approve("owner-1", client_id="client-b")
        sent_b = w.module.handle(w.command(client_id="client-b", approval_refs=["approval-b"],
                                           command_id="command-b", request_key="request-b"))
        self.assertEqual("done", sent_b["state"])
        sent_a = w.module.handle(w.command())
        self.assertEqual("done", sent_a["state"])
        keys = [r["request_key"] for r in channel.sent]
        self.assertEqual(["ufa-report:client-b:report-1:owner-1", "ufa-report:client-a:report-1:owner-1"], keys)
        self.assertEqual("sent", self.delivery(w, client_id="client-b")["body"]["state"])
        self.assertEqual("sent", self.delivery(w)["body"]["state"])
        # a receipt for client-b's message cannot mark client-a's delivery, and the other way round
        with self.assertRaises(Refusal):
            w.module.record_receipt("client-a", "message-b1", "delivered")
        with self.assertRaises(Refusal):
            w.module.record_receipt("client-b", "message-a1", "delivered")
        self.assertEqual("sent", self.delivery(w)["body"]["state"])
        self.assertEqual("sent", self.delivery(w, client_id="client-b")["body"]["state"])
        done = w.module.record_receipt("client-b", "message-b1", "delivered")
        self.assertEqual("delivered", done["body"]["state"])
        self.assertEqual("sent", self.delivery(w)["body"]["state"])


class TestA1OptOut(DeliveryCase):
    def test_opt_out_blocks_only_that_client_and_recipient(self):
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-1"},
                                 {"status": "sent", "message_id": "message-2"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        opt = w.module.note_opt_out("client-a", "owner-1", workspace_id="workspace-a",
                                    location_id="location-a", reason="Asked to stop email.")
        self.assertEqual(("owner-1", "Asked to stop email."), (opt["body"]["recipient_ref"], opt["body"]["reason"]))
        again = w.module.note_opt_out("client-a", "owner-1", workspace_id="workspace-a", location_id="location-a")
        self.assertEqual(opt, again)
        blocked = w.module.handle(w.command())
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (blocked["state"], blocked["failure_code"], blocked["retry"]))
        self.assertIn("opted out", blocked["message"])
        self.assertEqual(0, len(channel.sent))
        self.assertIsNone(self.delivery(w))
        self.assertEqual("not_sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        # the same recipient id for another client is not suppressed
        w.plant_approval(approval_id="approval-b", client_id="client-b", object_id="report-1")
        w.approve("owner-1", client_id="client-b")
        w.report("report-1", client_id="client-b")
        sent_b = w.module.handle(w.command(client_id="client-b", approval_refs=["approval-b"],
                                           command_id="command-b", request_key="request-b"))
        self.assertEqual(("done", "message-1"), (sent_b["state"], sent_b["details"]["provider_message_id"]))
        # another approved recipient for client-a is not suppressed
        w.approve("owner-2")
        w.report("report-2", recipient_ref="owner-2")
        w.plant_approval(approval_id="approval-2", object_id="report-2")
        sent = w.module.handle(w.command(report_id="report-2", command_id="command-2", request_key="request-2",
                                         approval_refs=["approval-2"]))
        self.assertEqual(("done", "message-2"), (sent["state"], sent["details"]["provider_message_id"]))
        self.assertEqual(2, len(channel.sent))


class TestA1RevokedApproval(DeliveryCase):
    def test_revoked_or_expired_approval_stops_the_send(self):
        w = self.world()
        w.approve("owner-1")
        w.report("report-1")
        w.plant_approval(status="revoked")
        revoked = w.module.handle(w.command())
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (revoked["state"], revoked["failure_code"], revoked["retry"]))
        self.assertEqual(0, len(w.channel.sent))
        self.assertIsNone(self.delivery(w))
        self.assertEqual("not_sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        w.plant_approval(status="approved", expires_at="2026-12-22T14:29:00Z")
        expired = w.module.handle(w.command())
        self.assertEqual(("refused", "not_authorized"), (expired["state"], expired["failure_code"]))
        no_yes = w.module.handle(w.command(approval_refs=[]))
        self.assertEqual(("refused", "not_authorized"), (no_yes["state"], no_yes["failure_code"]))
        self.assertEqual(0, len(w.channel.sent))
        # a current yes sends; revoking the yes afterwards stops the next report
        w.plant_approval(status="approved", expires_at="2027-01-01T00:00:00Z")
        sent = w.module.handle(w.command())
        self.assertEqual("done", sent["state"])
        self.assertEqual(1, len(w.channel.sent))
        w.report("report-2")
        w.plant_approval(approval_id="approval-2", object_id="report-2", status="approved")
        self.assertEqual("done", w.module.handle(w.command(report_id="report-2", command_id="command-2",
                                                           request_key="request-2", approval_refs=["approval-2"]))["state"])
        self.assertEqual(2, len(w.channel.sent))
        w.report("report-3")
        w.plant_approval(approval_id="approval-3", object_id="report-3", status="approved")
        w.plant_approval(approval_id="approval-3", object_id="report-3", status="revoked")
        stopped = w.module.handle(w.command(report_id="report-3", command_id="command-3",
                                            request_key="request-3", approval_refs=["approval-3"]))
        self.assertEqual(("refused", "not_authorized"), (stopped["state"], stopped["failure_code"]))
        self.assertEqual(2, len(w.channel.sent))


class TestA1TimeoutAndReconcile(DeliveryCase):
    def test_a_send_timeout_is_unknown_never_done_and_not_resent(self):
        channel = fx.FakeChannel({"status": "timeout", "message_id": None})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        alone = w.module.handle(w.command())
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"),
                         (alone["state"], alone["failure_code"], alone["retry"]))
        self.assertEqual(1, len(channel.sent))
        body = self.delivery(w)["body"]
        self.assertEqual(("unknown", "unknown", 1), (body["state"], body["provider_status"], body["attempts"]))
        self.assertEqual("unknown", w.store.get("client-a", "report", "report-1")["provider_status"])
        repeat = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual("unknown", repeat["state"])
        self.assertEqual(1, len(channel.sent), "an unanswered send is never sent again")
        first = w.module.reconcile("client-a")
        self.assertEqual(("unknown", True), (first[0]["body"]["state"], first[0]["body"]["alerted"]))
        self.assertEqual(("ufa-report:client-a:report-1:owner-1", None), channel.asked[0])
        self.assertEqual(1, len(w.host.messages))
        text = list(w.host.messages.values())[0]
        self.assertIn("report-1", text)
        self.assertIn("owner-1", text)
        self.assertIn("report-1:owner-1", text)
        second = w.module.reconcile("client-a")
        self.assertEqual("unknown", second[0]["body"]["state"])
        self.assertEqual(1, len(w.host.messages), "the operator is told once per episode")
        self.assertEqual(1, len(channel.sent))

    def test_reconcile_resolves_an_uncertain_send_without_sending_again(self):
        channel = fx.FakeChannel({"status": "timeout", "message_id": None},
                                 status_answers=[{"status": "delivered", "message_id": "message-9"}])
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        w.module.handle(w.command())
        resolved = w.module.reconcile("client-a")
        body = resolved[0]["body"]
        self.assertEqual(("delivered", "delivered", "message-9"),
                         (body["state"], body["provider_status"], body["provider_message_id"]))
        self.assertEqual("delivered", w.store.get("client-a", "report", "report-1")["provider_status"])
        self.assertEqual(1, len(channel.sent))
        self.assertEqual({}, w.host.messages)
        again = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual(("done", "delivered"), (again["state"], again["details"]["provider_status"]))
        self.assertEqual(1, len(channel.sent))

    def test_reconcile_says_not_received_and_the_next_command_sends_once(self):
        channel = fx.FakeChannel({"status": "timeout", "message_id": None},
                                 {"status": "sent", "message_id": "message-5"},
                                 status_answers=[{"status": "not_received", "message_id": None}])
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        w.module.handle(w.command())
        found = w.module.reconcile("client-a")
        self.assertEqual(("failed", "not_sent", 1, False),
                         (found[0]["body"]["state"], found[0]["body"]["provider_status"],
                          found[0]["body"]["attempts"], found[0]["body"]["alerted"]))
        self.assertEqual("not_sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        self.assertEqual(1, len(channel.sent))
        again = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual(("done", "message-5"), (again["state"], again["details"]["provider_message_id"]))
        self.assertEqual(2, len(channel.sent))

    def test_a_provider_exception_is_unknown_and_is_not_retried(self):
        channel = fx.FakeChannel(TimeoutError("socket timed out"))
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        out = w.module.handle(w.command())
        self.assertEqual(("unknown", "after_reconcile"), (out["state"], out["retry"]))
        self.assertEqual(1, len(channel.sent))


class TestA1Retry(DeliveryCase):
    def test_a_confirmed_failure_is_retried_once_with_the_same_key_then_alerts(self):
        channel = fx.FakeChannel({"status": "failed", "message_id": None},
                                 {"status": "failed", "message_id": None})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        out = w.module.handle(w.command())
        self.assertEqual(("failed", "provider_refused", "after_owner"),
                         (out["state"], out["failure_code"], out["retry"]))
        self.assertEqual(2, len(channel.sent))
        self.assertEqual(["ufa-report:client-a:report-1:owner-1"] * 2, [r["request_key"] for r in channel.sent])
        body = self.delivery(w)["body"]
        self.assertEqual(("failed", "failed", 2, True),
                         (body["state"], body["provider_status"], body["attempts"], body["alerted"]))
        self.assertEqual("failed", w.store.get("client-a", "report", "report-1")["provider_status"])
        self.assertEqual(1, len(w.host.messages))
        self.assertIn("report-1", list(w.host.messages.values())[0])
        more = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual(("failed", "provider_refused", "after_owner"),
                         (more["state"], more["failure_code"], more["retry"]))
        self.assertEqual(2, len(channel.sent), "the one retry is not repeated")

    def test_a_confirmed_failure_retried_once_can_succeed(self):
        channel = fx.FakeChannel({"status": "failed", "message_id": None},
                                 {"status": "sent", "message_id": "message-2"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        out = w.module.handle(w.command())
        self.assertEqual("done", out["state"])
        self.assertEqual("message-2", out["details"]["provider_message_id"])
        self.assertEqual(2, len(channel.sent))
        self.assertEqual(channel.sent[0]["request_key"], channel.sent[1]["request_key"])
        body = self.delivery(w)["body"]
        self.assertEqual(("sent", 2, "message-2"),
                         (body["state"], body["attempts"], body["provider_message_id"]))
        self.assertEqual({}, w.host.messages)

    def test_a_failure_found_by_reconcile_gets_its_one_retry_on_the_next_command(self):
        channel = fx.FakeChannel({"status": "timeout", "message_id": None},
                                 {"status": "sent", "message_id": "message-7"},
                                 status_answers=[{"status": "failed", "message_id": None}])
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        self.assertEqual("unknown", w.module.handle(w.command())["state"])
        found = w.module.reconcile("client-a")
        self.assertEqual(("failed", "failed", 1, False),
                         (found[0]["body"]["state"], found[0]["body"]["provider_status"],
                          found[0]["body"]["attempts"], found[0]["body"]["alerted"]))
        self.assertEqual({}, w.host.messages)
        self.assertEqual(1, len(channel.sent))
        # the retry is an action: with the yes revoked first, nothing goes out
        w.plant_approval(status="revoked")
        blocked = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "not_authorized"), (blocked["state"], blocked["failure_code"]))
        self.assertEqual(1, len(channel.sent))
        w.plant_approval(status="approved")
        retried = w.module.handle(w.command(command_id="command-3", request_key="request-3"))
        self.assertEqual(("done", "message-7"), (retried["state"], retried["details"]["provider_message_id"]))
        self.assertEqual(2, len(channel.sent))
        self.assertEqual(channel.sent[0]["request_key"], channel.sent[1]["request_key"])
        self.assertEqual(2, self.delivery(w)["body"]["attempts"])

    def test_a_failed_receipt_after_the_last_attempt_alerts_the_operator(self):
        channel = fx.FakeChannel({"status": "failed", "message_id": None},
                                 {"status": "sent", "message_id": "message-2"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        self.assertEqual("done", w.module.handle(w.command())["state"])
        out = w.module.record_receipt("client-a", "message-2", "failed")
        self.assertEqual(("failed", "failed", 2, True),
                         (out["body"]["state"], out["body"]["provider_status"],
                          out["body"]["attempts"], out["body"]["alerted"]))
        self.assertEqual("failed", w.store.get("client-a", "report", "report-1")["provider_status"])
        self.assertEqual(1, len(w.host.messages))

    def test_a_failed_retry_that_then_times_out_stays_unknown_until_reconciled(self):
        channel = fx.FakeChannel({"status": "failed", "message_id": None},
                                 {"status": "timeout", "message_id": None},
                                 status_answers=[{"status": "unknown", "message_id": None},
                                                 {"status": "failed", "message_id": None}])
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        out = w.module.handle(w.command())
        self.assertEqual(("unknown", "after_reconcile"), (out["state"], out["retry"]))
        self.assertEqual(2, len(channel.sent))
        first = w.module.reconcile("client-a")
        self.assertEqual(("unknown", True), (first[0]["body"]["state"], first[0]["body"]["alerted"]))
        second = w.module.reconcile("client-a")
        self.assertEqual(("failed", "failed", True),
                         (second[0]["body"]["state"], second[0]["body"]["provider_status"], second[0]["body"]["alerted"]))
        self.assertEqual(2, len(channel.sent), "reconcile asks the provider and never sends")
        self.assertEqual(1, len(w.host.messages))
        self.assertEqual("failed", w.store.get("client-a", "report", "report-1")["provider_status"])
        after = w.module.handle(w.command(command_id="command-2", request_key="request-2"))
        self.assertEqual(("failed", "provider_refused"), (after["state"], after["failure_code"]))
        self.assertEqual(2, len(channel.sent))


class TestA1Correction(DeliveryCase):
    def test_a_correction_links_to_its_predecessor_and_a_foreign_one_is_refused(self):
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-1"},
                                 {"status": "sent", "message_id": "message-2"},
                                 {"status": "sent", "message_id": "message-3"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1", html="<h1>Week 51</h1>")
        self.assertEqual("done", w.module.handle(w.command())["state"])
        w.report("report-2", html="<h1>Week 51, corrected</h1>", corrects_report_id="report-1",
                 delivery_key="report-2:owner-1")
        w.plant_approval(approval_id="approval-2", object_id="report-2")
        correction = w.module.handle(w.command(report_id="report-2", command_id="command-2",
                                               request_key="request-2", approval_refs=["approval-2"]))
        self.assertEqual("done", correction["state"])
        request = channel.sent[1]
        self.assertEqual(("correction", "report-1"), (request["label"], request["corrects_report_id"]))
        self.assertEqual("<h1>Week 51, corrected</h1>", request["html"])
        body = self.delivery(w, "report-2:owner-1")["body"]
        self.assertEqual(("report-2", "correction", "report-1", "report-1:owner-1", "message-1"),
                         (body["report_id"], body["label"], body["corrects_report_id"],
                          body["predecessor_delivery_key"], body["predecessor_message_id"]))
        self.assertEqual("sent", self.delivery(w)["body"]["state"])
        # a correction that names a report of another client is refused and sends nothing
        w.report("report-b", client_id="client-b")
        w.report("report-3", corrects_report_id="report-b", delivery_key="report-3:owner-1")
        w.plant_approval(approval_id="approval-3", object_id="report-3")
        foreign = w.module.handle(w.command(report_id="report-3", command_id="command-3",
                                            request_key="request-3", approval_refs=["approval-3"]))
        self.assertEqual(("refused", "missing_prerequisite"), (foreign["state"], foreign["failure_code"]))
        self.assertEqual(2, len(channel.sent))
        # a correction still links to a predecessor that was stored but never delivered
        w.report("report-4", corrects_report_id="report-3", delivery_key="report-4:owner-1")
        w.plant_approval(approval_id="approval-4", object_id="report-4")
        later = w.module.handle(w.command(report_id="report-4", command_id="command-4",
                                          request_key="request-4", approval_refs=["approval-4"]))
        self.assertEqual("done", later["state"])
        link = self.delivery(w, "report-4:owner-1")["body"]
        self.assertEqual(("report-3:owner-1", None),
                         (link["predecessor_delivery_key"], link["predecessor_message_id"]))


class TestA2SentIsNotProof(DeliveryCase):
    def test_sent_is_not_proof_of_receipt_and_read_is_never_recorded(self):
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-1"})
        w = self.world(channel)
        w.approve("owner-1")
        w.report("report-1")
        out = w.module.handle(w.command())
        self.assertEqual("done", out["state"])
        self.assertEqual("sent", out["details"]["provider_status"])
        self.assertEqual(("sent", "sent"), (self.delivery(w)["body"]["state"],
                                            self.delivery(w)["body"]["provider_status"]))
        self.assertEqual("sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        for status in ("read", "opened", "read_receipt", "opened_at"):
            with self.assertRaises(Refusal):
                w.module.record_receipt("client-a", "message-1", status)
        self.assertEqual("sent", self.delivery(w)["body"]["state"])
        self.assertEqual("sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        # asking the provider: "sent" is still only sent, never delivered
        channel.status_answers = [{"status": "sent", "message_id": "message-1"}]
        reconciled = w.module.reconcile("client-a")
        self.assertEqual(("sent", "sent"), (reconciled[0]["body"]["state"], reconciled[0]["body"]["provider_status"]))
        self.assertEqual("sent", w.store.get("client-a", "report", "report-1")["provider_status"])
        self.assertEqual({}, w.host.messages)
        # only a provider delivery receipt marks it delivered
        done = w.module.record_receipt("client-a", "message-1", "delivered")
        self.assertEqual(("delivered", "delivered"), (done["body"]["state"], done["body"]["provider_status"]))
        self.assertEqual("delivered", w.store.get("client-a", "report", "report-1")["provider_status"])
        again = w.module.record_receipt("client-a", "message-1", "delivered")
        self.assertEqual(done, again)
        self.assertEqual(done["revision"], self.delivery(w)["revision"])
        # a late failure notice does not undo a confirmed delivery
        with self.assertRaises(Refusal):
            w.module.record_receipt("client-a", "message-1", "failed")
        self.assertEqual("delivered", self.delivery(w)["body"]["state"])
        with self.assertRaises(Refusal):
            w.module.record_receipt("client-a", "message-404", "delivered")
        values = [self.delivery(w)["body"]["state"], self.delivery(w)["body"]["provider_status"],
                  w.store.get("client-a", "report", "report-1")["provider_status"]]
        self.assertEqual(["delivered", "delivered", "delivered"], values)


class TestGatesAndInputs(DeliveryCase):
    def test_switched_off_channel_and_preview_refuse_and_say_so(self):
        off_world = self.world(channel=None)
        off_world.approve("owner-1")
        off_world.report("report-1")
        off = off_world.module.handle(off_world.command())
        self.assertEqual(("refused", "unavailable", "never"),
                         (off["state"], off["failure_code"], off["retry"]))
        self.assertIn("switched off", off["message"])
        self.assertIsNone(self.delivery(off_world))
        self.assertEqual("not_sent", off_world.store.get("client-a", "report", "report-1")["provider_status"])
        channel = fx.FakeChannel({"status": "sent", "message_id": "message-1"})
        preview_world = self.world(channel)
        preview_world.approve("owner-1", delivery_enabled=False)
        preview_world.report("report-1")
        preview = preview_world.module.handle(preview_world.command())
        self.assertEqual(("refused", "unavailable", "after_owner"),
                         (preview["state"], preview["failure_code"], preview["retry"]))
        self.assertIn("preview", preview["message"])
        self.assertEqual(0, len(channel.sent))
        no_profile = self.world(channel)
        no_profile.report("report-1")
        missing = no_profile.module.handle(no_profile.command())
        self.assertEqual(("refused", "missing_prerequisite"), (missing["state"], missing["failure_code"]))
        unrendered = self.world(channel)
        unrendered.approve("owner-1")
        unrendered.report("report-2", text_file="runs/client-a/run-a/reports/absent.html")
        unrendered.plant_approval(approval_id="approval-2", object_id="report-2")
        gone = unrendered.module.handle(unrendered.command(report_id="report-2", command_id="command-2",
                                                           request_key="request-2", approval_refs=["approval-2"]))
        self.assertEqual(("refused", "missing_prerequisite"), (gone["state"], gone["failure_code"]))
        self.assertEqual(0, len(channel.sent))

    def test_bad_inputs_and_wrong_commands_are_refused_before_anything_happens(self):
        w = self.world()
        w.approve("owner-1")
        broken = w.command()
        broken["inputs"]["something_else"] = 1
        with self.assertRaises(records.ContractError):
            w.module.handle(broken)
        other = contract_tests.command("campaign.set_mode", approval_refs=["approval-1"])
        answer = w.module.handle(other)
        self.assertEqual(("refused", "unsupported"), (answer["state"], answer["failure_code"]))
        w.report("report-1")
        wrong_target = w.module.handle(w.command(target_id="report-2"))
        self.assertEqual(("refused", "invalid_input"), (wrong_target["state"], wrong_target["failure_code"]))
        no_report = w.module.handle(w.command(report_id="report-404", command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "missing_prerequisite"), (no_report["state"], no_report["failure_code"]))
        self.assertEqual(0, len(w.channel.sent))
        with self.assertRaises(records.ContractError):
            w.module.approve_recipient("client-a", "owner-1", workspace_id="workspace-a",
                                       location_id="location-a", channel="pigeon")
        with self.assertRaises(records.ContractError):
            w.module.note_opt_out("client-a", "not an id", workspace_id="workspace-a", location_id="location-a")
        for call in (lambda: w.module.approve_recipient("", "owner-1", workspace_id="workspace-a", location_id="location-a"),
                     lambda: w.module.reconcile(""),
                     lambda: w.module.record_receipt("", "message-1", "delivered"),
                     lambda: w.module.note_opt_out("", "owner-1", workspace_id="workspace-a", location_id="location-a")):
            with self.assertRaises(NoClient):
                call()
        with self.assertRaises(Refusal):
            w.module.record_receipt("client-a", "message-1", "maybe")

    def test_the_rendered_copy_and_durable_key_are_saved_before_the_channel_is_called(self):
        w = self.world()
        peek = {}

        class Peek(fx.FakeChannel):
            def send(self, request):
                record = w.store.get("client-a", "report_delivery", request["delivery_key"])
                peek["record"] = record
                peek["file"] = w.host.fetch_file("client-a", "run-a", record["body"]["rendered_file"]) if record else None
                return super().send(request)

        w.module.channel = Peek({"status": "sent", "message_id": "message-1"})
        w.approve("owner-1")
        w.report("report-1", html="<h1>Saved first</h1>")
        out = w.module.handle(w.command())
        self.assertEqual("done", out["state"])
        saved = peek["record"]
        self.assertEqual(("queued", "ufa-report:client-a:report-1:owner-1", "approval-1"),
                         (saved["body"]["state"], saved["body"]["provider_request_key"], saved["body"]["approval_id"]))
        self.assertEqual(b"<h1>Saved first</h1>", peek["file"])

    def test_approving_a_recipient_is_revisioned_and_idempotent(self):
        w = self.world()
        first = w.approve("owner-1", approved_by="owner-1")
        self.assertEqual((1, "owner-1", "email", True),
                         (first["revision"], first["body"]["recipient_ref"], first["body"]["channel"],
                          first["body"]["delivery_enabled"]))
        same = w.approve("owner-1", approved_by="owner-1")
        self.assertEqual(first, same)
        changed = w.approve("owner-2", approved_by="owner-1")
        self.assertEqual((2, "owner-2"), (changed["revision"], changed["body"]["recipient_ref"]))
        old = w.store.get("client-a", "report_delivery_profile", "report-delivery-profile", revision=1)
        self.assertEqual("owner-1", old["body"]["recipient_ref"])


if __name__ == "__main__":
    unittest.main()
