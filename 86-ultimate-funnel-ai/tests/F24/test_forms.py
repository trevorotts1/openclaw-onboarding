"""F24 field and form prerequisites: contract, A1 (reuse, whitelist, verified mapping, permission,
conflicting types), A2 (cannot activate follow-up), A3 (a tag is planned, never assumed)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[2]
REPOSITORY = ENGINE.parent
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))
TOOLS = REPOSITORY / "06-ghl-install-pages" / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from ufa.adapters.approvals.adapter import plan_sha256  # noqa: E402
from ufa.adapters.forms import Forms, plan_digest  # noqa: E402
from ufa.core.contracts import contract_tests, records, stand_ins  # noqa: E402
from ufa.core.contracts.interfaces import NotAuthorized  # noqa: E402
import ghl_form_survey_handoff as handoff  # noqa: E402

_DEFAULT = object()


def ok(payload):
    return {"exit_code": 0, "output": json.dumps(payload), "error_output": "", "timed_out": False}


class FakeCaf:
    """Skill 44's caf in memory: answers the three commands F24 uses and records what it was asked."""

    def __init__(self, world="works", *, fields=None, tags=None, readback_shows_create=True, create_returns_id=True):
        self.world = world
        self.fields = [dict(row) for row in (fields or [])]
        self.tags = [dict(row) for row in (tags or [])]
        self.calls, self.environments = [], []
        self.readback_shows_create, self.create_returns_id = readback_shows_create, create_returns_id
        self._next = len(self.fields)

    def __call__(self, argv, environment, folder, input_text, timeout_seconds):
        self.calls.append(list(argv))
        self.environments.append(dict(environment))
        if self.world == "no_answer":
            return {"exit_code": -1, "output": "", "error_output": "", "timed_out": True}
        if self.world == "refuses":
            return {"exit_code": 1, "output": "", "error_output": "WRITE REFUSED: provider says no", "timed_out": False}
        if "locations" in argv and "custom-fields" in argv and "create" not in argv:
            return ok({"customFields": [dict(row) for row in self.fields]})
        if "locations" in argv and "tags" in argv:
            return ok({"tags": [dict(row) for row in self.tags]})
        if "custom-fields" in argv and "create" in argv:
            name, data_type = argv[argv.index("--name") + 1], argv[argv.index("--data-type") + 1]
            self._next += 1
            field_id = f"field-{self._next}"
            while any(row["id"] == field_id for row in self.fields):
                self._next += 1
                field_id = f"field-{self._next}"
            if self.readback_shows_create:
                self.fields.append({"id": field_id, "name": name, "dataType": data_type})
            if not self.create_returns_id:
                return ok({"name": name, "dataType": data_type, "verified": True})
            return ok({"id": field_id, "name": name, "dataType": data_type, "verified": True})
        return {"exit_code": 2, "output": "", "error_output": "unknown command", "timed_out": False}


def approval_for(kind="automation_write", action="form.prerequisites", obj=None, *, approval_id="approval-1",
                 status="approved", location_id="location-a", run_id="run-a", expires_at="2027-01-01T00:00:00Z"):
    approved = status == "approved"
    request = {"kind": kind, "action": action, "object": obj or {"kind": "form", "id": "run-a:solo"},
               "plan": "Settle the fields and tags the form needs.", "audience": "Solo owners who clicked the ad",
               "amount": None, "expires_at": expires_at, "undo": "Created custom fields stay; remove them by hand if unwanted."}
    return records.check_shape("approval", {
        "approval_id": approval_id, "client_id": "client-a", "location_id": location_id, "run_id": run_id, "request": request,
        "status": status, "decided_by": {"kind": "owner", "id": "owner-1"} if approved else None,
        "decided_at": "2026-12-22T14:30:00Z" if approved else None, "decided_in": "chat" if approved else None})


def gate_values(approvals, client_id, run_id, approval_id):
    """The planted yes as the approvals part gives it to Skill 44: under Command Center's minted id."""
    approval = approvals.read(client_id, approval_id)
    if approval is None or approval["run_id"] != run_id:
        raise NotAuthorized("there is no such approval for this client and campaign")
    if approval["status"] != "approved":
        raise NotAuthorized(f"the approval is {approval['status']}; a write needs the owner's current yes")
    request = approval["request"]
    return {"approval_id": "minted-" + approval_id, "action": request["action"],
            "object_key": request["object"]["id"],
            "plan_sha256": plan_sha256(approval["client_id"], approval["location_id"], approval["run_id"], request),
            "scope": None}


def build(test, *, world="works", child=None, binding=_DEFAULT, settings=None, skills=True, approvals=None, intake=None):
    """A Forms module wired to stand-ins and a FakeCaf, in a scratch folder the test owns."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    clock = stand_ins.Clock()
    caf = child if child is not None else FakeCaf(world)
    if settings is None:
        settings = {"CAF_ALLOWED_LOCATION_IDS": "location-a"}
    host = stand_ins.OpenClawHostStandIn(
        tmp.name, settings=settings,
        skills={44: os.path.join(tmp.name, "44-convert-and-flow-operator")} if skills else {}, child=caf)
    binding = contract_tests.example("binding") if binding is _DEFAULT else binding
    access = stand_ins.ModuleStandIn("access", answers={"binding": binding})
    planted = stand_ins.ApprovalsStandIn(now=clock)
    for rec in (approvals if approvals is not None else [approval_for()]):
        planted.plant(rec)
    planted.read_for_write_gate = lambda client_id, run_id, approval_id: gate_values(planted, client_id, run_id, approval_id)
    test.approvals_standin = planted
    authority = stand_ins.AuthorityStandIn(planted, now=clock)
    test.host, test.clock, test.caf = host, clock, caf
    return Forms(host=host, authority=authority, access=access, intake=intake, now=clock)


def ask(**changes):
    fields = changes.pop("fields", None)
    tags = changes.pop("tags", None)
    refs = changes.pop("approval_refs", ["approval-1"])
    cmd = contract_tests.command("form.prerequisites", approval_refs=refs, **changes)
    if fields is not None:
        cmd["inputs"]["fields"] = fields
    if tags is not None:
        cmd["inputs"]["tags"] = tags
    return cmd


def plan_of(test, result):
    return json.loads(test.host.fetch_file("client-a", "run-a", result["details"]["plan_file"]))


class TestFormsContract(contract_tests.CONTRACT_TESTS["forms"], unittest.TestCase):
    """The frozen contract test class for the forms module (interface `forms`)."""

    def make(self, world):
        return build(self, world=world)


# ---- F24-A1: idempotent reuse, verified field mapping ------------------------------------------------
class TestIdempotentReuseAndMapping(unittest.TestCase):

    def test_a_field_created_once_is_reused_on_a_repeat_with_no_second_create(self):
        forms = build(self)
        first = records.check("result", forms.handle(ask()))
        self.assertEqual("done", first["state"], first["message"])
        creates = [call for call in self.caf.calls if "create" in call]
        self.assertEqual(1, len(creates))
        self.assertIn("--name", creates[0])
        self.assertEqual("zhc_visit_ref", creates[0][creates[0].index("--name") + 1])
        self.assertEqual("TEXT", creates[0][creates[0].index("--data-type") + 1])
        second = records.check("result", forms.handle(ask(command_id="command-2", request_key="request-2")))
        self.assertEqual("done", second["state"], second["message"])
        self.assertEqual(first["details"], second["details"])
        self.assertEqual(1, len([call for call in self.caf.calls if "create" in call]), "a repeat creates nothing")

    def test_an_existing_compatible_field_and_tag_are_reused_by_id(self):
        child = FakeCaf(fields=[{"id": "cf-existing", "name": "zhc_visit_ref", "dataType": "TEXT"}],
                        tags=[{"id": "tag-9", "name": "ufa-solo-a"}])
        forms = build(self, child=child)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([{"key": "visit_ref", "field_id": "cf-existing"}], result["details"]["fields"])
        self.assertEqual([{"name": "ufa-solo-a", "state": "read_back"}], result["details"]["tags"])
        self.assertEqual([], [call for call in child.calls if "create" in call])
        plan = plan_of(self, result)
        self.assertEqual(("reuse", "cf-existing"), (plan["custom_fields"][0]["action"], plan["custom_fields"][0]["field_id"]))
        self.assertEqual(("reuse", "tag-9", "read_back"),
                         (plan["tags"][0]["action"], plan["tags"][0]["tag_id"], plan["tags"][0]["state"]))

    def test_a_field_key_already_carrying_zhc_is_never_double_prefixed(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(fields=[{"key": "zhc_ufa_audience", "label": "Audience", "type": "text"}], tags=[])))
        self.assertEqual("done", result["state"], result["message"])
        names = [call[call.index("--name") + 1] for call in self.caf.calls if "create" in call]
        self.assertEqual(["zhc_ufa_audience", "zhc_visit_ref"], names)

    def test_a_create_the_read_back_does_not_show_fails_the_mapping(self):
        forms = build(self, child=FakeCaf(readback_shows_create=False))
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("not verified by read-back", result["message"])
        self.assertTrue(result["recovery_action"])
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir_of(), "runs", "client-a", "run-a", "routing", "form-dependency-plan.json")))

    def test_a_create_without_an_id_is_a_failure(self):
        forms = build(self, child=FakeCaf(create_returns_id=False))
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("failed", "check_failed"), (result["state"], result["failure_code"]))
        self.assertIn("not verified as created", result["message"])

    def tmpdir_of(self):
        return self.host.folder


# ---- F24-A1: location whitelist and permission --------------------------------------------------------
class TestLocationWhitelistAndPermission(unittest.TestCase):

    def test_a_location_other_than_the_clients_binding_is_refused_before_any_call(self):
        forms = build(self, approvals=[approval_for(location_id="location-b")])
        result = records.check("result", forms.handle(ask(location_id="location-b")))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertIn("binding", result["message"])
        self.assertEqual([], self.caf.calls)

    def test_a_binding_id_that_is_not_this_clients_is_refused(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(binding_id="binding-b")))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_another_clients_binding_never_settles_this_clients_form(self):
        forms = build(self, binding=contract_tests.example("binding", client_id="client-b"))
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_a_missing_binding_is_refused(self):
        forms = build(self, binding=None)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_a_command_naming_a_default_location_is_refused_by_the_record_door(self):
        forms = build(self)
        with self.assertRaises(records.ContractError) as caught:
            forms.handle(ask(location_id="auto"))
        self.assertEqual("implicit_default_account", caught.exception.code)
        self.assertEqual([], self.caf.calls)

    def test_no_approval_means_not_authorized_and_nothing_is_sent(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(approval_refs=[])))
        self.assertEqual(("refused", "not_authorized", "after_owner"), (result["state"], result["failure_code"], result["retry"]))
        self.assertEqual([], self.caf.calls)

    def test_an_approval_for_another_action_object_or_a_revoked_one_is_refused(self):
        cases = [approval_for(action="records.write"), approval_for(obj={"kind": "form", "id": "run-a:other"}),
                 approval_for(status="revoked"), approval_for(expires_at="2026-12-01T00:00:00Z")]
        for rec in cases:
            forms = build(self, approvals=[rec])
            result = records.check("result", forms.handle(ask()))
            self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]), rec["status"])
            self.assertEqual([], self.caf.calls)

    def test_another_client_cannot_use_this_clients_approval(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(client_id="client-b")))
        self.assertEqual(("refused", "not_authorized"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_the_skill_44_gate_gets_the_same_yes_whitelist_and_plan_digest_at_the_write(self):
        forms = build(self)
        command = ask()
        result = records.check("result", forms.handle(command))
        self.assertEqual("done", result["state"], result["message"])
        index = next(i for i, call in enumerate(self.caf.calls) if "create" in call)
        env = self.caf.environments[index]
        digest = plan_digest(command)
        approval = self.approvals_standin.read("client-a", "approval-1")
        bound_plan = plan_sha256(approval["client_id"], approval["location_id"], approval["run_id"], approval["request"])
        self.assertEqual("minted-approval-1", env["CAF_APPROVAL_ID"])
        self.assertEqual("form.prerequisites", env["CAF_WRITE_ACTION"])
        self.assertEqual("run-a:solo", env["CAF_OBJECT_KEY"])
        self.assertEqual(bound_plan, env["CAF_PLAN_SHA256"])
        self.assertNotEqual(digest, env["CAF_PLAN_SHA256"], "the gate gets the hash the approval binds, not this plan's digest")
        self.assertEqual("location-a", env["CAF_ALLOWED_LOCATION_IDS"])
        self.assertEqual(digest, plan_of(self, result)["plan_sha256"])
        self.assertEqual(plan_digest(command), digest, "the digest is deterministic")

    def test_a_machine_without_the_location_whitelist_setting_fails_without_a_write(self):
        forms = build(self, settings={})
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("CAF_ALLOWED_LOCATION_IDS", result["recovery_action"])
        self.assertEqual([], [call for call in self.caf.calls if "create" in call])

    def test_no_skill_44_on_the_machine_is_reported(self):
        forms = build(self, skills=False)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("failed", "unavailable"), (result["state"], result["failure_code"]))
        self.assertIn("Skill 44", result["message"])
        self.assertEqual([], self.caf.calls)


# ---- F24-A1: failure on conflicting types -------------------------------------------------------------
class TestConflictingTypes(unittest.TestCase):

    def test_an_existing_field_of_another_type_is_a_conflict_with_nothing_written(self):
        child = FakeCaf(fields=[{"id": "cf-1", "name": "zhc_ufa_audience", "dataType": "TEXT"}])
        forms = build(self, child=child)
        result = records.check("result", forms.handle(ask(fields=[{"key": "ufa_audience", "label": "Audience", "type": "choice"}], tags=[])))
        self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]))
        self.assertIn("zhc_ufa_audience", result["message"])
        self.assertEqual([], [call for call in child.calls if "create" in call])
        self.assertEqual(1, len(child.calls), "only the first read ran")

    def test_two_fields_with_the_same_name_are_a_conflict(self):
        child = FakeCaf(fields=[{"id": "cf-1", "name": "zhc_visit_ref", "dataType": "TEXT"},
                                {"id": "cf-2", "name": "zhc_visit_ref", "dataType": "TEXT"}])
        forms = build(self, child=child)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("refused", "conflict"), (result["state"], result["failure_code"]))
        self.assertEqual([], [call for call in child.calls if "create" in call])

    def test_the_same_type_existing_field_is_reused_not_refused(self):
        child = FakeCaf(fields=[{"id": "cf-1", "name": "zhc_ufa_audience", "dataType": "SINGLE_OPTIONS"}])
        forms = build(self, child=child)
        result = records.check("result", forms.handle(ask(fields=[{"key": "ufa_audience", "label": "Audience", "type": "choice"}], tags=[])))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([{"key": "ufa_audience", "field_id": "cf-1"}, {"key": "visit_ref", "field_id": "field-2"}],
                         result["details"]["fields"])


# ---- F24-A2: this stage cannot activate follow-up -----------------------------------------------------
class TestFollowUpNeverActivated(unittest.TestCase):

    def test_the_plan_says_follow_up_is_not_activated_and_no_workflow_command_is_run(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual("done", result["state"], result["message"])
        plan = plan_of(self, result)
        self.assertIs(False, plan["follow_up"]["activated"])
        self.assertIs(False, plan["tag_attachment"]["workflow"]["active"])
        self.assertEqual([{"kind": "form", "id": "run-a:solo"}], result["object_refs"])
        for call in self.caf.calls:
            words = " ".join(call)
            self.assertNotIn("workflow", words)
            self.assertNotIn("turn-on", words)
            self.assertNotIn("publish", words)
            self.assertTrue("locations" in call or "custom-fields" in call, call)

    def test_a_turn_on_command_is_refused_as_unsupported_and_starts_nothing(self):
        forms = build(self)
        result = records.check("result", forms.handle(contract_tests.command("follow_up.turn_on", approval_refs=["approval-1"])))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)


# ---- F24-A3: a tag is never assumed to exist ----------------------------------------------------------
class TestTagsArePlannedNotAssumed(unittest.TestCase):

    def test_an_absent_tag_is_planned_for_first_use_and_read_back_as_an_owner_proof(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(tags=["ufa-solo-a", "ufa-creators-a"])))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([{"name": "ufa-solo-a", "state": "planned"}, {"name": "ufa-creators-a", "state": "planned"}],
                         result["details"]["tags"])
        plan = plan_of(self, result)
        self.assertEqual(["create", "create"], [tag["action"] for tag in plan["tags"]])
        self.assertEqual([True, True], [tag["owner_proof"] for tag in plan["tags"]])
        self.assertEqual(2, len(plan["owner_proofs"]))
        for proof in plan["owner_proofs"]:
            self.assertEqual("location-a", proof["approved_test_location"])
            self.assertIs(True, proof["owner_must_prove"])
            self.assertIn("hidden Tags field", proof["first_use"])
            self.assertIn("caf contacts add-tag", proof["first_use"])
            self.assertEqual("caf locations tags", proof["read_back"])
        for call in self.caf.calls:
            words = " ".join(call)
            self.assertNotIn("add-tag", words)
            self.assertNotIn("contacts", words)

    def test_a_tag_the_location_already_has_is_read_back_and_not_planned(self):
        child = FakeCaf(tags=[{"id": "tag-7", "name": "ufa-solo-a"}])
        forms = build(self, child=child)
        result = records.check("result", forms.handle(ask(tags=["UFA-SOLO-A"])))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual([{"name": "UFA-SOLO-A", "state": "read_back"}], result["details"]["tags"])
        plan = plan_of(self, result)
        self.assertEqual([], plan["owner_proofs"])
        self.assertEqual(("reuse", "tag-7", False), (plan["tags"][0]["action"], plan["tags"][0]["tag_id"], plan["tags"][0]["owner_proof"]))
        self.assertEqual([], [call for call in child.calls if "add-tag" in call])

    def test_the_handoff_gate_refuses_the_plan_until_the_tag_is_actually_proven(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual("done", result["state"], result["message"])
        plan = plan_of(self, result)
        rec = handoff.make_handoff("form", {"location_id": "location-a", "approved": True, "source": "dispatcher"}, plan, run_id="run-a")
        handoff.record_dependency_results(rec, location_id="location-a",
                                          custom_fields=[{"field_key": "zhc_visit_ref", "id": "field-1", "action": "create"}],
                                          tags=[{"tag": "ufa-solo-a", "id": None, "action": "planned"}])
        verification = handoff.verify_dependencies(rec, readback_field_keys=["zhc_visit_ref"], readback_tag_names=["ufa-solo-a"])
        self.assertFalse(verification["ok"], "a planned tag proves nothing yet")
        with self.assertRaises(handoff.HandoffIncomplete):
            handoff.assert_ready_for_native_build(rec)
        handoff.record_dependency_results(rec, location_id="location-a",
                                          custom_fields=[{"field_key": "zhc_visit_ref", "id": "field-1", "action": "create"}],
                                          tags=[{"tag": "ufa-solo-a", "id": "tag-7", "action": "create"}])
        self.assertTrue(handoff.verify_dependencies(rec, readback_field_keys=["zhc_visit_ref"], readback_tag_names=["ufa-solo-a"])["ok"])
        handoff.assert_ready_for_native_build(rec)


# ---- the plan, visits and references, and the failure paths -------------------------------------------
class TestPlanAndFailures(unittest.TestCase):

    def test_contact_fields_stay_apart_from_public_tracking_and_the_visit_reference_is_hidden(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(
            fields=[{"key": "email", "label": "Email", "type": "email"}, {"key": "first_name", "label": "First name", "type": "text"}], tags=[])))
        self.assertEqual("done", result["state"], result["message"])
        self.assertEqual(["email", "first_name", "visit_ref"], [f["key"] for f in result["details"]["fields"]])
        plan = plan_of(self, result)
        by_key = {f["key"]: f for f in plan["custom_fields"]}
        self.assertEqual(("contact", "form", None), (by_key["email"]["scope"], by_key["email"]["placement"], by_key["email"]["query_key"]))
        self.assertEqual(("tracking", "hidden", "visit_ref"), (by_key["visit_ref"]["scope"], by_key["visit_ref"]["placement"], by_key["visit_ref"]["query_key"]))
        self.assertEqual(["email", "first_name"], plan["contact_fields"])
        self.assertEqual(["visit_ref"], plan["public_tracking"]["keys"])
        self.assertIs(False, plan["public_tracking"]["contains_contact_data"])
        self.assertEqual(("visit_ref", "zhc_visit_ref", True, True),
                         (plan["visit_reference"]["query_key"], plan["visit_reference"]["custom_field_name"],
                          plan["visit_reference"]["opaque"], plan["visit_reference"]["never_from_contact"]))

    def test_a_hidden_field_named_like_contact_data_is_refused(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(fields=[{"key": "email", "label": "Email", "type": "hidden"}], tags=[])))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertIn("public tracking", result["message"])
        self.assertEqual([], self.caf.calls)

    def test_the_visit_reference_must_be_hidden(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(fields=[{"key": "visit_ref", "label": "Visit", "type": "text"}], tags=[])))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_two_fields_that_map_to_one_custom_field_are_refused(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask(fields=[{"key": "email", "label": "Email", "type": "email"},
                                                                 {"key": "email", "label": "Email again", "type": "email"}], tags=[])))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_event_and_calendar_ids_come_only_from_confirmed_offer_facts(self):
        offer = stand_ins.stored("offer", {
            "name": "Evening class",
            "facts": [
                {"name": "event_id", "value": "event-1", "source": "https://www.example.com/class", "state": "confirmed"},
                {"name": "calendar_id", "value": "cal-1", "source": "https://www.example.com/class", "state": "confirmed"},
                {"name": "event_id", "value": "event-old", "source": "https://www.example.com/old", "state": "old"},
                {"name": "offer_name", "value": "Evening class", "source": "https://www.example.com/class", "state": "confirmed"}],
            "primary_action": "Register", "quality_outcome": "Attended", "terms": None, "restricted_category": None, "confirmed": True},
            record_id="run-a")
        intake = stand_ins.ModuleStandIn("intake", answers={"offer": offer})
        forms = build(self, intake=intake)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual("done", result["state"], result["message"])
        refs = plan_of(self, result)["references"]
        self.assertEqual((["event-1"], ["cal-1"], True), (refs["event_ids"], refs["calendar_ids"], refs["offer_available"]))

    def test_the_plan_file_is_named_inside_the_run_and_holds_no_absolute_path(self):
        forms = build(self)
        result = records.check("result", forms.handle(ask()))
        self.assertEqual("runs/client-a/run-a/routing/form-dependency-plan.json", result["details"]["plan_file"])
        text = self.host.fetch_file("client-a", "run-a", result["details"]["plan_file"]).decode("utf-8")
        for marker in ("/" + "Volumes/", "/" + "Users/"):
            self.assertNotIn(marker, text)
        plan = json.loads(text)
        self.assertEqual("form_dependency_plan", plan["kind"])
        self.assertEqual("solo", plan["page_key"])
        self.assertTrue(all(f["verified"] for f in plan["custom_fields"]))

    def test_a_timeout_is_unknown_and_asks_for_reconciliation(self):
        forms = build(self, child=FakeCaf(world="no_answer"))
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("unknown", "unknown_outcome", "after_reconcile"), (result["state"], result["failure_code"], result["retry"]))
        self.assertTrue(result["recovery_action"])

    def test_a_refusal_from_skill_44_is_a_failure_with_a_recovery_step(self):
        forms = build(self, child=FakeCaf(world="refuses"))
        result = records.check("result", forms.handle(ask()))
        self.assertEqual(("failed", "provider_refused"), (result["state"], result["failure_code"]))
        self.assertTrue(result["recovery_action"])

    def test_a_service_this_part_cannot_do_other_than_form_prerequisites_is_refused(self):
        forms = build(self)
        result = records.check("result", forms.handle(contract_tests.command("records.read", approval_refs=[])))
        self.assertEqual(("refused", "unsupported"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)

    def test_a_target_that_is_not_a_form_is_refused(self):
        forms = build(self)
        cmd = ask()
        cmd["target"] = {"kind": "campaign", "id": "run-a"}
        result = records.check("result", forms.handle(cmd))
        self.assertEqual(("refused", "invalid_input"), (result["state"], result["failure_code"]))
        self.assertEqual([], self.caf.calls)


if __name__ == "__main__":
    unittest.main()
