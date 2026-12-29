"""The guard credential pin, and every route that reads a saved graph with the approved credential bound.

Made-up values only. No network, no CRM.
"""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from crm import managed, provider
from crm.guard_credential import without_pinned_credential
from crm.journal import InstallationBlocked, WriteRefused, digest
from crm.managed import ManagedClient
from crm.routes import require_bound_guard
from crm.template_change import verify_held
from crm.tests import test_guard_credential as base
from crm.tests import test_installed_action_scope as scoped

BOUND = {"type": "BEARER_TOKEN", "data": {"token": base.TOKEN}}


class PinSpellingTests(unittest.TestCase):
    def test_a_pin_written_any_other_way_approves_nothing(self):
        saved = base.StoredFormAndPinTests()
        saved.setUp()
        steps = saved.bound()["actions"]
        require_bound_guard(lambda: steps, lambda: {"credentialSha256": base.PIN})  # control
        for pin in (base.PIN.upper(), " " + base.PIN, base.PIN + " ", base.PIN + "\n"):
            guard = {"credentialSha256": pin}
            with self.subTest(pin=pin):
                with self.assertRaises(WriteRefused):
                    require_bound_guard(lambda: steps, lambda: guard)
                with self.assertRaises(InstallationBlocked):
                    without_pinned_credential(steps, lambda: guard)


class RevisionOnlyTextTests(unittest.TestCase):
    def test_a_number_is_read_as_text_in_the_revision_condition_only(self):
        fixture = base.screen_fixture()
        fixture.guard["scope"]["campaignId"] = fixture.plan["campaignId"] = "7"
        from crm.routes import verify_saved_graph
        from crm.skill44 import definition
        _, bindings, draft = base.compile_screen(fixture)
        graph = definition(draft["templates"], draft["trigger"], draft["allowMultiple"])

        def verify():
            return verify_saved_graph(fixture.plan, bindings, fixture.capture, fixture.guard, graph, managed=True)

        conditions = graph["actions"][1]["attributes"]["branches"][0]["segments"][0]["conditions"]
        self.assertEqual(conditions[1]["conditionValue"], "7")
        conditions[2]["conditionValue"] = 4  # the revision may come back as a number
        verify()
        conditions[1]["conditionValue"] = 7  # the campaign may not
        with self.assertRaisesRegex(InstallationBlocked, "saved eligible step differs"):
            verify()


class V3CreateTests(unittest.TestCase):
    """The official-API create with a pinned guard: no connection value, and the credential already bound."""

    def setUp(self):
        fixture = scoped.WorkflowScopeTests()
        fixture.setUp()
        self.plan, self.bindings = fixture.plan, fixture.bindings
        self.capture, self.catalog = fixture.capture, fixture.catalog
        guard = self.capture["nodes"]["guard"]
        guard["type"] = "custom_webhook"
        del guard["attributes"]["CONNECTION_REF"]
        guard["attributes"]["authorization"] = {"type": "NONE", "data": None}
        self.capture["guardBinding"]["credentialSha256"] = base.PIN
        self.catalog[("action", "custom_webhook")] = {"name": "custom_webhook", "availability": {"canAdd": True}}
        self.capture["catalogDigests"]["guard"] = digest(self.catalog[("action", "custom_webhook")])

    def compiled(self):
        return provider.compile_workflow(self.plan, self.bindings, self.capture, self.catalog)

    def test_compile_needs_no_connection_value_when_the_guard_is_pinned(self):
        self.assertNotIn("CONNECTION_REF", self.compiled()["actions"][0]["attributes"])

    def test_create_reads_the_bound_credential_back_as_the_approved_graph(self):
        saved = self.compiled()
        del saved["createFolderIfMissing"]
        saved["source"] = {"system": "ad-to-text", "workflowId": "operation-key"}
        bound = copy.deepcopy(saved)
        bound["actions"][0]["attributes"]["authorization"] = BOUND
        row = {"id": "workflow-1", "name": self.plan["name"], "folderId": "folder-id",
               "locationId": self.plan["locationId"]}
        api = SimpleNamespace(
            location=self.plan["locationId"], workflow_catalog=lambda: self.catalog,
            workflow=lambda *_: {"workflows": [row], "count": 1, "total": 1},
            workflow_definition=lambda _: {"status": "draft", "warnings": None, "definition": bound})
        state = SimpleNamespace(state={"operations": {"workflow": {}}},
                                apply=lambda name, intent, write, observe, fields: observe(None, "operation-key"))
        bridge = SimpleNamespace(workflow_capture=lambda *_: self.capture, workflow_folder=lambda *_: True,
                                 _section=lambda _: self.capture["guardBinding"])
        result = provider.ensure_workflow(api, state, self.plan, self.bindings, {"workflowApi": "v3"}, bridge)
        self.assertEqual(result["workflowDigest"], provider.workflow_digest(saved))


class BoundReadbackRouteTests(unittest.TestCase):
    """Captured handoff, publish and rollback each digest a readback that holds the bound credential."""

    def setUp(self):
        saved = base.StoredFormAndPinTests()
        saved.setUp()
        self.plan = saved.f.plan
        self.guard = saved.f.guard
        self.approved = dict(saved.graph, name=self.plan["name"])
        self.bound = dict(saved.bound(), name=self.plan["name"])
        self.wanted = provider.workflow_digest(self.approved)
        client = ManagedClient.__new__(ManagedClient)
        client.scope, client.location, client.routes = self.guard["scope"], self.plan["locationId"], {}
        client.profile = {"guard": self.guard}
        self.client = client
        self.bindings = {"workflowId": "workflow-1", "workflowFolderId": "folder-id", "workflowApi": "managed",
                         "workflowDigest": self.wanted}

    def readback(self, status):
        return lambda *_, **__: {"id": "workflow-1", "workflowFolderId": "folder-id", "status": status,
                                 "definition": copy.deepcopy(self.bound)}

    def test_captured_handoff(self):
        with patch.object(managed, "run_capture", self.readback("draft")), \
                patch.object(ManagedClient, "check_workflow_graph", return_value=({}, {})):
            receipt = self.client._workflow_handoff(self.plan, self.bindings, "key")
        self.assertEqual((receipt["id"], receipt["status"]), ("workflow-1", "draft"))

    def test_captured_publish_readback(self):
        with patch.object(managed, "run_capture", self.readback("published")):
            receipt = self.client.observe("workflow-published", self.plan, self.bindings, "key")
        self.assertEqual(receipt["status"], "published")

    def test_v3_rollback_recognises_the_paused_workflow(self):
        row = {"id": "workflow-1", "folderId": "folder-id", "name": self.plan["name"],
               "locationId": self.plan["locationId"]}
        api = SimpleNamespace(
            location=self.plan["locationId"],
            workflow=lambda *_: {"workflows": [row], "count": 1, "total": 1},
            workflow_definition=lambda _: {"workflowId": "workflow-1", "status": "draft",
                                           "definition": copy.deepcopy(self.bound)})
        bridge = SimpleNamespace(location=self.plan["locationId"], _section=lambda _: self.guard)
        verify_held(api, bridge, self.plan, dict(self.bindings, workflowApi="v3", rollbackHeldDigest="held"))


if __name__ == "__main__":
    unittest.main()
