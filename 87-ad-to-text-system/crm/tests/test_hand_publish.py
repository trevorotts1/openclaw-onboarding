"""Publishing the workflow by hand, then Retry build: the only way an automation gets published today.

The journal, the two install steps, the managed readbacks, Workflow.create, the saved-graph walk and the
reply safety check are real. The provider, the capture builder and the Skill 44 dependency report are fakes.
"""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import crm
from crm.journal import InstallationBlocked, Journal, digest
from crm.tests import test_skill44_native as native

SAFE = {"eligibilityBeforeAssignment": True, "singleResponder": True, "parallelRouteCount": 0,
        "openingMode": "assignment-owned"}
NO_RECORD = "Missing independently readable scoped capture for workflow-published"
UNSAFE = "reply safety check could not be confirmed"


class HandPublishTests(unittest.TestCase):
    def setUp(self):
        self.fixture = f = native.ScreenBoundCredentialTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.plan = dict(f.plan, publish=True)
        for key in crm.IDENTITY:
            self.plan.setdefault(key, "x-" + key)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "journal.json"
        self.base = {"workflowId": "saved", "workflowApi": "managed", "workflowDriver": "skill44-draft",
                     "workflowFolderId": "folder-id", "workflowDigest": digest(f.wanted), "agentId": "agent"}
        self.unbound = native.advanced(f.draft["templates"])  # the guard step as the build saves it: no key

    def published(self, templates):
        """What the CRM shows after a person presses Publish."""
        provider = self.fixture.linked(templates, active=True)
        provider.row["status"] = "published"
        return provider

    def journal(self):
        state = json.loads(self.path.read_text()) if self.path.exists() else {"scope": {}, "operations": {}}
        return Journal(self.path, state)

    def operations(self):
        return {name: entry["state"] for name, entry in self.journal().state["operations"].items()}

    def install(self, provider):
        """The two journaled install steps that matter: workflow handoff, then publish."""
        client, reader = self.fixture.managed(provider)
        source = self.fixture.client
        capture = dict(source._section("workflowCapture"), guardBinding=source._section("guard"),
                       driver="skill44-draft")
        client.profile["nativeOperations"] = {}  # no workflow-published record: nothing can click Publish
        client.profile["skill44"] = {
            "scope": client.scope, "prefix": self.plan.get("prefix"), "line": self.plan.get("number"),
            "formIds": [], "guardDominatesAssignment": True, "soleRoute": True, "captureEvidenceRef": "c",
            "folderEvidenceRef": "f", "workflowFolderId": "folder-id",
            "workflowFolderName": self.plan.get("folder"), "reference": {"version": 1}}
        client.workflow_capture = lambda *_: capture

        def graph(plan, bindings, definition, **_):
            crm.routes.verify_saved_graph(plan, bindings, capture, source._section("guard"), definition,
                                          managed=True)
            return {"verdict": "PASS"}, {"verdict": "PASS"}

        client.check_workflow_graph = graph
        bindings, journal = dict(self.base), self.journal()
        with reader, patch("crm.require_fence"):
            receipt = crm._operation(journal, client, "workflow-handoff", self.plan, bindings, SAFE,
                                     ("skill44Receipt",))
            bindings["skill44Receipt"] = receipt["skill44Receipt"]
            return crm._set_workflow(journal, None, client, self.plan, bindings, True, "managed")

    def rebuild_workflow(self, provider):
        """Retry build: the real Workflow.create() over the journal the earlier run left."""
        f = self.fixture
        reader = native.driver(provider, f.client)
        reader.location = self.plan["locationId"]
        reader.degrade = SimpleNamespace(is_write_disabled=lambda: False)
        reader.gate = SimpleNamespace(check_write=lambda *_, **__: None, SafetyRefused=RuntimeError)
        reader.snapshots = SimpleNamespace(capture_payload=lambda *_: None)
        reader.contract = SimpleNamespace(save_steps_body=None, trigger_link_body=None)
        operations = self.journal().state["operations"]
        operations["workflow"] = {"fingerprint": digest({"draft": f.draft}), "id": "saved", "state": "observed"}
        env = {"CAF_DATA_DIR": str(self.path.parent), "CAF_DRY_RUN": "",
               "AD_TO_TEXT_SKILL44_ROOT": str(native.SKILL44)}
        with patch.dict(os.environ, env), \
                patch("crm.skill44.operator_input", return_value={"intent": {"draft": f.draft}}), \
                patch("crm.skill44.require_fence"), patch("crm.principal_binding.check_environment"), \
                patch("crm.workflow_inventory.bounded_inventory",
                      return_value=[{"id": "saved", "name": f.draft["name"]}]), \
                patch("crm.approval.draft_settings"), patch("crm.approval.request_draft", return_value="ok"), \
                patch("crm.approval.live_reader", return_value=nullcontext()), patch("crm.journal.write_json"), \
                patch("crm.skill44.read_reference", return_value={"version": 1}):
            journal = Journal(self.path.with_name("retry.json"), {"scope": {}, "operations": operations})
            return reader.create(f.plan, f.bindings, journal)["id"]

    def stop_with_key(self):
        with self.assertRaisesRegex(InstallationBlocked, NO_RECORD):
            self.install(self.fixture.linked(self.fixture.bound()))

    def stop_without_key(self):
        with self.assertRaisesRegex(InstallationBlocked, UNSAFE):
            self.install(self.fixture.linked(self.unbound))

    # -- the key was bound before the build stopped ------------------------

    def test_a1_first_build_stops_at_publish_and_keeps_the_intent(self):
        self.stop_with_key()
        self.assertEqual(self.operations(), {"workflow-handoff": "observed", "workflow-published": "intent"})

    def test_a2_retry_before_anyone_publishes_is_refused(self):
        self.stop_with_key()
        with self.assertRaisesRegex(InstallationBlocked, "earlier write still needs reconciliation"):
            self.install(self.fixture.linked(self.fixture.bound()))

    def test_a3_retry_accepts_the_workflow_published_by_hand(self):
        self.stop_with_key()
        self.assertEqual(self.rebuild_workflow(self.published(self.fixture.bound())), "saved")
        self.assertEqual(self.rebuild_workflow(self.fixture.linked(self.fixture.bound())), "saved")  # still draft

    def test_a4_retry_records_the_hand_publish(self):
        self.stop_with_key()
        self.assertEqual(self.install(self.published(self.fixture.bound()))["status"], "published")
        self.assertEqual(self.operations()["workflow-published"], "observed")

    # -- the key was not bound ----------------------------------------------

    def test_b1_build_without_the_key_publishes_nothing_and_keeps_no_intent(self):
        self.stop_without_key()
        self.assertEqual(self.operations(), {"workflow-handoff": "observed"})

    def test_b2_binding_and_publishing_together_is_refused_on_retry(self):
        self.stop_without_key()
        with self.assertRaisesRegex(InstallationBlocked, "unexpected active campaign"):
            self.rebuild_workflow(self.published(self.fixture.bound()))

    def test_b3_binding_and_leaving_a_draft_is_accepted_on_retry(self):
        self.stop_without_key()
        self.assertEqual(self.rebuild_workflow(self.fixture.linked(self.fixture.bound())), "saved")

    # -- reply safety after a hand publish ----------------------------------

    def test_c_publish_by_hand_without_the_key_is_refused(self):
        self.stop_with_key()
        with self.assertRaisesRegex(InstallationBlocked, UNSAFE):
            self.install(self.published(self.unbound))

    def test_d_publish_by_hand_with_a_changed_step_is_refused(self):
        self.stop_with_key()
        changed = self.fixture.bound()
        changed[0]["attributes"]["url"] = "https://changed.invalid/x"
        with self.assertRaisesRegex(InstallationBlocked, "could not reconcile the complete installed workflow graph"):
            self.install(self.published(changed))


if __name__ == "__main__":
    unittest.main()
