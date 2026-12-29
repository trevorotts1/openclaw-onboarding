"""A STOP under the account's name is stored even when the owner statement cannot be used."""
from contextlib import closing
import itertools
import shutil
import unittest
from unittest.mock import patch

import connection
import ghl_ingress
import provider_feed as feed
import receiver
import test_app_account as app
import webhook_bridge as bridge
from crm import owner_policy
from crm.inbound import release


class NamedStopTests(unittest.TestCase):
    def setUp(self):
        # The L1c harness, borrowed without rerunning its tests.
        self.app = app.AppAccountTests("test_an_app_text_is_claimed_with_the_shared_record")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()

    def assert_stop_recorded(self):
        posted = []

        def post(action, data, *args, **kwargs):
            posted.append((action, data["optOut"], data["suppressed"], data["replyPermitted"], data["to"]))
            self.assertIs(data["observationOnly"], True)
            return {"decision": "record-only"}

        self.app.new_text(body="STOP")
        raw, signature = self.app.callback()
        with patch.object(connection, "post", post):
            receiver.initialize()
            receiver.enqueue(raw, signature, app.KID)
            self.assertEqual(self.states(), ["stop"])
            receiver.maintain()
        self.assertEqual(posted, [("events/inbound", True, True, False, app.LINE)])
        self.assertEqual(self.states(), ["record-only"])

    def states(self):
        with closing(receiver.database()) as db:
            return [row[0] for row in db.execute("SELECT state FROM webhook")]

    def test_with_no_statement(self):
        shutil.rmtree(self.app.root / "owner-statements")
        self.assert_stop_recorded()

    def test_with_the_statement_withdrawn(self):
        owner_policy.withdraw("offer")
        self.assert_stop_recorded()

    def test_with_the_statement_expired(self):
        owner_policy.record("offer", 1, app.LINE, "lead", "Owner Name", "approval-1", now=app.NOW - 31 * 86400)
        self.assert_stop_recorded()

    def test_with_two_pilot_contacts(self):
        self.app.configure(pilot=True, contacts=("lead", "second"))
        self.assert_stop_recorded()

    # ---- a STOP after the route ran out or was switched off ----------------------------------------

    def off(self):
        """The three ways a registered route stops being live. time.time is the sample's fixed clock."""
        return {"expired": {"expiresAt": app.NOW - 1}, "disabled": {"enabled": False},
                "unobserved": {"observedAt": int(app.NOW) - 25 * 3600}}

    def routes(self, *entries):
        self.app.private("routes.json", {"scope": feed.installation(), "campaigns": list(entries)})

    def start(self, change):
        """A fresh box whose one registered route has `change` applied."""
        self.setUp()
        self.routes({**self.app.route, **change})

    def test_on_a_run_out_route(self):
        for name, change in self.off().items():
            with self.subTest(route=name):
                self.start(change)
                self.assert_stop_recorded()

    def numbered(self, body):
        """A text sent to the line's number, and what the private source would answer for it."""
        self.app.signed_copy = {"to": app.LINE}
        self.app.new_text(body=body, to=app.LINE)
        proof = {"observedAtMs": int(app.NOW * 1000), "evidenceRef": "fixture"}
        who = dict(proof, locationId="lab", contactId="lead", conversationId="thread", receivingNumber=app.LINE)
        return dict(ownership=dict(who, owner="none", activeAgentId=None), line=dict(
            proof, locationId="lab", phoneNumber=app.LINE, active=True, smsCapable=True),
            permission=dict(who, replyPermitted=True, globalDnd=False, smsDnd=False,
                            locationSuppressed=False, smsOptOut=False),
            contact=dict(proof, locationId="lab", contactId="lead", verifiedSender=app.SENDER),
            conversation=dict(proof, evidenceRef="fixture-conversation", record={"id": "thread", "locationId": "lab", "contactId": "lead"}),
            message=dict(proof, evidenceRef="fixture-message", record={**self.app.hello, "id": "hello", "messageId": "hello",
                                        "messageType": "SMS", "type": 2}))

    def test_sent_to_the_number_on_a_run_out_route(self):
        """The private-source path: it re-reads the route after the CRM snapshot."""
        for name, change in self.off().items():
            with self.subTest(route=name):
                self.start(change)
                capture = self.numbered("STOP")
                posted = []

                def claim(job, event):
                    posted.append((event["optOut"], event["replyPermitted"]))
                    return {"decision": "record-only"}

                with patch.object(ghl_ingress, "snapshot", lambda *a: capture), \
                        patch.object(feed, "claim_inbound", claim):
                    receiver.initialize()
                    receiver.enqueue(*self.app.callback(), app.KID)
                    self.assertEqual(self.states(), ["stop"])
                    receiver.maintain()
                self.assertEqual((posted, self.states()), ([(True, False)], ["record-only"]))

    def test_an_old_entry_for_another_line_does_not_hide_a_live_one(self):
        old = {**self.app.route, "campaignId": "old", "prefix": "WXYZ", "number": "+12025550199", "enabled": False}
        self.app.private("scopes.json", [{"locationId": "lab", "provider": "ghl", "campaignId": c, "pilot": True}
                                         for c in ("offer", "old")])
        self.routes(old, self.app.route)
        self.assert_stop_recorded()

    def test_a_bad_old_entry_does_not_lose_the_stop(self):
        self.routes({"enabled": False}, "junk", {**self.app.route, "enabled": False})
        self.assert_stop_recorded()

    def test_a_refused_hand_on_stays_stop_and_is_retried(self):
        self.routes({**self.app.route, "enabled": False})
        self.app.new_text(body="STOP")
        receiver.initialize()
        receiver.enqueue(*self.app.callback(), app.KID)
        with patch.object(connection, "post", side_effect=OSError("refused")), self.assertRaises(Exception):
            receiver.maintain()
        with closing(receiver.database()) as db, db:
            state, expires, raw = db.execute("SELECT state,expires,raw FROM webhook").fetchone()
            self.assertEqual((state, raw is not None), ("stop", True))
            self.assertTrue(app.NOW < expires <= app.NOW + 300)
            db.execute("UPDATE webhook SET expires=0")  # the wait is over
        with patch.object(connection, "post", return_value={"decision": "record-only"}):
            receiver.maintain()
        self.assertEqual(self.states(), ["record-only"])

    # ---- a softer stop wording: the contact is held and the owner is told ----------------------------

    def report(self):
        """The next route report, from the route file as it stands."""
        class Done(BaseException):
            pass

        sent = []
        with patch.object(bridge, "fetch_verification_key", side_effect=OSError("offline")), \
                patch.object(connection, "post", lambda action, data, **_: sent.append(data)), \
                patch.object(receiver.ROUTE_REPORT_WAKE, "wait", side_effect=Done), \
                self.assertRaises(Done):
            receiver.route_reports()
        return sent[0]

    def reported(self, **change):
        """The owner notices in the next route report, with the one campaign live again as `change` says."""
        self.routes({**self.app.route, **change})
        return [(i["campaignId"], i["revision"], i["reason"]) for i in self.report()["inboundIssues"]]

    def soft_stop(self):
        self.app.signed_copy = {"to": app.LINE}
        self.app.new_text(body="please stop texting me", to=app.LINE)
        receiver.initialize()
        receiver.enqueue(*self.app.callback(), app.KID)

    def test_a_hold_is_reported_under_its_campaign_while_nothing_is_live_until_it_is_settled(self):
        for name in ("expired", "disabled"):
            with self.subTest(route=name):
                self.start(self.off()[name])
                self.soft_stop()
                sent = self.report()
                self.assertEqual((sent["routes"], sent["inboundIssues"]), ([], []))
                self.assertEqual([h["campaignId"] for h in sent["held"]], ["offer"])
                self.assertEqual(sorted(sent["held"][0]), ["campaignId", "observed"])
                with closing(receiver.database()) as db, db:
                    self.assertTrue(release(db, "lab", "lead"))
                self.assertEqual(self.report()["held"], [])

    def test_a_hold_names_the_switched_off_campaign_on_its_line_not_a_live_one_elsewhere(self):
        other = {**self.app.route, "campaignId": "other", "prefix": "WXYZ", "number": "+12025550199"}
        self.app.private("scopes.json", [{"locationId": "lab", "provider": "ghl", "campaignId": c, "pilot": True}
                                         for c in ("offer", "other")])
        self.routes({**self.app.route, "enabled": False}, other)
        self.soft_stop()
        sent = self.report()
        self.assertEqual([h["campaignId"] for h in sent["held"]], ["offer"])
        self.assertEqual([i["campaignId"] for i in sent["inboundIssues"]], ["other"])  # as before

    def test_a_softer_stop_on_a_run_out_route_leaves_one_owner_notice(self):
        for name, change in self.off().items():
            with self.subTest(route=name):
                self.start(change)
                self.app.signed_copy = {"to": app.LINE}
                self.app.new_text(body="please stop texting me", to=app.LINE)
                receiver.initialize()
                for _ in range(2):
                    try:
                        receiver.enqueue(*self.app.callback(), app.KID)
                    except ValueError:  # an entry unobserved for a day fails the whole live list, as before
                        self.assertEqual(name, "unobserved")
                with closing(receiver.database()) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM maybe_stop").fetchone()[0], 1)
                    self.assertEqual([r for r, in db.execute("SELECT reason FROM inbound_issue")], ["stop-unclear"])
                # It reaches the owner once the campaign is live, even as a newer revision.
                for revision in (1, 2):
                    self.assertEqual(self.reported(revision=revision), [("offer", revision, "stop-unclear")])

    def test_a_notice_of_an_older_revision_or_a_gone_campaign_is_reported_once_under_the_live_one(self):
        receiver.initialize()
        with closing(receiver.database()) as db, db:
            db.executemany("INSERT INTO inbound_issue VALUES(?,?,?,1)", [
                ("offer", 1, "stop-unclear"), ("offer", 7, "stop-unclear"), ("gone", 1, "stop-unclear"),
                ("offer", 7, "delivery_readback_missing"), ("gone", 1, "stop-not-enforced")])
        self.assertEqual(self.reported(revision=2), [("offer", 2, "stop-unclear")])

    def test_a_line_in_no_entry_stores_nothing(self):
        for change in ({}, {"enabled": False}):
            with self.subTest(change=change):
                self.start(change)
                self.app.new_text(body="STOP")
                self.app.signed_copy = {"to": "+12025550199"}
                receiver.initialize()
                receiver.enqueue(*self.app.callback(), app.KID)
                self.assertEqual(self.states(), [])

    def request(self):
        return {"locationId": "lab", "messageId": "hello", "contactId": "lead", "conversationId": "thread",
                "to": app.LINE, "campaignId": "offer", "revision": 1, "pilot": True}

    def test_an_ordinary_text_on_a_run_out_route_is_never_queued(self):
        for name, change in self.off().items():
            with self.subTest(route=name):
                self.start(change)
                self.app.signed_copy = {"to": app.LINE}
                self.app.new_text(body="Here's my priority code: ABCD-A-TEST234567", to=app.LINE)
                receiver.initialize()
                try:
                    receiver.enqueue(*self.app.callback(), app.KID)
                except ValueError:  # an entry unobserved for a day fails the whole live list, as before
                    self.assertEqual(name, "unobserved")
                self.assertEqual(self.states(), [])
                with patch.object(receiver.time, "monotonic", itertools.count(0, 10).__next__):
                    self.assertEqual(receiver.guard_response(self.request())["decision"], "review")

    def test_a_text_queued_before_the_route_ran_out_cannot_claim(self):
        def run(change, numbered):
            self.start({})
            body = "Here's my priority code: ABCD-A-TEST234567"
            capture = self.numbered(body) if numbered else None
            if not numbered:
                self.app.new_text(body=body)
            snapshot = (lambda *a: capture) if numbered else ghl_ingress.snapshot
            receiver.initialize()
            receiver.enqueue(*self.app.callback(), app.KID)
            self.assertEqual(self.states(), ["waiting"])
            self.routes({**self.app.route, **change})
            with patch.object(ghl_ingress, "snapshot", snapshot), \
                    patch.object(ghl_ingress, "submit_signed_inbound",
                                 return_value={"decision": "record-only"}) as submit:
                try:
                    receiver.dispatch(self.request())
                except ValueError:
                    pass
            return submit.call_count

        for numbered in (False, True):
            with self.subTest(numbered=numbered):  # control: on a live route this text reaches Command Center
                self.assertEqual(run({}, numbered), 1)
            for name, change in self.off().items():
                with self.subTest(route=name, numbered=numbered):
                    self.assertEqual((run(change, numbered), self.states()), (0, ["uncertain"]))

    def test_status_counts_only_live_routes(self):
        receiver.initialize()
        self.assertEqual(receiver.status()["activeRoutes"], 1)
        for change in ({"enabled": False}, {"expiresAt": app.NOW - 1}):
            self.routes({**self.app.route, **change})
            self.assertEqual((receiver.status()["activeRoutes"], len(ghl_ingress.stop_routes())), (0, 1))


if __name__ == "__main__":
    unittest.main()
