"""F34-A1 and F34-A2: the Meta sender matrix and the trace of one action across Pixel, GTM, native
Events and CAPI; overlapping owners, mismatched identifiers and native-as-website are blocked.

    cd 86-ultimate-funnel-ai && python3 -m unittest discover -s tests/F34 -p 'test_*.py' -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from ufa.adapters.forms import Forms  # noqa: E402
from ufa.adapters.skill44.caf import WRITE_SETTINGS  # noqa: E402
from ufa.core.authority import Authority  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.measurement import gtm  # noqa: E402
from ufa.measurement.meta import (  # noqa: E402
    ACTIONS, CONSENT_KEYS, META_EVENT, SENDERS, MetaRefusal, matrix, meta_event_for, plan_senders, trace_action,
)

SPEC_ACTIONS = ["PageView", "ViewContent", "checkout", "Lead", "registration", "bookings", "paid_outcomes"]


def binding(**changes):
    base = {"channel": "meta", "dataset_id": "dataset-1", "ad_account_id": "ad-account-1", "page_id": "page-1",
            "permitted_operations": ["page.publish"]}
    base.update(changes)
    return contract_tests.example("binding", **base)


def decl(sender, action, **changes):
    base = {"sender": sender, "action": action, "dataset_id": "dataset-1", "event_name": META_EVENT.get(action, "PageView"),
            "site": "website", "page_key": "solo"}
    if sender == "capi":
        base["workflow_id"] = "capi-workflow-1"
    base.update(changes)
    return base


def tracking_plan(page_key="solo"):
    return gtm.page_tracking_tags(gtm.default_dictionary(), page_key)


def forms_plan(page_key="solo", **changes):
    plan = {
        "schema_version": "1.0", "kind": "form_dependency_plan", "page_key": page_key,
        "client_id": "client-a", "location_id": "location-a", "run_id": "run-a",
        "visit_reference": {"key": "visit_ref", "custom_field_name": "zhc_visit_ref", "field_id": "field-1",
                            "placement": "hidden", "query_key": "visit_ref", "opaque": True, "never_from_contact": True},
        "public_tracking": {"keys": ["visit_ref"], "contains_contact_data": False},
        "contact_fields": ["email"],
        "tags": [{"name": f"ufa-{page_key}-a", "state": "read_back"}, {"name": f"ufa-{page_key}-b", "state": "read_back"}],
    }
    plan.update(changes)
    return plan


def block_codes(trace):
    return {block["code"] for block in trace["blocks"]}


class TestSenderMatrix(unittest.TestCase):
    """The matrix itself: seven actions, four senders, verified native coverage preferred."""

    def test_the_matrix_lists_the_seven_actions_and_the_four_senders(self):
        found = matrix()
        self.assertEqual(SPEC_ACTIONS, list(ACTIONS))
        self.assertEqual(SPEC_ACTIONS, found["actions"])
        self.assertEqual(["pixel", "gtm", "native_events", "capi"], list(SENDERS))
        self.assertEqual(["pixel", "gtm", "native_events", "capi"], found["senders"])
        self.assertEqual(list(ACTIONS), [row["action"] for row in found["rows"]])
        self.assertEqual({"PageView": "PageView", "ViewContent": "ViewContent", "checkout": "InitiateCheckout",
                          "Lead": "Lead", "registration": "CompleteRegistration", "bookings": "Schedule",
                          "paid_outcomes": "Purchase"}, META_EVENT)

    def test_verified_native_coverage_is_preferred_where_it_exists(self):
        rows = {row["action"]: row for row in matrix()["rows"]}
        for action in ("PageView", "ViewContent", "checkout"):
            row = rows[action]
            self.assertEqual("preferred", row["senders"]["native_events"]["coverage"])
            self.assertEqual("native_events", row["preference"][0])
            self.assertEqual("not_supported", row["senders"]["capi"]["coverage"])
            self.assertFalse(row["verified_outcome"])
            self.assertFalse(row["dual_send_allowed"])
        for action in ("Lead", "registration", "bookings", "paid_outcomes"):
            row = rows[action]
            self.assertEqual("preferred", row["senders"]["capi"]["coverage"])
            self.assertEqual("capi", row["preference"][0])
            self.assertTrue(row["verified_outcome"])
            self.assertTrue(row["dual_send_allowed"])
        for row in rows.values():
            self.assertEqual(list(row["preference"]),
                             [sender for sender in row["preference"] if row["senders"][sender]["coverage"] != "not_supported"])
            for sender in SENDERS:
                self.assertIn(row["senders"][sender]["coverage"], ("preferred", "allowed", "not_supported"))
                self.assertTrue(row["senders"][sender]["reason"])
            self.assertTrue(row["proof"])

    def test_the_matrix_is_a_fresh_copy_and_an_unknown_action_is_refused(self):
        first, second = matrix(), matrix()
        first["rows"][0]["senders"]["pixel"]["coverage"] = "gone"
        self.assertEqual("allowed", second["rows"][0]["senders"]["pixel"]["coverage"])
        self.assertEqual("Purchase", meta_event_for("paid_outcomes"))
        with self.assertRaises(MetaRefusal) as caught:
            meta_event_for("Subscribe")
        self.assertEqual("unsupported", caught.exception.code)


class TestTraceOneAction(unittest.TestCase):
    """F34-A1: trace Pixel, GTM, native Events and CAPI for one action."""

    def test_a_page_view_is_traced_through_all_four_senders_with_native_events_owning(self):
        trace = trace_action("PageView", binding=binding(),
                             declarations=[decl("native_events", "PageView", trigger="HighLevel Events on page load")],
                             tracking_plan=tracking_plan(), page_key="solo")
        self.assertEqual(("PageView", "PageView"), (trace["action"], trace["meta_event"]))
        self.assertEqual(("native_events", None), (trace["owner"], trace["dual"]))
        self.assertFalse(trace["blocked"])
        self.assertEqual([], trace["blocks"])
        self.assertEqual(set(SENDERS), set(trace["senders"]))
        roles = {sender: row["role"] for sender, row in trace["senders"].items()}
        self.assertEqual({"pixel": "off", "gtm": "off", "native_events": "owner", "capi": "not_supported"}, roles)
        native = trace["senders"]["native_events"]
        self.assertEqual(("preferred", True, "dataset-1", "PageView", "website"),
                         (native["coverage"], native["declared"], native["dataset_id"], native["event_name"], native["site"]))
        self.assertEqual("HighLevel Events on page load", native["trigger"])
        self.assertEqual(list(CONSENT_KEYS), native["consent_required"])
        capi = trace["senders"]["capi"]
        self.assertEqual(("not_supported", False, "not_supported", []),
                         (capi["coverage"], capi["declared"], capi["role"], capi["consent_required"]))
        self.assertEqual(("allowed", "off"), (trace["senders"]["pixel"]["coverage"], trace["senders"]["pixel"]["role"]))
        self.assertEqual({"binding_id": "binding-a", "dataset_id": "dataset-1", "channel": "meta"}, trace["evidence"]["binding"])
        self.assertEqual(["GA4-Event-page_view"], trace["evidence"]["tracking_plan"]["gtm_tags"])
        self.assertEqual([], trace["evidence"]["tracking_plan"]["version_tags"])
        self.assertEqual({"dataset_id": "dataset-1", "event_name": "PageView", "event_id_source": None}, trace["dedupe"])

    def test_a_registration_is_traced_as_a_permitted_dual_send_sharing_dataset_event_name_and_event_id(self):
        declarations = [
            decl("gtm", "registration", event_id_source="outcome_key", trigger="GTM Meta pixel tag on form confirmation"),
            decl("capi", "registration", event_id_source="outcome_key"),
        ]
        trace = trace_action("registration", binding=binding(), declarations=declarations,
                             tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo")
        self.assertFalse(trace["blocked"], trace["blocks"])
        self.assertEqual([], trace["blocks"])
        self.assertIsNone(trace["owner"])
        dual = {"browser": "gtm", "server": "capi", "dataset_id": "dataset-1", "event_name": "CompleteRegistration",
                "event_id_source": "outcome_key"}
        self.assertEqual(dual, trace["dual"])
        self.assertEqual({"dataset_id": "dataset-1", "event_name": "CompleteRegistration", "event_id_source": "outcome_key"},
                         trace["dedupe"])
        roles = {sender: row["role"] for sender, row in trace["senders"].items()}
        self.assertEqual({"pixel": "off", "gtm": "dual", "native_events": "off", "capi": "dual"}, roles)
        self.assertEqual("capi-workflow-1", trace["senders"]["capi"]["workflow_id"])
        self.assertEqual("outcome_key", trace["senders"]["gtm"]["event_id_source"])
        self.assertEqual("outcome_key", trace["senders"]["capi"]["event_id_source"])
        self.assertEqual(("CompleteRegistration", True), (trace["meta_event"], trace["verified_outcome"]))

    def test_the_trace_carries_the_tracking_plan_and_the_form_plan_evidence(self):
        declarations = [decl("gtm", "registration", event_id_source="outcome_key"),
                        decl("capi", "registration", event_id_source="outcome_key")]
        trace = trace_action("registration", binding=binding(), declarations=declarations,
                             tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo")
        evidence = trace["evidence"]
        self.assertEqual(["Ads-Conversion-registration_confirmed", "GA4-Event-registration_confirmed"],
                         evidence["tracking_plan"]["gtm_tags"])
        self.assertEqual(["ufa-solo-a", "ufa-solo-b"], evidence["tracking_plan"]["version_tags"])
        self.assertEqual({"page_key": "solo", "visit_reference": "visit_ref", "tags": ["ufa-solo-a", "ufa-solo-b"]},
                         evidence["forms_plan"])
        self.assertEqual(["Ads-Conversion-registration_confirmed", "GA4-Event-registration_confirmed"],
                         trace["senders"]["gtm"]["evidence"]["gtm_tags"])
        self.assertEqual(["ufa-solo-a", "ufa-solo-b"], trace["senders"]["capi"]["evidence"]["version_tags"])
        self.assertEqual("capi-workflow-1", trace["senders"]["capi"]["evidence"]["workflow_id"])
        self.assertEqual(trace, trace_action("registration", binding=binding(), declarations=declarations,
                                             tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo"),
                         "the same inputs give the same trace")

    def test_a_checkout_traced_to_its_pixel_owner_and_a_native_lead_to_its_native_record(self):
        checkout = trace_action("checkout", binding=binding(),
                                declarations=[decl("pixel", "checkout", trigger="Meta Pixel tag on checkout click")],
                                tracking_plan=tracking_plan(), page_key="solo")
        self.assertFalse(checkout["blocked"], checkout["blocks"])
        self.assertEqual(("pixel", None), (checkout["owner"], checkout["dual"]))
        self.assertEqual("owner", checkout["senders"]["pixel"]["role"])
        self.assertEqual("InitiateCheckout", checkout["meta_event"])
        self.assertEqual("not_supported", checkout["senders"]["capi"]["role"])

        native = trace_action("Lead", binding=binding(),
                              declarations=[decl("native_events", "Lead", site="native", trigger="Meta native lead record")],
                              page_key="solo")
        self.assertFalse(native["blocked"], native["blocks"])
        self.assertEqual("native_events", native["owner"])
        self.assertEqual("native", native["senders"]["native_events"]["site"])
        self.assertIsNone(native["evidence"]["tracking_plan"])
        self.assertIsNone(native["evidence"]["forms_plan"])

    def test_the_gtm_path_needs_the_pages_tracking_plan_and_its_tag(self):
        declarations = [decl("gtm", "registration", event_id_source="outcome_key")]
        missing = trace_action("registration", binding=binding(), declarations=declarations,
                               forms_plan=forms_plan(), page_key="solo")
        self.assertTrue(missing["blocked"])
        self.assertEqual("blocked", missing["senders"]["gtm"]["role"])
        self.assertIsNone(missing["owner"])
        self.assertIn("missing_prerequisite", block_codes(missing))
        self.assertTrue(any("tracking plan" in block["message"] for block in missing["blocks"]))

        without_tag = {"tags": [{"tag_id": "GA4-Event-page_view", "event": "ufa_page_view", "sender": "gtm"}]}
        no_tag = trace_action("registration", binding=binding(), declarations=declarations,
                              tracking_plan=without_tag, forms_plan=forms_plan(), page_key="solo")
        self.assertTrue(no_tag["blocked"])
        self.assertIn("missing_prerequisite", block_codes(no_tag))
        self.assertTrue(any("no GTM tag" in block["message"] for block in no_tag["blocks"]))

        ok = trace_action("registration", binding=binding(), declarations=declarations,
                          tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo")
        self.assertFalse(ok["blocked"], ok["blocks"])
        self.assertEqual("gtm", ok["owner"])

    def test_a_form_action_from_a_website_needs_the_safe_form_plan(self):
        declarations = [decl("capi", "registration")]
        missing = trace_action("registration", binding=binding(), declarations=declarations,
                               tracking_plan=tracking_plan(), page_key="solo")
        self.assertTrue(missing["blocked"])
        self.assertIn("missing_prerequisite", block_codes(missing))
        self.assertEqual("blocked", missing["senders"]["capi"]["role"])

        unsafe = [
            (forms_plan(public_tracking={"keys": ["email"], "contains_contact_data": True}), "pii"),
            (forms_plan(visit_reference={**forms_plan()["visit_reference"], "placement": "form"}), "pii"),
            (forms_plan(visit_reference={**forms_plan()["visit_reference"], "opaque": False}), "pii"),
            (forms_plan(visit_reference={**forms_plan()["visit_reference"], "query_key": "email"}), "bad_form"),
            (forms_plan(page_key="creators"), "mismatched_page"),
            (forms_plan(kind="something_else"), "bad_form"),
        ]
        for plan, code in unsafe:
            trace = trace_action("registration", binding=binding(), declarations=declarations,
                                 tracking_plan=tracking_plan(), forms_plan=plan, page_key="solo")
            self.assertTrue(trace["blocked"], plan)
            self.assertIn(code, block_codes(trace), plan)
            self.assertEqual("blocked", trace["senders"]["capi"]["role"])
        ok = trace_action("registration", binding=binding(), declarations=declarations,
                          tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo")
        self.assertFalse(ok["blocked"], ok["blocks"])

    def test_the_form_plan_is_f24s_own_plan_and_traces_cleanly(self):
        """The real F24 adapter and the real F33 tracking plan feed the trace (the pair tested together)."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = str(Path(folder.name))

        def fake_caf(argv, environment, folder_path, input_text, timeout_seconds):
            def says(payload):
                return {"exit_code": 0, "output": json.dumps(payload), "error_output": "", "timed_out": False}
            if "custom-fields" in argv and "create" not in argv:
                return says({"customFields": [{"id": "field-1", "name": "zhc_visit_ref", "dataType": "TEXT"}]})
            if "locations" in argv and "tags" in argv:
                return says({"tags": [{"id": "tag-1", "name": "ufa-solo-a"}]})
            return {"exit_code": 2, "output": "", "error_output": "unknown command", "timed_out": False}

        clock = stand_ins.Clock()
        host = stand_ins.OpenClawHostStandIn(root, settings={name: "made-up-value" for name in WRITE_SETTINGS},
                                             skills={44: str(Path(root) / "44-convert-and-flow-operator")},
                                             child=fake_caf)
        approvals = stand_ins.ApprovalsStandIn(now=clock)
        approvals.plant(records.check_shape("approval", {
            "approval_id": "approval-1", "client_id": "client-a", "location_id": "location-a", "run_id": "run-a",
            "request": {"kind": "automation_write", "action": "form.prerequisites",
                        "object": {"kind": "form", "id": "run-a:solo"},
                        "plan": "Settle the fields and tags the form needs.", "audience": "Solo owners",
                        "amount": None, "expires_at": "2027-01-01T00:00:00Z", "undo": "Remove unwanted fields by hand."},
            "status": "approved", "decided_by": {"kind": "owner", "id": "owner-1"},
            "decided_at": "2026-12-22T14:30:00Z", "decided_in": "chat"}))
        forms = Forms(host=host, authority=Authority(approvals, stand_ins.StoreStandIn(now=clock), clock),
                      access=stand_ins.ModuleStandIn("access", answers={"binding": contract_tests.example("binding")}),
                      intake=None, now=clock)
        asked = contract_tests.example("command", action="form.prerequisites", target={"kind": "form", "id": "run-a:solo"},
                                       expected_revision=0, approval_refs=["approval-1"], inputs={
                                           "page_key": "solo",
                                           "fields": [{"key": "visit_ref", "label": "Visit reference", "type": "hidden"}],
                                           "tags": ["ufa-solo-a"]})
        result = records.check("result", forms.handle(asked))
        self.assertEqual("done", result["state"], result["message"])
        f24_plan = json.loads(host.fetch_file("client-a", "run-a", result["details"]["plan_file"]).decode("utf-8"))
        self.assertEqual("form_dependency_plan", f24_plan["kind"])

        trace = trace_action("registration", binding=binding(),
                             declarations=[decl("gtm", "registration", event_id_source="outcome_key"),
                                           decl("capi", "registration", event_id_source="outcome_key")],
                             tracking_plan=tracking_plan(), forms_plan=f24_plan, page_key="solo")
        self.assertFalse(trace["blocked"], trace["blocks"])
        self.assertEqual("gtm", trace["dual"]["browser"])
        self.assertEqual({"page_key": "solo", "visit_reference": "visit_ref", "tags": ["ufa-solo-a"]},
                         trace["evidence"]["forms_plan"])

    def test_the_trace_reads_only_this_pages_declarations(self):
        declarations = [decl("native_events", "PageView", page_key="solo"),
                        decl("pixel", "PageView", page_key="creators")]
        solo = trace_action("PageView", binding=binding(), declarations=declarations, tracking_plan=tracking_plan(), page_key="solo")
        creators = trace_action("PageView", binding=binding(), declarations=declarations,
                                tracking_plan=tracking_plan("creators"), page_key="creators")
        self.assertEqual(("native_events", False), (solo["owner"], solo["senders"]["pixel"]["declared"]))
        self.assertEqual(("pixel", False), (creators["owner"], creators["senders"]["native_events"]["declared"]))
        for trace in (solo, creators):
            self.assertFalse(trace["blocked"], trace["blocks"])
        funnel_wide = [decl("native_events", "PageView"), decl("pixel", "PageView", page_key="solo")]
        overlap = trace_action("PageView", binding=binding(), declarations=funnel_wide,
                               tracking_plan=tracking_plan(), page_key="solo")
        self.assertTrue(overlap["blocked"])
        self.assertIn("overlapping_owners", block_codes(overlap))

    def test_a_trace_refuses_an_unknown_action_environment_or_bad_input(self):
        with self.assertRaises(MetaRefusal) as caught:
            trace_action("Subscribe", binding=binding(), declarations=[])
        self.assertEqual("unsupported", caught.exception.code)
        with self.assertRaises(MetaRefusal):
            trace_action("PageView", binding=binding(), declarations=[], environment="preview")
        with self.assertRaises(MetaRefusal):
            trace_action("PageView", binding="not a binding", declarations=[])
        with self.assertRaises(MetaRefusal):
            trace_action("PageView", binding=binding(), declarations="not a list")
        with self.assertRaises(MetaRefusal):
            trace_action("PageView", binding=binding(channel="google_search"), declarations=[])
        with self.assertRaises(records.ContractError):
            trace_action("PageView", binding=contract_tests.example("binding", client_id="client-a", location_id="auto"),
                         declarations=[])


class TestBlockedOwnersAndIdentifiers(unittest.TestCase):
    """F34-A2: overlapping owners, mismatched identifiers and a native action turned into a website view."""

    def test_overlapping_owners_are_blocked_and_named(self):
        for declarations in (
            [decl("pixel", "PageView"), decl("gtm", "PageView")],
            [decl("native_events", "PageView"), decl("gtm", "PageView")],
            [decl("pixel", "PageView"), decl("gtm", "PageView"), decl("native_events", "PageView")],
        ):
            with self.assertRaises(MetaRefusal) as caught:
                plan_senders(binding(), declarations)
            self.assertEqual("conflict", caught.exception.code)
            codes = [problem.code for problem in caught.exception.problems]
            self.assertIn("overlapping_owners", codes)
            message = str(caught.exception)
            self.assertIn("elect one owner", message)
            self.assertIn("permission", message)
            for declaration in declarations:
                self.assertIn(declaration["sender"], message)
        trace = trace_action("PageView", binding=binding(), declarations=[decl("pixel", "PageView"), decl("gtm", "PageView")],
                             tracking_plan=tracking_plan(), page_key="solo")
        self.assertTrue(trace["blocked"])
        self.assertIsNone(trace["owner"])
        self.assertEqual({"pixel": "blocked", "gtm": "blocked", "native_events": "off", "capi": "not_supported"},
                         {sender: row["role"] for sender, row in trace["senders"].items()})
        self.assertIn("overlapping_owners", block_codes(trace))

    def test_a_competing_path_turned_off_is_not_an_owner(self):
        declarations = [decl("native_events", "PageView"), decl("pixel", "PageView", enabled=False)]
        plan = plan_senders(binding(), declarations, page_key="solo")
        page_view = plan["actions"]["PageView"]
        self.assertEqual("native_events", page_view["owner"])
        self.assertEqual(("owner", "off", False),
                         (page_view["senders"]["native_events"]["role"], page_view["senders"]["pixel"]["role"],
                          page_view["senders"]["pixel"]["declaration"]["enabled"]))

    def test_the_same_sender_declared_twice_for_one_action_is_an_overlap(self):
        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [decl("native_events", "PageView", trigger="one"),
                                     decl("native_events", "PageView", trigger="two")])
        self.assertEqual("conflict", caught.exception.code)
        self.assertIn("overlapping_owners", [problem.code for problem in caught.exception.problems])
        self.assertIn("more than once", str(caught.exception))

    def test_a_permitted_dual_send_must_share_the_stable_event_id_source(self):
        for browser_source, server_source in ((None, None), ("outcome_key", None), (None, "outcome_key"),
                                              ("outcome_key", "unit_id")):
            gtm_decl = decl("gtm", "registration")
            capi_decl = decl("capi", "registration")
            if browser_source is not None:
                gtm_decl["event_id_source"] = browser_source
            if server_source is not None:
                capi_decl["event_id_source"] = server_source
            with self.assertRaises(MetaRefusal) as caught:
                plan_senders(binding(), [gtm_decl, capi_decl], page_key="solo")
            self.assertEqual("conflict", caught.exception.code, (browser_source, server_source))
            self.assertIn("mismatched_event_id", [problem.code for problem in caught.exception.problems])
            self.assertIn("event ID", str(caught.exception))
        shared = [decl("pixel", "registration", event_id_source="outcome_key"), decl("capi", "registration", event_id_source="outcome_key")]
        plan = plan_senders(binding(), shared, page_key="solo")
        self.assertEqual({"browser": "pixel", "server": "capi", "dataset_id": "dataset-1",
                          "event_name": "CompleteRegistration", "event_id_source": "outcome_key"},
                         plan["actions"]["registration"]["dual"])
        self.assertEqual(("dual", "dual"), (plan["actions"]["registration"]["senders"]["pixel"]["role"],
                                             plan["actions"]["registration"]["senders"]["capi"]["role"]))

    def test_mismatched_and_foreign_identifiers_are_blocked(self):
        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [decl("native_events", "PageView", dataset_id="dataset-other")])
        self.assertEqual("conflict", caught.exception.code)
        self.assertEqual(["mismatched_dataset"], [problem.code for problem in caught.exception.problems])
        self.assertIn("never borrow another client's pixel", str(caught.exception))

        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [decl("gtm", "registration", event_name="Purchase")])
        self.assertEqual("conflict", caught.exception.code)
        self.assertIn("mismatched_event_name", [problem.code for problem in caught.exception.problems])
        self.assertIn("CompleteRegistration", str(caught.exception))

        trace = trace_action("registration", binding=binding(),
                             declarations=[decl("gtm", "registration", event_name="Purchase", event_id_source="outcome_key")],
                             tracking_plan=tracking_plan(), forms_plan=forms_plan(), page_key="solo")
        self.assertTrue(trace["blocked"])
        self.assertIsNone(trace["owner"])
        self.assertEqual("blocked", trace["senders"]["gtm"]["role"])
        self.assertIn("mismatched_event_name", block_codes(trace))

        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [decl("gtm", "registration", event_id_source="outcome_key"),
                                     decl("capi", "registration", dataset_id="dataset-other", event_id_source="outcome_key")])
        self.assertEqual("conflict", caught.exception.code)

    def test_a_binding_that_is_not_a_meta_binding_or_names_no_dataset_is_refused(self):
        for bad, code in ((binding(channel="google_search"), "missing_prerequisite"),
                          (binding(dataset_id=None), "missing_prerequisite"),
                          (binding(channel=None), "missing_prerequisite")):
            with self.assertRaises(MetaRefusal) as caught:
                plan_senders(bad, [decl("native_events", "PageView")])
            self.assertEqual(code, caught.exception.code)
            self.assertEqual("missing_prerequisite", caught.exception.problems[0].code)
        with self.assertRaises(MetaRefusal):
            plan_senders("not a binding", [])
        with self.assertRaises(MetaRefusal):
            plan_senders(binding(), "not a list")

    def test_a_native_action_is_never_turned_into_a_website_view(self):
        for declaration in (decl("pixel", "Lead", site="native"), decl("gtm", "Lead", site="native"),
                            decl("capi", "Lead", site="native"), decl("native_events", "PageView", site="native")):
            with self.assertRaises(MetaRefusal) as caught:
                plan_senders(binding(), [declaration])
            self.assertEqual("invalid_input", caught.exception.code)
            self.assertIn("native_website_view", [problem.code for problem in caught.exception.problems])
            self.assertIn("no website view", str(caught.exception))

    def test_an_unsupported_sender_and_a_capi_without_a_workflow_are_blocked(self):
        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [decl("capi", "PageView")])
        self.assertEqual("invalid_input", caught.exception.code)
        self.assertIn("not_supported", [problem.code for problem in caught.exception.problems])
        self.assertIn("downstream outcomes", str(caught.exception))
        trace = trace_action("PageView", binding=binding(), declarations=[decl("capi", "PageView")],
                             tracking_plan=tracking_plan(), page_key="solo")
        self.assertTrue(trace["blocked"])
        self.assertEqual("not_supported", trace["senders"]["capi"]["role"])
        self.assertIn("not_supported", block_codes(trace))

        no_workflow = decl("capi", "registration", workflow_id=None)
        with self.assertRaises(MetaRefusal) as caught:
            plan_senders(binding(), [no_workflow])
        self.assertEqual("missing_prerequisite", caught.exception.code)
        self.assertIn("workflow_id", str(caught.exception))

    def test_a_bad_declaration_is_refused_with_its_reason(self):
        cases = [
            (decl("server", "PageView"), "not_allowed"),
            (decl("native_events", "Subscribe"), "not_allowed"),
            (dict(decl("native_events", "PageView"), user="x"), "unknown_field"),
            ({k: v for k, v in decl("native_events", "PageView").items() if k != "event_name"}, "missing"),
            (decl("native_events", "PageView", site="app"), "not_allowed"),
            (decl("native_events", "PageView", trigger="email me at person@example.com"), "pii"),
            (decl("native_events", "PageView", trigger="call 555-123-4567 now"), "pii"),
            (decl("gtm", "registration", event_id_source="email"), "not_allowed"),
            (decl("native_events", "PageView", enabled="yes"), "wrong_type"),
            (decl("native_events", "PageView", dataset_id="not a dataset"), "bad_form"),
            (decl("native_events", "PageView", page_key="page key with spaces"), "bad_form"),
        ]
        for declaration, code in cases:
            with self.assertRaises(MetaRefusal, msg=repr(declaration)) as caught:
                plan_senders(binding(), [declaration])
            self.assertEqual("invalid_input", caught.exception.code, declaration)
            self.assertIn(code, [problem.code for problem in caught.exception.problems], declaration)


if __name__ == "__main__":
    unittest.main()
