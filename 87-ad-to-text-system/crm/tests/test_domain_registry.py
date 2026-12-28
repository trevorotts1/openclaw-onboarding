"""Deferred coverage for the two-stage Skill 6 draft and native domain record."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from crm.registry import PATCH, assemble, missing_inputs, profile, _review, InstallationBlocked
from crm.domain import write_intent
from crm.journal import digest
from crm.routes import supported_routes


class DomainRegistry(unittest.TestCase):
    def test_native_ids_follow_the_blank_page(self):
        name = "pageOperations/funnel-domain"
        self.assertNotIn(name, missing_inputs({},goal="guide",phase="page"))
        for phase in ("agent", "workflow", "publish"):
            self.assertIn(name,missing_inputs({},goal="guide",phase=phase))
        profile = {"pageOperations":{"funnel-domain":{"readback": ["observed"]}}}
        self.assertNotIn(name,missing_inputs(profile,goal="guide",phase="agent"))
        self.assertIn(name,missing_inputs(profile,goal="guide",phase="publish",command="resume"))
        profile["pageOperations"]["funnel-domain"]["commandRevision"] = 2
        self.assertNotIn(name,missing_inputs(profile,goal="guide",phase="publish",command="resume"))

    def test_skill44_preflight_evidence_is_required_before_page(self):
        import copy
        import time
        from crm.skill44 import TRIGGER, ASSIGNMENT
        scope = {"companyId":"company", "workspaceId":"workspace", "locationId":"location",
                 "campaignId":"campaign", "revision":1}
        proof = {"scope":scope, "line":"+12025550123", "prefix":"TEST-", "formIds":[],
                 "guardDominatesAssignment":True, "soleRoute":True, "captureEvidenceRef":"proof",
                 "folderEvidenceRef":"folder-proof", "workflowFolderName":"ZHC Ad to Text",
                 "workflowFolderId":"folder", "reference":{"schema":"ats.skill44.reference.v1",
                 "triggerRead":"skill44-managed", "locationId":"location", "providerCompanyId":"company",
                 "observedAt":time.time(), "assignment":ASSIGNMENT, "activeValue":"active",
                 "trigger":TRIGGER, "workflowId":"reference"}}
        capture = {"schema":"ats.ghl.workflow-capture.v1", "scope":scope, "locationId":"location",
                   "version":"managed", "offer":"Offer", "nodes":{role:{"type":role,"attributes":{}}
                   for role in ("guard","eligible","attribute","claimedEnd","declinedEnd")}}
        base = {"scope":scope,"target":{"providerCompanyId":"company"},
                "routes":{"workflowApi":"managed","workflowDriver":"skill44-draft"},
                "workflowCapture":capture,"skill44":proof}
        def missing(value): return missing_inputs(value, goal="guide", phase="page")
        self.assertFalse({"workflowCapture", "skill44", "workflowCapture/skill44"} & set(missing(base)))
        for section in ("workflowCapture", "skill44"):
            for invalid in (None, {}, "bad"):
                bad = copy.deepcopy(base); bad[section] = invalid
                with self.subTest(section=section, invalid=invalid): self.assertIn(section, missing(bad))
        for mutate in (
            lambda x: x["skill44"].pop("workflowFolderId"),
            lambda x: x["skill44"].update(reference="bad"),
            lambda x: x["workflowCapture"]["nodes"]["guard"].update(attributes="bad"),
            lambda x: x["skill44"].update(soleRoute=False),
            lambda x: x["skill44"]["reference"].update(observedAt=time.time()-90000),
            lambda x: x["skill44"]["reference"].update(locationId="foreign"),
            lambda x: x["workflowCapture"]["nodes"].pop("guard"),
            lambda x: x["workflowCapture"].update(scope={}),
            lambda x: x["workflowCapture"].update(offer=""),
        ):
            bad=copy.deepcopy(base); mutate(bad)
            self.assertIn("workflowCapture/skill44", missing(bad))
        for route in ({"workflowApi":"v3"},{"workflowApi":"managed"}):
            other={"routes":route}
            self.assertNotIn("workflowCapture/skill44", missing(other))
            self.assertNotIn("skill44", missing(other))

    def test_capture_replacement_cannot_reassign_the_funnel(self):
        for field in ("domainId", "host", "path", "pageId", "stepId", "funnelFolderId",
                      "funnelId", "installationId", "permissionRevision", "settingsUrl"):
            before = {field:"original"}
            old = {"section":"pageOperations","operation":"funnel-domain","observedAt":1,"value":before}
            with self.subTest(field=field),self.assertRaises(InstallationBlocked):
                _review(old,{field:"changed"},{"observedAt":2,"replacesDigest":digest(before)})

    def test_setup_never_issues_an_operational_grant(self):
        with self.assertRaisesRegex(InstallationBlocked, "Private setup"):
            supported_routes({}, {}, "setup-" + "e"*64)

    def _packet(self, now, command=None):
        scope = {"companyId": "company", "workspaceId": "workspace", "locationId": "location",
                 "campaignId": "campaign", "revision": 1}
        approved = {"observedAt": now, "evidenceRef": "proof-" + str(now),
                    "approvalRef": "authority", "approved": True}
        if command is not None:
            approved["commandRevision"] = command
        binding = {**approved, "scope": scope, "permissionRevision": "grant", "installationId": "install",
                   "funnelId": "funnel", "stepId": "step", "pageId": "page", "funnelFolderId": "folder",
                   "domainId": "domain", "host": "host.example.test", "path": "/campaign",
                   "url": "https://host.example.test/campaign", "settingsUrl": "https://app.example.test/settings",
                   "canonicalRead": "https://backend.example.test/read", "fields": {"funnel": ["data"]},
                   "inventory": {"evidenceRef": "inventory-" + str(now), "draftSafe": True},
                   "readback": ["read-" + str(now)]}
        if command is None:
            binding["mutation"] = ["choose existing host", "save"]
        entry = {**approved, "section": "pageOperations", "operation": "funnel-domain", "value": binding}
        return {"schema": PATCH, "scope": scope, "permissionRevision": "grant", "observations": [entry]}

    def test_refresh_retains_mutation_while_expiry_never_inherits_controls(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            install = self._packet(100)
            scope = install["scope"]
            assemble(directory, install, now=100)
            previous = install["observations"][0]["value"]
            refresh = self._packet(101)
            updated = refresh["observations"][0]
            updated["replacesDigest"] = digest(previous)
            updated["value"]["routeChecks"] = {"/campaign": {"evidenceRef": "new-lookup"}}
            self.assertEqual(write_intent(previous), write_intent(updated["value"]))
            assemble(directory, refresh, now=101)
            original, _ = profile(directory, scope, "grant", now=101)
            self.assertEqual(original["pageOperations"]["funnel-domain"], updated["value"])
            for rev in (1, 3):
                command, _ = profile(directory, scope, "grant", rev, now=101)
                self.assertNotIn("funnel-domain", command.get("pageOperations", {}))
            assemble(directory, self._packet(102, 2), now=102)
            command, _ = profile(directory, scope, "grant", 2, now=103)
            self.assertNotIn("mutation", command["pageOperations"]["funnel-domain"])
            self.assertEqual(command["pageOperations"]["funnel-domain"]["commandRevision"], 2)
            command, expired = profile(directory, scope, "grant", 2, now=102 + 86401)
            self.assertNotIn("funnel-domain", command.get("pageOperations", {}))
            self.assertIn("2/pageOperations/funnel-domain", expired)

    def test_mixed_approvals_and_command_picker_cannot_be_registered(self):
        with TemporaryDirectory() as temp:
            for changes in ({"observedAt": 99}, {"approved": False}, {"approvalRef": "unrelated"},
                            {"permissionRevision": "old"}, {"scope": {}}, {"pageId": None},
                            {"commandRevision": 3}, {"commandRevision": True}, {"mutation": ["write"]}):
                packet = self._packet(100, 1)
                packet["observations"][0]["value"].update(changes)
                with self.subTest(changes=changes), self.assertRaises(InstallationBlocked):
                    assemble(Path(temp).resolve(), packet, now=100)


class TransferBindings(unittest.TestCase):
    def test_only_commissioned_bridge_selects_driver_before_recheck(self):
        import hashlib
        from unittest.mock import Mock, patch
        from crm import reconcile_import

        fragment = "<section>Sample</section>"
        url = "https://site.example.test/approved"
        ids = {k: k for k in ("agentId", "workflowId", "pageId", "funnelId", "stepId", "funnelFolderId",
                              "mediaFolderId", "workflowFolderId")}
        plan = {"fragmentDigest": digest(fragment), "url": url, "name": "Approved"}
        saved = {**ids, "fragment": fragment, "url": url, "workflowDriver": "foreign", "workflowApi": "foreign"}
        observed = {**ids, "url": url, "contentDigest": digest(fragment), "published": True,
                    "singleResponder": True, "workflowDriver": "foreign"}
        for routes in ({"workflowApi": "v3"}, {"workflowApi": "managed"},
                       {"workflowApi": "managed", "workflowDriver": "skill44-draft"}):
            bridge = Mock(routes=routes)
            bridge.agent_action_capture.return_value = {"translationReceipt": "verified"}
            bridge.observe.return_value = {"id": "pageId", "published": True,
                                           "pageContentDigest": hashlib.sha256(fragment.encode()).hexdigest()}
            with self.subTest(routes=routes), patch("crm._recheck") as recheck, patch("crm._require_pilot"):
                result = reconcile_import(bridge, plan, saved, observed)
                self.assertEqual(recheck.call_args.args[2], result)
                self.assertEqual({k: result[k] for k in ("workflowApi", "workflowDriver") if k in result}, routes)
                self.assertEqual(saved["workflowDriver"], "foreign")
