"""Deferred coverage using only synthetic captures and in-memory native forms."""
import os
from pathlib import Path
import tempfile
import time
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from crm.domain import domain_capture, _selection, _reconcile, bind_domain, require_unbound_funnel
from crm.native import verify_domain
from crm.journal import InstallationBlocked, open_journal
from crm.plan import FOLDER


class DomainTests(unittest.TestCase):
    def setUp(self):
        scope = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc",
                 "campaignId": "campaign", "revision": 1}
        self.client = Mock(scope=scope, origin="https://app.example.test", location="loc")
        self.plan = {**scope, "url": "https://site.example.test/text-test", "name": "Approved",
                     "permissionRevision": "grant", "installationId": "install", "folder": FOLDER,
                     "publish": True}
        self.bindings = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page"}
        self.capture = {**self.bindings, "scope": scope, "url": self.plan["url"], "permissionRevision": "grant",
                        "installationId": "install", "host": "site.example.test", "path": "/text-test",
                        "observedAt": time.time(), "evidenceRef": "observed", "approvalRef": "approved",
                        "approved": True, "domainId": "domain", "fields": {}, "inventory": {},
                        "settingsUrl": self.client.origin + "/v2/location/loc/funnels-websites/funnels/funnel/settings"}
        self.client._section.side_effect = lambda name: {
            "pageOperations": {"funnel-domain": self.capture}, "target": {"providerCompanyId": "agency"}}[name]

    def test_capture_requires_exact_approved_identity_and_freshness(self):
        self.assertEqual(domain_capture(self.client, self.plan, self.bindings), self.capture)
        for name, other in {**{k: "other" for k in self.bindings}, "host": "other.example.test",
                            "path": "/alternate", "url": "https://site.example.test/alternate",
                            "approved": False, "observedAt": time.time() - 86401, "evidenceRef": "",
                            "permissionRevision": "another", "installationId": "other", "scope": {},
                            "settingsUrl": self.capture["settingsUrl"] + "?next=other"}.items():
            with self.subTest(name=name), patch.dict(self.capture, {name: other}), self.assertRaises(InstallationBlocked):
                domain_capture(self.client, self.plan, self.bindings)
        with self.assertRaises(InstallationBlocked):
            domain_capture(self.client, {**self.plan, "commandRevision": 3}, self.bindings)

    def test_only_existing_domain_and_scoped_save(self):
        select = {"action": "select", "value": "domain", "target": {"by": "label", "value": "Test domain", "scope": "#add-remove-domain"}}
        save = {"action": "click", "target": {"by": "role", "role": "button", "value": "Save"}}
        _selection([select, save], self.capture)
        for bad in ([select, select, save], [dict(select, value="other"), save],
                    [dict(select, action="fill"), save],
                    [select, dict(save, target=dict(save["target"], value="Publish"))]):
            with self.assertRaises(InstallationBlocked):
                _selection(bad, self.capture)

    def test_no_domain_assignment_without_publication_authority(self):
        for publish, hold in ((False, ""), (None, ""), (1, ""), (True, " YES ")):
            with self.subTest(publish=publish, hold=hold), patch.dict(os.environ, {"GOHIGHLEVEL_DRAFT_ONLY": hold}):
                with self.assertRaisesRegex(InstallationBlocked, "publication approval"):
                    bind_domain(self.client, Mock(), Mock(), dict(self.plan, publish=publish), self.bindings, Mock())
        self.client._section.assert_not_called()

    @patch("crm.domain._inventory")
    def test_draft_writes_require_a_known_unbound_funnel(self, inventory):
        row = self._fixtures()["funnel"]["data"]
        inventory.return_value = {"funnel": row}
        for change in ({}, {"domainId": "assigned"}, {"domainId": None}, {"domainId": "", "parentId": "other"}):
            with self.subTest(change=change), self.assertRaises(InstallationBlocked):
                inventory.return_value = {"funnel": {**row, **change}}
                require_unbound_funnel(self.client, self.plan, "folder", "funnel")
        inventory.return_value = {"funnel": {**row, "domainId": ""}}
        require_unbound_funnel(self.client, self.plan, "folder", "funnel")

    @patch("crm.domain.require_fence")
    @patch("crm.domain._options")
    @patch("crm.domain.read_domain")
    @patch("crm.domain._tenant")
    def test_unknown_write_never_retries_or_reassigns(self, tenant, read, options, fence):
        ui, page = Mock(), Mock()
        options.return_value = {"_context": {}, "steps": [{"action": "click", "target": {}}]}
        ui.option_locator.return_value.count.return_value = 1
        ui.options.side_effect = TimeoutError
        read.return_value = None
        with tempfile.TemporaryDirectory() as root, open_journal(Path(root) / "state", self.client.scope) as state:
            def bind():
                return bind_domain(self.client, page, ui, self.plan, self.bindings, state)
            with self.assertRaises(InstallationBlocked):
                bind()
            for name, key in (("step", "stepId"), ("page-shell", "pageId"), ("page-content", "pageId")):
                state.state["operations"][name] = {"state": "observed", "id": self.bindings[key]}
            with self.assertRaises(TimeoutError):
                bind()
            with self.assertRaises(InstallationBlocked):
                bind()
            read.return_value = {"id": "funnel", "domainId": "domain", "url": self.plan["url"]}
            self.assertEqual(bind(), read.return_value)
            ui.options.assert_called_once()
            fence.assert_called()

    @patch("crm.native._load_skill6", return_value=(None, Mock()))
    @patch("crm.native.managed_page")
    @patch("crm.native.read_domain", return_value=None)
    def test_unassigned_cannot_reopen_enrollment(self, read, browser, loader):
        with self.assertRaises(InstallationBlocked):
            verify_domain(self.client, self.plan, self.bindings)
        loader.return_value[1].options.assert_not_called()

    def _fixtures(self):
        self.capture["fields"] = {"funnel": ["data"], "routes": ["data"], "funnelPath": "/container"}
        selected = {"id": "domain", "companyId": "agency", "locationId": "loc", "deleted": False,
                    "url": self.capture["host"]}
        row = {"_id": "funnel", "name": "Approved", "locationId": "loc", "deleted": False,
               "parentId": "folder", "type": "funnel", "url": "/container",
               "steps": [{"id": "step", "url": "/text-test", "pages": ["page"]}]}
        return {"domains": {"domains": [selected]}, "funnel": {"data": row}}

    @patch("crm.domain._inventory")
    def test_approved_native_binding_and_conflicting_routes(self, inventory):
        record = self._fixtures()
        row = record["funnel"]["data"]
        site = {"_id": "site", "type": "website", "url": "/website", "domainId": "domain",
                "steps": [{"url": "/earlier", "pages": ["other"]}]}
        redirects_seen = {}
        inventory.side_effect = lambda client, redirects=False: redirects_seen if redirects else {"funnel": row, "site": site}
        def assigned():
            return _reconcile(self.client, self.plan, self.capture, record)
        with self.assertRaises(InstallationBlocked):
            assigned()
        evidence = {"schema": "ats.ghl.route-observation.v1", "locationId": "loc", "providerCompanyId": "agency",
                    "domain": self.capture["host"], "domainId": "domain", "collisionObserved": False,
                    "allLinkedObjectIdsCovered": True, "matchingRouteCount": 0, "domainRegexCount": 0,
                    "additionalRoutesCount": 0, "inventorySteps": 1, "stepsWithIdenticalLookupPath": 1,
                    "linkedInventory": {"website": 1, "funnel": 0}, "lookupIdsDigest": "a" * 64,
                    "evidenceRef": "test", "observedAt": datetime.now(timezone.utc).isoformat()}
        self.capture["routeChecks"] = {path: dict(evidence, path=path) for path in ("/container", "/text-test")}
        self.assertFalse(assigned())
        with patch.dict(self.capture["routeChecks"]["/container"], matchingRouteCount=1), self.assertRaises(InstallationBlocked):
            assigned()
        row["domainId"] = "domain"
        self.assertTrue(assigned())
        for route in ("/TeXt-Test/", "/%74ext-test", "/CONTAINER", "/*"):
            with patch.dict(site["steps"][0], url=route), self.assertRaises(InstallationBlocked):
                assigned()
        with patch.dict(redirects_seen, {"existing": {"domain": self.capture["host"], "path": "/TEXT-TEST"}}), self.assertRaises(InstallationBlocked):
            assigned()
        for key in ("domainId", "parentId", "locationId", "name"):
            with patch.dict(row, {key: "wrong"}), self.assertRaises(InstallationBlocked):
                assigned()
        for value in ({"url": "/text-test-1"}, {"pages": ["page", "other"]}, {"id": "other"}):
            with patch.dict(row["steps"][0], value), self.assertRaises(InstallationBlocked):
                assigned()
        with patch.dict(record["domains"]["domains"][0], companyId="other"), self.assertRaises(InstallationBlocked):
            assigned()
        record["domains"]["domains"] *= 2
        with self.assertRaises(InstallationBlocked):
            assigned()

    def test_partial_and_repeated_inventory_blocks(self):
        from crm.domain import _inventory
        row = self._fixtures()["funnel"]["data"]
        self.client.api.request.side_effect = [{"count": 2, "funnels": [row]}, {"count": 2, "funnels": []}]
        with self.assertRaises(InstallationBlocked):
            _inventory(self.client)
        self.client.api.request.side_effect = [{"count": 2, "funnels": [row, row]}]
        with self.assertRaises(InstallationBlocked):
            _inventory(self.client)

    def test_read_domain_api_mode_name_is_read_exact(self):
        from crm.domain import read_domain_api
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch("crm.domain.domain_capture", return_value=self.capture), \
                patch("crm.domain._sources", return_value={"domains": "url"}), \
                patch("crm.domain._api_answer", return_value={}), \
                patch("crm.domain._reconcile", return_value=None) as reconcile:
            self.assertIsNone(read_domain_api(self.client, self.plan, self.bindings))
        reconcile.assert_called_once_with(self.client, self.plan, self.capture, {"domains": {}}, None)
        for value in (" owner-tab", "owner-tab ", "OWNER-TAB", "Owner-Tab", "owner-tab\n", "", "other"):
            with self.subTest(value=value), patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": value}), \
                    patch("crm.domain.domain_capture") as capture:
                with self.assertRaisesRegex(InstallationBlocked, "only for owner-tab mode"):
                    read_domain_api(self.client, self.plan, self.bindings)
                capture.assert_not_called()
        with patch.dict(os.environ), patch("crm.domain.domain_capture") as capture:
            os.environ.pop("AD_TO_TEXT_CRM_SCREEN", None)
            with self.assertRaisesRegex(InstallationBlocked, "only for owner-tab mode"):
                read_domain_api(self.client, self.plan, self.bindings)
            capture.assert_not_called()
