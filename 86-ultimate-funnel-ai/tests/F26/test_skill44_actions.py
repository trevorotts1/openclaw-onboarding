"""F26 actions and helpers beyond the four rows: records, follow_up.write, restore, receipts,
the review on record, and the Skill 44 build documents."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import f26_kit  # noqa: E402
from ufa.adapters.skill44 import handoff  # noqa: E402
from ufa.adapters.skill44.caf import EMAIL_SETTINGS, READ_SETTINGS, WORKFLOW_SETTINGS, WRITE_SETTINGS  # noqa: E402
from ufa.core.contracts import records  # noqa: E402
from ufa.core.contracts.interfaces import NoClient, Refusal  # noqa: E402

CLIENT, RUN = f26_kit.CLIENT, f26_kit.RUN
WORKFLOW_TARGET = {"kind": "workflow", "id": "run-a:solo"}
DRAFT_CMD = {"target": WORKFLOW_TARGET, "inputs": f26_kit.DRAFT_INPUTS}


class TestRecordsRead(unittest.TestCase):
    def test_each_what_reads_through_caf(self):
        cases = [
            ("custom_fields", {}, "locations custom-fields"),
            ("tags", {}, "locations tags"),
            ("forms", {"limit": 5}, "forms list --limit 5"),
            ("workflows", {}, "workflows list"),
            ("workflow", {"workflow_id": "workflow-1"}, "workflows get --workflow-id workflow-1"),
            ("contacts", {"contact_id": "contact-1"}, "contacts get contact-1"),
            ("form_submissions", {"form_id": "form-1"}, "forms submissions form-1 --limit 20 --page 1"),
        ]
        w = f26_kit.build_world(test_case=self)
        for i, (what, filt, expected) in enumerate(cases):
            before = len(w.child.calls)
            res = w.adapter.handle(f26_kit.command("records.read", inputs={"what": what, "filter": filt},
                                                   command_id=f"command-r{i}", request_key=f"request-r{i}"))
            self.assertEqual("done", res["state"], f"{what}: {res['message']}")
            self.assertIsInstance(res["details"]["rows"], list)
            self.assertIs(True, res["details"]["complete"])
            self.assertEqual([], res["object_refs"])
            self.assertEqual(1, len(w.child.calls) - before)
            self.assertIn(expected, " ".join(w.child.calls[-1]["argv"]))
        self.assertEqual(sorted(WORKFLOW_SETTINGS), w.host.children[4]["settings"],
                         "a workflow read asks the host for the Firebase token by name")
        self.assertEqual(sorted(READ_SETTINGS), w.host.children[0]["settings"])

    def test_a_bad_filter_is_refused_before_any_child_runs(self):
        w = f26_kit.build_world(test_case=self)
        for what, filt in (("form_submissions", {}), ("workflow", {}), ("contacts", {"nope": 1})):
            res = w.adapter.handle(f26_kit.command("records.read", inputs={"what": what, "filter": filt}))
            self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]), what)
            self.assertTrue(res["recovery_action"])
        self.assertEqual([], w.child.calls)


class TestRecordsWrite(unittest.TestCase):
    def test_custom_field_tag_and_contact_field_are_written_and_read_back(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command("records.write"))
        self.assertEqual("done", res["state"], res["message"])
        self.assertEqual({"objects": [{"kind": "field", "id": "field-1"}], "read_back": True}, res["details"])
        call = w.child.calls[-1]
        self.assertEqual(("minted-approval-1", "records.write", "true"),
                         (call["environment"]["CAF_APPROVAL_ID"], call["environment"]["CAF_WRITE_ACTION"],
                          call["environment"]["CAF_DRAFT_ONLY"]))
        self.assertEqual(64, len(call["environment"]["CAF_PLAN_SHA256"]))
        self.assertEqual(sorted(WRITE_SETTINGS), w.host.children[-1]["settings"])

        tag = w.adapter.handle(f26_kit.command(
            "records.write", inputs={"what": "contact_tag", "values": {"contact_id": "contact-1",
                                                                      "tags": ["ufa-solo-a", "ufa-solo-b"]}},
            target={"kind": "tag", "id": "run-a:solo"}, command_id="command-tag", request_key="request-tag"))
        self.assertEqual("done", tag["state"], tag["message"])
        self.assertEqual({"objects": [{"kind": "contact_record", "id": "contact-1"}], "read_back": True},
                         tag["details"])
        self.assertEqual(["ufa-solo-a", "ufa-solo-b"], w.child.tags["contact-1"])
        self.assertIn("contacts add-tag contact-1 ufa-solo-a ufa-solo-b", " ".join(w.child.calls[-2]["argv"]))
        self.assertIn("contacts get contact-1", " ".join(w.child.calls[-1]["argv"]))

        field = w.adapter.handle(f26_kit.command(
            "records.write", inputs={"what": "contact_field",
                                     "values": {"contact_id": "contact-1", "fields": {"first_name": "Sam",
                                                                                      "email": "sam@example.com"}}},
            target={"kind": "contact_record", "id": "contact-1"}, command_id="command-cf", request_key="request-cf"))
        self.assertEqual("done", field["state"], field["message"])
        self.assertIs(True, field["details"]["read_back"])
        self.assertEqual({"firstName": "Sam", "email": "sam@example.com"}, w.child.contact_fields["contact-1"])

    def test_a_write_without_the_owners_yes_stops_before_the_child(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command("records.write", approval_refs=[]))
        self.assertEqual(("refused", "not_authorized", "after_owner"),
                         (res["state"], res["failure_code"], res["retry"]))
        self.assertEqual([], w.child.calls)

    def test_missing_values_and_bad_fields_are_refused(self):
        w = f26_kit.build_world(test_case=self)
        for inputs in ({"what": "custom_field", "values": {}},
                       {"what": "contact_field", "values": {"contact_id": "contact-1", "fields": {"age": 3}}},
                       {"what": "contact_tag", "values": {"contact_id": "contact-1", "tags": []}}):
            res = w.adapter.handle(f26_kit.command("records.write", inputs=inputs))
            self.assertEqual(("refused", "invalid_input"), (res["state"], res["failure_code"]), inputs)
        self.assertEqual([], w.child.calls)

    def test_a_write_not_read_back_is_never_done(self):
        w = f26_kit.build_world(test_case=self)
        w.child.verified = False
        res = w.adapter.handle(f26_kit.command("records.write"))
        self.assertEqual(("failed", "check_failed"), (res["state"], res["failure_code"]))
        self.assertTrue(res["recovery_action"])
        w2 = f26_kit.build_world(test_case=self)
        w2.child.drop_tags = True
        tag = w2.adapter.handle(f26_kit.command(
            "records.write", inputs={"what": "contact_tag", "values": {"contact_id": "contact-1", "tags": ["t"]}},
            target={"kind": "tag", "id": "run-a:solo"}))
        self.assertEqual(("failed", "check_failed"), (tag["state"], tag["failure_code"]))


class TestFollowUpWrite(unittest.TestCase):
    def test_skill50_writes_approved_emails_as_workspace_files(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command("follow_up.write"))
        self.assertEqual("done", res["state"], res["message"])
        emails = res["details"]["emails"]
        self.assertEqual(1, len(emails))
        self.assertEqual("Your seat is saved", emails[0]["subject"])
        self.assertTrue(emails[0]["body_file"].startswith("runs/"))
        self.assertIn(b"Thanks for signing up", w.host.fetch_file(CLIENT, RUN, emails[0]["body_file"]))
        self.assertEqual("email-engine-entry.sh", w.child.calls[-1]["argv"][1].split("/")[-1])
        self.assertEqual(sorted(EMAIL_SETTINGS), w.host.children[-1]["settings"])
        self.assertIn(str(w.folder), w.child.calls[-1]["argv"][w.child.calls[-1]["argv"].index("--run-dir") + 1])

    def test_the_offer_revision_must_match_the_campaign(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command("follow_up.write",
                                               inputs={"offer_revision": 2, "emails": 1, "audience": "Solo owners"}))
        self.assertEqual(("refused", "stale_revision", "after_fresh_diff"),
                         (res["state"], res["failure_code"], res["retry"]))
        self.assertEqual([], w.child.calls)

    def test_missing_skill50_is_reported_unavailable(self):
        w = f26_kit.build_world(skills={44: f26_kit.SKILL_DIRS[44]}, test_case=self)
        res = w.adapter.handle(f26_kit.command("follow_up.write"))
        self.assertEqual(("failed", "unavailable"), (res["state"], res["failure_code"]))
        self.assertIn("Skill 50", res["message"])
        self.assertEqual([], w.child.calls)


class TestRestoreAndReceipts(unittest.TestCase):
    def test_restore_puts_the_snapshot_back_and_reads_it_back(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command("follow_up.restore", target=WORKFLOW_TARGET))
        self.assertEqual("done", res["state"], res["message"])
        self.assertEqual({"workflow_id": "workflow-1", "read_back": True}, res["details"])
        body = w.store.get(CLIENT, "automation_wiring", "run-a:solo")["body"]
        self.assertEqual("restored", body["state"])
        self.assertEqual("runs/run-a/workflows/1.json", body["snapshot_file"])
        self.assertEqual("<p>old</p>",
                         json.loads(w.host.fetch_file(CLIENT, RUN, body["readback_file"]))
                         ["workflowData"]["templates"][0]["attributes"]["body"])
        self.assertTrue(any("workflows restore" in " ".join(c["argv"]) for c in w.child.calls))
        self.assertEqual("true", w.child.calls[-2]["environment"]["CAF_DRAFT_ONLY"])

    def test_restore_needs_a_snapshot_in_this_run(self):
        w = f26_kit.build_world(test_case=self)
        res = w.adapter.handle(f26_kit.command(
            "follow_up.restore", target=WORKFLOW_TARGET,
            inputs={"workflow_id": "workflow-1", "snapshot_file": "runs/run-a/workflows/9.json"}))
        self.assertEqual(("refused", "missing_prerequisite"), (res["state"], res["failure_code"]))
        self.assertEqual([], w.child.calls)

    def test_receipt_preserves_authorization_draft_export_quality_and_gate(self):
        w = f26_kit.build_world(test_case=self)
        draft = w.adapter.handle(f26_kit.command("follow_up.draft", command_id="command-d",
                                                 request_key="request-d", **DRAFT_CMD))
        self.assertEqual("done", draft["state"], draft["message"])
        on = w.adapter.handle(f26_kit.command("follow_up.turn_on", target=WORKFLOW_TARGET,
                                              command_id="command-o", request_key="request-o"))
        self.assertEqual("done", on["state"], on["message"])
        record = w.store.get(CLIENT, "automation_wiring", "run-a:solo")
        self.assertEqual(3, record["revision"])
        body = record["body"]
        self.assertEqual(("turned_on", True, True, {"allowed": True, "missing": []}),
                         (body["state"], body["switched_on"], body["draft"], body["gate"]))
        self.assertEqual(("approval-1", "publish", "follow_up.turn_on"),
                         (body["grant"]["approval_id"], body["grant"]["kind"], body["grant"]["action"]))
        self.assertTrue(body["export_file"].endswith("/automation/solo/export.json"))
        self.assertTrue(body["export_file_after"].endswith("/automation/solo/export-after.json"))
        receipt = json.loads(w.host.fetch_file(CLIENT, RUN, on["evidence"]))
        self.assertEqual(body, receipt)
        review = w.store.get(CLIENT, "automation_review", "run-a:solo")["body"]
        self.assertEqual(("reviewer-model", "builder-model", True, 0, True),
                         (review["reviewer_model"], review["builder_model"], review["independent"],
                          review["qc"]["exit_code"], review["qc"]["checklist_complete"]))
        for key in body:
            self.assertIsNone(records.SECRET_NAME.match(str(key)), f"secret-looking key {key}")

    def test_record_review_checks_its_evidence_and_scope(self):
        w = f26_kit.build_world(seed_review=False, test_case=self)
        with self.assertRaises(Refusal):
            w.adapter.record_review(CLIENT, RUN, "solo", {"workflow_id": "workflow-1", "builder_model": "m",
                                                         "reviewer_model": "n", "passed": True})
        with self.assertRaises(Refusal):
            w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, reviewer_model=" "))
        with self.assertRaises(Refusal):
            w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, passed="yes"))
        with self.assertRaises(Refusal):
            w.adapter.record_review(CLIENT, RUN, "nobody", dict(f26_kit.REVIEW))
        with self.assertRaises(NoClient):
            w.adapter.record_review("", RUN, "solo", dict(f26_kit.REVIEW))
        same = w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, reviewer_model="builder-model",
                                                                 independent=True))
        self.assertIs(False, same["body"]["independent"], "independence is computed, never trusted")
        recorded = w.adapter.record_review(CLIENT, RUN, "solo", dict(f26_kit.REVIEW, notes="line\nwith break"))
        self.assertEqual("line with break", recorded["body"]["notes"])
        self.assertEqual(2, recorded["revision"])


class TestHandoffDocuments(unittest.TestCase):
    def test_build_document_is_a_ready_draft_automation_build(self):
        bodies = {"runs/run-a/emails/1.html": "<p>Thanks for signing up. See you Thursday at 7.</p>"}
        doc, wf_key, wf_name = handoff.build_document(
            run_id="run-a", page_key="solo", form_id="form-1", start_tag="ufa-solo-a", re_entry="once",
            emails=[f26_kit.EMAIL_ITEM], bodies=bodies)
        self.assertIs(True, doc["draft_only"])
        self.assertEqual("ufa-run-a", doc["launch_id"])
        self.assertEqual(("follow_up_solo", "Skill 86 follow-up: solo"), (wf_key, wf_name))
        build = doc["builds"][0]
        self.assertEqual(("ready", [], "opt_in", "welcome_access", "skill44_engine"),
                         (build["state"], build["blocked_by"], build["family"], build["phase"], build["build_rail"]))
        self.assertEqual({"type": "tag_added"}, build["trigger"])
        self.assertEqual((False, {"reentry": "block"}), (build["allow_reentry"], build["settings"]))
        workflow = build["workflows"][0]
        self.assertEqual(("ufa-solo-a", "draft", 1, 0),
                         (workflow["tag"], workflow["status"], workflow["email_count"], workflow["wait_count"]))
        step = workflow["steps"][0]
        self.assertEqual(("e1", "email"), (step["id"], step["type"]))
        self.assertEqual("Your seat is saved", step["attributes"]["subject"])
        self.assertIn("<p>Thanks for signing up", step["attributes"]["html"])
        multiple, _, _ = handoff.build_document(
            run_id="run-a", page_key="solo", form_id="form-1", start_tag="ufa-solo-a", re_entry="multiple",
            emails=[f26_kit.EMAIL_ITEM], bodies=bodies)
        self.assertEqual((True, {"reentry": "allow"}),
                         (multiple["builds"][0]["allow_reentry"], multiple["builds"][0]["settings"]))

    def test_outside_host_reasons(self):
        self.assertEqual([], handoff.outside_host_reasons({"publish_target": "ghl"},
                                                          {"pages": [{"page_host": "convert_and_flow"}]}))
        self.assertIn("vercel", " ".join(handoff.outside_host_reasons({"host": "vercel"})))
        self.assertTrue(handoff.outside_host_reasons({"pages": [{"hosting": "netlify"}]}))
        self.assertTrue(handoff.outside_host_reasons({"publish_target": "vercel"}))
        self.assertTrue(handoff.intake_reasons(None))
        self.assertTrue(handoff.intake_reasons({"publish_target": "vercel"}))
        self.assertEqual([], handoff.intake_reasons({"publish_target": "ghl"}))

    def test_trigger_flags_and_activation_copy(self):
        self.assertEqual([], handoff.draft_export_reasons(f26_kit.DRAFT_EXPORT))
        active = json.loads(json.dumps(f26_kit.DRAFT_EXPORT))
        active["newTriggers"][0]["active"] = True
        self.assertTrue(handoff.draft_export_reasons(active))
        self.assertEqual([], handoff.active_export_reasons(active))
        self.assertTrue(handoff.active_export_reasons(f26_kit.DRAFT_EXPORT))
        trigger = handoff.trigger_for_activation(f26_kit.DRAFT_EXPORT)
        self.assertIs(True, trigger["active"])
        self.assertIs(False, f26_kit.DRAFT_EXPORT["newTriggers"][0]["active"])
        self.assertIs(False, handoff.trigger_active_flag(f26_kit.DRAFT_EXPORT))
        self.assertIs(True, handoff.trigger_active_flag(active))
        self.assertTrue(handoff.draft_export_reasons({"status": "published", "newTriggers": []}))

    def test_review_reasons(self):
        record = {"body": {"workflow_id": "workflow-1", "builder_model": "a", "reviewer_model": "b",
                           "independent": True, "passed": True,
                           "qc": {"exit_code": 0, "checklist_complete": True}}}
        self.assertEqual([], handoff.review_reasons(record, workflow_id="workflow-1"))
        self.assertTrue(handoff.review_reasons(None, workflow_id="workflow-1"))
        self.assertTrue(handoff.review_reasons(record, workflow_id="workflow-2"))
        bad = {"body": dict(record["body"], reviewer_model="a", independent=True)}
        self.assertIn("not independent", " ".join(handoff.review_reasons(bad, workflow_id="workflow-1")))
        bad = {"body": dict(record["body"], passed=False)}
        self.assertIn("did not pass", " ".join(handoff.review_reasons(bad, workflow_id="workflow-1")))
        bad = {"body": dict(record["body"], qc={"exit_code": 2, "checklist_complete": True})}
        self.assertIn("did not exit 0", " ".join(handoff.review_reasons(bad, workflow_id="workflow-1")))


if __name__ == "__main__":
    unittest.main()
