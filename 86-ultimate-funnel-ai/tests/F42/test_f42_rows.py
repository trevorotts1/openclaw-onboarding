"""F42 acceptance rows A1, A2, A3, A6, A7 and A8 on the engine's split module."""
import copy
import hashlib
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import split_fixtures as fx  # noqa: E402
from ufa.adapters.access import access as access_module  # noqa: E402
from ufa.adapters.skill06.bridge import Skill6CallError  # noqa: E402
from ufa.core.contracts import contract_tests as ct, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402

SPLIT_RUN = {"experiment_id": fx.EXPERIMENT, "page_key": "solo",
             "page_ids": {"A": "page-1", "B": "page-2"}, "allocation": "even",
             "control_traffic": 50, "variant_traffic": 50,
             "route": {"destination_id": "destination-1", "page_key": "solo"},
             "started_at": fx.AT, "source": "convert_and_flow"}
PHRASE = "not yet proven live"


def ok(parts, action, **changes):
    result = fx.run_split(parts, action, **changes)
    return records.check("result", result)


class A1DomainAndTrace(unittest.TestCase):
    def test_missing_connected_domain_stops_before_any_change_and_returns_the_setup_step(self):
        for domain in ("no", "unknown"):
            with self.subTest(domain=domain):
                parts = fx.build(state="planned", domain=domain)
                result = ok(parts, "split.start")
                self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
                self.assertIn("Connect a domain", result["recovery_action"])
                self.assertTrue(result["details"]["setup_steps"])
                self.assertIn("Connect a domain", result["details"]["setup_steps"][0])
                self.assertEqual([], parts.skill06.handled)
                self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
                self.assertIsNone(parts.store.get("client-a", "split_run", "run-a:experiment-1"))

    def test_an_unknown_account_report_returns_the_setup_step_and_changes_nothing(self):
        parts = fx.build(state="planned")
        parts.access = stand_ins.ModuleStandIn("access", answers={"report": None})
        result = ok(parts, "split.start")
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("Connect a domain", result["recovery_action"])
        self.assertEqual([], parts.skill06.handled)

    def test_split_starts_when_access_reads_a_connected_domain(self):
        """The domain answer is never written here: the real Access makes it from what a played Skill 6 child prints."""
        def skill6(domain_id):
            def child(argv, environment, folder, input_text, timeout_seconds):
                answer = {"ok": False, "error_type": "NotPlayed"}  # Access also asks for Skill 6's probe
                if json.loads(input_text)["op"] == "list_funnels":
                    answer = {"ok": True, "value": [{"locationId": "location-a", "domainId": domain_id}]}
                return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}
            return child

        def broken(*asked):
            return {"exit_code": 1, "output": "", "error_output": "", "timed_out": False}

        for label, child, connected in (("a connected domain", skill6("domain-1"), "yes"),
                                        ("no domain", skill6(""), "no"), ("the child fails", broken, "unknown")):
            with self.subTest(label):
                parts = fx.build(state="planned")
                parts.host.skills, parts.host.child = {6: "skills/06"}, child
                parts.store.put("binding", ct.example("binding"))
                # the default prerequisite reader looks for this machine's own keys, so it is left out of the test
                parts.access = access_module.Access(parts.store, host=parts.host, now=parts.now, prereq_reader=lambda *a: [])
                result = ok(parts, "split.start")
                step = None if connected == "yes" else access_module.CONNECT_DOMAIN_STEP
                if connected == "yes":
                    self.assertEqual("done", result["state"], result["message"])
                    self.assertEqual("collecting", parts.store.get("client-a", "experiment", "experiment-1")["state"])
                    self.assertEqual({"A": "page-1", "B": "page-2"},
                                     parts.store.get("client-a", "split_run", "run-a:experiment-1")["body"]["page_ids"])
                else:
                    self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]), result["message"])
                    self.assertEqual((step, [step]), (result["recovery_action"], result["details"]["setup_steps"]))
                    self.assertEqual([], parts.skill06.handled)
                    self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
                    for kind in ("split_draft", "split_run"):
                        self.assertIsNone(parts.store.get("client-a", kind, "run-a:experiment-1"))
                domain = parts.access.cached_report("client-a", "location-a", "binding-a")["domain"]
                self.assertEqual((connected, step), (domain["connected"], domain["next_step"]), domain["how_read"])

    def test_only_the_domain_of_this_pages_funnel_counts_for_the_split(self):
        """Another funnel of the account has the domain; the funnel that holds this page has none."""
        def skill6(domain_id):
            def child(argv, environment, folder, input_text, timeout_seconds):
                answer = {"ok": False, "error_type": "NotPlayed"}  # Access also asks for Skill 6's probe
                if json.loads(input_text)["op"] == "list_funnels":
                    answer = {"ok": True, "value": [{"locationId": "location-a", "domainId": domain_id},
                                                    {"locationId": "location-a", "domainId": "domain-other"}]}
                return {"exit_code": 0, "output": json.dumps(answer), "error_output": "", "timed_out": False}
            return child
        parts = fx.build(state="planned", skill06=fx.FakeSkill06("works", funnel={"domain": False, "pages": ["page-1"]}))
        parts.host.skills, parts.host.child = {6: "skills/06"}, skill6("")
        parts.store.put("binding", ct.example("binding"))
        parts.access = access_module.Access(parts.store, host=parts.host, now=parts.now, prereq_reader=lambda *a: [])
        self.assertEqual("yes", parts.access.report("client-a", "binding-a")["domain"]["connected"], "the account-wide answer stays")
        result = ok(parts, "split.start")
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertIn("new funnel starts without a domain", result["recovery_action"])
        self.assertIn("Settings, Domain, Save", result["recovery_action"])
        self.assertEqual([result["recovery_action"]], result["details"]["setup_steps"])
        self.assertEqual(["funnel-1"], parts.skill06.funnels_asked, "the funnel that holds this page is the one asked about")
        self.assertEqual([], parts.skill06.handled, "no split_step or page.install was sent")
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
        for kind in ("split_draft", "split_run"):
            self.assertIsNone(parts.store.get("client-a", kind, "run-a:experiment-1"))

    def test_a_funnel_domain_that_cannot_be_read_is_not_a_yes(self):
        for label, funnel, state, code in (
                ("no answer from Skill 6", Skill6CallError("unknown", "Skill 6 did not answer in time.", retry="after_reconcile"),
                 "unknown", "unknown_outcome"),
                ("Skill 6 stopped", Skill6CallError("failed", "Skill 6 stopped: the funnel list does not name this funnel",
                                                    failure_code="provider_refused"), "failed", "provider_refused"),
                ("an answer with no domain field", {}, "failed", "check_failed")):
            with self.subTest(label):
                parts = fx.build(state="planned", skill06=fx.FakeSkill06("works", funnel=funnel))
                result = ok(parts, "split.start")
                self.assertEqual((state, code), (result["state"], result["failure_code"]), result["message"])
                self.assertEqual([], parts.skill06.handled)
                self.assertEqual(["funnel-1"], parts.skill06.funnels_asked)
                self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))

    def test_owner_yes_is_checked_before_any_change(self):
        parts = fx.build(state="planned")
        result = ok(parts, "split.start", approval_refs=[])
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], parts.skill06.handled)

    def test_yes_is_asked_again_before_traffic_starts(self):
        parts = fx.build(state="planned")

        class SecondRefuses(fx.GrantAll):
            def __init__(self, exp):
                super().__init__(exp)
                self.count = 0

            def check(self, command, kind, object_ref, *, amount=None):
                self.count += 1
                if self.count == 2:
                    raise NotAuthorized("it has run out")
                return super().check(command, kind, object_ref, amount=amount)

        parts.authority = SecondRefuses(parts.experiment)
        result = ok(parts, "split.start")
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual(["funnels.split_variant:create_variant", "page.install"],
                         [c["action"] if c["action"] == "page.install" else
                          c["inputs"]["operation"] + (":start_even_split" if c["inputs"]["operation_inputs"]["expected_variant_id"] else ":create_variant")
                          for c in parts.skill06.handled])
        # version B was only a draft; no traffic moved and nothing was recorded as collecting
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
        self.assertIsNone(parts.store.get("client-a", "split_run", "run-a:experiment-1"))

    def test_trace_no_split_active_limits_retention_and_prior_allocation(self):
        parts = fx.build(state="planned")
        routes = stand_ins.RoutesStandIn(destinations=[parts.destination])
        self.assertEqual({"takes_traffic": True, "versions": ["A"]},
                         routes.page_versions(parts.destination, "solo", None))
        started = ok(parts, "split.start")
        self.assertEqual("done", started["state"], started["message"])
        sequence = [(c["action"], c["inputs"].get("operation")) for c in parts.skill06.handled]
        self.assertEqual([
            ("convert_flow.split_step", "funnels.split_variant"),
            ("page.install", None),
            ("convert_flow.split_step", "funnels.split_variant"),
        ], sequence)
        create, install, activate = parts.skill06.handled
        self.assertEqual((False, False, 100, 100),
                         (create["inputs"]["operation_inputs"]["active"],
                          create["inputs"]["operation_inputs"]["expected_active"],
                          create["inputs"]["operation_inputs"]["control_traffic"],
                          create["inputs"]["operation_inputs"]["expected_control_traffic"]))
        self.assertEqual(("B", 1, "page-2", "funnel-1", "https://www.example.com/solo"),
                         (install["inputs"]["version"], install["inputs"]["revision"], install["inputs"]["page_id"],
                          install["inputs"]["funnel_id"], install["inputs"]["seo"]["canonical"]))
        # nothing in a child call is a field Skill 6's validators would refuse
        for child in parts.skill06.handled:
            if child["action"] == "convert_flow.split_step":
                got = set(child["inputs"]["operation_inputs"])
                self.assertIn(got, (fx.VARIANT, fx.FINISH))
        self.assertEqual((True, 50, "page-2", True),
                         (activate["inputs"]["operation_inputs"]["active"],
                          activate["inputs"]["operation_inputs"]["control_traffic"],
                          activate["inputs"]["operation_inputs"]["expected_variant_id"],
                          activate["inputs"]["operation_inputs"]["traffic_change_authorized"]))
        updated = parts.store.get("client-a", "experiment", "experiment-1")
        self.assertEqual(("collecting", 2, "page-1", "page-2"),
                         (updated["state"], updated["revision"], updated["old_route"], updated["new_route"]))
        self.assertEqual(["A", "B"], routes.page_versions(parts.destination, "solo", updated)["versions"])
        stored = parts.store.get("client-a", "split_run", "run-a:experiment-1")["body"]
        self.assertEqual(("even", 50, 50, {"A": "page-1", "B": "page-2"}),
                         (stored["allocation"], stored["control_traffic"], stored["variant_traffic"], stored["page_ids"]))
        # assigned visitors keep their arm across the start (F36 ledger untouched)
        ledger = stand_ins.OutcomesStandIn()
        for number, arm in ((1, "A"), (2, "B")):
            line = ct.example("assignment_outcome", record_id=f"assign-{number}", record_type="assignment",
                              unit_id=f"visit-{number}", experiment_id="experiment-1", arm=arm,
                              provider_key=f"delivery-{number}", assigned_at=fx.AT, outcome_key=None,
                              outcome_kind=None, status="received")
            self.assertTrue(ledger.record(line))
        before = ledger.lines("client-a", "location-a", "run-a")
        again = ok(parts, "split.start")
        self.assertEqual("done", again["state"])
        self.assertEqual(len(parts.skill06.handled), 3, "a repeated start never repeats the provider writes")
        self.assertEqual(before, ledger.lines("client-a", "location-a", "run-a"))
        self.assertEqual(1, ledger.counts("client-a", "location-a", "run-a",
                                          experiment_id="experiment-1", arm="A")["assigned"])
        self.assertEqual(1, ledger.counts("client-a", "location-a", "run-a",
                                          experiment_id="experiment-1", arm="B")["assigned"])

    def test_a_changed_or_non_even_prior_allocation_is_refused_without_a_provider_call(self):
        changed = dict(SPLIT_RUN, allocation="weighted", control_traffic=70, variant_traffic=30)
        parts = fx.build(state="collecting", split_run=changed)
        result = ok(parts, "split.start")
        self.assertEqual(("refused", "conflict", "after_fresh_diff"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], parts.skill06.handled)
        self.assertEqual(changed, parts.store.get("client-a", "split_run", "run-a:experiment-1")["body"])


class A2ProofIsNeverClaimed(unittest.TestCase):
    def test_every_split_result_says_not_yet_proven_live(self):
        for action in ("split.start", "split.read_numbers", "split.finish"):
            with self.subTest(action=action):
                parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN))
                result = ok(parts, action)
                self.assertEqual("done", result["state"], result["message"])
                self.assertIn(PHRASE, result["message"])
        refused = ok(fx.build(state="planned", domain="no"), "split.start")
        self.assertEqual("refused", refused["state"])
        self.assertIn(PHRASE, refused["message"])
        unknown = ok(fx.build(state="planned", world="no_answer"), "split.start")
        self.assertEqual("unknown", unknown["state"])
        self.assertIn(PHRASE, unknown["message"])

    def test_a_long_child_failure_message_still_carries_the_proof_phrase(self):
        for length in (244, 253, 290, 300):
            with self.subTest(child_message_length=length):
                parts = fx.build(state="planned")

                def long_fail(command, n=length):
                    return records.result_for(command, "failed", "x" * n, fx.AT,
                                              failure_code="provider_refused",
                                              recovery_action="Read what the provider says.")

                parts.skill06.fail_on = {"funnels.split_variant:create_variant": long_fail}
                result = ok(parts, "split.start")
                self.assertEqual("failed", result["state"])
                self.assertIn(PHRASE, result["message"])
                self.assertLessEqual(len(result["message"]), 300)

    def test_recipe_success_is_not_functional_proof_until_owner_proof_is_stored(self):
        parts = fx.build(state="planned")
        started = ok(parts, "split.start")
        self.assertEqual("done", started["state"])
        self.assertIs(False, started["details"]["proven_live"])
        self.assertIn(PHRASE, started["message"])
        parts.store.put("split_live_proof", records.new(
            "stored_record", client_id="client-a", workspace_id="workspace-a", location_id="location-a",
            run_id="run-a", kind="split_live_proof", record_id="run-a:proof", revision=1,
            body={"proven": True, "proved_at": fx.AT, "by": "owner"}))
        read = ok(parts, "split.read_numbers")
        self.assertEqual("done", read["state"])
        self.assertNotIn(PHRASE, read["message"])
        repeated = ok(parts, "split.start")
        self.assertIs(True, repeated["details"]["proven_live"])


class A3ByHandAndCapture(unittest.TestCase):
    def test_finish_without_capture_returns_the_by_hand_steps_and_stops_nothing(self):
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN))
        result = ok(parts, "split.finish")
        self.assertEqual("done", result["state"])
        self.assertEqual({"experiment_id": fx.EXPERIMENT, "kept": "B", "stopped": False},
                         {k: result["details"][k] for k in ("experiment_id", "kept", "stopped")})
        text = " ".join(result["details"]["by_hand"])
        for part in ("Convert & Flow", "Funnels", "end its split test", "keep version B", "page-2", "Declare this as Winner", "version A's page leaves this step at once", "Edit", "today's date"):
            self.assertIn(part, text)
        self.assertIn(PHRASE, result["message"])
        self.assertEqual([], parts.skill06.handled, 'no capture means no Skill 6 call at all')
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
        self.assertIsNone(parts.store.get("client-a", "split_finish", "run-a:experiment-1"))

    def test_finish_with_an_approved_capture_goes_to_skill6_and_a_by_hand_answer_still_stops_nothing(self):
        steps = ["Open Convert & Flow, open the split step, end the test, keep version B, reload and send the date."]
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN), capture=fx.CAPTURE,
                         skill06=fx.FakeSkill06("works", finish_by_hand=steps))
        result = ok(parts, "split.finish")
        self.assertEqual("done", result["state"])
        self.assertEqual(({"A": "page-1", "B": "page-2"}, "B", fx.CAPTURE),
                         ({k: parts.skill06.handled[0]["inputs"]["operation_inputs"][k] for k in ("control_page_id", "variant_page_id", "keep", "capture_file")} | {}, "B", fx.CAPTURE)
                         if False else ({"A": parts.skill06.handled[0]["inputs"]["operation_inputs"]["control_page_id"],
                                         "B": parts.skill06.handled[0]["inputs"]["operation_inputs"]["variant_page_id"]},
                                        parts.skill06.handled[0]["inputs"]["operation_inputs"]["keep"],
                                        parts.skill06.handled[0]["inputs"]["operation_inputs"]["capture_file"]))
        self.assertEqual(("funnels.split_finish", "location-a", "funnel-1"),
                         (parts.skill06.handled[0]["inputs"]["operation"], parts.skill06.handled[0]["location_id"],
                          parts.skill06.handled[0]["inputs"]["operation_inputs"]["funnel_id"]))
        self.assertEqual({"experiment_id": fx.EXPERIMENT, "kept": "B", "stopped": False, "by_hand": steps},
                         result["details"])
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))

    def test_finish_with_capture_stops_keeps_and_is_recorded_once(self):
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN), capture=fx.CAPTURE)
        first = ok(parts, "split.finish")
        self.assertEqual({"experiment_id": fx.EXPERIMENT, "kept": "B", "stopped": True, "by_hand": []},
                         first["details"])
        finished = parts.store.get("client-a", "split_finish", "run-a:experiment-1")["body"]
        self.assertEqual(("B", True, "page-2"), (finished["kept"], finished["stopped"], finished["page_id"]))
        self.assertEqual("closed_to_analysis", parts.store.get("client-a", "experiment", "experiment-1")["state"])
        self.assertEqual(len(parts.skill06.handled), 1)
        again = ok(parts, "split.finish")
        self.assertEqual("done", again["state"])
        self.assertEqual(len(parts.skill06.handled), 1, "a repeated finish never calls the provider twice")
        other = ok(parts, "split.finish", inputs={"experiment_id": fx.EXPERIMENT, "keep": "A"})
        self.assertEqual(("refused", "conflict"), (other["state"], other["failure_code"]))
        self.assertEqual(len(parts.skill06.handled), 1)

    def test_finish_refuses_when_the_version_to_destroy_has_no_stored_copy(self):
        for revisions, keep in ((("B",), "B"), (("A",), "A")):
            with self.subTest(revisions=revisions, keep=keep):
                parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN), revisions=revisions)
                result = ok(parts, "split.finish", inputs={"experiment_id": fx.EXPERIMENT, "keep": keep})
                self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
                self.assertIn("no stored", result["recovery_action"])
                self.assertEqual([], parts.skill06.handled, "no stop was sent")
                self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))


class A6VersionBAndStoredRevisions(unittest.TestCase):
    def test_version_b_is_made_through_skill6_on_its_own_page_with_revision_b(self):
        parts = fx.build(state="planned")
        started = ok(parts, "split.start")
        self.assertEqual("done", started["state"], started["message"])
        self.assertEqual({"A": "page-1", "B": "page-2"}, started["details"]["page_ids"])
        create, install, activate = parts.skill06.handled
        self.assertEqual("funnels.split_variant", create["inputs"]["operation"])
        self.assertEqual((True, "page-1", "step-1", "https://www.example.com/solo"),
                         (create["inputs"]["operation_inputs"]["allow_creation"],
                          create["inputs"]["operation_inputs"]["control_page_id"],
                          create["inputs"]["operation_inputs"]["step_id"],
                          create["inputs"]["operation_inputs"]["step_url"]))
        self.assertEqual({"page_key": "solo", "version": "B", "revision": 1, "funnel_id": "funnel-1",
                          "funnel_name": "Evening class", "page_id": "page-2", "page_name": "Solo owners",
                          "path": "/solo", "chooser_file": None},
                         {k: v for k, v in install["inputs"].items() if k != "seo"})
        self.assertEqual(set(fx.INSTALL), set(install["inputs"]))
        self.assertEqual("funnels.split_variant", activate["inputs"]["operation"])
        # every child command goes through F25's Skill 6 actions only; no separate page and no outside host
        for child in parts.skill06.handled:
            self.assertIn(child["action"], ("convert_flow.split_step", "page.install"))
            if child["action"] == "convert_flow.split_step":
                self.assertEqual("funnels.split_variant", child["inputs"]["operation"])
        self.assertNotIn("embed", repr(parts.skill06.handled).lower())
        self.assertNotIn("vercel", repr(parts.skill06.handled).lower())

    def test_split_is_refused_when_either_stored_revision_is_missing(self):
        for revisions in (("A",), ("B",)):
            with self.subTest(revisions=revisions):
                parts = fx.build(state="planned", revisions=revisions)
                result = ok(parts, "split.start")
                self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
                self.assertIn("Both stored page revisions", result["message"])
                self.assertEqual([], parts.skill06.handled)
                self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))

    def test_without_the_pages_step_records_nothing_is_sent_to_skill6(self):
        parts = fx.build(state="planned", place=False)
        result = ok(parts, "split.start")
        self.assertEqual(("refused", "missing_prerequisite", "after_reconcile"),
                         (result["state"], result["failure_code"], result["retry"]))
        for part in ("funnel_id", "step_id", "page_name", "seo title"):
            self.assertIn(part, result["recovery_action"])
        self.assertEqual([], parts.skill06.handled)
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))

    def test_a_retry_after_a_failed_block_reuses_version_b_instead_of_creating_it_again(self):
        parts = fx.build(state="planned")
        good = parts.skill06.blocks
        parts.skill06.blocks = records.result_for(fx.command("page.install"), "failed", "Block 02 failed.",
                                                  fx.AT, failure_code="provider_refused", recovery_action="Fix the block.")
        first = ok(parts, "split.start")
        self.assertEqual("failed", first["state"])
        draft = parts.store.get("client-a", "split_draft", "run-a:experiment-1")["body"]
        self.assertEqual(("page-1", "page-2"), (draft["control_page_id"], draft["variant_page_id"]))
        parts.skill06.blocks = good
        second = ok(parts, "split.start")
        self.assertEqual("done", second["state"], second["message"])
        actions = [c["action"] for c in parts.skill06.handled]
        self.assertEqual(["convert_flow.split_step", "page.install", "page.install", "convert_flow.split_step"],
                         actions, "the retry never asks for version B again")

    def test_main_page_split_requires_the_chooser_on_both_versions(self):
        chooser_script = stand_ins.ChooserStandIn.MARK + "</script><section>Main</section>"
        main_destination = {"default_page_key": "main", "pages": [
            {"page_key": "main", "address": "https://www.example.com/class", "rules": {}, "state": "published",
             "versions": [{"version": "A", "revision": 1, "page_id": "page-0"},
                          {"version": "B", "revision": 1, "page_id": "page-0b"}]},
        ]}
        main_route = {"destination_id": "destination-1", "page_key": "main"}
        good = fx.build(state="planned", html_a=chooser_script, html_b=chooser_script,
                        destination_overrides=main_destination,
                        experiment_overrides={"route": main_route, "old_route": "page-0"})
        chosen = ok(good, "split.start")
        self.assertEqual("done", chosen["state"], chosen["message"])
        bad = fx.build(state="planned", html_a=chooser_script, html_b="<section>No chooser here</section>",
                       destination_overrides=main_destination,
                       experiment_overrides={"route": main_route, "old_route": "page-0"})
        refused = ok(bad, "split.start")
        self.assertEqual(("refused", "check_failed"), (refused["state"], refused["failure_code"]))
        self.assertIn("chooser", refused["message"])
        self.assertEqual([], bad.skill06.handled)


class A7Numbers(unittest.TestCase):
    def test_convert_and_flow_numbers_keep_missing_counts_as_not_counted_never_zero(self):
        stats = {"numbers": [{"version": "A", "visits": 700, "sign_ups": None},
                             {"version": "B", "visits": None, "sign_ups": 112}]}
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN), capture=fx.CAPTURE,
                         skill06=fx.FakeSkill06("works", stats=stats))
        result = ok(parts, "split.read_numbers")
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual("convert_and_flow", result["details"]["source"])
        self.assertEqual(fx.AT, result["details"]["read_at"])
        self.assertEqual(stats["numbers"], result["details"]["numbers"])
        self.assertEqual([], result["details"]["by_hand"])
        self.assertIsNone(result["details"]["numbers"][0]["sign_ups"])
        self.assertIsNone(result["details"]["numbers"][1]["visits"])

    def test_without_a_capture_numbers_are_not_counted_with_by_hand_steps(self):
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN))
        result = ok(parts, "split.read_numbers")
        self.assertEqual("done", result["state"])
        self.assertEqual("not_counted", result["details"]["source"])
        self.assertEqual(fx.NO_NUMBERS, result["details"]["numbers"])
        self.assertEqual([], parts.skill06.handled, 'no capture means no Skill 6 call at all')
        text = " ".join(result["details"]["by_hand"])
        for part in ("Convert & Flow", "Funnels", "Stats tab", "version A", "page-1", "version B", "page-2", "today's date"):
            self.assertIn(part, text)
        self.assertTrue(all(v is None for row in result["details"]["numbers"] for k, v in row.items() if k != "version"))

    def test_with_a_capture_an_unapproved_one_stops_and_is_never_treated_as_numbers(self):
        refused = records.result_for(fx.command("convert_flow.split_read"), "refused",
                                     "The split capture at runs/run-a/split/approved-capture.json is refused as evidence.",
                                     fx.AT, failure_code="invalid_input", recovery_action="Capture the controls.")
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN), capture=fx.CAPTURE,
                         skill06=fx.FakeSkill06(fail_on={"funnels.split_stats": refused}))
        result = ok(parts, "split.read_numbers")
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("refused as evidence", result["message"])
        self.assertIn("by_hand", result["details"])
        self.assertNotIn("numbers", result["details"])

    def test_numbers_given_by_the_owner_are_labelled_with_their_date(self):
        parts = fx.build(state="collecting", split_run=dict(SPLIT_RUN))
        given_at = "2026-12-21T10:00:00Z"
        split = fx.split(parts)
        stored = split.owner_given_numbers("client-a", "run-a", "experiment-1",
                                           [{"version": "B", "visits": 11, "sign_ups": None},
                                            {"version": "A", "visits": 12, "sign_ups": 3}], given_at=given_at)
        self.assertEqual(("given_by_owner", given_at, "owner"),
                         (stored["body"]["source"], stored["body"]["given_at"], stored["body"]["given_by"]))
        result = ok(parts, "split.read_numbers")
        self.assertEqual("done", result["state"])
        self.assertEqual("given_by_owner", result["details"]["source"])
        self.assertEqual(given_at, result["details"]["read_at"])
        self.assertEqual([{"version": "A", "visits": 12, "sign_ups": 3},
                          {"version": "B", "visits": 11, "sign_ups": None}], result["details"]["numbers"])
        self.assertEqual([], result["details"]["by_hand"])


def _planted_blocks(parts, limit=180 * 1024):
    """A faithful stand-in for F25's block plan: pack top-level sections up to 180 KB in order."""
    def plan(command):
        raw = parts.host.fetch_file("client-a", "run-a", parts.kept["B"]).decode("utf-8")
        pieces = [p for p in re.split(r"(?=<section)", raw) if p]
        chunks, current = [], ""
        for piece in pieces:
            if len(piece.encode("utf-8")) > 256 * 1024:
                return records.result_for(command, "failed", "A top-level part is over 256 KB and cannot be placed.",
                                          fx.AT, failure_code="check_failed", recovery_action="Cut the part before retrying.")
            if current and len((current + piece).encode("utf-8")) > limit:
                chunks.append(current)
                current = piece
            else:
                current += piece
        if current:
            chunks.append(current)
        blocks = []
        for place, chunk in enumerate(chunks, 1):
            data = chunk.encode("utf-8")
            blocks.append({"name": f"solo-b{place:02d}", "place": place, "bytes": len(data),
                           "sha256": hashlib.sha256(data).hexdigest(),
                           "receipt": f"runs/run-a/solo/b{place:02d}-receipt.json"})
        return blocks
    return plan


class A8CodeBlockRuleForVersionB(unittest.TestCase):
    def planted_html(self):
        section = "<section><p>" + ("a" * 70000) + "</p></section>"
        return section * 4

    def test_planted_revision_b_over_256kb_ends_as_several_blocks_in_order_on_version_b_page(self):
        html_b = self.planted_html()
        self.assertGreater(len(html_b.encode("utf-8")), 256 * 1024)
        parts = fx.build(state="planned", html_b=html_b)
        parts.skill06.blocks = _planted_blocks(parts)
        started = ok(parts, "split.start")
        self.assertEqual("done", started["state"], started["message"])
        install = next(c for c in parts.skill06.handled if c["action"] == "page.install")
        self.assertEqual(("page-2", "B", 1), (install["inputs"]["page_id"], install["inputs"]["version"], install["inputs"]["revision"]))
        blocks = parts.store.get("client-a", "split_run", "run-a:experiment-1")["body"]["proof"]["blocks"]
        self.assertGreaterEqual(len(blocks), 2)
        self.assertEqual(list(range(1, len(blocks) + 1)), [b["place"] for b in blocks])
        self.assertEqual(len({b["name"] for b in blocks}), len(blocks))
        for block in blocks:
            self.assertRegex(block["sha256"], r"^[0-9a-f]{64}$")
            self.assertLess(block["bytes"], 256 * 1024)
        self.assertEqual(["convert_flow.split_step", "page.install", "convert_flow.split_step"],
                         [c["action"] for c in parts.skill06.handled])
        self.assertNotIn("embed", repr(parts.skill06.handled).lower())

    def test_a_failed_block_leaves_version_b_unpublished_and_the_split_not_started(self):
        parts = fx.build(state="planned")

        def fail_block(command):
            return records.result_for(command, "failed", "Block 02 failed to install; version B was not published.",
                                      fx.AT, failure_code="provider_refused",
                                      recovery_action="Fix the block plan before retrying; version B is an unpublished draft.")

        parts.skill06.blocks = fail_block
        result = ok(parts, "split.start")
        self.assertIn(result["state"], ("failed", "refused"))
        self.assertTrue(result["recovery_action"])
        self.assertEqual(["convert_flow.split_step", "page.install"], [c["action"] for c in parts.skill06.handled])
        self.assertFalse(any(c["action"] == "page.publish" for c in parts.skill06.handled))
        self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))
        self.assertIsNone(parts.store.get("client-a", "split_run", "run-a:experiment-1"))

    def test_a_block_plan_out_of_order_or_on_another_page_stops_before_traffic(self):
        for blocks in (
            [{"name": "solo-b02", "place": 2, "bytes": 10, "sha256": "a" * 64, "receipt": "runs/run-a/b2.json"},
             {"name": "solo-b01", "place": 1, "bytes": 10, "sha256": "b" * 64, "receipt": "runs/run-a/b1.json"}],
            [{"name": "solo-b01", "place": 1, "bytes": 10, "sha256": "a" * 64, "receipt": "runs/run-a/b1.json"},
             {"name": "solo-b01", "place": 2, "bytes": 10, "sha256": "b" * 64, "receipt": "runs/run-a/b2.json"}],
            [{"name": "solo-b01", "place": 1, "bytes": 256 * 1024 + 1, "sha256": "a" * 64, "receipt": "runs/run-a/b1.json"}],
        ):
            with self.subTest(blocks=blocks):
                parts = fx.build(state="planned")
                parts.skill06.blocks = blocks
                result = ok(parts, "split.start")
                self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
                self.assertFalse(any(c["action"] == "convert_flow.split_step" and
                                     c["inputs"]["operation_inputs"].get("expected_variant_id") is not None
                                     for c in parts.skill06.handled))
                self.assertEqual(parts.experiment, parts.store.get("client-a", "experiment", "experiment-1"))


if __name__ == "__main__":
    unittest.main()
