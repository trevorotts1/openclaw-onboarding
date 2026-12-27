"""Isolated regression for installed action and workflow agent/location scope."""
import copy
import unittest
from unittest.mock import Mock

from crm import provider
from crm.journal import InstallationBlocked, digest
from crm.managed import ManagedClient
from crm.routes import verify_saved_graph, workflow_values
from crm.skill44 import ASSIGNMENT, render

_OMIT = object()


def hours():
    return {"enabled": True, "channels": ["SMS"], "timezoneMode": "business",
            "schedule": {day: {"enabled": False, "slots": []} for day in
                         ("mon", "tue", "wed", "thu", "fri", "sat", "sun")},
            "continueConversations": {"enabled": False,
                "inactivityTimeout": {"value": 15, "unit": "minutes"}},
            "offHoursAutoReply": {"enabled": False, "message": ""},
            "followUp": {"enabled": False, "message": "Follow-up disabled."}}


def capture():
    return {"schema": "ats.ghl.actions-capture.v1", "locationId": "location", "revision": 1,
            "goal": "guide", "translationReceipt": "reviewed", "workingHours": hours(),
            "actions": [{"name": "ZHC ATS Stop", "type": "stopBot", "details": {"safe": True}},
                        {"name": "ZHC ATS Handoff", "type": "humanHandOver", "details": {"safe": True}}]}


class Api:
    location = "location"
    def __init__(self, extra=None, omit=()):
        self.actions = []
        self.extra = extra or {}
        self.omit = set(omit)
    def request(self, method, path, body=None, version=None):
        if path.endswith("/actions"):
            if method == "GET":
                return {"success": True, "data": copy.deepcopy(self.actions)}
            item = {**copy.deepcopy(body), "id": "action-" + str(len(self.actions)),
                    "agentId": "agent", **self.extra}
            for key in self.omit:
                item.pop(key, None)
            self.actions.append(item)
            return {"success": True, "data": copy.deepcopy(item)}
        if "/actions/" in path:
            return {"success": True,
                    "data": copy.deepcopy(next(a for a in self.actions if a["id"] == path.rsplit("/", 1)[1]))}
        if path.endswith("/working-hours"):
            if method == "GET":
                from crm.highlevel import ProviderRejected
                if not hasattr(self, "hours"):
                    raise ProviderRejected("read", 404)
                return {"success": True, "data": copy.deepcopy(self.hours)}
            self.hours = copy.deepcopy(body)
            return {"success": True, "data": {}}
        raise AssertionError("unexpected provider request")


class State:
    def apply(self, name, intent, write, observe, fields, known_id=None):
        value = observe(known_id, "fixture")
        if value is None:
            result_id = write("fixture")
            value = observe(result_id, "fixture")
        return value


def bridge():
    b = Mock()
    b.agent_action_capture.return_value = capture()
    b.validate_agent_actions.return_value = True
    b.agent_settings.return_value = {"runtime": "native_ghl", "workingHoursVerified": True,
                                     "nonPrimary": True, "mode": "off"}
    return b


def install(api):
    return provider.attach_agent_actions(api, State(), {"goal": "guide", "revision": 1},
                                         "agent", {}, bridge())


class ActionScopeTests(unittest.TestCase):
    def test_goal_action_missing_or_unbound_is_refused_before_activation(self):
        client = ManagedClient.__new__(ManagedClient)
        handoff = {"type": "humanHandOver", "details": {"owner": "primary"}}
        for goal, kind, field, path in (("book", "appointmentBooking", "calendarId", "calendarPath"),
                                        ("qualify", "updateContactField", "crmField", "fieldPath")):
            plan = {"goal": goal, "owner": "primary", "backupOwner": "backup", "goalFields": {field: "target"}}
            actions = [handoff, {"type": kind, "details": {field: "target"}}]
            binding = {"owner": "primary", "backupOwner": "backup", "ownerPath": ["owner"],
                       "goalFieldsDigest": digest(plan["goalFields"]), "evidenceRef": "verified",
                       "calendarId": "target", path: [field]}
            client.profile = {"agentActionCapture": {"actionBindings": binding}}
            ready = {"calendar": {"id": "target"}} if goal == "book" else {}
            with self.subTest(goal=goal):
                binding["payloadDigest"] = digest(actions)
                self.assertTrue(client.validate_agent_actions(plan, ready, actions))
                if goal == "book":
                    for missing in ({}, {"calendar": None}, {"calendar": {}}):
                        self.assertFalse(client.validate_agent_actions(plan, missing, actions))
            for incomplete in ([handoff], [handoff, {"type": kind}]):
                with self.subTest(goal=goal, incomplete=incomplete):
                    binding["payloadDigest"] = digest(incomplete)
                    self.assertFalse(client.validate_agent_actions(plan, ready, incomplete))

    def test_action_readback_accepts_matching_scope_and_omitted_optional_fields(self):
        install(Api())
        install(Api({"locationId": "location"}))
        for omit in (("agentId",), ("locationId",), ("agentId", "locationId")):
            with self.subTest(omit=omit):
                install(Api(omit=omit))

    def test_action_readback_rejects_other_scope_or_unbound_agent(self):
        for extra in ({"locationId": "other-location"}, {"locationId": None},
                      {"agentId": "other-agent"}, {"agentId": None}):
            with self.subTest(extra=extra), self.assertRaises(InstallationBlocked):
                install(Api(extra))

    def test_unbound_operator_translation_stops_before_workflow_compilation(self):
        from crm.skill44 import operator_input
        client = bridge()
        for observed in (None, {}, {"translationReceipt": "other"}):
            client.agent_action_capture.return_value = observed
            with self.subTest(observed=observed), self.assertRaisesRegex(InstallationBlocked, "unbound agent translation"):
                operator_input(client, {}, {"agentId": "test-agent", "translationReceipt": "reviewed"})

    def test_native_translation_receipt_must_be_a_nonblank_string(self):
        b = bridge()
        for bad in (" ", 7, None):
            captured = capture()
            captured["translationReceipt"] = bad
            b.agent_action_capture.return_value = captured
            with self.subTest(receipt=bad), self.assertRaises(InstallationBlocked):
                provider.attach_agent_actions(
                    Api(), State(), {"goal": "guide", "revision": 1}, "agent", {}, b)
        captured = capture()
        captured["translationReceipt"] = "reviewed"
        b.agent_action_capture.return_value = captured
        result = provider.attach_agent_actions(
            Api(), State(), {"goal": "guide", "revision": 1}, "agent", {}, b)
        self.assertEqual(result["translationReceipt"], "reviewed")


class WorkflowScopeTests(unittest.TestCase):
    def setUp(self):
        from crm.tests import test_production
        f = test_production.ClaimGraphTests()
        f.setUp()
        self.plan = {**f.plan, "name": "Synthetic workflow", "folder": "ZHC Ad to Text",
                     "reentry": "once-per-campaign"}
        self.bindings = dict(f.bindings)
        self.capture = copy.deepcopy(f.capture)
        self.capture.update(
            schema="ats.ghl.workflow-capture.v1", version="v3",
            locationId=self.plan["locationId"], guardCredentialSource="managed-connection",
            guardBinding=copy.deepcopy(f.guard),
            trigger={"type": "fixture-trigger", "conditions": ["$ATS.PREFIX"]})
        self.catalog = {("trigger", "fixture-trigger"):
                        {"name": "Customer Replied", "availability": {"canAdd": True}}}
        for role, node in self.capture["nodes"].items():
            self.catalog[("action", node["type"])] = {
                "name": "Update Conversation AI Bot and Status" if role == "assignment" else node["type"],
                "availability": {"canAdd": True}}
        self.capture["catalogDigests"] = {
            "trigger": digest(self.catalog[("trigger", "fixture-trigger")]),
            **{role: digest(self.catalog[("action", node["type"])])
               for role, node in self.capture["nodes"].items()}}

    def install(self, row_extra=None, definition_extra=None):
        plan, capture, catalog = self.plan, self.capture, self.catalog

        def merge(base, changes):
            out = dict(base)
            for key, value in (changes or {}).items():
                if value is _OMIT:
                    out.pop(key, None)
                else:
                    out[key] = value
            return out

        class WorkflowApi:
            location = plan["locationId"]
            def __init__(self):
                self.definition = None
            def workflow_catalog(self):
                return catalog
            def workflow(self, method, path, body=None, **query):
                if (method, path) != ("POST", "/workflows/search"):
                    raise AssertionError("unexpected workflow request")
                row = merge({"id": "workflow-1", "name": plan["name"], "folderId": "folder-id",
                             "locationId": plan["locationId"]}, row_extra)
                return {"workflows": [row], "count": 1, "total": 1}
            def workflow_definition(self, identifier):
                if identifier != "workflow-1":
                    raise AssertionError("unexpected workflow identifier")
                return merge(self.definition, definition_extra)

        class WorkflowState:
            def apply(self, name, intent, write, observe, fields, known_id=None):
                saved = {**copy.deepcopy(intent),
                         "source": {"system": "ad-to-text", "workflowId": "operation-key"}}
                saved.pop("createFolderIfMissing", None)
                api.definition = {"workflowId": "workflow-1", "status": "draft",
                                  "warnings": None, "definition": saved}
                return observe("workflow-1", "operation-key")

        api = WorkflowApi()
        bridge = Mock()
        bridge.workflow_capture.return_value = capture
        bridge.workflow_folder.return_value = True
        return provider.ensure_workflow(api, WorkflowState(), plan, self.bindings,
                                        {"workflowApi": "v3"}, bridge)

    def test_workflow_readback_accepts_matching_or_omitted_location(self):
        self.assertEqual(self.install()["id"], "workflow-1")
        self.assertEqual(self.install({"locationId": "loc"}, {"locationId": "loc"})["id"], "workflow-1")
        self.assertEqual(self.install({"locationId": _OMIT}, {"locationId": _OMIT})["id"], "workflow-1")

    def test_workflow_readback_rejects_foreign_or_explicit_null_location(self):
        for row_extra, definition_extra in (
                ({"locationId": "other-location"}, None),
                ({"locationId": None}, None),
                (None, {"locationId": "other-location"}),
                (None, {"locationId": None})):
            with self.subTest(row=row_extra, definition=definition_extra), \
                    self.assertRaises(InstallationBlocked):
                self.install(row_extra, definition_extra)


class WorkflowFolderScopeTests(unittest.TestCase):
    def check(self, row_extra=None, omit=()):
        row = {"id": "workflow-1", "folderId": "folder", "name": "Workflow",
               "locationId": "location", **(row_extra or {})}
        for key in omit:
            row.pop(key, None)
        client = ManagedClient.__new__(ManagedClient)
        client.location = "location"
        client.api = Mock()
        client.api.workflow.return_value = {"workflows": [row], "count": 1, "total": 1}
        return client.workflow_folder({"name": "Workflow"}, "folder")

    def test_folder_reopen_accepts_matching_or_omitted_location(self):
        self.assertTrue(self.check())
        self.assertTrue(self.check(omit=("locationId",)))

    def test_folder_reopen_rejects_foreign_or_explicit_null_location(self):
        for extra in ({"locationId": "other-location"}, {"locationId": None}):
            with self.subTest(extra=extra):
                self.assertFalse(self.check(extra))


class SavedWorkflowActionScopeTests(unittest.TestCase):
    def setUp(self):
        from crm.tests import test_production
        f = test_production.ClaimGraphTests()
        f.setUp()
        self.plan, self.bindings = f.plan, f.bindings
        self.guard, self.capture, self.graph = f.guard, f.capture, f.graph
        self.values = workflow_values(self.plan, self.bindings, self.guard)

    def check(self, capture, graph):
        return verify_saved_graph(self.plan, self.bindings, capture, self.guard, graph, managed=True)

    def realistic(self):
        capture, graph = copy.deepcopy(self.capture), copy.deepcopy(self.graph)
        capture["driver"] = "skill44-draft"
        values = {**self.values, "ACTIVE": "active"}
        guard_attributes = {
            "url": "$ATS.GUARD_URL", "method": "POST", "connectionRef": "$ATS.CONNECTION_REF",
            "body": {"contentType": "application/json", "rawData": "$ATS.GUARD_BODY",
                     "keyValueData": []},
            "headers": [], "authorization": {"type": "NONE", "data": None}, "saveResponse": True}
        capture["nodes"]["guard"]["attributes"] = guard_attributes
        graph["actions"][0]["attributes"] = render(guard_attributes, values)
        capture["nodes"]["assignment"]["attributes"] = copy.deepcopy(ASSIGNMENT)
        graph["actions"][3]["attributes"] = render(ASSIGNMENT, values)
        return capture, graph, values

    def test_baseline_still_passes(self):
        self.assertEqual(self.check(copy.deepcopy(self.capture), copy.deepcopy(self.graph)), "guard")

    def test_assignment_action_must_bind_the_approved_agent_id(self):
        capture, graph = copy.deepcopy(self.capture), copy.deepcopy(self.graph)
        capture["nodes"]["assignment"]["attributes"] = {
            "assignedEmployeeId": "other-agent", "status": "$ATS.ACTIVE", "note": "$ATS.AGENT_ID"}
        graph["actions"][3]["attributes"] = {
            "assignedEmployeeId": "other-agent", "status": self.values["ACTIVE"],
            "note": self.values["AGENT_ID"]}
        with self.assertRaises(InstallationBlocked):
            self.check(capture, graph)

    def test_guard_action_must_bind_the_approved_location_and_contract(self):
        capture, graph = copy.deepcopy(self.capture), copy.deepcopy(self.graph)
        bad_body = {"locationId": "other-location", "to": "x"}
        capture["nodes"]["guard"]["attributes"] = {
            "GUARD_URL": "$ATS.GUARD_URL", "GUARD_BODY": bad_body,
            "CONNECTION_REF": "$ATS.CONNECTION_REF", "note": "$ATS.GUARD_BODY"}
        graph["actions"][0]["attributes"] = {
            "GUARD_URL": self.values["GUARD_URL"], "GUARD_BODY": bad_body,
            "CONNECTION_REF": self.values["CONNECTION_REF"], "note": self.values["GUARD_BODY"]}
        with self.assertRaises(InstallationBlocked):
            self.check(capture, graph)

    def test_realistic_native_guard_and_assignment_schema_still_passes(self):
        capture, graph, _values = self.realistic()
        self.assertEqual(self.check(capture, graph), "guard")

    def test_realistic_guard_body_and_connection_must_bind_approved_scope(self):
        capture, graph, values = self.realistic()
        capture["nodes"]["guard"]["attributes"]["body"]["rawData"] = {
            **self.values["GUARD_BODY"], "locationId": "other-location"}
        graph["actions"][0]["attributes"] = render(capture["nodes"]["guard"]["attributes"], values)
        with self.assertRaises(InstallationBlocked):
            self.check(copy.deepcopy(capture), copy.deepcopy(graph))
        capture, graph, values = self.realistic()
        capture["nodes"]["guard"]["attributes"]["connectionRef"] = "other-connection"
        capture["nodes"]["guard"]["attributes"]["CONNECTION_REF"] = "$ATS.CONNECTION_REF"
        graph["actions"][0]["attributes"] = render(capture["nodes"]["guard"]["attributes"], values)
        with self.assertRaises(InstallationBlocked):
            self.check(copy.deepcopy(capture), copy.deepcopy(graph))


if __name__ == "__main__":
    unittest.main()
