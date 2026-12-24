"""F53b rows A1 to A4, A6 and A7 for the onboarding approval bridge.

The real adapter, the real child code and F03's real Authority run against a fake Command Center
behind the host's child runner. No network, no browser and no credential are used."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from _world import BASE, OWNER, TOKEN, World  # noqa: E402
from ufa.adapters.approvals import Approvals, cc_child, plan_sha256  # noqa: E402
from ufa.campaign.commands.dispatcher import Dispatcher  # noqa: E402
from ufa.campaign.stages.reporter import StageReporter  # noqa: E402
from ufa.core.authority.authority import APPROVAL_KINDS, Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, NotAvailable  # noqa: E402

# One owner yes of each frozen kind: the action, the object and the amount it binds (F03's table).
AT_WORK = (
    ("plan_build", "page_set.build", {"kind": "funnel", "id": "run-a:class", "revision": 1}, None),
    ("paid_asset_budget", "picture.make", {"kind": "creative", "id": "creative-1", "revision": 1},
     {"amount_minor": 500, "currency": "USD"}),
    ("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1}, None),
    ("automation_write", "records.write", {"kind": "field", "id": "run-a:audience", "revision": 1}, None),
    ("traffic_routing", "split.start", {"kind": "experiment", "id": "experiment-1", "revision": 1}, None),
    ("paid_launch", "ads.launch", {"kind": "ad_set", "id": "ads-1", "revision": 1},
     {"amount_minor": 5000, "currency": "USD"}),
    ("report_delivery", "report.send", {"kind": "report", "id": "report-1", "revision": 1}, None),
)
MONEY = {"amount_minor": 5000, "currency": "USD"}


def make_request(kind, action, obj, *, amount=None, plan="Do the step for the owner.", audience="Solo owners",
                 expires_at="2027-01-01T00:00:00Z", undo="Put it back as it was."):
    return {"kind": kind, "action": action, "object": dict(obj), "plan": plan, "audience": audience,
            "amount": amount, "expires_at": expires_at, "undo": undo}


def ask_command(request, *, command_id="command-ask-1", request_key="request-ask-1",
                client_id="client-a", run_id="run-a", principal=None):
    cmd = contract_tests.command("approval.ask", command_id=command_id, request_key=request_key,
                                 client_id=client_id, run_id=run_id)
    cmd["target"] = {"kind": request["object"]["kind"], "id": request["object"]["id"]}
    cmd["inputs"] = {"request": request}
    if principal is not None:
        cmd["principal"] = principal
    return cmd


def ask_ok(world, request, **more):
    result = world.adapter.handle(ask_command(request, **more))
    assert result["state"] == "done", result
    records.check("result", result)
    return result["details"]["approval_id"], result


class TestReadAndPermissionTranslation(unittest.TestCase):
    """F53-A1: every frozen kind translates both ways, and reads are scoped to one client."""

    def test_every_frozen_kind_translates_through_ask_and_read(self):
        self.assertEqual(set(APPROVAL_KINDS), {row[0] for row in AT_WORK})
        self.assertEqual(7, len(AT_WORK))
        for number, (kind, action, obj, amount) in enumerate(AT_WORK, 1):
            with World() as w:
                request = make_request(kind, action, obj, amount=amount)
                approval_id, _ = ask_ok(w, request, command_id=f"ask-{number}", request_key=f"key-{number}")
                self.assertEqual(w.cc.requests[approval_id]["kind"], kind)
                post = w.asked()
                self.assertEqual((BASE + "/api/approval-requests", post["body"]["kind"], post["body"]["action"],
                                  post["body"]["object_key"], post["body"]["location_id"]),
                                 (BASE + "/api/approval-requests", kind, action, obj["id"], "location-a"))
                self.assertEqual(plan_sha256("client-a", "location-a", "run-a", request), post["body"]["plan_sha256"])
                self.assertEqual(64, len(post["body"]["plan_sha256"]))
                self.assertIn(request["plan"], post["body"]["summary"])
                self.assertIn(request["audience"], post["body"]["summary"])
                self.assertIn(request["undo"], post["body"]["summary"])
                if kind == "paid_asset_budget":
                    self.assertEqual((amount["amount_minor"], amount["currency"]),
                                     (post["body"]["cap_minor"], post["body"]["currency"]))
                else:
                    self.assertNotIn("cap_minor", post["body"])
                    self.assertNotIn("currency", post["body"])

                # Pending: no yes exists yet, and nothing is decided by the agent.
                pending = records.check_shape("approval", w.adapter.read("client-a", approval_id))
                self.assertEqual(("pending", None, None, None, approval_id),
                                 (pending["status"], pending["decided_by"], pending["decided_at"],
                                  pending["decided_in"], pending["approval_id"]))
                self.assertEqual(request, pending["request"])

                # The owner decides on Command Center's page: the record reads back approved.
                w.cc.owner_decides(approval_id, via="page")
                approved = records.check_shape("approval", w.adapter.read("client-a", approval_id))
                self.assertEqual("approved", approved["status"])
                self.assertEqual("owner", approved["decided_by"]["kind"])
                self.assertEqual("command_center", approved["decided_in"])
                self.assertEqual("2026-12-22T14:30:00Z", approved["decided_at"])
                self.assertEqual("2026-12-29T14:30:00Z", approved["request"]["expires_at"])
                self.assertEqual(amount, approved["request"]["amount"])
                self.assertEqual(approval_id, approved["approval_id"])
                self.assertNotIn("@", approved["decided_by"]["id"], "the contract keeps an opaque owner id")

    def test_read_is_scoped_to_one_client_and_unknown_ids_are_not_answers(self):
        with World() as w:
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            approval_id, _ = ask_ok(w, request)
            self.assertIsNone(w.adapter.read("client-b", approval_id))
            self.assertIsNone(w.adapter.read("client-a", "approval-made-up"))
            for blank in ("", None):
                with self.assertRaises(NoClient):
                    w.adapter.read(blank, approval_id)
            with self.assertRaises(NoClient):
                w.adapter.copy_for_publish_gate("", "run-a", approval_id, ["page-1"])

    def test_owner_identity_translates_both_ways_and_chat_is_told_from_the_page(self):
        with World() as w:
            request = make_request("report_delivery", "report.send", {"kind": "report", "id": "report-1", "revision": 1})
            first, _ = ask_ok(w, request)
            w.cc.owner_decides(first, via="page", approver=OWNER)
            page = w.adapter.read("client-a", first)
            self.assertEqual("command_center", page["decided_in"])
            self.assertEqual("owner-" + hashlib.sha256(OWNER.encode()).hexdigest()[:24], page["decided_by"]["id"])

            second, _ = ask_ok(w, {**request, "plan": "Send the report a second time."}, command_id="ask-2", request_key="key-2")
            self.assertNotEqual(first, second)
            w.cc.owner_decides(second, via="chat", approver="invited-owner:0123456789abcdef")
            chat = w.adapter.read("client-a", second)
            self.assertEqual("chat", chat["decided_in"])
            self.assertEqual("invited-owner:0123456789abcdef", chat["decided_by"]["id"], "an opaque owner id stays as it is")
            self.assertNotIn("@", chat["decided_by"]["id"])

    def test_the_plan_hash_binds_every_field_of_the_yes(self):
        with World() as w:
            base = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            first, _ = ask_ok(w, base)
            same, _ = ask_ok(w, base, command_id="ask-2", request_key="key-2")
            self.assertEqual(first, same, "the same yes asked twice is one request")
            self.assertEqual(1, len(w.cc.requests))
            changed = [
                {**base, "plan": base["plan"] + " Now."},
                {**base, "audience": "Creators"},
                {**base, "undo": "Delete it."},
                {**base, "object": {"kind": "page", "id": "run-a:solo:A", "revision": 2}},
            ]
            for number, other in enumerate(changed, 1):
                again, _ = ask_ok(w, other, command_id=f"changed-{number}", request_key=f"changed-key-{number}")
                self.assertNotEqual(first, again, f"changed field {number} must not reuse the old request")

    def test_the_address_and_bearer_reach_the_child_as_named_settings(self):
        with World() as w:
            ask_ok(w, make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1}))
            child = w.host.children[-1]
            self.assertEqual(["MC_API_TOKEN", "MISSION_CONTROL_URL"], child["settings"])
            self.assertEqual(str(Approvals.__module__).split(".")[0], "ufa")
            from ufa.adapters.approvals.adapter import CHILD
            self.assertEqual(str(CHILD), child["argv"][1])
            self.assertEqual("ask", child["argv"][2])


class TestAgentCannotImpersonate(unittest.TestCase):
    """F53-A2: the engine asks and reads only; a made-up yes grants nothing."""

    def test_the_adapter_has_no_way_to_decide_and_the_child_names_no_decision_route(self):
        public = sorted(name for name in dir(Approvals) if not name.startswith("_"))
        self.assertEqual(["copy_for_publish_gate", "handle", "module", "read", "read_for_write_gate"], public)
        for word in ("decide", "approve", "mint", "create", "grant", "owner_decides"):
            for name in public:
                self.assertNotIn(word, name.lower())
        self.assertEqual(("ask", "request", "approval"), cc_child.OPS)
        source = Path(cc_child.__file__).read_text(encoding="utf-8").lower()
        for forbidden in ("/chat-decision", "decision", "decided", "decide", "/decide"):
            self.assertNotIn(forbidden, source)

    def test_an_ask_cannot_write_server_owned_fields(self):
        with World() as w:
            base = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            for field, value in (("status", "approved"), ("decided_by", {"kind": "owner", "id": "owner-1"}),
                                 ("approver", OWNER), ("approval_id", "approval-1"), ("verification_class", "x")):
                broken = ask_command({**base, field: value})
                with self.assertRaises(records.ContractError, msg=field):
                    w.adapter.handle(broken)
            self.assertEqual([], w.cc.http_calls, "nothing reached Command Center")

    def test_a_request_called_approved_without_a_verified_owner_record_is_not_a_yes(self):
        with World() as w:
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            approval_id, _ = ask_ok(w, request)
            w.cc.owner_decides(approval_id, via="page")
            minted = w.cc.requests[approval_id]["approval_id"]
            good = w.adapter.read("client-a", approval_id)
            self.assertEqual("approved", good["status"])
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            asked = contract_tests.command("page.publish", approval_refs=[approval_id])
            self.assertEqual(approval_id, authority.check(asked, "publish", request["object"])["approval_id"])

            faults = (
                lambda: w.cc.drop_launch(minted),
                lambda: w.cc.corrupt_launch(minted, approver=""),
                lambda: w.cc.corrupt_launch(minted, approver="   "),
                lambda: w.cc.corrupt_launch(minted, verification_class="recorded_consent_not_cryptographically_sealed"),
                lambda: w.cc.corrupt_launch(minted, verification_class=""),
                lambda: w.cc.corrupt_launch(minted, kind="paid_launch"),
                lambda: w.cc.corrupt_launch(minted, action="page.restore"),
                lambda: w.cc.corrupt_launch(minted, object_key="run-a:creators:A"),
                lambda: w.cc.corrupt_launch(minted, location_id="location-b"),
                lambda: w.cc.corrupt_launch(minted, plan_sha256="b" * 64),
                lambda: w.cc.corrupt_launch(minted, request_id="another-request"),
                lambda: w.cc.requests[approval_id].update(approval_id=None),
            )
            for number, fault in enumerate(faults):
                with self.subTest(fault=number):
                    snapshot = (json.loads(json.dumps(w.cc.requests[approval_id])),
                                json.loads(json.dumps(w.cc.launch[minted])))
                    fault()
                    self.assertIsNone(w.adapter.read("client-a", approval_id))
                    with self.assertRaises(NotAuthorized):
                        authority.check(asked, "publish", request["object"])
                    with self.assertRaises(NotAuthorized):
                        w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])
                    w.cc.requests[approval_id].clear()
                    w.cc.requests[approval_id].update(snapshot[0])
                    w.cc.launch[minted] = snapshot[1]

    def test_the_decider_is_the_verified_owner_never_the_sender(self):
        with World() as w:
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            approval_id, _ = ask_ok(w, request, principal={"kind": "agent", "id": "worker-1"})
            w.cc.owner_decides(approval_id, via="page", approver=OWNER)
            approval = w.adapter.read("client-a", approval_id)
            self.assertEqual({"kind": "owner", "id": "owner-" + hashlib.sha256(OWNER.encode()).hexdigest()[:24]},
                             approval["decided_by"])
            self.assertNotIn("worker-1", json.dumps(approval))


class TestTheYesAsSkill44sGateReadsIt(unittest.TestCase):
    """F26FU2: the write gate looks a yes up by the minted id; only this adapter turns one id into the other."""

    def test_the_minted_id_comes_from_the_same_verified_yes_and_from_nothing_else(self):
        request = make_request("automation_write", "records.write", {"kind": "field", "id": "run-a:audience"})
        with World() as w:
            approval_id, _ = ask_ok(w, request)

            def refused(why, client_id="client-a", run_id="run-a"):
                with self.assertRaisesRegex(NotAuthorized, why):
                    w.adapter.read_for_write_gate(client_id, run_id, approval_id)

            refused("pending")
            w.cc.owner_decides(approval_id)
            minted = w.cc.requests[approval_id]["approval_id"]
            launch = w.cc.launch[minted]
            self.assertNotEqual(approval_id, minted)
            self.assertEqual({"approval_id": minted, "action": "records.write", "object_key": "run-a:audience",
                              "plan_sha256": plan_sha256("client-a", "location-a", "run-a", request),
                              "scope": launch["scope"]},
                             w.adapter.read_for_write_gate("client-a", "run-a", approval_id))
            self.assertEqual(approval_id, w.adapter.read("client-a", approval_id)["approval_id"])
            with self.assertRaises(NotAuthorized):
                w.adapter.read_for_write_gate("client-a", "run-a", minted)
            refused("no such approval", client_id="client-b")
            refused("no such approval", run_id="run-b")
            w.cc.corrupt_launch(minted, object_key="run-a:other")
            refused("no such approval")
            w.cc.corrupt_launch(minted, object_key="run-a:audience")
            w.cc.revoke(minted)
            refused("revoked")

    def test_a_yes_from_the_machines_own_bearer_is_not_the_owners(self):
        with World() as w:
            page = {"kind": "page", "id": "run-a:solo:A", "revision": 1}
            approval_id, _ = ask_ok(w, make_request("publish", "page.publish", page))
            w.cc.owner_decides(approval_id, approver="operator:api")
            seen = records.check_shape("approval", w.adapter.read("client-a", approval_id))
            self.assertEqual(("pending", None), (seen["status"], seen["decided_by"]))
            with self.assertRaisesRegex(NotAuthorized, "the owner did not decide it"):
                Authority(approvals=w.adapter, store=w.store, now=w.now).check(
                    contract_tests.command("page.publish", approval_refs=[approval_id]), "publish", page)
            for refused in (lambda: w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"]),
                            lambda: w.adapter.read_for_write_gate("client-a", "run-a", approval_id)):
                with self.assertRaises(NotAuthorized):
                    refused()


class TestPlanAnswers(unittest.TestCase):
    """F26FU4-A1, A2, A3: a plan_build request may carry the owner's two answers; nothing else may."""

    FLOW = {"kind": "workflow", "id": "run-a:solo"}

    def plan_request(self, reentry="ONCE"):
        return {**make_request("plan_build", "follow_up.draft", self.FLOW),
                "plan_answers": {"publish": "DRAFT", "reentry": reentry}}

    def test_the_answers_are_sent_covered_by_the_plan_hash_and_read_back(self):
        for reentry, words in (("ONCE", "once only"), ("ALLOW-MULTIPLE", "more than once")):
            with self.subTest(reentry), World() as w:
                request = self.plan_request(reentry)
                approval_id, _ = ask_ok(w, request)
                post = w.asked()
                self.assertEqual({"publish": "DRAFT", "reentry": reentry}, post["body"]["plan_answers"])
                self.assertEqual(plan_sha256("client-a", "location-a", "run-a", request),
                                 post["body"]["plan_sha256"])
                self.assertIn("only drafted, not switched on", post["body"]["summary"])
                self.assertIn(words, post["body"]["summary"])
                self.assertEqual(request, w.adapter.read("client-a", approval_id)["request"])
                w.cc.owner_decides(approval_id, via="page")
                approved = w.adapter.read("client-a", approval_id)
                self.assertEqual(("approved", "2026-12-29T14:30:00Z",
                                  {**request, "expires_at": "2026-12-29T14:30:00Z"}),
                                 (approved["status"], approved["request"]["expires_at"], approved["request"]))
                launch = w.cc.launch[w.cc.requests[approval_id]["approval_id"]]
                self.assertEqual(["publish:DRAFT", f"reentry:{reentry}"], launch["scope"])
                grant = Authority(approvals=w.adapter, store=w.store, now=w.now).check(
                    contract_tests.command("follow_up.draft", approval_refs=[approval_id]),
                    "plan_build", self.FLOW)
                self.assertEqual(approval_id, grant["approval_id"])

    def test_the_answers_change_the_plan_hash_so_a_different_answer_is_a_new_request(self):
        with World() as w:
            first, _ = ask_ok(w, self.plan_request("ONCE"))
            second, _ = ask_ok(w, self.plan_request("ALLOW-MULTIPLE"), command_id="ask-2", request_key="key-2")
            self.assertNotEqual(first, second)
            self.assertEqual(2, len(w.cc.requests))

    def test_the_answers_are_refused_on_any_other_kind_in_plain_words(self):
        answers = {"publish": "DRAFT", "reentry": "ONCE"}
        with World() as w:
            for number, (kind, action, obj) in enumerate((
                    ("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A"}),
                    ("automation_write", "follow_up.draft", self.FLOW),
                    ("paid_launch", "ads.launch", {"kind": "ad_set", "id": "ads-1"}),
                    ("report_delivery", "report.send", {"kind": "report", "id": "report-1"})), 1):
                request = {**make_request(kind, action, obj), "plan_answers": answers}
                result = w.adapter.handle(ask_command(request, command_id=f"bad-{number}",
                                                      request_key=f"bad-key-{number}"))
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), kind)
                self.assertIn("plan_build", result["message"])
                self.assertTrue(result["recovery_action"])
            self.assertEqual([], w.cc.http_calls, "nothing reached Command Center")

    def test_malformed_answers_never_leave_the_engine(self):
        bad = ({"publish": "LIVE", "reentry": "ONCE"}, {"publish": "DRAFT"},
               {"publish": "DRAFT", "reentry": "ONCE", "extra": 1}, {"publish": "draft", "reentry": "once"},
               None, "publish:DRAFT, reentry:ONCE")
        with World() as w:
            for number, answers in enumerate(bad, 1):
                request = {**self.plan_request(), "plan_answers": answers}
                with self.assertRaises(records.ContractError, msg=repr(answers)):
                    w.adapter.handle(ask_command(request, command_id=f"malformed-{number}",
                                                 request_key=f"malformed-key-{number}"))
            self.assertEqual([], w.cc.http_calls)

    def test_a_request_without_the_field_sends_exactly_the_base_body(self):
        with World() as w:
            request = make_request("plan_build", "page_set.build", {"kind": "funnel", "id": "run-a:class"})
            approval_id, _ = ask_ok(w, request)
            post = w.asked()
            self.assertEqual({"kind", "location_id", "action", "object_key", "plan_sha256", "title",
                              "summary", "preview", "requested_by", "expires_at"}, set(post["body"]))
            self.assertNotIn("plan_answers", post["body"])
            self.assertNotIn("Follow-up:", post["body"]["summary"])
            self.assertEqual(request, w.adapter.read("client-a", approval_id)["request"])


class TestNoSpendUnderARoutingPolicy(unittest.TestCase):
    """F53-A3: a routing policy carries no money, and spend stays inside its own kind and amount."""

    def test_a_routing_or_delivery_yes_can_never_carry_an_amount(self):
        with World() as w:
            for kind, action, obj in (("traffic_routing", "split.start", {"kind": "experiment", "id": "experiment-1"}),
                                      ("report_delivery", "report.send", {"kind": "report", "id": "report-1"}),
                                      ("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A"}),
                                      ("automation_write", "records.write", {"kind": "field", "id": "run-a:audience"}),
                                      ("plan_build", "page_set.build", {"kind": "funnel", "id": "run-a:class"})):
                result = w.adapter.handle(ask_command(make_request(kind, action, obj, amount=MONEY)))
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]), kind)
                self.assertTrue(result["recovery_action"])
            self.assertEqual([], w.cc.http_calls, "no money-carrying routing request ever left the engine")
            for bad in (None, {"amount_minor": 0, "currency": "USD"}):
                result = w.adapter.handle(ask_command(make_request(
                    "paid_asset_budget", "picture.make", {"kind": "creative", "id": "creative-1"}, amount=bad)))
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
            self.assertEqual([], w.cc.http_calls)

    def test_a_routing_yes_gives_no_grant_to_a_spend(self):
        with World() as w:
            routing = make_request("traffic_routing", "split.start", {"kind": "experiment", "id": "experiment-1", "revision": 1})
            approval_id, _ = ask_ok(w, routing)
            w.cc.owner_decides(approval_id, via="page")
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            grant = authority.check(contract_tests.command("split.start", approval_refs=[approval_id]),
                                    "traffic_routing", routing["object"])
            self.assertEqual(("traffic_routing", approval_id), (grant["kind"], grant["approval_id"]))
            ads = {"kind": "ad_set", "id": "ads-1", "revision": 1}
            ads_command = contract_tests.command("ads.launch", approval_refs=[approval_id])
            for kind, obj, amount in (("paid_launch", ads, MONEY),
                                      ("paid_asset_budget", {"kind": "creative", "id": "creative-1", "revision": 1}, MONEY),
                                      ("traffic_routing", routing["object"], MONEY)):
                with self.assertRaises(NotAuthorized):
                    authority.check(ads_command, kind, obj, amount=amount)
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])

    def test_each_spend_kind_grants_only_up_to_its_own_amount(self):
        with World() as w:
            budget = make_request("paid_asset_budget", "picture.make",
                                  {"kind": "creative", "id": "creative-1", "revision": 1}, amount=MONEY)
            budget_id, _ = ask_ok(w, budget, command_id="ask-budget", request_key="key-budget")
            body = w.asked()["body"]
            self.assertEqual((MONEY["amount_minor"], MONEY["currency"]), (body["cap_minor"], body["currency"]))
            w.cc.owner_decides(budget_id, via="page")
            launch = w.cc.launch[w.cc.requests[budget_id]["approval_id"]]
            self.assertEqual((MONEY["amount_minor"], MONEY["currency"]), (launch["cap_minor"], launch["currency"]))

            launch_req = make_request("paid_launch", "ads.launch", {"kind": "ad_set", "id": "ads-1", "revision": 1}, amount=MONEY)
            launch_id, _ = ask_ok(w, launch_req, command_id="ask-launch", request_key="key-launch")
            launch_body = w.asked()["body"]
            self.assertNotIn("cap_minor", launch_body)
            self.assertNotIn("currency", launch_body)
            self.assertIn("5000 USD", launch_body["summary"], "the owner reads the amount in the plan")
            w.cc.owner_decides(launch_id, via="page")

            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            for approval_id, kind, action, obj in ((budget_id, "paid_asset_budget", "picture.make", budget["object"]),
                                                   (launch_id, "paid_launch", "ads.launch", launch_req["object"])):
                asked = contract_tests.command(action, approval_refs=[approval_id])
                grant = authority.check(asked, kind, obj, amount=MONEY)
                self.assertEqual(MONEY, grant["amount"])
                self.assertEqual(approval_id, grant["approval_id"])
                for wrong in ({"amount_minor": MONEY["amount_minor"] + 1, "currency": "USD"},
                              {"amount_minor": MONEY["amount_minor"], "currency": "EUR"}, None):
                    with self.assertRaises(NotAuthorized):
                        authority.check(asked, kind, obj, amount=wrong)


class TestRevokedSupersededAndExpired(unittest.TestCase):
    """F53-A4: a revoked, superseded or expired yes fails every door, checked again at execution."""

    def test_a_revoked_yes_fails_the_read_the_grant_and_the_publish_copy(self):
        with World() as w:
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            approval_id, _ = ask_ok(w, request)
            w.cc.owner_decides(approval_id, via="page")
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            asked = contract_tests.command("page.publish", approval_refs=[approval_id])
            self.assertEqual("approved", w.adapter.read("client-a", approval_id)["status"])
            self.assertEqual(approval_id, authority.check(asked, "publish", request["object"])["approval_id"])
            gate, record = w.gate_record("client-a", "run-a", approval_id)
            self.assertEqual(approval_id, gate["approval_ref"])

            w.cc.revoke(w.cc.requests[approval_id]["approval_id"])
            self.assertEqual("revoked", w.adapter.read("client-a", approval_id)["status"])
            with self.assertRaises(NotAuthorized):
                authority.check(asked, "publish", request["object"])
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", approval_id, ["page-1"])

    def test_superseded_and_expired_requests_and_expired_launch_records_fail(self):
        with World() as w:
            base = make_request("report_delivery", "report.send", {"kind": "report", "id": "report-1", "revision": 1})
            superseded, _ = ask_ok(w, base, command_id="ask-1", request_key="key-1")
            w.cc.owner_decides(superseded, via="page")
            w.cc.supersede(superseded)
            shape = records.check_shape("approval", w.adapter.read("client-a", superseded))
            self.assertEqual(("superseded", None), (shape["status"], shape["decided_by"]))
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            asked = contract_tests.command("report.send", approval_refs=[superseded])
            with self.assertRaises(NotAuthorized):
                authority.check(asked, "report_delivery", base["object"])

            expired, _ = ask_ok(w, base, command_id="ask-2", request_key="key-2")
            w.cc.expire_request(expired)
            self.assertEqual("expired", w.adapter.read("client-a", expired)["status"])
            with self.assertRaises(NotAuthorized):
                authority.check(contract_tests.command("report.send", approval_refs=[expired]),
                                "report_delivery", base["object"])

            publish = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            late, _ = ask_ok(w, publish, command_id="ask-3", request_key="key-3")
            w.cc.owner_decides(late, via="page")
            w.cc.expire_launch(w.cc.requests[late]["approval_id"])
            self.assertEqual("expired", w.adapter.read("client-a", late)["status"])
            with self.assertRaises(NotAuthorized):
                authority.check(contract_tests.command("page.publish", approval_refs=[late]), "publish", publish["object"])
            with self.assertRaises(NotAuthorized):
                w.adapter.copy_for_publish_gate("client-a", "run-a", late, ["page-1"])

            unknown, _ = ask_ok(w, publish, command_id="ask-4", request_key="key-4")
            w.cc.owner_decides(unknown, via="page")
            w.cc.set_request_status(unknown, "maybe")
            self.assertIsNone(w.adapter.read("client-a", unknown), "an unknown status is not an approval")


class TestOneDecisionEverywhere(unittest.TestCase):
    """F53-A6: one decision in either place; the other gets it back and the action runs once."""

    def test_the_second_place_gets_the_first_decision_and_nothing_is_minted_twice(self):
        with World() as w:
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            approval_id, _ = ask_ok(w, request)
            first = w.cc.owner_decides(approval_id, via="page")[1]
            before = (w.cc.mints, json.loads(json.dumps(w.cc.requests[approval_id])))
            self.assertEqual("approved", w.adapter.read("client-a", approval_id)["status"])
            self.assertEqual(1, w.cc.mints)
            status, replay = w.cc.second_attempt(approval_id, via="chat")
            self.assertEqual((200, True, before[0]), (status, replay.get("replayed"), w.cc.mints))
            self.assertEqual(before[1]["approval_id"], w.cc.requests[approval_id]["approval_id"])
            after = w.adapter.read("client-a", approval_id)
            self.assertEqual(("approved", "command_center"), (after["status"], after["decided_in"]),
                             "a late chat attempt never moves the first decision")
            status, refused = w.cc.second_attempt(approval_id, via="chat", decision="changes")
            self.assertEqual((409, "request_not_pending"), (status, refused.get("error")))
            again_id, again = ask_ok(w, request, command_id="ask-again", request_key="key-again")
            self.assertEqual((approval_id, "approved"), (again_id, again["details"]["status"]))
            self.assertEqual(1, len(w.cc.requests))
            self.assertEqual(1, w.cc.mints)
            self.assertEqual(after, w.adapter.read("client-a", approval_id))

    def test_chat_first_then_the_page_keeps_the_first_decision(self):
        with World() as w:
            request = make_request("report_delivery", "report.send", {"kind": "report", "id": "report-1", "revision": 1})
            approval_id, _ = ask_ok(w, request)
            w.cc.owner_decides(approval_id, via="chat")
            first = w.adapter.read("client-a", approval_id)
            self.assertEqual(("approved", "chat"), (first["status"], first["decided_in"]))
            status, replay = w.cc.second_attempt(approval_id, via="page")
            self.assertEqual((200, True), (status, replay.get("replayed")))
            self.assertEqual(1, w.cc.mints)
            self.assertEqual(first, w.adapter.read("client-a", approval_id))

    def test_the_approved_action_runs_once(self):
        with World() as w:
            w.store.put("campaign", contract_tests.example("campaign"))
            report_delivery = stand_ins.ModuleStandIn("report_delivery", now=w.now)
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            dispatcher = Dispatcher(w.store, w.now, host=w.host, authority=authority,
                                    modules=[w.adapter, report_delivery])
            request = make_request("report_delivery", "report.send", {"kind": "report", "id": "report-1"})
            asked = ask_command(request, command_id="command-ask-r", request_key="request-ask-r")
            asked["target"] = {"kind": "report", "id": "report-1"}
            answer = dispatcher.submit(asked)
            self.assertEqual("done", answer["state"], answer)
            approval_id = answer["details"]["approval_id"]
            self.assertEqual("pending", answer["details"]["status"])
            self.assertEqual([], report_delivery.handled)

            w.cc.owner_decides(approval_id, via="page")
            acted = []
            for number in (1, 2):
                command = contract_tests.command("approval.act", command_id=f"command-act-{number}",
                                                 request_key=f"request-act-{number}", approval_refs=[])
                command["target"] = {"kind": "approval", "id": approval_id}
                command["inputs"] = {"approval_id": approval_id}
                result = dispatcher.submit(command)
                self.assertEqual("done", result["state"], result)
                self.assertEqual({"approval_id": approval_id, "action": "report.send"}, {
                    key: result["details"][key] for key in ("approval_id", "action")})
                acted.append(result["details"]["command_id"])
            self.assertEqual(acted[0], acted[1], "the second attempt gets the first result back")
            self.assertEqual(1, len(report_delivery.handled), "the approved action runs once")


class TestStageCardApprovalIsOneRecord(unittest.TestCase):
    """F53-A7: the blocked stage waits on the same one approval id the read and gate use."""

    def test_the_blocked_stage_stores_the_one_id_and_a_second_place_asks_nothing_twice(self):
        with World(stage_reporter=StageReporter()) as w:
            w.store.put("campaign", contract_tests.example("campaign"))
            authority = Authority(approvals=w.adapter, store=w.store, now=w.now)
            dispatcher = Dispatcher(w.store, w.now, host=w.host, authority=authority, modules=[w.adapter])
            request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
            asked = ask_command(request, command_id="command-ask-card", request_key="request-ask-card")
            result = dispatcher.submit(asked)
            self.assertEqual("done", result["state"], result)
            approval_id = result["details"]["approval_id"]
            self.assertEqual("pending", result["details"]["status"])

            waiting = [event for event in w.store.events("client-a", "run-a")
                       if event.get("approval_id") == approval_id]
            self.assertEqual(1, len(waiting), waiting)
            event = records.check("step_event", waiting[0])
            self.assertEqual(("page.approve", "waiting", "pages", "waiting_on_owner", approval_id),
                             (event["step"], event["state"], event["stage"], event["stage_state"], event["approval_id"]))
            self.assertEqual(f"/approvals/{approval_id}", w.cc.requests[approval_id]["path"],
                             "the Answer button opens the same one record")

            w.cc.owner_decides(approval_id, via="chat")
            approved = w.adapter.read("client-a", approval_id)
            self.assertEqual(("approved", "chat", approval_id), (approved["status"], approved["decided_in"], approved["approval_id"]))
            status, replay = w.cc.second_attempt(approval_id, via="page")
            self.assertEqual((200, True), (status, replay.get("replayed")))
            again_id, again = ask_ok(w, request, command_id="command-ask-card-2", request_key="request-ask-card-2")
            self.assertEqual((approval_id, "approved"), (again_id, again["details"]["status"]))
            self.assertEqual(1, len(w.cc.requests), "the owner is asked nothing twice")
            self.assertEqual(1, w.cc.mints)
            gate, record = w.gate_record("client-a", "run-a", approval_id)
            self.assertEqual(approval_id, gate["approval_ref"])
            self.assertEqual(approval_id, record["request_id"])
            self.assertEqual(approval_id, record["approval_ref"])


class TestAReadThatFails(unittest.TestCase):
    """A read of the owner's answer that fails is tried again, then said to be a failed read: never a missing yes, never a yes."""

    def setUp(self):
        slept = mock.patch("time.sleep")
        self.slept = slept.start()
        self.addCleanup(slept.stop)
        self.w = World()
        self.addCleanup(self.w.close)
        self.request = make_request("publish", "page.publish", {"kind": "page", "id": "run-a:solo:A", "revision": 1})
        self.approval_id, _ = ask_ok(self.w, self.request)
        self.w.cc.owner_decides(self.approval_id)
        self.authority = Authority(approvals=self.w.adapter, store=self.w.store, now=self.w.now)
        self.asked = contract_tests.command("page.publish", approval_refs=[self.approval_id])
        self.answer = self.w.cc.request
        self.failing = 0

    def fail(self, times, route, answer):
        """The next `times` calls of this route give `answer`; the rest are Command Center's own."""
        self.failing = times

        def request(method, url, headers, body, timeout):
            if route in url and self.failing:
                self.failing -= 1
                return answer()
            return self.answer(method, url, headers, body, timeout)
        self.w.cc.request = request

    FAILURES = (lambda: (_ for _ in ()).throw(OSError("timed out")), lambda: (503, {"error": "busy"}), lambda: (200, None),
                lambda: (403, {"error": "tenant_identity_required"}), lambda: (404, None))

    def test_a_read_that_fails_twice_still_finds_the_owners_yes(self):
        for route in ("/approval-requests/", "/launch-approvals/"):
            for number, answer in enumerate(self.FAILURES):
                with self.subTest(route=route, failure=number):
                    self.fail(2, route, answer)
                    self.assertEqual("approved", self.w.adapter.read("client-a", self.approval_id)["status"])
                    self.fail(2, route, answer)
                    self.assertEqual(self.approval_id, self.authority.check(self.asked, "publish", self.request["object"])["approval_id"])

    def test_a_read_that_keeps_failing_is_said_to_be_a_failed_read_at_every_door(self):
        doors = (lambda: self.w.adapter.read("client-a", self.approval_id),
                 lambda: self.w.adapter.read_for_write_gate("client-a", "run-a", self.approval_id),
                 lambda: self.w.adapter.copy_for_publish_gate("client-a", "run-a", self.approval_id, ["page-1"]),
                 lambda: self.authority.check(self.asked, "publish", self.request["object"]))
        for route in ("/approval-requests/", "/launch-approvals/"):
            for number, door in enumerate(doors):
                with self.subTest(route=route, door=number):
                    self.fail(99, route, self.FAILURES[0])
                    with self.assertRaisesRegex(NotAvailable, "could not be read.*Do not ask the owner again"):
                        door()
                    self.assertEqual(96, self.failing, "three tries, and no more")

    def test_an_answer_that_there_is_none_is_believed_at_once_and_an_ask_is_sent_once(self):
        self.w.cc.requests.clear()
        self.assertIsNone(self.w.adapter.read("client-a", self.approval_id))
        self.fail(99, "/approval-requests", self.FAILURES[0])
        result = self.w.adapter.handle(ask_command(self.request, command_id="command-2", request_key="request-2"))
        self.assertEqual(("unknown", 98), (result["state"], self.failing))
        self.slept.assert_not_called()


class TestChildProcess(unittest.TestCase):
    """The one child that names Command Center's approval routes: body, id encoding and refusals."""

    def test_ask_and_reads_use_the_routes_and_bearer_and_encode_the_id(self):
        calls = []

        def fake_request(method, url, headers, body, timeout):
            calls.append((method, url, headers, body, timeout))
            return 200, {"request_id": "req-1", "status": "pending"}

        env = {"MISSION_CONTROL_URL": "https://cc.example.test/", "MC_API_TOKEN": "tok-1"}
        out = cc_child.execute(json.dumps({"op": "ask", "args": {"body": {"kind": "publish"}}}), environ=env, request=fake_request)
        self.assertEqual("ok", out["state"])
        method, url, headers, body, _ = calls[-1]
        self.assertEqual(("POST", "https://cc.example.test/api/approval-requests"), (method, url))
        self.assertEqual(("Bearer tok-1", "application/json"), (headers["Authorization"], headers["Content-Type"]))
        self.assertEqual({"kind": "publish"}, json.loads(body.decode("utf-8")))

        cc_child.execute(json.dumps({"op": "request", "args": {"request_id": "req 1"}}), environ=env, request=fake_request)
        self.assertEqual("https://cc.example.test/api/approval-requests/req%201", calls[-1][1])
        cc_child.execute(json.dumps({"op": "approval", "args": {"approval_id": "apr-1"}}), environ=env, request=fake_request)
        self.assertEqual(("GET", "https://cc.example.test/api/launch-approvals/apr-1"), calls[-1][:2])

    def test_refusals_timeouts_and_missing_settings_are_plain_states(self):
        env = {"MISSION_CONTROL_URL": "http://127.0.0.1:9", "MC_API_TOKEN": "tok-1"}
        for answer, state in ((lambda *a: (404, {"error": "request_not_found"}), "not_found"),
                              (lambda *a: (403, {"error": "client_identity_required", "detail": "no"}), "refused"),
                              (lambda *a: (503, {}), "unreachable"),
                              (lambda *a: (_ for _ in ()).throw(OSError("down")), "unreachable")):
            out = cc_child.execute(json.dumps({"op": "request", "args": {"request_id": "req-1"}}), environ=env, request=answer)
            self.assertEqual(state, out["state"])
        self.assertEqual("unavailable", cc_child.execute(json.dumps({"op": "request", "args": {"request_id": "req-1"}}),
                                                         environ={}, request=lambda *a: (200, {}))["state"])
        for bad in ("not json", json.dumps({"op": "decide"}), json.dumps({"op": "request", "args": {"request_id": "a/b"}}),
                    json.dumps({"op": "ask", "args": {}})):
            self.assertEqual("refused", cc_child.execute(bad, environ=env, request=lambda *a: (200, {}))["state"])

    def test_the_script_itself_runs_on_the_standard_library_with_no_configuration(self):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
        done = subprocess.run([sys.executable, str(Path(cc_child.__file__))], input='{"op": "ask", "args": {"body": {}}}',
                              capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertEqual("unavailable", json.loads(done.stdout.strip().splitlines()[-1])["state"])


if __name__ == "__main__":
    unittest.main()
