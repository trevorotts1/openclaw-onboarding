"""Template-only edits. Provider and native UI boundaries are in memory."""
from contextlib import contextmanager
from copy import deepcopy
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import crm
from crm.journal import Journal, InstallationBlocked, digest
from crm.plan import identity, install_plan
from crm.provider import native_agent_body, compile_workflow, workflow_digest
from crm.routes import verify_saved_graph
from crm.tests import test_draft_agent_reuse as base, test_installed_action_scope as scoped


def capture(plan):
    fixture = scoped.WorkflowScopeTests()
    fixture.setUp()
    row = fixture.capture
    row.update(scope=identity(plan), locationId=plan["locationId"])
    row["guardBinding"].update(scope=identity(plan))
    return row, fixture.catalog


class Boundary(base._Api):
    def __init__(self, plan, current):
        super().__init__(plan["locationId"], "off")
        self.current, self.status, self.writes = current, "draft", 0
        self.owner = self.location
        self.catalog = capture(plan)[1]

    def workflow_catalog(self):
        return self.catalog

    def workflow(self, method, path, body=None, **kwargs):
        if (method, path) != ("POST", "/workflows/search"):
            raise AssertionError("unexpected allocation")
        return {"count": 1, "total": 1, "workflows": [{
            "id": "workflow-one", "folderId": "folder-one",
            "name": self.current["name"], "locationId": self.owner}]}

    def workflow_definition(self, identifier):
        if identifier != "workflow-one":
            raise AssertionError("foreign workflow")
        return {"workflowId": identifier, "definition": self.current,
                "status": self.status, "locationId": self.location}


class TemplateTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.journal = Path(directory.name) / "journal.json"
        env = patch.dict(os.environ, {"AD_TO_TEXT_GUARD_URL": "https://private.example.test/v1/guard"})
        env.start()
        self.addCleanup(env.stop)
        first = base._job({})
        first["revision"] = 1
        first["answers"]["style"] = "1"
        old = install_plan(first, '<section class="one">Text Me Now</section>')
        bridge = self.bridge = base._Bridge("off")
        agent = native_agent_body(old, bridge.preflight(old))
        settings = bridge.agent_action_capture(old, None)
        responder = digest([old[k] for k in ("companyId", "workspaceId", "locationId", "campaignId")] + [
            {k: v for k, v in agent.items() if k != "name"}, settings["actions"], settings["workingHours"],
            old["owner"], old["backupOwner"]])
        binding = {"agentId": "prior-agent", "agentName": old["name"], "responderDigest": responder}
        original = compile_workflow(old, binding, *capture(old))
        original.pop("createFolderIfMissing")
        original["source"] = {"system": "ad-to-text", "workflowId": "operation-key"}
        before = dict(workflowId="workflow-one", workflowDigest=workflow_digest(original))
        binding.update(before, workflowFolderId="folder-one", workflowApi="v3", templateSourceRevision=1)
        self.job = base._job(binding)
        self.job["answers"]["style"] = "2"
        self.fragment = '<section class="two">Text Me Now</section>'
        plan = install_plan(self.job, self.fragment)
        self.api = Boundary(plan, original)
        self.next = compile_workflow(plan, binding, *capture(plan))
        self.next.pop("createFolderIfMissing")
        self.approval = {"scope": identity(plan), "approvalRef": "edit-one",
                         "transition": dict(before, revision=1, workflowFolderId="folder-one",
                                            nextGraph=digest(self.next))}
        self.next["source"] = original["source"]
        bridge.scope, bridge.location = identity(plan), plan["locationId"]
        bridge._section = lambda key: {"nativeOperations": {"workflow-revise": self.approval}}[key]
        bridge.workflow_capture = lambda p, b: capture(p)[0]
        bridge.check_workflow_graph = lambda p, b, g, **kw: verify_saved_graph(
            p, b, capture(p)[0], capture(p)[0]["guardBinding"], g, managed=False)
        self.state = Journal(self.journal, {"scope": bridge.scope, "operations": {}})

    def change(self, *, lose_ack=False, stale=False):
        @contextmanager
        def opened(path, scope):
            yield self.state

        def update(client, name, plan, values, *, mutate):
            self.assertEqual(name, "workflow-revise")
            self.assertEqual(values["workflowId"], "workflow-one")
            self.assertTrue(mutate)
            self.api.writes += 1
            if not stale:
                self.api.current = deepcopy(self.next)
            if lose_ack:
                raise TimeoutError("lost acknowledgement")
        with patch("crm.HighLevel", return_value=self.api), patch("crm.managed_client", return_value=self.bridge), \
                patch("crm._require_native_install_responder"), patch("crm.open_journal", side_effect=opened), \
                patch("crm.draft_page", return_value={"pageId": "page-two"}), \
                patch("crm.campaign_media_folder", return_value="media-one"), \
                patch("crm.captured_working_hours", side_effect=lambda v: v["workingHours"]), \
                patch("crm.captured.run_capture", side_effect=update), \
                patch("crm.ensure_agent", side_effect=AssertionError("unexpected agent allocation")):
            return crm.install(self.job, self.fragment, self.journal, lambda *_: None)

    def test_one_revision_no_extra_allocation(self):
        result = self.change()
        self.assertEqual(result["workflowId"], "workflow-one")
        self.assertEqual(result["agentId"], "prior-agent")
        self.assertEqual(result["workflowDigest"], workflow_digest(self.next))
        self.assertFalse(result["published"])
        self.assertEqual(self.api.writes, 1)

    def test_deny_active_foreign_or_changed_prior(self):
        for obj, name, value in ((self.api, "status", "published"), (self.api, "owner", "foreign")):
            with patch.object(obj, name, value), self.assertRaises(InstallationBlocked):
                self.change()
        with patch.dict(self.job["bindings"], responderDigest="changed"), self.assertRaises(InstallationBlocked):
            self.change()
        with patch.dict(self.approval, approvalRef=""), self.assertRaises(InstallationBlocked):
            self.change()
        with patch.dict(self.api.current, edges=[]), self.assertRaises(InstallationBlocked):
            self.change()
        self.assertEqual(self.api.writes, 0)

    def test_official_api_readback_is_unbound_before_any_check(self):
        with patch("crm.template_change.approved_form", side_effect=lambda definition, _: definition) as form:
            self.change()
        form.assert_called_with(self.api.current, self.bridge)

    def test_lost_ack_reconciles_without_rewrite(self):
        with self.assertRaisesRegex(InstallationBlocked, 'TimeoutError'):
            self.change(lose_ack=True)
        self.assertEqual(self.change()["workflowDigest"], workflow_digest(self.next))
        self.assertEqual(self.api.writes, 1)

    def test_no_replay_of_ambiguous_update(self):
        for _ in range(2):
            with self.assertRaises(InstallationBlocked):
                self.change(stale=True)
        self.assertEqual(self.api.writes, 1)
        self.assertEqual(self.api.status, "draft")

    def test_managed_draft_targets_the_existing_workflow(self):
        from crm import skill44
        from crm.template_change import revise
        from contextlib import nullcontext
        from unittest.mock import Mock
        api, bridge, prior = self.api, self.bridge, self.job["bindings"]
        prior.update(workflowApi="managed", workflowDriver="skill44-draft")
        bridge.routes.update(workflowApi="managed", workflowDriver="skill44-draft")
        plan = install_plan(self.job, self.fragment)
        row = capture(plan)[0]
        row.update(version="managed", driver="skill44-draft", trigger=skill44.TRIGGER)
        row["nodes"]["assignment"] = skill44.ASSIGNMENT
        bridge._section = lambda key: {"nativeOperations": {"workflow-revise": self.approval},
                                       "skill44": {"workflowFolderId": "folder-one"}}[key]
        bridge.workflow_capture = lambda p,b: row
        bridge.check_workflow_graph = lambda p,b,g,**kw: verify_saved_graph(
            p,b,row,row["guardBinding"],g,managed=True)
        bindings = {"agentId": prior["agentId"], "responderDigest": prior["responderDigest"],
                    "translationReceipt": "fixture"}
        draft = skill44.compile_draft(bridge, plan, bindings)
        graph = dict(skill44.definition(draft["templates"], draft["trigger"], draft["allowMultiple"]),
                     name=draft["name"], folderId=draft["folderId"], targetActionId=draft["templates"][0]["id"])
        self.approval["transition"]["nextGraph"] = digest(graph)
        driver = Mock()
        driver.observed.side_effect = lambda identifier: {"id": identifier, "status": "draft",
            "workflowFolderId": "folder-one", "definition": api.current}
        driver.degrade.is_write_disabled.return_value = False
        driver.locks.WriteLock.return_value = nullcontext()

        def change(*args, **kwargs):
            api.current = deepcopy(graph)

        with patch("crm.skill44.Workflow", return_value=driver), patch("crm.principal_binding.check_environment"), \
                patch("crm.approval.request_draft", return_value="approved-one") as request, \
                patch("crm.approval.decision") as verify, patch("crm.captured.run_capture", side_effect=change):
            result = revise(api, self.state, plan, bindings, bridge, prior)
            self.assertEqual(result["id"], prior["workflowId"])
            approved = request.call_args.args[1]["intent"]
            self.assertEqual(approved["revisionOf"]["workflowId"], prior["workflowId"])
            verify.assert_called_once_with(plan, approved, "approved-one")
            self.assertEqual(result["workflowDigest"], workflow_digest(graph))

    def test_rollback_of_revised_workflow_only_accepts_known_paused_digests(self):
        from crm.template_change import verify_held
        plan = install_plan(self.job, self.fragment)
        bindings = dict(self.job["bindings"], rollbackHeldDigest=workflow_digest(self.next))
        verify_held(self.api, self.bridge, plan, bindings)
        self.api.current = deepcopy(self.next)
        verify_held(self.api, self.bridge, plan, bindings)
        with patch.object(self.api, "status", "published"), self.assertRaises(InstallationBlocked):
            verify_held(self.api, self.bridge, plan, bindings)
        with patch.dict(self.api.current, edges=[]), self.assertRaises(InstallationBlocked):
            verify_held(self.api, self.bridge, plan, bindings)

    def test_update_approval_has_its_own_action_and_target(self):
        from types import SimpleNamespace
        from crm.approval import decision
        plan = {"runId": "run", "fence": 1, "locationId": "one", "name": "new draft"}
        intent = {"revisionOf": {"workflowId": "workflow-one"}}
        row = dict(active=True, revoked=False, action="workflow-update", kind="automation_write",
                   object_key="workflow-one", location_id="one", tenant_id="fixture",
                   plan_sha256=digest(intent), approval_id="approved-one")
        connection = SimpleNamespace(post=lambda *a, **kw: {"status": "approved", "approval": row})
        with patch.dict("sys.modules", connection=connection), patch.dict(os.environ, AD_TO_TEXT_TENANT_ID="fixture"):
            self.assertEqual(decision(plan, intent, "approved-one"), row)
            for changes in ({"action": "workflow-create"}, {"object_key": "other"}, {"location_id": "elsewhere"},
                            {"plan_sha256": "other"}, {"revoked": True}):
                with patch.dict(row, changes), self.assertRaises(InstallationBlocked):
                    decision(plan, intent, "approved-one")
