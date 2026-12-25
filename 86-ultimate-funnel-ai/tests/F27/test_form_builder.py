"""F27 form_builder: the form.build contract and one version's own copy of the form."""
import json
import tempfile
import unittest
from pathlib import Path

from ufa.core.contracts import contract_tests, records, stand_ins
from ufa.core.contracts.interfaces import Refusal
from ufa.journeys.forms import form_builder, marks, restrictions

HERE = Path(__file__).resolve().parent
PLAN = (HERE / "fixtures" / "form-dependency-plan.json").read_bytes()
EXAMPLE_PLAN_FILE = "runs/run-a/routing/form-dependency-plan.json"


def plan(**more):
    value = json.loads(PLAN)
    value.update(more)
    return json.dumps(value).encode("utf-8")


class _PlanHost(stand_ins.OpenClawHostStandIn):
    """The host stand-in, also reading the contract example's plan path from the run folder it kept."""

    def fetch_file(self, client_id, run_id, path):
        if path == EXAMPLE_PLAN_FILE:
            path = "form-dependency-plan.json"
        return super().fetch_file(client_id, run_id, path)


class Recorder:
    """A Skill 6 adapter stand-in that answers each convert_flow.form_step for itself."""
    module = "skill06"

    def __init__(self, now, *, world="works", by_hand=(), objects=None):
        self.now, self.world, self.by_hand, self.objects = now, world, list(by_hand), objects
        self.handled = []

    def handle(self, command):
        records.check("command", command)
        self.handled.append(command)
        at = records.time_text(self.now())
        operation = command["inputs"]["operation"]
        if self.world == "refuses":
            return records.result_for(command, "failed", "The provider refused it.", at,
                                      failure_code="provider_refused", recovery_action="Read what the provider says.")
        if self.world == "no_answer":
            return records.result_for(command, "unknown", "It was sent and no answer came back.", at)
        if self.objects is not None:
            objects = self.objects(command)
        elif operation == "forms.create":
            objects = [{"kind": "form", "id": "form-" + command["inputs"]["operation_inputs"]["name"]}]
        else:
            objects = []
        return records.result_for(
            command, "done", f"{operation}: done.", at,
            details={"objects": objects, "receipt": f"runs/run-a/forms/{operation.replace('.', '-')}.json",
                     "by_hand": self.by_hand if operation == "forms.configure" else []},
            object_refs=[dict(command["target"])])


class TestFormBuilderContract(contract_tests.CONTRACT_TESTS["form_builder"], unittest.TestCase):
    """F01's frozen contract for the form_builder module, run against the real module."""

    def make(self, world):
        folder = tempfile.TemporaryDirectory(prefix="f27-host-")
        self.addCleanup(folder.cleanup)
        now = stand_ins.Clock()
        host = _PlanHost(folder.name)
        host.keep_file("client-a", "run-a", "form-dependency-plan.json", PLAN)
        return form_builder.FormBuilder(host=host, store=stand_ins.StoreStandIn(now=now),
                                        skill06=stand_ins.ModuleStandIn("skill06", now=now, world=world), now=now)


class TestFormBuild(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="f27-host-")
        self.addCleanup(folder.cleanup)
        self.now = stand_ins.Clock()
        self.host = stand_ins.OpenClawHostStandIn(folder.name)
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.plan_file = self.host.keep_file("client-a", "run-a", "form-dependency-plan.json", PLAN)

    def ask(self, *, page_key="solo", version="A", plan_file=None, **changes):
        example = contract_tests.tables.actions()["form.build"]["example"]
        return contract_tests.example("command", action="form.build", target=dict(example["target"]),
                                      inputs={"page_key": page_key, "version": version,
                                              "plan_file": plan_file or self.plan_file},
                                      expected_revision=0, **changes)

    def builder(self, recorder=None, **more):
        recorder = recorder or Recorder(self.now, **more)
        return form_builder.FormBuilder(host=self.host, store=self.store, skill06=recorder, now=self.now), recorder

    def test_one_version_builds_its_own_copy_through_skill6(self):
        builder, skill = self.builder()
        result = records.check("result", builder.handle(self.ask()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual({"form_id": "form-ufa-solo-a-form", "page_key": "solo", "version": "A",
                          "version_tag": "ufa-solo-a"}, result["details"])
        self.assertEqual([{"kind": "form", "id": "form-ufa-solo-a-form"}], result["object_refs"])
        self.assertEqual([], [k for k in ("client_id", "workspace_id", "location_id", "run_id", "command_id",
                                          "request_key") if result[k] != self.ask()[k]])
        self.assertEqual(["forms.create", "forms.configure"], [c["inputs"]["operation"] for c in skill.handled])
        create, configure = skill.handled
        for step in (create, configure):
            self.assertEqual(("convert_flow.form_step", "client-a", "location-a", "run-a"),
                             (step["action"], step["client_id"], step["location_id"], step["run_id"]))
            self.assertEqual([], step["approval_refs"])
        self.assertEqual({"name": "ufa-solo-a-form", "allow_creation": True, "required": {"Email": True},
                          "plain_names": True}, create["inputs"]["operation_inputs"])
        self.assertEqual(({"kind": "form", "id": "run-a:solo:A"}, 0), (create["target"], create["expected_revision"]))
        self.assertEqual(({"kind": "form", "id": "form-ufa-solo-a-form"}, 1),
                         (configure["target"], configure["expected_revision"]))
        self.assertEqual([
            {"field": "Visit reference", "hidden": True, "required": False, "query_key": "visit_ref",
             "field_type": "text", "current_placeholder": "Visit reference", "current_query_key": "zhc_visit_ref"},
            {"field": "Audience", "hidden": True, "required": False, "query_key": "aud",
             "field_type": "text", "current_placeholder": "Audience", "current_query_key": "zhc_aud"},
            {"field": "Tags", "hidden": True, "required": False, "hidden_value": "ufa-solo-a",
             "field_type": "text", "current_placeholder": "Tags", "current_query_key": "tags"},
        ], configure["inputs"]["operation_inputs"]["fields"])
        kept = self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a")
        self.assertEqual(1, len(kept))
        self.assertEqual({"form_id": "form-ufa-solo-a-form", "page_key": "solo", "version": "A",
                          "version_tag": "ufa-solo-a"}, kept[0]["body"])
        self.assertEqual("run-a:solo:A", kept[0]["record_id"])

    def test_each_version_of_a_page_carries_its_own_mark_and_its_own_copy(self):
        builder, skill = self.builder()
        first = builder.handle(self.ask(version="A"))
        second = builder.handle(self.ask(version="B", command_id="command-2", request_key="request-2"))
        self.assertEqual(("done", "done"), (first["state"], second["state"]))
        self.assertNotEqual(first["details"]["version_tag"], second["details"]["version_tag"])
        self.assertEqual(("ufa-solo-a", "ufa-solo-b"),
                         (first["details"]["version_tag"], second["details"]["version_tag"]))
        self.assertNotEqual(first["details"]["form_id"], second["details"]["form_id"])
        tags = [c["inputs"]["operation_inputs"]["fields"][-1]["hidden_value"] for c in skill.handled
                if c["inputs"]["operation"] == "forms.configure"]
        self.assertEqual(["ufa-solo-a", "ufa-solo-b"], tags)
        copies = self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a")
        inspected = restrictions.inspect(restrictions.entries(copies))
        self.assertTrue(inspected["ok"], inspected["problems"])
        self.assertEqual({"ufa-solo-a", "ufa-solo-b"}, {row["version_tag"] for row in inspected["rows"]})

    def test_the_form_asks_only_for_what_the_owner_said(self):
        def fact(value):
            return [{"client_id": "client-a", "body": {"facts": [{"name": "form_fields", "state": "confirmed", "value": value}]}}]

        real, said = self.store.find, []
        self.store.find = lambda client_id, kind, **more: said if kind == "offer" else real(client_id, kind, **more)
        said[:] = fact("name and email only")
        builder, skill = self.builder()
        result = builder.handle(self.ask())
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["forms.create", "forms.configure", "forms.style"], [c["inputs"]["operation"] for c in skill.handled])
        self.assertEqual({"field": "Phone", "hidden": True, "required": False}, skill.handled[1]["inputs"]["operation_inputs"]["fields"][-1])
        self.assertEqual(4, len(skill.handled[1]["inputs"]["operation_inputs"]["fields"]), "both names stay")
        self.assertIn(".terms-and-conditions", skill.handled[2]["inputs"]["operation_inputs"]["custom_css"], "no agreement to text messages is asked")
        said[:] = fact("email and phone")
        builder, skill = self.builder()
        self.assertEqual("done", builder.handle(self.ask(version="B", command_id="command-2", request_key="request-2"))["state"])
        self.assertEqual(["forms.create", "forms.configure"], [c["inputs"]["operation"] for c in skill.handled])
        self.assertEqual(["First Name", "Last Name"], [one["field"] for one in skill.handled[1]["inputs"]["operation_inputs"]["fields"][-2:]])

    def test_an_approved_submission_and_settings_in_the_plan_are_the_other_two_operations(self):
        self.host.keep_file("client-a", "run-a", "form-dependency-plan.json", plan(
            submission={"mode": "Message", "message": "Thanks. Check your inbox."}, settings={"save_progress": False}))
        builder, skill = self.builder()
        result = builder.handle(self.ask())
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["forms.create", "forms.configure", "forms.submission", "forms.settings"],
                         [c["inputs"]["operation"] for c in skill.handled])
        self.assertEqual({"submission": {"mode": "Message", "message": "Thanks. Check your inbox."}},
                         skill.handled[2]["inputs"]["operation_inputs"])
        self.assertEqual({"settings": {"save_progress": False}}, skill.handled[3]["inputs"]["operation_inputs"])
        self.assertEqual("form-ufa-solo-a-form", skill.handled[3]["target"]["id"])

    def test_a_plan_with_a_tags_field_inventory_overrides_the_default_anchors(self):
        self.host.keep_file("client-a", "run-a", "form-dependency-plan.json", plan(
            tags_field={"current_placeholder": "Tags (hidden)", "current_query_key": "contact_tags"}))
        builder, skill = self.builder()
        self.assertEqual("done", builder.handle(self.ask())["state"])
        self.assertEqual({"field": "Tags", "hidden": True, "required": False, "hidden_value": "ufa-solo-a",
                          "field_type": "text", "current_placeholder": "Tags (hidden)", "current_query_key": "contact_tags"},
                         skill.handled[1]["inputs"]["operation_inputs"]["fields"][-1])

    def test_a_missing_plan_is_refused_and_skill6_is_not_called(self):
        builder, skill = self.builder()
        result = builder.handle(self.ask(plan_file="runs/client-a/run-a/no-such-plan.json"))
        self.assertEqual(("refused", "missing_prerequisite"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], skill.handled)

    def test_a_plan_without_the_visit_reference_or_the_audience_field_is_refused_before_skill6(self):
        for missing in ("visit_ref", "aud"):
            with self.subTest(missing=missing):
                self.host.keep_file("client-a", "run-a", "form-dependency-plan.json", plan(
                    custom_fields=[item for item in json.loads(PLAN)["custom_fields"] if item["key"] != missing]))
                builder, skill = self.builder()
                result = builder.handle(self.ask())
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
                self.assertIn(missing, result["message"])
                self.assertEqual([], skill.handled)

    def test_a_plan_that_is_not_readable_is_refused(self):
        self.host.keep_file("client-a", "run-a", "form-dependency-plan.json", b"not json")
        builder, skill = self.builder()
        result = builder.handle(self.ask())
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertEqual([], skill.handled)

    def test_a_page_key_that_cannot_make_a_version_tag_is_refused_before_skill6(self):
        for page_key in ("solo_class", "solo.class", "solo:class", "y" * 45):
            with self.subTest(page_key=page_key):
                builder, skill = self.builder()
                result = builder.handle(self.ask(page_key=page_key))
                self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
                self.assertTrue(result["recovery_action"])
                self.assertEqual([], skill.handled)

    def test_a_skill6_refusal_is_told_and_no_copy_is_kept(self):
        builder, _ = self.builder(world="refuses")
        result = builder.handle(self.ask())
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])
        self.assertEqual([], self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"))

    def test_a_skill6_answer_that_never_came_is_unknown_never_done(self):
        builder, _ = self.builder(world="no_answer")
        result = builder.handle(self.ask())
        self.assertEqual(("unknown", "after_reconcile"), (result["state"], result["retry"]))
        self.assertEqual([], self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"))

    def test_a_step_left_for_the_owner_by_hand_is_not_a_built_form(self):
        builder, _ = self.builder(by_hand=["Add the hidden Tags field by hand."])
        result = builder.handle(self.ask())
        self.assertEqual(("failed", "unavailable", "after_owner"),
                         (result["state"], result["failure_code"], result["retry"]))
        self.assertIn("Add the hidden Tags field by hand.", result["recovery_action"])
        self.assertEqual([], self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"))

    def test_skill6_must_name_the_one_form_it_created(self):
        builder, _ = self.builder(objects=lambda command: [])
        result = builder.handle(self.ask())
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a"))

    def test_a_form_copy_cannot_be_replaced_by_another_form(self):
        builder, _ = self.builder()
        self.assertEqual("done", builder.handle(self.ask())["state"])
        changed = Recorder(self.now, objects=lambda command: (
            [{"kind": "form", "id": "form-someone-else"}] if command["inputs"]["operation"] == "forms.create" else []))
        result = form_builder.FormBuilder(host=self.host, store=self.store, skill06=changed, now=self.now).handle(
            self.ask(command_id="command-2", request_key="request-2"))
        self.assertEqual(("refused", "stale_revision"), (result["state"], result["failure_code"]))
        kept = self.store.find("client-a", restrictions.FORM_COPY, run_id="run-a")
        self.assertEqual(["form-ufa-solo-a-form"], [record["body"]["form_id"] for record in kept])

    def test_marks_refuse_a_page_key_that_cannot_make_a_tag(self):
        self.assertEqual("ufa-solo-a", marks.version_tag("solo", "A"))
        for page_key, version in (("solo", "C"), ("", "A"), ("x" * 50, "A")):
            with self.subTest(page_key=page_key, version=version), self.assertRaises(ValueError):
                marks.version_tag(page_key, version)


if __name__ == "__main__":
    unittest.main()
