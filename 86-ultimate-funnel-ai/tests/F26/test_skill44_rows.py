"""F26 acceptance rows A1 to A4: build_now to job and receipt, the P5 gate, activation blocks, and
hand-offs only from a page published to Convert & Flow."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import f26_kit  # noqa: E402
from ufa.core.contracts import contract_tests, records  # noqa: E402

CLIENT, RUN = f26_kit.CLIENT, f26_kit.RUN
TARGET = {"kind": "workflow", "id": "run-a:solo"}


def draft_command(command_id="command-draft", request_key="request-draft", inputs=None):
    return f26_kit.command("follow_up.draft", inputs=inputs or f26_kit.DRAFT_INPUTS, target=TARGET,
                           command_id=command_id, request_key=request_key)


def turn_on_command(command_id="command-on", request_key="request-on"):
    return f26_kit.command("follow_up.turn_on", target=TARGET, command_id=command_id, request_key=request_key)


def wiring(world):
    return world.store.get(CLIENT, "automation_wiring", "run-a:solo")


class TestF26A1BuildNowToJobAndReceipt(unittest.TestCase):
    def test_build_now_traces_to_one_dispatched_job_and_final_receipt(self):
        w = f26_kit.build_world(seed_draft=False, seed_review=False, test_case=self)
        first = w.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertTrue(first["dispatched"], first)
        self.assertEqual(["soap-opera-sequence"], first["build_now"])
        job = first["job"]
        self.assertEqual(("queued", "follow_up.draft", "follow_up.draft", "crm", "agent"),
                         (job["state"], job["step"], job["action"], job["department"], job["doer"]))
        self.assertEqual([job], w.store.jobs(CLIENT, RUN))
        again = w.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertTrue(again["resumed"])
        self.assertEqual(job["job_id"], again["job_id"])
        self.assertEqual(1, len(w.store.jobs(CLIENT, RUN)), "a repeated hand-off makes no second job")
        kept = wiring(w)
        self.assertEqual(("dispatched", job["job_id"], ["soap-opera-sequence"]),
                         (kept["body"]["state"], kept["body"]["job_id"], kept["body"]["build_now"]))
        claimed = w.store.claim_job(CLIENT, "runner-1", 300, run_id=RUN)
        self.assertEqual(job["job_id"], claimed["job_id"])
        done = w.adapter.handle(draft_command(command_id="command-f26", request_key="request-f26"))
        self.assertEqual("done", done["state"], done["message"])
        finished = w.store.jobs(CLIENT, RUN)[0]
        self.assertEqual(("done", "runner-1", done["evidence"]),
                         (finished["state"], finished["runner"], finished["result_ref"]))
        receipt = json.loads(w.host.fetch_file(CLIENT, RUN, finished["result_ref"]))
        self.assertEqual((["soap-opera-sequence"], job["job_id"], "workflow-1", "drafted", True, False),
                         (receipt["build_now"], receipt["job_id"], receipt["workflow_id"], receipt["state"],
                          receipt["draft"], receipt["switched_on"]))
        latest = wiring(w)
        self.assertEqual((receipt["job_id"], receipt["build_now"]),
                         (latest["body"]["job_id"], latest["body"]["build_now"]))

    def test_a_hand_off_with_no_build_now_dispatches_no_job(self):
        w = f26_kit.build_world(seed_draft=False, seed_review=False, test_case=self)
        f26_kit.rewrite_file(w.host, "routing/skill44-handoff.json",
                             dict(f26_kit.SKILL6_HANDOFF, to_build=[{"automation_id": "x", "build_now": False}]))
        out = w.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertFalse(out["dispatched"])
        self.assertIn("build_now", " ".join(out["missing"]))
        self.assertEqual([], w.store.jobs(CLIENT, RUN))

    def test_a_missing_skill6_hand_off_dispatches_no_job(self):
        w = f26_kit.build_world(seed_draft=False, seed_review=False, test_case=self)
        (w.folder / "runs" / CLIENT / RUN / "routing" / "skill44-handoff.json").unlink()
        out = w.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertFalse(out["dispatched"])
        self.assertIn("routing/skill44-handoff.json", " ".join(out["missing"]))
        self.assertEqual([], w.store.jobs(CLIENT, RUN))


class TestF26A2P5RequiresP2eAndVerifiedP4(unittest.TestCase):
    MISSING = ["P2e approved email sequence is not on record.", "P4 page build is not verified yet."]

    def test_p5_refuses_until_p2e_and_verified_p4(self):
        w = f26_kit.build_world(gate_answer={"allowed": False, "missing": self.MISSING}, test_case=self)
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "missing_prerequisite", "after_owner"),
                         (res["state"], res["failure_code"], res["retry"]))
        self.assertEqual(self.MISSING, res["details"]["missing"])
        self.assertEqual([], w.child.calls, "nothing is sent to Skill 44")
        self.assertEqual("drafted", wiring(w)["body"]["state"])

    def test_an_unknown_run_never_starts_p5(self):
        w = f26_kit.build_world(gate_callable=lambda client_id, *args, **more: None, test_case=self)
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("full-funnel gate", res["message"])
        self.assertEqual([], w.child.calls)

    def test_dispatch_handoff_asks_the_same_gate(self):
        w = f26_kit.build_world(gate_answer={"allowed": False, "missing": ["P4 is not verified yet."]},
                                seed_draft=False, seed_review=False, test_case=self)
        out = w.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertFalse(out["dispatched"])
        self.assertIn("P4 is not verified yet.", out["missing"])
        self.assertEqual([], w.store.jobs(CLIENT, RUN))

    def test_when_p2e_and_p4_are_verified_the_follow_up_is_drafted(self):
        w = f26_kit.build_world(gate_answer={"allowed": True, "missing": []}, test_case=self)
        res = w.adapter.handle(draft_command())
        self.assertEqual("done", res["state"], res["message"])
        self.assertIs(False, res["details"]["switched_on"])


class TestF26A3ActivationBlocks(unittest.TestCase):
    def test_authority_blocks_writing_drafting_and_activation(self):
        w = f26_kit.build_world(authority_block=True, test_case=self)
        for action, changes in (
                ("follow_up.turn_on", {"target": TARGET}),
                ("follow_up.draft", {"target": TARGET, "inputs": f26_kit.DRAFT_INPUTS}),
                ("follow_up.restore", {"target": TARGET}),
                ("records.write", {"target": {"kind": "field", "id": "run-a:audience"}})):
            res = w.adapter.handle(f26_kit.command(action, command_id=f"command-{action}",
                                                   request_key=f"request-{action}", **changes))
            self.assertEqual(("refused", "not_authorized", "after_owner"),
                             (res["state"], res["failure_code"], res["retry"]), action)
        self.assertEqual([], w.child.calls)
        self.assertEqual("drafted", wiring(w)["body"]["state"])

    def test_missing_prerequisites_block_drafting(self):
        w = f26_kit.build_world(test_case=self)
        f26_kit.rewrite_file(w.host, "handoff/automation-handoff.json",
                             {"location_id": f26_kit.LOCATION, "funnel_id": "funnel-1", "page_id": "page-1",
                              "forms": []})
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("lists no forms", res["message"])
        self.assertEqual([], w.child.calls)

    def test_activation_needs_a_drafted_receipt(self):
        w = f26_kit.build_world(seed_draft=False, test_case=self)
        res = w.adapter.handle(turn_on_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("No drafted follow-up receipt", res["message"])
        self.assertEqual([], w.child.calls)

    def test_independent_review_blocks_activation(self):
        w = f26_kit.build_world(seed_review=False, test_case=self)
        res = w.adapter.handle(turn_on_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("no independent review", res["message"])
        self.assertEqual([], w.child.calls)

        w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, reviewer_model="builder-model"))
        res = w.adapter.handle(turn_on_command(command_id="command-on-2", request_key="request-on-2"))
        self.assertEqual("refused", res["state"])
        self.assertIn("not independent", res["message"])

        w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, passed=False))
        res = w.adapter.handle(turn_on_command(command_id="command-on-3", request_key="request-on-3"))
        self.assertEqual("refused", res["state"])
        self.assertIn("did not pass", res["message"])

        w.adapter.record_review(CLIENT, RUN, "solo",
                                dict(f26_kit.REVIEW, qc={**f26_kit.REVIEW["qc"], "exit_code": 1}))
        res = w.adapter.handle(turn_on_command(command_id="command-on-4", request_key="request-on-4"))
        self.assertEqual("refused", res["state"])
        self.assertIn("did not exit 0", res["message"])

        recorded = w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW))
        self.assertTrue(recorded["body"]["independent"])
        res = w.adapter.handle(turn_on_command(command_id="command-on-5", request_key="request-on-5"))
        self.assertEqual("done", res["state"], res["message"])
        self.assertEqual({"workflow_id": "workflow-1", "switched_on": True}, res["details"])
        self.assertEqual("turned_on", wiring(w)["body"]["state"])

    def test_activation_rechecks_the_published_page(self):
        w = f26_kit.build_world(test_case=self)
        dest = contract_tests.example("destination")
        dest["revision"] = 2
        for page in dest["pages"]:
            if page["page_key"] == "solo":
                page["state"] = "draft"
        w.store.put("destination", dest)
        res = w.adapter.handle(turn_on_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("not published to Convert & Flow", res["message"])
        self.assertEqual([], w.child.calls)

    def test_switching_on_twice_is_refused(self):
        w = f26_kit.build_world(test_case=self)
        first = w.adapter.handle(turn_on_command())
        self.assertEqual("done", first["state"], first["message"])
        second = w.adapter.handle(turn_on_command(command_id="command-on-2", request_key="request-on-2"))
        self.assertEqual(("refused", "conflict", "never"),
                         (second["state"], second["failure_code"], second["retry"]))
        patches = [c for c in w.child.calls if "patch-trigger" in c["argv"]]
        self.assertEqual(1, len(patches))


class TestF26A4HandoffFromPublishedPage(unittest.TestCase):
    def test_published_page_handoff_is_accepted_as_a_draft_plan(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(draft_command())
        self.assertEqual("done", res["state"], res["message"])
        self.assertIs(False, res["details"]["switched_on"])
        exported = json.loads(w.host.fetch_file(CLIENT, RUN, res["details"]["export_file"]))
        self.assertEqual("draft", exported["status"])
        self.assertEqual([False], [t["active"] for t in exported["newTriggers"]])
        body = wiring(w)["body"]
        self.assertEqual(("page-1", "drafted", True, False),
                         (body["handoff_page_id"], body["state"], body["draft"], body["switched_on"]))
        plan = json.loads(w.host.fetch_file(CLIENT, RUN, body["plan_file"]))
        self.assertIs(True, plan["draft_only"])
        build = plan["builds"][0]
        self.assertEqual(("ready", []), (build["state"], build["blocked_by"]))
        self.assertEqual({"type": "tag_added"}, build["trigger"])
        self.assertEqual("welcome_access", build["phase"])
        workflow = build["workflows"][0]
        self.assertEqual(("ufa-solo-a", "draft", 1), (workflow["tag"], workflow["status"], workflow["email_count"]))
        self.assertIn("Thanks for signing up", workflow["steps"][0]["attributes"]["html"])
        mode = json.loads(w.host.fetch_file(CLIENT, RUN, "automation/solo/plan-mode.json"))
        self.assertEqual(("launch-approval-1", "DRAFT", "ONCE"),
                         (mode["approval_id"], mode["publish_intent"], mode["re_entry"]))
        verb_calls = [" ".join(c["argv"]) for c in w.child.calls]
        self.assertTrue(any("workflows precheck --from-plan" in call for call in verb_calls))
        self.assertTrue(any("workflows build --from-automation-build" in call for call in verb_calls))
        self.assertTrue(any("workflows export" in call for call in verb_calls))

    def test_a_draft_page_is_refused(self):
        w = f26_kit.build_world(test_case=self)
        dest = contract_tests.example("destination")
        dest["revision"] = 2
        for page in dest["pages"]:
            if page["page_key"] == "solo":
                page["state"] = "draft"
        w.store.put("destination", dest)
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("not published to Convert & Flow", res["message"])
        self.assertEqual([], w.child.calls)

    def test_a_page_the_engine_installed_needs_no_skill71_intake(self):
        w = f26_kit.build_world(seed_draft=False, seed_review=False, test_case=self)
        scope = {"client_id": CLIENT, "workspace_id": f26_kit.WORKSPACE, "location_id": f26_kit.LOCATION, "run_id": RUN}
        for kind, record_id, body in (("skill06_current", "run-a:solo:A", {"funnel_id": "funnel-1", "page_id": "page-1"}),
                                      ("form_copy", "run-a:solo:A", {"page_key": "solo", "form_id": "form-1"})):
            w.store.put(kind, records.new("stored_record", **scope, kind=kind, record_id=record_id, revision=1, body=body))
        for name in ("handoff/automation-handoff.json", "intake.json"):  # Skill 71 writes these; Skill 56 built this page
            next(Path(w.folder).rglob(name)).unlink()
        res = w.adapter.handle(draft_command())
        self.assertEqual("done", res["state"], res["message"])

    def test_a_plan_for_a_page_hosted_elsewhere_is_refused(self):
        w = f26_kit.build_world(test_case=self)
        f26_kit.rewrite_file(w.host, "intake.json",
                             {"publish_target": "vercel", "automation_scope": "workflows"})
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "unsupported", "never"), (res["state"], res["failure_code"], res["retry"]))
        self.assertIn("Convert & Flow", res["message"])
        self.assertEqual([], w.child.calls)
        self.assertEqual("drafted", wiring(w)["body"]["state"])

        w2 = f26_kit.build_world(seed_draft=False, seed_review=False, test_case=self)
        f26_kit.rewrite_file(w2.host, "routing/skill44-handoff.json",
                             dict(f26_kit.SKILL6_HANDOFF, host="vercel"))
        out = w2.adapter.dispatch_handoff(CLIENT, RUN, **f26_kit.DRAFT_INPUTS)
        self.assertFalse(out["dispatched"])
        self.assertEqual("outside_host", out["reason"])
        self.assertEqual([], w2.store.jobs(CLIENT, RUN))

    def test_the_handoff_page_id_must_match_the_published_page(self):
        w = f26_kit.build_world(test_case=self)
        f26_kit.rewrite_file(w.host, "handoff/automation-handoff.json", dict(f26_kit.HANDOFF, page_id="page-9"))
        res = w.adapter.handle(draft_command())
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("page-9", res["recovery_action"])
        self.assertEqual([], w.child.calls)

    def test_the_form_must_be_a_verified_form_in_the_handoff(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(draft_command(inputs=dict(f26_kit.DRAFT_INPUTS, form_id="form-9")))
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertIn("form-9", res["recovery_action"])
        self.assertEqual([], w.child.calls)


if __name__ == "__main__":
    unittest.main()
