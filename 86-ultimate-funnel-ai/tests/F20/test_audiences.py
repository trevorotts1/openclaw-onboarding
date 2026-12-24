"""F20-A1, F20-A2: retargeting and exclusions (ufa.campaign.audiences)."""
import ast
import copy
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ufa.core.contracts import contract_tests, records, stand_ins, tables  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, NotAvailable, Refusal  # noqa: E402
from ufa.core.store import Store, StoreConnector  # noqa: E402
from ufa.campaign.audiences import (EXCLUSION_PRECEDENCE, MAX_RETRY_SECONDS, RESTRICTED_CATEGORIES,  # noqa: E402
                                    UPLOAD_ACTION, UPLOAD_APPROVAL_KIND, Suppression, exclusion_for, may_send,
                                    retry_delay)

NOW = datetime(2026, 12, 22, 14, 30, tzinfo=timezone.utc)
AT_1D = "2026-12-21T14:30:00Z"
AT_2D = "2026-12-20T14:30:00Z"
AT_30D = "2026-11-22T14:30:00Z"
AT_30D_OLD = "2026-11-22T14:29:59Z"
AT_60D = "2026-10-23T14:30:00Z"
AT_FUTURE = "2026-12-23T14:30:00Z"
RULES = tables.examples()["shapes"]["playbook_rules"]


class PlaybooksFor(stand_ins.ModuleStandIn):
    """F10's playbooks as F20 sees it: one scripted answer for each client (a shape, None, or an exception)."""

    def __init__(self, by_client=None):
        super().__init__("playbooks")
        self.by_client = {"client-a": copy.deepcopy(RULES), **(by_client or {})}

    def rules(self, client_id, run_id):
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        answer = self.by_client.get(client_id)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(client_id, run_id)
        return copy.deepcopy(answer)


def spec(**changes):
    base = {"audience_id": "audience-1", "run_id": "run-a", "purpose": "retargeting",
            "behaviors": ["video_view"], "lookback_days": 30,
            "permitted_sources": ["convert_and_flow", "meta"], "goal_ids": ["registration"],
            "audience_tag": "solo"}
    base.update(changes)
    return base


def fact(contact_id, client_id="client-a", **changes):
    base = {"client_id": client_id, "contact_id": contact_id, "run_id": "run-a",
            "consent": {"retargeting": "granted"}, "suppressed": False, "completed_goals": [],
            "behaviors": [{"behavior": "video_view", "source": "convert_and_flow", "at": AT_1D}]}
    base.update(changes)
    return base


def behavior(at, name="video_view", source="convert_and_flow"):
    return [{"behavior": name, "source": source, "at": at}]


def removed_state():
    return {"audience-1": {"value": "removed", "at": AT_1D, "source": "meta"}}


def approval(approval_id="approval-1", *, status="approved", client_id="client-a", run_id="run-a",
             kind=UPLOAD_APPROVAL_KIND, action=UPLOAD_ACTION, object_id="audience-1", revision=1,
             expires_at="2027-01-01T00:00:00Z"):
    decided = status == "approved"
    return records.check_shape("approval", {
        "approval_id": approval_id, "client_id": client_id, "location_id": "location-a", "run_id": run_id,
        "request": {"kind": kind, "action": action,
                    "object": {"kind": "audience_plan", "id": object_id, "revision": revision},
                    "plan": "Upload the retargeting audience for the solo owners.",
                    "audience": "Visitors who watched the video and have not registered.",
                    "amount": None, "expires_at": expires_at,
                    "undo": "Remove the audience from the ad account."},
        "status": status,
        "decided_by": {"kind": "owner", "id": "owner-1"} if decided else None,
        "decided_at": "2026-12-22T14:30:00Z" if decided else None,
        "decided_in": "chat" if decided else None})


def command(**changes):
    base = {"schema_version": records.SCHEMA_VERSION, "client_id": "client-a", "workspace_id": "workspace-a",
            "location_id": "location-a", "run_id": "run-a", "command_id": "command-1", "request_key": "request-1",
            "source_channel": "chat", "principal": {"kind": "owner", "id": "owner-1"}, "binding_id": "binding-a",
            "action": UPLOAD_ACTION, "target": {"kind": "audience_plan", "id": "audience-1"},
            "expected_revision": 1, "inputs": {}, "approval_refs": ["approval-1"]}
    base.update(changes)
    return records.check("command", base)


class EngineCase(unittest.TestCase):
    """One in-memory engine with the F01 stand-ins and a clock that moves only when a test moves it."""

    def new_store(self):
        return None

    def engine(self, contacts=(), playbooks=None, routes=True):
        self.clock = stand_ins.Clock(NOW)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.clock)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, now=self.clock)
        self.audiences = Suppression(playbooks or PlaybooksFor(), self.authority, store=self.new_store(), now=self.clock,
                                     routes=stand_ins.RoutesStandIn() if routes is True else routes,
                                     contacts=list(contacts))
        return self.audiences

    def approve(self, **changes):
        record = approval(**changes)
        self.approvals.plant(record)
        return record


class TestSuppressionInterface(contract_tests.CONTRACT_TESTS["suppression"], unittest.TestCase):
    """The real module passes the contract test F01 wrote for the `suppression` interface."""

    def make_ready(self):
        clock = stand_ins.Clock(NOW)
        authority = stand_ins.AuthorityStandIn(stand_ins.ApprovalsStandIn(now=clock), now=clock)
        return Suppression(PlaybooksFor(), authority, now=clock, contacts=[
            {"client_id": "client-a", "contact_id": "contact-1", "run_id": "run-a", "consent": "granted"}])


class TestExclusionPrecedence(EngineCase):
    """F20-A1: the same code runs in check, build_audience and gate_upload, highest rule first."""

    CASES = [
        ({"suppressed": True, "consent": "denied", "completed_goals": ["registration"]}, True, "suppressed", True),
        ({"consent": "denied", "completed_goals": ["registration"]}, True, "consent_denied", True),
        ({"consent": "granted", "completed_goals": ["registration"]}, True, "completed_goal", True),
        ({"consent": "granted"}, True, "provider_removed", True),
        ({"consent": "unknown", "completed_goals": ["registration"]}, True, "completed_goal", True),
        ({"consent": "unknown"}, True, "provider_removed", True),
        ({"consent": "unknown"}, False, "consent_unknown", None),
        ({"consent": "granted"}, False, None, None),
    ]

    def test_the_documented_order_is_the_order_of_the_codes(self):
        self.assertEqual(("suppressed", "consent_denied", "completed_goal", "provider_removed", "consent_unknown"),
                         EXCLUSION_PRECEDENCE)

    def test_the_first_matching_rule_is_the_one_reported(self):
        for contact, removed, code, excluded in self.CASES:
            found = exclusion_for(contact, "retargeting:registration", provider_removed=removed)
            self.assertEqual(code, found and found[0], contact)
            if found is None:
                self.assertIsNone(code)
            else:
                self.assertEqual((excluded, True), (found[1], isinstance(found[2], str) and bool(found[2])))
            if found is not None:
                self.assertIn(found[0], EXCLUSION_PRECEDENCE)

    def test_the_goal_named_by_a_retargeting_purpose_is_the_only_one_that_excludes(self):
        contact = {"consent": "granted", "completed_goals": ["sale"]}
        self.assertIsNone(exclusion_for(contact, "retargeting:registration"))
        self.assertEqual("completed_goal", exclusion_for(contact, "retargeting")[0])
        self.assertIsNone(exclusion_for(contact, "follow_up"))
        self.assertEqual("completed_goal", exclusion_for({"consent": "granted", "completed_goals": ["registration"]},
                                                         "follow_up", goal_ids=["registration"])[0])

    def test_build_reports_the_same_order_for_a_contact_that_matches_several_rules(self):
        contacts = [
            fact("c-all", suppressed=True, consent={"retargeting": "denied"}, completed_goals=["registration"],
                 provider=removed_state()),
            fact("c-deny", consent={"retargeting": "denied"}, completed_goals=["registration"],
                 provider=removed_state()),
            fact("c-complete", consent={"retargeting": "granted"}, completed_goals=["registration"],
                 provider=removed_state()),
            fact("c-removed", consent={"retargeting": "granted"}, provider=removed_state()),
            fact("c-unknown", consent={"retargeting": "unknown"}),
            fact("c-unknown-removed", consent={"retargeting": "unknown"}, provider=removed_state()),
            fact("c-ok", consent={"retargeting": "granted"}),
        ]
        audiences = self.engine(contacts)
        plan = audiences.build_audience("client-a", spec())
        self.assertEqual(["c-ok"], plan["eligible"]["first_time"])
        found = {row["contact_id"]: (row["code"], row["excluded"]) for row in plan["excluded"]}
        self.assertEqual({
            "c-all": ("suppressed", True), "c-deny": ("consent_denied", True),
            "c-complete": ("completed_goal", True), "c-removed": ("provider_removed", True),
            "c-unknown": ("consent_unknown", None), "c-unknown-removed": ("provider_removed", True),
        }, found)
        reasons = {row["contact_id"]: row["reason"] for row in plan["excluded"]}
        self.assertIn("stop", reasons["c-all"])
        self.assertIn("denied", reasons["c-deny"])
        self.assertIn("registration", reasons["c-complete"])
        self.assertIn("provider", reasons["c-removed"])
        self.assertIn("not known", reasons["c-unknown"])
        for row in plan["excluded"]:
            self.assertTrue(0 < len(row["reason"]) <= 300)


class TestSuppressionCheck(EngineCase):
    """F20-A1: unknown consent and the precedence through the frozen `suppression` interface."""

    CONTACTS = [
        fact("c-suppressed", suppressed=True),
        fact("c-all", suppressed=True, consent={"retargeting": "denied"}, completed_goals=["registration"]),
        fact("c-denied", consent={"retargeting": "denied"}, completed_goals=["registration"]),
        fact("c-complete", consent={"retargeting": "granted"}, completed_goals=["registration"]),
        fact("c-unknown", consent={"retargeting": "unknown"}),
        fact("c-bogus", consent={"retargeting": "maybe"}),
        fact("c-none", consent=None),
        fact("c-missing", consent={}),
        fact("c-granted", consent={"retargeting": "granted"}),
        fact("c-follow", consent={"follow_up": "granted"}, completed_goals=["registration"]),
    ]

    def setUp(self):
        self.audiences = self.engine(self.CONTACTS)

    def check(self, client_id, contact_id, purpose="retargeting"):
        return records.check_shape("suppression", self.audiences.check(client_id, contact_id, purpose))

    def test_the_highest_exclusion_names_the_reason(self):
        self.assertIn("stop", self.check("client-a", "c-all")["reason"])
        self.assertNotIn("denied", self.check("client-a", "c-all")["reason"])
        self.assertIn("denied", self.check("client-a", "c-denied")["reason"])
        self.assertIn("completed the goal registration", self.check("client-a", "c-complete")["reason"])
        self.assertIn("stop", self.check("client-a", "c-suppressed")["reason"])
        for contact in ("c-all", "c-denied", "c-complete", "c-suppressed"):
            self.assertIs(True, self.check("client-a", contact)["excluded"], contact)

    def test_unknown_consent_is_excluded_null_and_never_send(self):
        for contact in ("c-unknown", "c-bogus", "c-none", "c-missing"):
            answer = self.check("client-a", contact)
            self.assertIsNone(answer["excluded"], contact)
            self.assertIn("not known", answer["reason"], contact)
            self.assertFalse(may_send(answer), contact)
        granted = self.check("client-a", "c-granted")
        self.assertEqual({"excluded": False, "reason": "Consent for retargeting is granted and nothing excludes this contact."},
                         granted)
        self.assertTrue(may_send(granted))
        self.assertFalse(may_send(None))
        self.assertFalse(may_send({"excluded": None, "reason": "Consent is not known."}))

    def test_consent_is_scoped_to_its_purpose_and_completed_goals_do_not_stop_follow_up(self):
        self.assertIs(False, self.check("client-a", "c-follow", "follow_up")["excluded"])
        self.assertIsNone(self.check("client-a", "c-granted", "follow_up")["excluded"])

    def test_only_the_named_client_and_a_named_purpose_are_answered(self):
        self.assertIsNone(self.audiences.check("client-a", "nobody", "retargeting"))
        self.assertIsNone(self.audiences.check("client-b", "c-granted", "retargeting"))
        for blank in ("", None):
            with self.assertRaises(NoClient):
                self.audiences.check(blank, "c-granted", "retargeting")
        with self.assertRaises(Refusal):
            self.audiences.check("client-a", "c-granted", "")


class TestAudienceBuilding(EngineCase):
    """F20-A1: eligible audiences by permitted behaviour, time window and consent; returning visitors apart."""

    CONTACTS = [
        fact("first"),
        fact("returning", returning=True),
        fact("returning-visits", visits=3),
        fact("completed", completed_goals=["registration"]),
        fact("completed-other", completed_goals=["sale"]),
        fact("suppressed", suppressed=True),
        fact("unknown-consent", consent={"retargeting": "unknown"}),
        fact("denied", consent={"retargeting": "denied"}),
        fact("old", behaviors=behavior(AT_30D_OLD)),
        fact("edge", behaviors=behavior(AT_30D)),
        fact("future", behaviors=behavior(AT_FUTURE)),
        fact("unpermitted", behaviors=behavior(AT_1D, source="tiktok")),
        fact("other-behavior", behaviors=behavior(AT_1D, name="page_view")),
        fact("no-behavior", behaviors=[]),
        fact("other-run", run_id="run-b"),
        fact("b-first", client_id="client-b"),
    ]

    def setUp(self):
        self.audiences = self.engine(self.CONTACTS)

    def test_eligible_audience_by_permitted_behaviour_time_window_and_consent(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertEqual(("client-a", "audience-1", "run-a", "retargeting", 1),
                         tuple(plan[key] for key in ("client_id", "audience_id", "run_id", "purpose", "revision")))
        self.assertEqual({"first_time": ["completed-other", "edge", "first"],
                          "returning": ["returning", "returning-visits"]}, plan["eligible"])
        self.assertEqual(["future", "no-behavior", "old", "other-behavior", "unpermitted"], plan["not_qualified"])
        excluded = {row["contact_id"]: (row["code"], row["excluded"]) for row in plan["excluded"]}
        self.assertEqual({"completed": ("completed_goal", True), "denied": ("consent_denied", True),
                          "suppressed": ("suppressed", True), "unknown-consent": ("consent_unknown", None)}, excluded)
        self.assertEqual([], plan["blocked_codes"])
        self.assertTrue(plan["enforceable"])
        self.assertFalse(plan["needs_review"])

    def test_returning_visitors_form_their_own_reporting_group(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertEqual(["returning", "returning-visits"], plan["eligible"]["returning"])
        self.assertEqual(set(), set(plan["eligible"]["returning"]) & set(plan["eligible"]["first_time"]))
        self.assertNotIn("first", plan["eligible"]["returning"])

    def test_completed_goals_are_scoped_to_the_audiences_own_goals(self):
        plan = self.audiences.build_audience("client-a", spec())
        codes = {row["contact_id"]: row["code"] for row in plan["excluded"]}
        self.assertEqual("completed_goal", codes["completed"])
        self.assertNotIn("completed-other", codes)
        self.assertIn("completed-other", plan["eligible"]["first_time"])
        other = self.audiences.build_audience("client-a", spec(goal_ids=["sale"]))
        other_codes = {row["contact_id"]: row["code"] for row in other["excluded"]}
        self.assertEqual("completed_goal", other_codes["completed-other"])
        self.assertIn("completed", other["eligible"]["first_time"])

    def test_the_lookback_window_holds_at_its_boundary_and_ignores_old_and_future(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertIn("edge", plan["eligible"]["first_time"], "exactly lookback_days ago is inside")
        self.assertIn("old", plan["not_qualified"])
        self.assertIn("future", plan["not_qualified"], "a future-dated event is never included")
        one_day = self.audiences.build_audience("client-a", spec(lookback_days=1))
        self.assertIn("first", one_day["eligible"]["first_time"])
        self.assertIn("edge", one_day["not_qualified"])

    def test_spec_and_contact_fields_are_closed_so_no_protected_trait_filters(self):
        for extra in ({"age": 55}, {"gender": "female"}, {"protected_trait": "x"}, {"targeting": {}},
                      {"exclusions": []}, {"interests": ["yoga"]}):
            with self.assertRaises(Refusal, msg=str(extra)):
                self.audiences.build_audience("client-a", {**spec(), **extra})
        for changes in ({"lookback_days": 0}, {"lookback_days": -1}, {"lookback_days": 1.5}, {"lookback_days": True},
                        {"behaviors": []}, {"permitted_sources": []}, {"goal_ids": []}, {"purpose": "two words"},
                        {"audience_tag": "Solo"}, {"audience_id": "bad id"}, {"run_id": None}):
            with self.assertRaises(Refusal, msg=str(changes)):
                self.audiences.build_audience("client-a", spec(**changes))
        for bad in ({"email": "someone@example.com"}, {"name": "Jane"}, {"phone": "555"}):
            with self.assertRaises(Refusal, msg=str(bad)):
                self.audiences.remember({**fact("c-1"), **bad})

    def test_links_come_from_f21_routes_for_the_approved_tag(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertNotIn("tag_without_link", plan["blocked_codes"])
        self.assertEqual(2, len(plan["links"]))
        for link in plan["links"]:
            self.assertEqual(("solo", "solo"), (link["page_key"], link["audience_tag"]))
            self.assertTrue(link["address"].startswith("https://www.example.com/solo?aud=solo"))
            records.check_shape("link", link)
        missing = self.audiences.build_audience("client-a", spec(audience_tag="creators"))
        self.assertIn("tag_without_link", missing["blocked_codes"])
        self.assertTrue(missing["needs_review"])
        self.assertEqual([], missing["links"])
        no_routes = self.engine(self.CONTACTS, routes=None)
        self.assertIn("tag_without_link", no_routes.build_audience("client-a", spec())["blocked_codes"])
        plain = dict(spec())
        plain.pop("audience_tag")
        unlinked = no_routes.build_audience("client-a", plain)
        self.assertEqual(([], True, False), (unlinked["blocked_codes"], unlinked["enforceable"], unlinked["needs_review"]))

    def test_every_mutation_is_a_draft_that_needs_the_owners_review(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertEqual(("draft", True), (plan["state"], plan["requires_review"]))
        later = self.audiences.reconcile("client-a", plan, [
            {"contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}])
        self.assertEqual(("draft", True, 2), (later["state"], later["requires_review"], later["revision"]))

    def test_another_client_and_another_run_never_enter(self):
        plan = self.audiences.build_audience("client-a", spec())
        self.assertNotIn("b-first", plan["eligible"]["first_time"] + plan["eligible"]["returning"])
        self.assertNotIn("other-run", plan["eligible"]["first_time"] + plan["eligible"]["returning"])
        self.assertNotIn("other-run", plan["not_qualified"])
        both = self.engine([fact("a-first"), fact("b-first", client_id="client-b")],
                           playbooks=PlaybooksFor({"client-b": copy.deepcopy(RULES)}))
        self.assertEqual(["a-first"], both.build_audience("client-a", spec())["eligible"]["first_time"])
        self.assertEqual(["b-first"], both.build_audience("client-b", spec())["eligible"]["first_time"])


class TestCategoryRestrictions(EngineCase):
    """F20-A1: restricted categories and unsettled classifications pause the audience for review."""

    def playbooks(self, **rules):
        return PlaybooksFor({"client-a": {**copy.deepcopy(RULES), **rules}})

    def test_every_restricted_category_keeps_the_audience_in_draft(self):
        for category in RESTRICTED_CATEGORIES:
            audiences = self.engine([fact("first")], playbooks=self.playbooks(restricted_category=category,
                                                                               needs_review=True))
            plan = audiences.build_audience("client-a", spec())
            self.assertEqual(("draft", True, True, True),
                             (plan["state"], plan["requires_review"], plan["needs_review"], plan["enforceable"]))
            self.assertIn("category_restricted", plan["blocked_codes"])
            self.assertTrue(any(category in reason for reason in plan["blocked_reasons"]))
            with self.assertRaises(NotAuthorized):
                audiences.gate_upload("client-a", plan, command())
            self.approve()
            payload = audiences.gate_upload("client-a", plan, command())
            self.assertEqual(["first"], payload["contact_ids"])

    def test_an_unsettled_classification_needs_review(self):
        audiences = self.engine([fact("first")], playbooks=self.playbooks(needs_review=True))
        plan = audiences.build_audience("client-a", spec())
        self.assertEqual(["classification_review"], plan["blocked_codes"])
        self.assertEqual((True, True), (plan["needs_review"], plan["enforceable"]))

    def test_clean_rules_need_no_extra_block(self):
        audiences = self.engine([fact("first")])
        plan = audiences.build_audience("client-a", spec())
        self.assertEqual(([], True, False), (plan["blocked_codes"], plan["enforceable"], plan["needs_review"]))

    def test_rules_that_cannot_be_read_keep_the_audience_in_draft_for_good(self):
        for answer, code in ((None, "rules_unavailable"), (NotAvailable("the intake did not answer"), "rules_unavailable"),
                             ({"path": "generic"}, "rules_invalid")):
            audiences = self.engine([fact("first")], playbooks=PlaybooksFor({"client-a": answer}))
            plan = audiences.build_audience("client-a", spec())
            self.assertFalse(plan["enforceable"], code)
            self.assertTrue(plan["needs_review"], code)
            self.assertEqual([code], plan["blocked_codes"], code)
            self.approve()
            with self.assertRaises(Refusal, msg=code):
                audiences.gate_upload("client-a", plan, command())


class TestProviderReconciliation(EngineCase):
    """F20-A1: provider updates reconcile in event order; a delayed update and a bounded retry are safe."""

    CONTACTS = [fact("first"), fact("goal"), fact("returning", returning=True),
                fact("old", behaviors=behavior(AT_60D)), fact("unknown", consent={"retargeting": "unknown"})]

    def setUp(self):
        self.audiences = self.engine(self.CONTACTS)
        self.plan = self.audiences.build_audience("client-a", spec())

    def test_a_late_opt_out_removes_a_contact_and_bumps_the_revision(self):
        self.assertEqual(["first", "goal"], self.plan["eligible"]["first_time"])
        late = [{"update_id": "u-1", "contact_id": "first", "kind": "opt_out",
                 "event_at": "2026-11-01T00:00:00Z", "source": "convert_and_flow"}]
        changed = self.audiences.reconcile("client-a", self.plan, late)
        self.assertEqual(2, changed["revision"])
        self.assertEqual(["goal"], changed["eligible"]["first_time"])
        codes = {row["contact_id"]: (row["code"], row["excluded"]) for row in changed["excluded"]}
        self.assertEqual(("suppressed", True), codes["first"])
        self.assertEqual(["first", "goal"], self.plan["eligible"]["first_time"], "the earlier plan is untouched")
        self.assertIs(True, self.audiences.check("client-a", "first", "retargeting")["excluded"])

    def test_provider_updates_add_remove_and_change_consent_and_goals(self):
        updates = [
            {"contact_id": "old", "kind": "add", "event_at": AT_1D, "source": "meta"},
            {"contact_id": "returning", "kind": "remove", "event_at": AT_1D, "source": "meta"},
            {"contact_id": "unknown", "kind": "consent", "event_at": AT_1D, "source": "meta", "value": "granted"},
            {"contact_id": "goal", "kind": "goal_completed", "event_at": AT_1D, "source": "convert_and_flow",
             "value": "registration"},
            {"contact_id": "first", "kind": "consent", "event_at": AT_1D, "source": "convert_and_flow", "value": "denied"},
        ]
        changed = self.audiences.reconcile("client-a", self.plan, updates)
        self.assertEqual(2, changed["revision"])
        self.assertEqual({"first_time": ["old", "unknown"], "returning": []}, changed["eligible"])
        codes = {row["contact_id"]: (row["code"], row["excluded"]) for row in changed["excluded"]}
        self.assertEqual({"first": ("consent_denied", True), "goal": ("completed_goal", True),
                          "returning": ("provider_removed", True)}, codes)
        self.assertEqual([], changed["not_qualified"])
        self.assertIs(False, self.audiences.check("client-a", "unknown", "retargeting")["excluded"])
        self.assertIs(True, self.audiences.check("client-a", "returning", "retargeting")["excluded"])

    def test_updates_apply_by_event_time_not_arrival_order_and_a_tie_excludes(self):
        audiences = self.engine([fact("a-newer"), fact("r-newer"), fact("tie")])
        plan = audiences.build_audience("client-a", spec())
        updates = [
            {"update_id": "u1", "contact_id": "a-newer", "kind": "add", "event_at": AT_1D, "source": "meta"},
            {"update_id": "u2", "contact_id": "a-newer", "kind": "remove", "event_at": AT_2D, "source": "meta"},
            {"update_id": "u3", "contact_id": "r-newer", "kind": "remove", "event_at": AT_1D, "source": "meta"},
            {"update_id": "u4", "contact_id": "r-newer", "kind": "add", "event_at": AT_2D, "source": "meta"},
            {"update_id": "u5", "contact_id": "tie", "kind": "add", "event_at": AT_1D, "source": "meta"},
            {"update_id": "u6", "contact_id": "tie", "kind": "remove", "event_at": AT_1D, "source": "meta"},
        ]
        one = audiences.reconcile("client-a", plan, updates)
        two = audiences.reconcile("client-a", plan, list(reversed(updates)))
        self.assertEqual(one, two)
        self.assertEqual(["a-newer"], one["eligible"]["first_time"], "a newer add beats an older remove")
        codes = {row["contact_id"]: row["code"] for row in one["excluded"]}
        self.assertEqual({"r-newer": "provider_removed", "tie": "provider_removed"}, codes)

    def test_reconcile_is_idempotent_and_duplicate_update_ids_count_once(self):
        audiences = self.engine([fact("first")])
        plan = audiences.build_audience("client-a", spec())
        update = {"update_id": "u-1", "contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}
        one = audiences.reconcile("client-a", plan, [update])
        again = audiences.reconcile("client-a", plan, [update])
        self.assertEqual(one, again)
        self.assertEqual(one, audiences.reconcile("client-a", one, [update]), "repeating it changes nothing or the revision")
        self.assertEqual(one, audiences.reconcile("client-a", plan, [update, copy.deepcopy(update)]))
        conflict = self.engine([fact("first")])
        cplan = conflict.build_audience("client-a", spec())
        with self.assertRaises(Refusal):
            conflict.reconcile("client-a", cplan, [update, dict(update, kind="add", value=None)])
        self.assertIs(False, conflict.check("client-a", "first", "retargeting")["excluded"],
                      "a conflicting update changes nothing")

    def test_a_reconcile_that_changes_nothing_keeps_the_revision(self):
        audiences = self.engine([fact("s", suppressed=True)])
        plan = audiences.build_audience("client-a", spec())
        same = audiences.reconcile("client-a", plan, [
            {"contact_id": "s", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}])
        self.assertEqual(plan, same)

    def test_only_a_permitted_source_can_add_or_grant_and_any_exclusion_always_counts(self):
        audiences = self.engine([fact("first"), fact("returning", returning=True),
                                 fact("old", behaviors=behavior(AT_60D)), fact("unknown", consent={"retargeting": "unknown"})])
        plan = audiences.build_audience("client-a", spec())
        updates = [
            {"contact_id": "old", "kind": "add", "event_at": AT_1D, "source": "tiktok"},
            {"contact_id": "unknown", "kind": "consent", "event_at": AT_1D, "source": "tiktok", "value": "granted"},
            {"contact_id": "first", "kind": "consent", "event_at": AT_1D, "source": "tiktok", "value": "denied"},
            {"contact_id": "returning", "kind": "remove", "event_at": AT_1D, "source": "tiktok"},
        ]
        changed = audiences.reconcile("client-a", plan, updates)
        self.assertEqual([], changed["eligible"]["first_time"] + changed["eligible"]["returning"])
        codes = {row["contact_id"]: (row["code"], row["excluded"]) for row in changed["excluded"]}
        self.assertEqual({"first": ("consent_denied", True), "returning": ("provider_removed", True),
                          "unknown": ("consent_unknown", None)}, codes)
        self.assertIn("old", changed["not_qualified"], "an unpermitted source cannot add a contact")
        self.assertFalse(may_send(audiences.check("client-a", "unknown", "retargeting")))

    def test_a_provider_add_of_an_unknown_contact_never_grants_consent(self):
        audiences = self.engine([fact("first")])
        plan = audiences.build_audience("client-a", spec())
        changed = audiences.reconcile("client-a", plan, [
            {"contact_id": "stranger", "kind": "add", "event_at": AT_1D, "source": "meta"}])
        self.assertEqual(["first"], changed["eligible"]["first_time"])
        self.assertNotIn("stranger", changed["eligible"]["first_time"] + changed["eligible"]["returning"])
        row = next(r for r in changed["excluded"] if r["contact_id"] == "stranger")
        self.assertEqual(("consent_unknown", None), (row["code"], row["excluded"]))

    def test_a_future_dated_update_is_refused_and_nothing_changes(self):
        audiences = self.engine([fact("first")])
        plan = audiences.build_audience("client-a", spec())
        with self.assertRaises(Refusal):
            audiences.reconcile("client-a", plan, [
                {"contact_id": "first", "kind": "opt_out", "event_at": AT_FUTURE, "source": "meta"}])
        self.assertIs(False, audiences.check("client-a", "first", "retargeting")["excluded"])
        changed = audiences.reconcile("client-a", plan, [
            {"contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}])
        self.assertEqual(2, changed["revision"])

    def test_malformed_updates_are_refused_before_anything_changes(self):
        audiences = self.engine([fact("first")])
        plan = audiences.build_audience("client-a", spec())
        good = {"contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}
        for bad in ({"bad": 1}, "an update", {**good, "contact_id": "bad id"}, {**good, "kind": "remove_all"},
                    {**good, "event_at": "yesterday"}, {**good, "consent": "yes"},
                    {"contact_id": "first", "kind": "consent", "event_at": AT_1D, "source": "meta", "value": "yes"},
                    {"contact_id": "first", "kind": "goal_completed", "event_at": AT_1D, "source": "meta"},
                    {**good, "value": "x"}, {**good, "note": "x"}, {**good, "update_id": "bad id"}):
            with self.assertRaises(Refusal, msg=str(bad)):
                audiences.reconcile("client-a", plan, [bad])
        self.assertIs(False, audiences.check("client-a", "first", "retargeting")["excluded"])
        self.assertEqual(2, audiences.reconcile("client-a", plan, [good])["revision"])

    def test_retry_delay_is_bounded(self):
        self.assertEqual([2, 4, 8, 16, 32, 60, 60], [retry_delay(n) for n in (1, 2, 3, 4, 5, 6, 100)])
        self.assertEqual([5, 10, 20, 20], [retry_delay(n, 5, 20) for n in (1, 2, 3, 9)])
        self.assertEqual(MAX_RETRY_SECONDS, retry_delay(65))
        for bad in (0, -1, True, "1", 1.0):
            with self.assertRaises(Refusal, msg=repr(bad)):
                retry_delay(bad)
        with self.assertRaises(Refusal):
            retry_delay(1, base_seconds=0)
        with self.assertRaises(Refusal):
            retry_delay(1, base_seconds=10, max_seconds=5)


class TestUnapprovedUpload(EngineCase):
    """F20-A2: no upload of a contact list without a current owner's yes on this exact plan revision."""

    def ready(self, playbooks=None, contacts=None, **spec_changes):
        if contacts is None:
            contacts = [fact("first"), fact("returning", returning=True), fact("blocked", suppressed=True)]
        self.engine(contacts, playbooks=playbooks)
        self.plan = self.audiences.build_audience("client-a", spec(**spec_changes))
        return self.plan

    def test_an_approved_upload_returns_a_payload_of_opaque_ids_and_sends_nothing(self):
        plan = self.ready()
        self.assertEqual((["first"], ["returning"]),
                         (plan["eligible"]["first_time"], plan["eligible"]["returning"]))
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command())
        self.approve(status="pending")
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command())
        self.approve()
        payload = self.audiences.gate_upload("client-a", plan, command())
        self.assertEqual({"sent", "audience_id", "revision", "purpose", "approval_id", "grant_id", "groups",
                          "contact_ids"}, set(payload))
        self.assertEqual({"sent": False, "audience_id": "audience-1", "revision": 1, "purpose": "retargeting",
                          "approval_id": "approval-1", "grant_id": "grant:approval-1",
                          "groups": {"first_time": ["first"], "returning": ["returning"]},
                          "contact_ids": ["first", "returning"]}, payload)
        self.assertEqual(payload, self.audiences.gate_upload("client-a", plan, command()),
                         "a repeated gate request returns the same payload and sends nothing")
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command(approval_refs=[]))

    def test_the_yes_must_be_for_this_plan_revision_kind_action_and_scope(self):
        plan = self.ready()
        for changes in ({"revision": 2}, {"object_id": "audience-2"}, {"kind": "publish"},
                        {"action": "page.publish"}, {"expires_at": "2026-12-22T14:30:00Z"},
                        {"expires_at": "2026-12-22T14:29:59Z"}, {"status": "pending"}, {"status": "revoked"},
                        {"client_id": "client-b"}, {"run_id": "run-b"}):
            self.approve(**changes)
            with self.assertRaises(NotAuthorized, msg=str(changes)):
                self.audiences.gate_upload("client-a", plan, command())

    def test_a_changed_plan_needs_a_new_review(self):
        plan = self.ready()
        self.approve()
        self.assertEqual(["first", "returning"], self.audiences.gate_upload("client-a", plan, command())["contact_ids"])
        changed = self.audiences.reconcile("client-a", plan, [
            {"contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}])
        self.assertEqual(2, changed["revision"])
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", changed, command())
        self.approve(approval_id="approval-2", revision=2)
        payload = self.audiences.gate_upload("client-a", changed, command(
            command_id="command-2", request_key="request-2", approval_refs=["approval-2"]))
        self.assertEqual(("approval-2", "grant:approval-2", 2, ["returning"]),
                         (payload["approval_id"], payload["grant_id"], payload["revision"], payload["contact_ids"]))
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", changed, command())

    def test_a_late_exclusion_after_the_plan_was_built_blocks_the_upload(self):
        for change in ({"suppressed": True}, {"consent": {"retargeting": "denied"}},
                       {"consent": {"retargeting": "unknown"}}):
            plan = self.ready()
            self.approve()
            self.audiences.remember({"client_id": "client-a", "contact_id": "first", **change})
            with self.assertRaises(Refusal, msg=str(change)):
                self.audiences.gate_upload("client-a", plan, command())

    def test_a_tampered_or_foreign_contact_list_is_refused(self):
        plan = self.ready()
        self.approve()
        tampered = copy.deepcopy(plan)
        tampered["eligible"]["first_time"] = ["first", "blocked"]
        with self.assertRaises(Refusal):
            self.audiences.gate_upload("client-a", tampered, command())
        ghost = copy.deepcopy(plan)
        ghost["eligible"]["first_time"] = ["first", "ghost"]
        with self.assertRaises(Refusal):
            self.audiences.gate_upload("client-a", ghost, command())
        for bad_plan in ({}, copy.deepcopy(dict(plan, client_id="client-b"))):
            with self.assertRaises(Refusal):
                self.audiences.gate_upload("client-a", bad_plan, command())
        with self.assertRaises(Refusal):
            self.audiences.gate_upload("client-b", plan, command(client_id="client-b"))
        with self.assertRaises(NoClient):
            self.audiences.gate_upload("", plan, command())
        self.assertTrue(self.audiences.gate_upload("client-a", plan, command())["sent"] is False)

    def test_the_command_and_the_plan_must_agree(self):
        plan = self.ready()
        self.approve()
        for bad in (command(target={"kind": "audience_plan", "id": "audience-2"}), command(action="later.added"),
                    command(run_id="run-b"), command(client_id="client-b")):
            with self.assertRaises(Refusal, msg=bad["action"]):
                self.audiences.gate_upload("client-a", plan, bad)
        with self.assertRaises(Refusal):
            self.audiences.gate_upload("client-a", plan, command(client_id="client-b"))

    def test_a_restricted_category_needs_the_owners_explicit_review(self):
        rules = {**copy.deepcopy(RULES), "restricted_category": "housing", "needs_review": True}
        plan = self.ready(playbooks=PlaybooksFor({"client-a": rules}))
        self.assertIn("category_restricted", plan["blocked_codes"])
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command())
        self.approve()
        payload = self.audiences.gate_upload("client-a", plan, command())
        self.assertEqual(["first", "returning"], payload["contact_ids"])

    def test_unenforceable_rules_refuse_the_upload_even_with_an_owners_yes(self):
        for answer in (None, NotAvailable("the intake did not answer")):
            plan = self.ready(playbooks=PlaybooksFor({"client-a": answer}))
            self.assertFalse(plan["enforceable"])
            self.approve()
            with self.assertRaises(Refusal):
                self.audiences.gate_upload("client-a", plan, command())

    def test_the_approval_is_asked_again_every_time(self):
        plan = self.ready()
        self.approve(expires_at="2026-12-22T14:31:00Z")
        self.assertFalse(self.audiences.gate_upload("client-a", plan, command())["sent"])
        self.clock.forward(61)
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command())
        self.approve()
        self.assertFalse(self.audiences.gate_upload("client-a", plan, command())["sent"])
        self.approve(status="revoked")
        with self.assertRaises(NotAuthorized):
            self.audiences.gate_upload("client-a", plan, command())

    def test_the_module_uses_stdlib_and_the_frozen_contracts_only_and_keeps_no_personal_detail(self):
        source = Path(__file__).resolve().parents[2] / "ufa" / "campaign" / "audiences" / "suppression.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                imported.add(node.module.split(".")[0])
        self.assertLessEqual(imported, {"__future__", "copy", "datetime", "ufa"})
        plan = self.ready()
        self.approve()
        payload = self.audiences.gate_upload("client-a", plan, command())
        self.assertNotIn("@", records.canonical(payload))
        self.assertTrue(all(isinstance(c, str) and " " not in c for c in payload["contact_ids"]))


class WithAStore:
    """The rows above again, on an object that keeps what it learns."""

    def new_store(self):
        store = stand_ins.StoreStandIn(now=self.clock)
        store.put("campaign", contract_tests.example("campaign"))
        return store


class TestProviderReconciliationWithAStore(WithAStore, TestProviderReconciliation):
    pass


class TestUnapprovedUploadWithAStore(WithAStore, TestUnapprovedUpload):
    pass


class TestFactsAreKept(EngineCase):
    """F20FU1: a fact learned in reconcile is kept in the store, so the next process still honours it."""

    PEOPLE = [fact("first"), fact("goal")]
    OPT_OUT = {"contact_id": "first", "kind": "opt_out", "event_at": AT_1D, "source": "meta"}

    def setUp(self):
        self.engine()
        self.approve()
        self.make_store()
        self.opened().put("campaign", contract_tests.example("campaign"))

    def make_store(self):
        store = stand_ins.StoreStandIn(now=self.clock)
        self.opened = lambda: store

    def process(self, contacts=()):
        """A new object on the same store, told only `contacts`, with the same owner's approvals."""
        return Suppression(PlaybooksFor(), self.authority, store=self.opened(), now=self.clock,
                           routes=stand_ins.RoutesStandIn(), contacts=list(contacts))

    def excluded(self, contact_id="first"):
        """What a process that was told nothing answers."""
        return self.process().check("client-a", contact_id, "retargeting")["excluded"]

    def test_an_opt_out_survives_a_new_object(self):
        one = self.process(self.PEOPLE)
        plan = one.build_audience("client-a", spec())
        self.assertEqual(["first", "goal"], one.gate_upload("client-a", plan, command())["contact_ids"])
        one.reconcile("client-a", plan, [self.OPT_OUT])
        # The next process is told the old list again by a source that missed the opt-out, or is told nothing.
        for told in (self.PEOPLE, []):
            two = self.process(told)
            answer = two.check("client-a", "first", "retargeting")
            self.assertIsNotNone(answer, "the opt-out itself is known, not only that nothing is known")
            self.assertIs(True, answer["excluded"])
            self.assertIn("asked to stop", answer["reason"])
            with self.assertRaisesRegex(Refusal, "changed since it was reviewed"):
                two.gate_upload("client-a", plan, command())
        self.assertIs(False, self.process(self.PEOPLE).check("client-a", "goal", "retargeting")["excluded"],
                      "nobody else is stopped")

    def test_a_newer_fact_replaces_the_stored_one_and_an_older_one_never_does(self):
        def consent(value, at):
            return {**self.OPT_OUT, "kind": "consent", "event_at": at, "value": value}

        plan = self.process(self.PEOPLE).build_audience("client-a", spec())
        for value, at, excluded, revision in (("denied", AT_2D, True, 1), ("granted", AT_30D, True, 1),
                                              ("granted", AT_1D, False, 2), ("denied", AT_2D, False, 2)):
            self.process(self.PEOPLE).reconcile("client-a", plan, [consent(value, at)])
            self.assertIs(excluded, self.excluded(), (value, at))
            self.assertEqual(revision, self.opened().get("client-a", "contact_fact", "first")["revision"], (value, at))
        self.process().reconcile("client-a", plan, [self.OPT_OUT, consent("granted", "2026-12-22T00:00:00Z")])
        self.assertIs(True, self.excluded(), "a later consent does not undo an opt-out")
        for later, excluded in (({"suppressed": False}, False), ({"consent": {"retargeting": "denied"}}, True)):
            self.process().remember({"client_id": "client-a", "contact_id": "first", **later})
            self.assertIs(excluded, self.excluded(), later)

    def test_a_stored_fact_is_one_clients_and_holds_no_personal_detail(self):
        one = self.process([*self.PEOPLE, fact("first", client_id="client-b")])
        plan = one.build_audience("client-a", spec())
        for _ in range(2):
            one.reconcile("client-a", plan, [self.OPT_OUT])
        kept = self.opened().find("client-a", "contact_fact")
        self.assertEqual([("client-a", "run-a", "contact_fact", "first", 1)], [
            tuple(row[key] for key in ("client_id", "run_id", "kind", "record_id", "revision")) for row in kept],
            "only what was learned is written, once, under the opaque contact id")
        self.assertEqual({"client_id", "contact_id", "run_id", "consent", "suppressed", "completed_goals",
                          "behaviors", "returning", "visits", "provider"}, set(kept[0]["body"]))
        self.assertEqual([], self.opened().find("client-b", "contact_fact"))
        two = self.process()
        self.assertIsNone(two.check("client-b", "first", "retargeting"), "another client's fact is never read")
        self.assertIsNone(two.check("client-a", "goal", "retargeting"), "no fact still means do not send")
        with self.assertRaises(NoClient):
            two.check("", "first", "retargeting")

    def test_an_object_that_was_already_there_honours_what_another_one_learned(self):
        early, late = self.process(self.PEOPLE), self.process(self.PEOPLE)
        plan = early.build_audience("client-a", spec())
        late.reconcile("client-a", plan, [self.OPT_OUT])
        with self.assertRaisesRegex(Refusal, "changed since it was reviewed"):
            early.gate_upload("client-a", plan, command())
        self.assertIs(True, early.check("client-a", "first", "retargeting")["excluded"])
        early.reconcile("client-a", plan, [{**self.OPT_OUT, "kind": "add"}])
        self.assertIs(True, self.excluded(), "the older object never writes over the opt-out")
        early.remember({"client_id": "client-a", "contact_id": "goal", "suppressed": True})
        late.reconcile("client-a", plan, [{**self.OPT_OUT, "contact_id": "goal", "kind": "consent", "value": "granted"}])
        self.assertIs(True, early.check("client-a", "goal", "retargeting")["excluded"], "nor does the store lift one it was told")

    def test_a_stop_stands_whether_the_store_or_the_list_told_again_says_it(self):
        member = {"value": "added", "at": AT_2D, "source": "meta"}
        plan = self.process(self.PEOPLE).build_audience("client-a", spec())
        stops = [{"kind": "opt_out"}, {"kind": "consent", "value": "denied"}, {"kind": "consent", "value": "unknown"},
                 {"kind": "goal_completed", "value": "registration"}, {"kind": "remove"}]
        for number, stop in enumerate(stops):
            who = f"stopped-{number}"
            old = fact(who, consent="granted", provider={"audience-1": member, "audience-2": member})
            self.process([old]).reconcile("client-a", plan, [{**self.OPT_OUT, "contact_id": who, **stop}])
            for told in ([], [old]):
                self.assertFalse(may_send(self.process(told).check("client-a", who, "retargeting")), (stop, told))
            self.assertEqual([who], [row["contact_id"] for row in self.process([old]).build_audience("client-a", spec())["excluded"]])
        opt_in = {**self.OPT_OUT, "contact_id": "in", "kind": "consent", "value": "granted"}
        self.process().reconcile("client-a", plan, [opt_in, {**opt_in, "kind": "add", "value": None, "event_at": AT_2D}])
        for says, sends in (({}, True), ({"consent": {}}, True), ({"consent": "denied"}, False),
                            ({"consent": {"retargeting": "denied"}}, False), ({"consent": None}, False),
                            ({"suppressed": True}, False), ({"completed_goals": ["registration"]}, False),
                            ({"provider": {"audience-1": {**member, "value": "removed"}}}, False),
                            ({"provider": {"audience-1": {**member, "value": "removed", "at": AT_30D}}}, True)):
            told = {"client_id": "client-a", "contact_id": "in", **says}
            self.assertIs(sends, may_send(self.process([told]).check("client-a", "in", "retargeting")), says)
        self.assertTrue(may_send(self.process().check("client-a", "in", "retargeting")), "a list never changes the store")

    def test_an_upload_reviewed_before_a_restart_still_passes_when_nothing_changed(self):
        one = self.process([fact("first"), fact("goal", returning=True)])
        plan = one.build_audience("client-a", spec())
        plan = one.reconcile("client-a", plan, [{**self.OPT_OUT, "contact_id": who, "kind": "add"} for who in ("first", "goal")])
        payload = self.process().gate_upload("client-a", plan, command())
        self.assertEqual({"first_time": ["first"], "returning": ["goal"]}, payload["groups"])

    def test_facts_that_cannot_be_kept_are_refused_and_nothing_changes(self):
        self.make_store()  # an empty store: the run has no campaign, so its workspace and location are not known
        one = self.process(self.PEOPLE)
        plan = one.build_audience("client-a", spec())
        self.assertEqual(plan, one.reconcile("client-a", plan, []))
        with self.assertRaisesRegex(Refusal, "no campaign"):
            one.reconcile("client-a", plan, [self.OPT_OUT])
        self.assertIs(False, one.check("client-a", "first", "retargeting")["excluded"])
        self.assertEqual([], self.opened().find("client-a", "contact_fact"))


class TestFactsAreKeptInTheRealStore(TestFactsAreKept):
    """The same rows on F04's store, opened again from its file for every object, as a new process does."""

    def make_store(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = str(Path(folder.name) / "store.db")

        def opened():
            store = Store(now=self.clock, host=stand_ins.OpenClawHostStandIn(
                folder.name, connect=lambda: StoreConnector().connect(path)))
            self.addCleanup(store._conn.close)
            return store

        self.opened = opened


if __name__ == "__main__":
    unittest.main()
