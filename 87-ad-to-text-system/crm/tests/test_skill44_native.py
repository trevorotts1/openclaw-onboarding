"""Deferred checks for the managed Skill 44 schema. No network, credentials or CRM."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from crm.journal import InstallationBlocked
from crm.skill44 import ASSIGNMENT, TRIGGER, bind_reference, render


class Skill44NativeTests(unittest.TestCase):
    def setUp(self):
        self.ref = {"schema": "ats.skill44.reference.v1", "workflowId": "reference",
                    "triggerRead": "skill44-managed", "providerCompanyId": "provider",
                    "locationId": "location", "observedAt": 100,
                    "trigger": copy.deepcopy(TRIGGER), "assignment": copy.deepcopy(ASSIGNMENT),
                    "activeValue": "active"}
        self.plan = {"locationId": "location", "folder": "folder", "prefix": "ABCD-", "number": "line"}
        sections = {"target": {"providerCompanyId": "provider"},
                    "skill44": {"reference": self.ref, "scope": self.plan, "line": "line", "prefix": "ABCD-",
                                "formIds": [], "guardDominatesAssignment": True, "soleRoute": True,
                                "captureEvidenceRef": "capture", "folderEvidenceRef": "folder",
                                "workflowFolderId": "folder-id", "workflowFolderName": "folder"}}
        self.client = SimpleNamespace(scope=self.plan, location="location", _section=sections.__getitem__)
        self.capture = {"schema": "ats.ghl.workflow-capture.v1", "locationId": "location",
                        "version": "managed", "nodes": {}}

    @patch("crm.skill44.time.time", return_value=105)
    def test_binds_campaign_not_example(self, _clock):
        native = bind_reference(self.client, self.plan, self.capture)
        trigger = render(native["trigger"], {"PREFIX": self.plan["prefix"]})
        self.assertEqual(trigger["type"], "customer_reply")
        sms, body = trigger["conditions"]
        self.assertEqual((sms["field"], sms["operator"], sms["value"]), ("message.type", "==", 2))
        self.assertEqual((body["field"], body["operator"], body["value"]),
                         ("message.body", "string-contains-any-of", ["ABCD-"]))
        node = render(native["nodes"]["assignment"], {"AGENT_ID": "bound", "ACTIVE": "active"})
        self.assertEqual(node["attributes"]["assignedEmployeeId"], "bound")
        self.assertEqual(node["attributes"]["status"], "active")
        self.assertEqual(TRIGGER["conditions"][1]["value"], ["$ATS.PREFIX"])

    @patch("crm.skill44.time.time", return_value=105)
    def test_unapproved_trigger_or_location_refused(self, _clock):
        for field in ("providerCompanyId", "locationId", "triggerRead", "activeValue"):
            with patch.dict(self.ref, {field: "other"}), self.assertRaises(InstallationBlocked):
                bind_reference(self.client, self.plan, self.capture)
        self.ref["trigger"]["conditions"][0]["value"] = 1
        with self.assertRaises(InstallationBlocked):
            bind_reference(self.client, self.plan, self.capture)

    @patch("crm.skill44.time.time", return_value=86501)
    def test_expired_reference_refused(self, _clock):
        with self.assertRaises(InstallationBlocked):
            bind_reference(self.client, self.plan, self.capture)


class ApprovalReaderTests(unittest.TestCase):
    def test_canonical_draft_settings_and_exact_campaign(self):
        from crm.approval import draft_packet, draft_settings, live_reader
        from crm.skill44 import compile_draft
        scope = dict(companyId="org", workspaceId="desk", locationId="loc", campaignId="job", revision=1)
        plan = dict(scope, name="Synthetic draft")
        for changed in (dict(scope, revision=True), dict(scope, campaignId="other"), {"locationId": "loc"}):
            with self.assertRaises(InstallationBlocked):
                compile_draft(SimpleNamespace(scope=changed), plan, {})
        packet = draft_packet("loc", {"scope": scope, "draft": {"name": plan["name"]}})
        self.assertEqual(draft_settings(plan, packet)["CAF_DRAFT_ONLY"], "true")
        for change in (lambda p: p["operatorSettings"].pop("CAF_DRAFT_ONLY"),
                       lambda p: p["operatorSettings"].update(CAF_DRAFT_ONLY="false"),
                       lambda p: p["operatorSettings"].update(CAF_ALLOWED_LOCATION_IDS="other"),
                       lambda p: p["approval"].update(scope="{}"),
                       lambda p: p["intent"]["scope"].update(revision=2)):
            damaged = copy.deepcopy(packet)
            change(damaged)
            with patch("crm.approval.HTTPServer") as server, self.assertRaises(InstallationBlocked):
                with live_reader(plan, damaged, "fixture-approval"):
                    self.fail("Unexpected live bridge")
            server.assert_not_called()

    def test_exact_live_record_required(self):
        from crm.approval import decision
        from crm.journal import digest
        from unittest.mock import Mock
        plan = {"runId": "run", "fence": "lease", "locationId": "loc", "name": "object"}
        intent = {"draft": {"name": "object"}}
        row = {"approval_id": "demo-approval", "kind": "automation_write", "active": True,
               "revoked": False, "action": "workflow-create", "tenant_id": "org",
               "object_key": "object", "location_id": "loc", "plan_sha256": digest(intent)}
        post = Mock(return_value={"status": "pending"})
        with patch.dict("sys.modules", {"connection": SimpleNamespace(post=post)}), \
                patch.dict("os.environ", {"AD_TO_TEXT_TENANT_ID": "org"}, clear=True):
            self.assertIsNone(decision(plan, intent))
            self.assertEqual(post.call_args.args[0], "workflow-approval")
            self.assertIs(post.call_args.kwargs["signed"], True)
            with self.assertRaises(InstallationBlocked):
                decision(plan, intent, row["approval_id"])
            post.return_value = {"status": "approved", "approval": row}
            self.assertEqual(decision(plan, intent, row["approval_id"]), row)
            for changes in ({"active": False}, {"revoked": True}, {"action": "publish"},
                            {"location_id": "elsewhere"}, {"tenant_id": "wrong"},
                            {"plan_sha256": "wrong"}, {"object_key": "other"},
                            {"approval_id": "different-record"}):
                post.return_value = {"status": "approved", "approval": {**row, **changes}}
                with self.assertRaises(InstallationBlocked):
                    decision(plan, intent, row["approval_id"])
            for status in ("changes_requested", "expired", "unknown"):
                post.return_value = {"status": status, "approval": row}
                with self.assertRaises(InstallationBlocked):
                    decision(plan, intent)
