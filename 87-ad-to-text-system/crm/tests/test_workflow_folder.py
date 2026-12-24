"""Deferred operator coverage. No CRM, live credentials, real board or workflow."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from crm.journal import InstallationBlocked, open_journal
from crm.workflow_folder import ACTION, FOLDER, authorize, directory, reconcile, request_fields


class WorkflowFolderTests(unittest.TestCase):
    def setUp(self):
        self.scope = {"tenantId": "tenant", "installationId": "install", "companyId": "business",
                      "workspaceId": "workspace", "locationId": "loc", "providerCompanyId": "agency",
                      "ownerSubject": "owner", "origin": "https://cc.example", "locationName": "Business",
                      "permissionRevision": "permission"}
        self.op = Mock()
        self.paths = SimpleNamespace(folder=lambda loc: "/workflow/" + loc)
        self.gate = Mock()
        self.degrade = Mock()
        self.degrade.is_write_disabled.return_value = False
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "journal.json"
        self.row = {"id": "folder", "name": FOLDER, "locationId": "loc", "companyId": "agency",
                    "type": "directory", "deleted": False}
        self.empty = {"rows": [], "count": 0}
        self.found = {"rows": [self.row], "count": 1}

    def operation(self, apply=True):
        with open_journal(self.path, self.scope) as journal:
            return reconcile(self.op, self.paths, self.scope, journal, self.gate, self.degrade, apply, None)

    def test_full_inventory_and_existing_directory(self):
        rows = [dict(self.row, id=str(n), name="Other " + str(n)) for n in range(100)]
        self.op.transport.request.side_effect = [{"count": 101, "rows": rows},
                                                 {"count": 101, "rows": [self.row]}]
        self.assertEqual(self.operation()["workflowFolderId"], "folder")
        self.assertIn("offset=100", self.op.transport.request.call_args.args[1])
        self.op.create_folder.assert_not_called()

    def test_ambiguous_incomplete_or_wrong_tenant(self):
        cases = [[dict(self.row, **change)] for change in ({"deleted": True}, {"type": "workflow"},
                 {"companyId": "other"}, {"locationId": "elsewhere"}, {"name": FOLDER.lower()}, {"parentId": "nested"})]
        cases += [[self.row, self.row], [self.row, dict(self.row, id="other")]]
        for rows in cases:
            self.op.transport.request.return_value = {"rows": rows, "count": len(rows)}
            with self.assertRaises(InstallationBlocked):
                directory(self.op, self.paths, self.scope)
        self.op.transport.request.return_value = {"rows": [], "count": 10}
        with self.assertRaises(InstallationBlocked):
            self.operation()
        self.op.create_folder.assert_not_called()

    def test_inspection_does_not_write_or_register(self):
        self.op.transport.request.return_value = self.empty
        fields = self.operation(False)["approvalRequest"]
        self.assertEqual((fields["kind"], fields["action"], fields["object_key"]),
                         ("automation_write", ACTION, FOLDER))
        for key in self.scope:
            self.assertNotEqual(fields["plan_sha256"], request_fields({**self.scope, key: "changed"})["plan_sha256"])
        self.gate._require_approval.assert_not_called()
        self.op.create_folder.assert_not_called()

    def test_draft_or_unrelated_approval_refused(self):
        fields = request_fields(self.scope)
        approval = {**fields, "active": True, "revoked": False, "approval_id": "demo-approval", "tenant_id": "tenant",
                    "request_id": "demo-request", "source_message_ref": "approval-request:demo-request",
                    "plan_hash": "sha256:" + fields["plan_sha256"], "approver": "owner",
                    "client_identity_ref": "owner", "verification_class": "authenticated_platform_record"}
        env = {"MISSION_CONTROL_URL": self.scope["origin"], "CAF_WRITE_ACTION": ACTION, "CAF_OBJECT_KEY": FOLDER,
               "CAF_PLAN_SHA256": fields["plan_sha256"], "CAF_APPROVAL_ID": "demo-approval",
               "CAF_ALLOWED_LOCATION_IDS": "loc"}
        for bad in ({"action": "workflow-create"}, {"approver": "wrong"}, {"tenant_id": "other"}, {"revoked": True},
                    {"active": False}, {"source_message_ref": "wrong"}, {"plan_hash": "different"}):
            self.gate._require_approval.return_value = {**approval, **bad}
            with patch.dict("os.environ", env, clear=True), self.assertRaises(InstallationBlocked):
                authorize(self.gate, self.scope, fields, None)

    @patch("crm.workflow_folder.authorize")
    def test_approved_once_and_reopen(self, approval):
        self.op.transport.request.side_effect = [self.empty, self.empty, self.found, self.found]
        self.op.create_folder.return_value = SimpleNamespace(ok=True, data={"id": "folder"})
        self.assertEqual(self.operation()["workflowFolderId"], "folder")
        self.assertEqual(self.operation(False)["workflowFolderId"], "folder")
        approval.assert_called_once()
        self.op.create_folder.assert_called_once_with(FOLDER)

    @patch("crm.workflow_folder.authorize")
    def test_uncertain_creation_never_repeated(self, approval):
        self.op.transport.request.return_value = self.empty
        self.op.create_folder.return_value = SimpleNamespace(ok=False)
        with self.assertRaises(InstallationBlocked):
            self.operation()
        self.op.transport.request.return_value = self.found
        with self.assertRaises(InstallationBlocked):
            self.operation()
        self.op.create_folder.assert_called_once_with(FOLDER)

    @patch("crm.workflow_folder.authorize")
    def test_conflicting_readback_blocks_replacement(self, approval):
        self.op.transport.request.side_effect = [self.empty, self.empty, self.found, self.empty]
        self.op.create_folder.return_value = SimpleNamespace(ok=True, data={"id": "different"})
        for _ in range(2):
            with self.assertRaises(InstallationBlocked):
                self.operation()
        self.op.create_folder.assert_called_once_with(FOLDER)
