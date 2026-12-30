"""Shipped templates against the product's own checks. Sample values only, no network."""
import copy
import importlib.util
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from crm import registry, skill44, templates
from crm.ats_bridge import expected_ats_trigger
from crm.domain import _options, _sources, domain_capture
from crm.journal import InstallationBlocked
from crm.managed import ManagedClient
from crm.native import _load_skill6
from crm.plan import FOLDER, identity
from crm.routes import verify_saved_graph

ROOT = Path(__file__).resolve().parents[3]
SKILL44 = ROOT / "44-convert-and-flow-operator"
ENGINE = ROOT / "38-conversational-ai-system/tools/playbook_engine.py"
CRM = Path(templates.__file__).parent
SHIPPED = sorted((CRM / "templates").glob("*.json")) + [CRM / "templates.py"]

SCOPE = {"companyId": "company", "workspaceId": "desk", "locationId": "loc", "campaignId": "job", "revision": 2}
PLAN = {**SCOPE, "name": "Sample draft", "offer": "Sample offer", "prefix": "AB1U-", "number": "+12025550126",
        "pilot": False, "guard": "https://private.example.test/v1/guard", "reentry": "once-per-campaign",
        "url": "https://site.example.test/text-test", "permissionRevision": "grant", "installationId": "install",
        "folder": FOLDER, "publish": True}
EXTERNAL = {**PLAN, "conversationResponder": "openclaw", "responderDigest": "a" * 64}
RECIPE = {"appOrigin": "https://app.example.test", "locationId": "loc", "url": PLAN["url"],
          "host": "site.example.test", "path": "/text-test", "funnelPath": "/own-path", "funnelFolderId": "folder",
          "funnelId": "funnel", "stepId": "step", "pageId": "page", "domainId": "domain", "evidenceRef": "observed"}
BINDINGS = {key: RECIPE[key] for key in ("funnelFolderId", "funnelId", "stepId", "pageId")}


def workflow_ids(value):
    """Every workflow_id held anywhere in a record."""
    if isinstance(value, dict):
        return ([value["workflow_id"]] if "workflow_id" in value else []) + workflow_ids(list(value.values()))
    return [found for item in value for found in workflow_ids(item)] if isinstance(value, list) else []


FORBIDDEN = {
    "uuid": r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
    # A digit followed by a letter: ids and hashes mix them, names like credentialSha256 do not.
    "record id": r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*\d[A-Za-z])[A-Za-z0-9]{12,}",
    "email": r"[\w.+-]+@[\w-]+\.\w+",
    "host": r"[a-z]+://[^\s\"'$\{]|(?i:\b[a-z0-9-]+\.(com|us|io|net|app|co|org|ai|me|dev|cloud|biz|info)\b)",
    "phone": r"\+?\d[\d() -]{8,}\d",
    "token": r"(?i:bearer\s+[a-z0-9._-]{8,})|eyJ[A-Za-z0-9_-]{10,}|\b(sk|pit|ghp|xoxb)-[A-Za-z0-9-]{8,}",
    "installation ref": r"(location|installation)=",
}


def found(text):
    return sorted(name for name, pattern in FORBIDDEN.items() if re.search(pattern, text))


def client_for(plan, profile, bindings):
    """The real capture reader and graph check over an in-memory registry profile."""
    client = ManagedClient.__new__(ManagedClient)
    client.scope, client.location, client.profile = identity(plan), plan["locationId"], profile
    client.routes = profile["routes"]
    return client


def compile_sample(plan, capture=None, guard=None):
    spec = importlib.util.spec_from_file_location("template_engine", ENGINE)
    engine = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine)
    scope, external = identity(plan), "conversationResponder" in plan
    parsed = engine.parse_playbook(
        "# Test\n\ndeclares\ntools-used: escalate_to_human\n\n### Phase 1 - Help\ntools: escalate_to_human\n")
    proof = {"scope": scope, "line": plan["number"], "prefix": plan["prefix"], "formIds": [],
             "guardDominatesAssignment": True, "soleRoute": True, "captureEvidenceRef": "capture",
             "folderEvidenceRef": "folder", "workflowFolderName": plan["folder"], "workflowFolderId": "folderid",
             "buildContract": engine.write_build_contract(parsed, "fixture", "fixture.md",
                                                          ats_trigger=expected_ats_trigger(plan)),
             # Skill 44 reads the guard's {{contact.id}} merge tag as a custom field named "id".
             "dependencyManifest": {"tags": ["ats-priority-ab1u"], "custom_fields": ["id"]},
             "reference": {"schema": "ats.skill44.reference.v1", "triggerRead": "skill44-managed",
                           "locationId": "loc", "providerCompanyId": "provider", "workflowId": "reference",
                           "observedAt": int(time.time()), "trigger": skill44.TRIGGER,
                           "assignment": skill44.ASSIGNMENT, "activeValue": "active"}}
    guard = guard or {**templates.guard(plan), "connectionRef": "fixture-connection",
                      "credentialSha256": "b" * 64, "competingResponder": False, "evidenceRef": "guard"}
    profile = {"routes": templates.routes(scope, "grant", "install", "fixture-connection"),
               "workflowCapture": capture or templates.workflow(plan), "guard": guard,
               "skill44": proof, "target": {"providerCompanyId": "provider"}}
    bindings = ({"conversationResponder": "openclaw", "responderDigest": "a" * 64,
                 "workflowApi": "managed", "workflowDriver": "skill44-draft"}
                if external else {"agentId": "agent", "workflowApi": "managed", "workflowDriver": "skill44-draft"})
    with patch.dict(os.environ, {"AD_TO_TEXT_SKILL44_ROOT": str(SKILL44)}):
        return skill44.compile_draft(client_for(plan, profile, bindings), plan, bindings)


class ShippedFileTests(unittest.TestCase):
    def test_no_identifier_in_any_shipped_file(self):
        self.assertEqual(len(SHIPPED), 5)
        for path in SHIPPED:
            with self.subTest(path=path.name):
                text = path.read_text()
                self.assertEqual(found(text), [])
                self.assertNotIn("blackceo", text.lower())

    def test_scanner_catches_each_shape(self):
        for name, sample in {"uuid": "01234567-89ab-cdef-0123-456789abcdef", "record id": "Ab3dEf6hIj9kLm2n",
                             "email": "person@example.test", "host": "https://app.example.test",
                             "phone": "+1 202 555 0126", "token": "Bearer abcdefgh12345",
                             "installation ref": "skill44:location=x"}.items():
            with self.subTest(name=name):
                self.assertIn(name, found(sample))
        self.assertIn("host", found('"example.com"'))


class RouteTests(unittest.TestCase):
    def test_routes_pass_and_broken_file_is_refused(self):
        value = templates.routes(SCOPE, "grant", "install", "connection")
        self.assertEqual(len(value["operations"]), 15)
        for damage in (lambda v: v["operations"].pop("workflowApi.create"),
                       lambda v: v["operations"]["agentApi.create"].update(permitted=False),
                       lambda v: v["operations"]["agentApi.read"].update(schemaRef=""),
                       lambda v: v.update(workflowDriver="other")):
            broken = templates._load("routes")
            damage(broken)
            with patch.object(templates, "_load", return_value=broken), self.assertRaises(InstallationBlocked):
                templates.routes(SCOPE, "grant", "install", "connection")

    def test_setup_grant_is_refused(self):
        with self.assertRaises(InstallationBlocked):
            templates.routes(SCOPE, "setup-only", "install", "connection")


class WorkflowTests(unittest.TestCase):
    def test_capture_omits_what_skill44_injects_and_holds_no_fixed_sample_or_email_condition(self):
        capture = templates.workflow(PLAN)
        self.assertNotIn("trigger", capture)
        self.assertNotIn("assignment", capture["nodes"])
        self.assertEqual(capture["nodes"]["guard"]["attributes"]["webhookResponse"], {
            "data": {"decision": "claimed", "campaignId": "$ATS.CAMPAIGN_ID", "revision": "$ATS.REVISION"},
            "status": 200, "headers": {}, "isSampleRequested": True, "loading": False, "recordType": "contact"})
        self.assertNotIn("contact_detail\", \"conditionSubType", json.dumps(capture))
        conditions = capture["nodes"]["eligible"]["attributes"]["branches"][0]["segments"][0]["conditions"]
        self.assertEqual([c["conditionType"] for c in conditions], ["custom_webhook"] * 3)

    def test_no_shipped_end_step_names_a_literal_workflow(self):
        held = [ids for path in SHIPPED if path.suffix == ".json" for ids in workflow_ids(json.loads(path.read_text()))]
        self.assertEqual(held, [["$ATS.THIS_WORKFLOW"]] * 2)

    def test_a_capture_naming_another_workflow_does_not_compile(self):
        for named in (["sample"], ["$ATS.THIS_WORKFLOW", "sample"], [], "$ATS.THIS_WORKFLOW"):
            capture = templates.workflow(PLAN)
            capture["nodes"]["claimedEnd"]["attributes"]["workflow_id"] = named
            with self.subTest(named=named), self.assertRaisesRegex(InstallationBlocked, "this workflow only"):
                compile_sample(PLAN, capture=capture)

    def test_native_draft_compiles_as_shipped(self):
        templates.require_settled(templates.workflow(PLAN))
        draft = compile_sample(PLAN)
        unpinned = {**templates.guard(PLAN), "connectionRef": "fixture-connection"}
        self.assertEqual(len(compile_sample(PLAN, guard=unpinned)["templates"]), 6)
        steps = {step["type"]: step["attributes"] for step in draft["templates"]}
        self.assertEqual(len(draft["templates"]), 6)
        self.assertEqual(workflow_ids(draft["templates"]), [["$ATS.THIS_WORKFLOW"]] * 2)
        self.assertEqual(json.loads(steps["custom_webhook"]["body"]["rawData"])["revision"], 2)
        self.assertEqual(steps["custom_webhook"]["webhookResponse"]["data"],
                         {"decision": "claimed", "campaignId": "job", "revision": "2"})
        self.assertEqual(steps["add_contact_tag"]["tags"], ["ats-priority-ab1u"])
        conditions = steps["if_else"]["branches"][0]["segments"][0]["conditions"]
        self.assertEqual([c["conditionValue"] for c in conditions], ["claimed", "job", "2"])
        self.assertNotIn("${", json.dumps(draft))

    def test_only_the_skill44_route_accepts_the_end_step_marker(self):
        draft = compile_sample(PLAN)
        capture = templates.workflow(PLAN)
        capture["nodes"]["assignment"] = skill44.ASSIGNMENT
        capture["trigger"] = skill44.TRIGGER
        guard = {**templates.guard(PLAN), "connectionRef": "fixture-connection"}
        for version, managed in (("managed", True), ("v3", False)):
            route = {**capture, "version": version}
            literal = copy.deepcopy(route)
            for role in ("claimedEnd", "declinedEnd"):
                literal["nodes"][role]["attributes"]["workflow_id"] = ["own"]
            for named in ("$ATS.THIS_WORKFLOW", "own", "other"):
                steps = copy.deepcopy(draft["templates"])
                for step in steps:
                    if step["type"] == "remove_from_workflow":
                        step["attributes"]["workflow_id"] = [named]
                    if step["type"] == skill44.ASSIGNMENT["type"]:
                        step["attributes"]["status"] = "Active"  # what a route without the driver saves
                graph = skill44.definition(steps, draft["trigger"], draft["allowMultiple"])
                with self.subTest(version=version, named=named):
                    with self.assertRaisesRegex(InstallationBlocked, "Unknown value"):
                        verify_saved_graph(PLAN, {"agentId": "agent"}, route, guard, graph, managed=managed)
                    if named == "own":  # control: nothing else in this graph is refused
                        verify_saved_graph(PLAN, {"agentId": "agent"}, literal, guard, graph, managed=managed)

    def test_external_draft_compiles_without_waiting_for_end_steps(self):
        templates.require_settled(templates.workflow(EXTERNAL))
        self.assertEqual([s["type"] for s in compile_sample(EXTERNAL)["templates"]], ["custom_webhook", "end"])

    def test_broken_workflow_file_is_refused(self):
        for damage in (lambda v: v["semantics"].update(comparison="contains"),
                       lambda v: v["nodes"]["guard"]["attributes"].pop("url"),
                       lambda v: v["nodes"]["eligible"]["attributes"]["branches"][0]["segments"][0]["conditions"].pop(),
                       lambda v: v["nodes"]["attribute"]["attributes"].update(tags=["not-in-the-manifest"]),
                       lambda v: v.update(claimedBranch="no")):
            broken = templates._load("workflow")
            damage(broken)
            real = templates._load
            load = lambda name: copy.deepcopy(broken) if name == "workflow" else real(name)
            with patch.object(templates, "_load", load), self.assertRaises(InstallationBlocked):
                compile_sample(PLAN)

    def test_readback_accepts_an_old_number_and_a_new_text_sample_reply(self):
        from crm.routes import by_meaning
        def guard(revision):
            return {"webhookResponse": {"data": {"revision": revision}, "status": 200}}
        self.assertEqual(by_meaning("guard", guard(2), None), by_meaning("guard", guard("2"), None))
        self.assertNotEqual(by_meaning("guard", guard(3), None), by_meaning("guard", guard("2"), None))

    def test_guard_constants_pass_the_preflight_guard_check(self):
        for plan in (PLAN, EXTERNAL):
            plan = {**plan, "goal": "guide", "goalFields": {}, "owner": "owner", "backupOwner": "backup"}
            guard = {**templates.guard(plan), "connectionRef": "fixture", "competingResponder": False,
                     "evidenceRef": "guard"}
            target = {"providerCompanyId": "provider", "url": plan["url"], "owner": "owner",
                      "backupOwner": "backup", "goal": "other"}
            client = client_for(plan, {"routes": {"installationId": "install", "workflowApi": "managed",
                                                  "workflowDriver": "skill44-draft"},
                                       "permissionRevision": "grant", "target": target, "guard": guard}, {})
            client.location_name = "name"
            client.api = SimpleNamespace(request=lambda *_: {"location": {
                "id": "loc", "name": "name", "companyId": "provider"}})
            # The next check after the guard is the target goal, so reaching it means the guard passed.
            with self.assertRaisesRegex(InstallationBlocked, "target setup"):
                client.preflight(plan)
            guard["runtime"] = "unknown"
            with self.assertRaisesRegex(InstallationBlocked, "sole"):
                client.preflight(plan)


def capture_of(values=RECIPE):
    """A caller's record: the shipped control part plus what only the run knows."""
    return {**templates.recipe("funnel-domain", values), "scope": SCOPE, "permissionRevision": "grant",
            "installationId": "install", "approvalRef": "approved", "approved": True, "observedAt": time.time()}


class RecipeTests(unittest.TestCase):
    def setUp(self):
        self.value = capture_of()
        self.plan = {**PLAN, "name": "Approved"}
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)
        self.client = Mock(scope=SCOPE, origin=RECIPE["appOrigin"], location="loc", location_name="name",
                           state_root=Path(self.state.name).resolve())
        self.client._section.side_effect = lambda name: {"pageOperations": {"funnel-domain": self.value}}[name]

    def test_recipe_passes_domain_checks_and_screen_step_validator(self):
        self.assertEqual(domain_capture(self.client, self.plan, BINDINGS), self.value)
        _sources(self.client, self.value)
        ui = _load_skill6()[1]
        for name in ("before", "mutation", "readback"):
            _options(self.client, ui, self.value, name)
        self.assertNotIn("${", json.dumps(self.value))

    def test_keys_not_given_stay_as_placeholders(self):
        value = templates.recipe("funnel-domain", {"funnelId": "funnel"})
        self.assertIn("${host}", json.dumps(value))
        self.assertEqual(value["settingsUrl"],
                         "${appOrigin}/v2/location/${locationId}/funnels-websites/funnels/funnel/settings")

    def test_recipe_enters_the_capture_registry(self):
        with tempfile.TemporaryDirectory() as folder:
            os.chmod(folder, 0o700)
            entry = {"section": "pageOperations", "operation": "funnel-domain", "value": self.value,
                     "approved": True, **{k: self.value[k] for k in ("approvalRef", "evidenceRef", "observedAt")}}
            directory = Path(folder).resolve()
            registry.assemble(directory, {"schema": registry.PATCH, "scope": SCOPE, "permissionRevision": "grant",
                                          "observations": [entry]})
            profile, expired = registry.profile(directory, SCOPE, "grant")
        self.assertEqual((profile["pageOperations"]["funnel-domain"], expired), (self.value, []))

    def test_broken_recipe_is_refused(self):
        ui = _load_skill6()[1]
        for name, damage in (("mutation", lambda steps: steps.pop(2)),
                             ("mutation", lambda steps: steps[1]["target"].update(value="other.example.test")),
                             ("readback", lambda steps: steps.append(steps[0] | {"action": "click"}))):
            broken = templates._load("recipes")
            damage(broken["funnel-domain"][name])
            with self.subTest(name=name), patch.object(templates, "_load", return_value=broken), \
                    self.assertRaises((InstallationBlocked, ui.Stop)):
                _options(self.client, ui, capture_of(), name)

    def test_bad_id_and_unrecorded_operation_are_refused(self):
        with self.assertRaises(InstallationBlocked):
            templates.recipe("funnel-domain", {**RECIPE, "funnelId": "../other"})
        for name in ("page-publish", "workflow-published", "workflow-draft", "handoff-active", "page-pause"):
            with self.assertRaisesRegex(InstallationBlocked, "No reviewed click recipe"):
                templates.recipe(name, RECIPE)


if __name__ == "__main__":
    unittest.main()
