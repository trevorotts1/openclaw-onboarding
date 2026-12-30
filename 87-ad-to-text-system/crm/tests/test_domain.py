"""Deferred coverage using only synthetic captures and in-memory native forms."""
import contextlib
import os
from pathlib import Path
import tempfile
import time
import types
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from crm import domain, registry, token_read
from crm.domain import domain_capture, _selection, _reconcile, bind_domain, require_unbound_funnel
from crm.managed import ManagedClient
from crm.native import verify_domain
from crm.journal import InstallationBlocked, WriteRefused, digest, open_journal
from crm.owner_tab_page import attach_domain as owner_tab_attach_domain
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

    def _clearance(self, identical, unrouted="missing"):
        from crm.domain import _clearance
        linked = [{"type": "funnel", "steps": [{"id": "s1"}, {"id": "s2"}]}]
        evidence = {"schema": "ats.ghl.route-observation.v1", "locationId": "loc", "providerCompanyId": "agency",
                    "domain": "site.example.test", "domainId": "domain", "collisionObserved": False,
                    "allLinkedObjectIdsCovered": True, "matchingRouteCount": 0, "domainRegexCount": 0,
                    "additionalRoutesCount": 0, "inventorySteps": 2, "stepsWithIdenticalLookupPath": identical,
                    "linkedInventory": {"website": 0, "funnel": 1}, "lookupIdsDigest": "a" * 64,
                    "evidenceRef": "test", "observedAt": datetime.now(timezone.utc).isoformat()}
        if unrouted != "missing":
            evidence["stepsWithoutLiveLookup"] = unrouted
        capture = {"domainId": "domain", "host": "site.example.test", "path": "/ours",
                   "routeChecks": {p: dict(evidence, path=p) for p in ("/root", "/ours")}}
        client = types.SimpleNamespace(location="loc", _section=lambda n: {"providerCompanyId": "agency"})
        return _clearance(client, capture, linked, "/root")

    def test_clearance_unrouted_accounted(self):
        self._clearance(1, 1)   # 47 + 1 unrouted of 48 shape: accounted, no raise
        self._clearance(2, 0)
        for identical, unrouted in ((1, 0), (1, "missing"), ("1", 1), (1, -1)):
            with self.assertRaises(InstallationBlocked):
                self._clearance(identical, unrouted)

    def _observe(self, steps, found):
        from crm.domain import _observe_routes
        client = types.SimpleNamespace(location="loc", origin="https://app.test", location_name="x",
                                       _section=lambda n: {"providerCompanyId": "agency"})
        site = {"_id": "site1", "type": "funnel", "name": "Other", "steps": steps}
        with patch("crm.domain._read", return_value={"routes": {"data": []}}), \
                patch("crm.domain._lookup_rows", return_value=found):
            return _observe_routes(client, None, None, "domain", "site.example.test",
                                   {"/root", "/ours"}, [site])["/ours"]

    def test_observe_unrouted_counting(self):
        s1 = {"id": "s1", "url": "/a"}
        live_s1 = {"id": "r1", "typeId": "s1", "path": "/a", "deleted": False}
        check = self._observe([s1, {"id": "s2", "url": "/b"}], [live_s1])
        self.assertEqual((check["stepsWithIdenticalLookupPath"], check["stepsWithoutLiveLookup"]), (1, 1))
        # live row with a DIFFERENT path: routed (not identical, not unrouted)
        other = {"id": "r2", "typeId": "s2", "path": "/other", "deleted": False}
        check = self._observe([s1, {"id": "s2", "url": "/b"}], [live_s1, other])
        self.assertEqual((check["stepsWithIdenticalLookupPath"], check["stepsWithoutLiveLookup"]), (1, 0))
        # unrouted step whose own path is ours: never counted unrouted
        check = self._observe([s1, {"id": "s2", "url": "/ours"}], [live_s1])
        self.assertEqual((check["stepsWithIdenticalLookupPath"], check["stepsWithoutLiveLookup"]), (1, 0))
        # only a deleted row: counts as unrouted
        gone = {"id": "r2", "typeId": "s2", "path": "/b", "deleted": True}
        check = self._observe([s1, {"id": "s2", "url": "/b"}], [live_s1, gone])
        self.assertEqual((check["stepsWithIdenticalLookupPath"], check["stepsWithoutLiveLookup"]), (1, 1))
        # empty answer for the whole neighbour: missing evidence, nothing counted unrouted
        check = self._observe([s1, {"id": "s2", "url": "/b"}], [])
        self.assertEqual((check["stepsWithIdenticalLookupPath"], check["stepsWithoutLiveLookup"]), (0, 0))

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

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc",
         "campaignId": "campaign", "revision": 1}
ORIGIN, HOST, PATH = "https://app.example.test", "site.example.test", "/text-test"
BACKEND = domain._BACKEND


class OwnerReply:
    """A recorded-shape token GET answer: direct GET from the approved address only."""

    from_service_worker = False

    def __init__(self, url, body):
        self.url, self.status, self._body = url, 200, body
        self.request = types.SimpleNamespace(method="GET", redirected_from=None)

    def json(self):
        return self._body


class OwnerClient:
    """Owner-tab client: a real private registry, a fake CRM inventory and token answers."""

    def __init__(self, directory, state_root):
        self.scope, self.origin, self.location, self.location_name = SCOPE, ORIGIN, "loc", "Account"
        self.state_root = Path(state_root)
        stored, _ = registry.profile(Path(directory), SCOPE, "grant", allow_empty=True)
        self.profile = {**stored, "target": {"providerCompanyId": "agency", "setupApprovalRef": "setup-ok"}}
        self.funnel = {"_id": "funnel", "locationId": "loc", "name": "Approved", "deleted": False,
                       "type": "funnel", "domainId": "", "parentId": "folder", "url": "root-abc",
                       "steps": [{"id": "step", "url": PATH, "pages": ["page"]}]}
        self.others, self.redirects, self.lookups = [], [], {}
        self.domains = [{"id": "domain", "url": HOST, "deleted": False, "locationId": "loc",
                         "companyId": "agency"}]
        self.token_calls, self.api_calls, self.token_refuse = [], [], None
        self.api = Mock(request=self.request)

    def request(self, method, route, query):
        self.api_calls.append((method, route, query))
        if method != "GET":
            raise AssertionError("owner-tab mode sent a non-GET inventory request")
        key, rows = (("data", self.redirects) if "redirect" in route else ("funnels", [self.funnel, *self.others]))
        return {"count": len(rows), key: rows}

    def _section(self, name):
        if not isinstance(self.profile.get(name), dict):
            raise InstallationBlocked(f"missing {name}")
        return self.profile[name]


class OwnerTabDomainRecordTests(unittest.TestCase):
    def setUp(self):
        registry_dir, state_dir = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
        self.addCleanup(registry_dir.cleanup)
        self.addCleanup(state_dir.cleanup)
        self.directory, self.state_root = registry_dir.name, state_dir.name
        self.plan = {**SCOPE, "url": f"https://{HOST}{PATH}", "name": "Approved", "folder": FOLDER,
                     "permissionRevision": "grant", "installationId": "install", "publish": True}
        self.bindings = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page"}

    def client(self, directory=None):
        return OwnerClient(directory or self.directory, self.state_root)

    def saved(self, directory=None):
        files = list(Path(directory or self.directory).glob("*.json"))
        return registry.private_read(files[0])["entries"] if files else {}

    def answer(self, client, url):
        """Recorded-shape JSON for each approved token GET; anything else is a test bug."""
        if url == f"{BACKEND}domain/?locationId={client.location}":
            return {"domains": client.domains}
        if url == f"{BACKEND}funnel/fetch/{client.funnel['_id']}":
            return {"data": client.funnel}
        prefix, suffix = f"{BACKEND}lookup/list?funnelId=", f"&locationId={client.location}"
        if url.startswith(prefix) and url.endswith(suffix):
            return {"data": client.lookups.get(url[len(prefix):-len(suffix)], [])}
        raise AssertionError(f"unexpected token GET {url}")

    def token_get(self, client, url, *, method="GET", operator=None):
        if method != "GET":
            raise AssertionError("the token reader only allows GET")
        token_read._route(url, client.location)  # the real allowlist accepts every address used
        client.token_calls.append(url)
        if client.token_refuse is not None and client.token_refuse(url):
            raise InstallationBlocked("The CRM token read was refused with status 401")
        return OwnerReply(url, self.answer(client, url))

    @contextlib.contextmanager
    def owner_tab(self, directory=None):
        """Mode on, with every browser door patched to raise: _load, _options, ui and the managed browser."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {
                "AD_TO_TEXT_CRM_SCREEN": "owner-tab",
                "AD_TO_TEXT_CRM_CAPTURE_REGISTRY": directory or self.directory,
                "GOHIGHLEVEL_DRAFT_ONLY": ""}))
            stack.enter_context(patch.object(domain, "_load", side_effect=AssertionError("browser _load called")))
            stack.enter_context(patch.object(domain, "_options", side_effect=AssertionError("browser _options called")))
            stack.enter_context(patch.object(domain, "_tenant", side_effect=AssertionError("browser ui tenant check called")))
            stack.enter_context(patch.object(ManagedClient, "browser", side_effect=AssertionError("managed browser opened")))
            stack.enter_context(patch("crm.native._load_skill6", side_effect=AssertionError("Skill 6 ui loaded")))
            stack.enter_context(patch("crm.token_read.get", self.token_get))
            yield

    def browser_record(self, client):
        """The same inputs through the browser builder: its write intent must equal the token record's."""
        def load(page, ui, workspace, sources):
            return {name: self.answer(client, url) for name, url in sources.items()}
        with patch.object(domain, "_load", load):
            value = domain._build_domain(client, Mock(), Mock(), self.plan, self.bindings)
        value = {**value, "scope": client.scope, "observedAt": time.time()}
        value["evidenceRef"] = domain.IN_RUN + digest([domain._OPERATION, value.get("pageId"), value.get("url")])
        return value

    def add_neighbour(self, client, *, path="/elsewhere", location="loc", kind="funnel"):
        client.others.append({**client.funnel, "_id": "near", "name": "Near", "type": kind,
                              "domainId": "domain", "url": "near-root",
                              "steps": [{"id": "near-step", "url": "/elsewhere"}]})
        row = {"_id": "l1", "locationId": location, "funnelId": "near", "type": "step",
               "typeId": "near-step", "domain": HOST, "path": path, "deleted": False}
        client.lookups["near"] = [row]
        return row

    def add_many(self, client):
        client.others = [{**client.funnel, "_id": f"site{n}", "name": f"Site {n}", "domainId": "domain",
                          "url": f"site{n}-root", "steps": [{"id": f"s{n}", "url": f"/p{n}"}]}
                         for n in range(domain.MAX_LINKED_SITES + 1)]

    def test_unconnected_record_is_built_and_saved_from_token_reads_only(self):
        client = self.client()
        with self.owner_tab():
            domain.record_domain_api(client, self.plan, self.bindings)
        value = self.saved()["install/pageOperations/funnel-domain"]["value"]
        self.assertEqual(set(value["routeChecks"]), {"/root-abc", PATH})
        self.assertTrue(all(check["evidenceRef"] == "in-run:token-lookups"
                            for check in value["routeChecks"].values()))
        self.assertEqual(value["inventory"]["draftSafe"], domain.ASSUMED)
        self.assertEqual(value["inventory"]["evidenceRef"], "in-run:token-inventory")
        self.assertTrue(value["evidenceRef"].startswith("in-run:"))
        self.assertEqual((value["approvalRef"], value["domainId"], value["fields"]["funnelPath"]),
                         ("setup-ok", "domain", "root-abc"))
        browser = self.browser_record(self.client())
        self.assertEqual((browser["inventory"]["evidenceRef"], browser["routeChecks"][PATH]["evidenceRef"]),
                         ("in-run:inventory", "in-run:native-lookups"))
        self.assertEqual(domain.write_intent(browser), domain.write_intent(value))
        domains, funnel = f"{BACKEND}domain/?locationId=loc", f"{BACKEND}funnel/fetch/funnel"
        self.assertEqual((client.token_calls.count(domains), client.token_calls.count(funnel),
                          len(client.token_calls)), (2, 2, 4))
        self.assertEqual([route for _, route, _ in client.api_calls],
                         ["/funnels/funnel/list", "/funnels/funnel/list", "/funnels/lookup/redirect/list"])
        self.assertTrue(all(method == "GET" and query["locationId"] == "loc"
                            for method, _, query in client.api_calls))

    def test_other_sites_on_the_host_are_read_by_one_token_lookup_each(self):
        client = self.client()
        self.add_neighbour(client, kind="website")
        with self.owner_tab():
            domain.record_domain_api(client, self.plan, self.bindings)
        self.assertIn(f"{BACKEND}lookup/list?funnelId=near&locationId=loc", client.token_calls)
        self.assertEqual(len(client.token_calls), 5)
        checks = self.saved()["install/pageOperations/funnel-domain"]["value"]["routeChecks"]
        for path in ("/root-abc", PATH):
            self.assertEqual(checks[path]["evidenceRef"], "in-run:token-lookups")
            self.assertEqual(checks[path]["lookupIdsDigest"], digest(["l1"]))
            self.assertEqual((checks[path]["linkedInventory"], checks[path]["inventorySteps"],
                              checks[path]["stepsWithIdenticalLookupPath"]), ({"website": 1, "funnel": 0}, 1, 1))

    def test_a_fresh_stored_record_sends_no_build_get(self):
        first = self.client()
        with self.owner_tab():
            domain.record_domain_api(first, self.plan, self.bindings)
        saved = self.saved()
        again = self.client()
        self.assertIn("funnel-domain", again.profile.get("pageOperations", {}))
        with self.owner_tab():
            domain.record_domain_api(again, self.plan, self.bindings)
        self.assertEqual((again.token_calls, again.api_calls), ([], []))
        self.assertEqual(self.saved(), saved)

    def test_an_expired_record_is_rebuilt_and_the_registry_accepts_the_replacement(self):
        first = self.client()
        with self.owner_tab():
            domain.record_domain_api(first, self.plan, self.bindings)
        original = self.saved()["install/pageOperations/funnel-domain"]
        with tempfile.TemporaryDirectory() as aged:
            old = time.time() - 90000
            old_value = {**original["value"], "observedAt": old}
            registry.assemble(Path(aged), {
                "schema": registry.PATCH, "scope": SCOPE, "permissionRevision": "grant",
                "observations": [{"section": "pageOperations", "operation": "funnel-domain",
                                  "value": old_value, "evidenceRef": old_value["evidenceRef"],
                                  "approvalRef": old_value["approvalRef"], "observedAt": old,
                                  "approved": True}]}, now=old)
            stored, expired = registry.profile(Path(aged), SCOPE, "grant", allow_empty=True)
            self.assertNotIn("funnel-domain", stored.get("pageOperations", {}))
            self.assertEqual(expired, ["install/pageOperations/funnel-domain"])
            client = self.client(aged)
            with self.owner_tab(aged):
                domain.record_domain_api(client, self.plan, self.bindings)
            self.assertTrue(client.token_calls)
            entry = registry.private_read(next(Path(aged).glob("*.json")))["entries"][
                "install/pageOperations/funnel-domain"]
            self.assertEqual(entry["replacesDigest"], digest(old_value))
            self.assertGreater(entry["observedAt"], old)
            fresh, expired = registry.profile(Path(aged), SCOPE, "grant", allow_empty=True)
            self.assertEqual((fresh["pageOperations"]["funnel-domain"], expired), (entry["value"], []))
            self.assertEqual(entry["value"]["inventory"]["evidenceRef"], "in-run:token-inventory")
            self.assertEqual(set(entry["value"]["routeChecks"]), {"/root-abc", PATH})

    def test_refusals_save_and_send_no_writes(self):
        cases = {
            "host none": (lambda c: c.domains.clear(), "exactly one connected domain"),
            "host duplicate": (lambda c: c.domains.append(dict(c.domains[0])), "exactly one connected domain"),
            "other site answers root": (lambda c: self.add_neighbour(c, path="/root-abc"), "already answers /root-abc"),
            "other site answers step": (lambda c: self.add_neighbour(c, path=PATH), "already answers /text-test"),
            "lookup row from another location": (lambda c: self.add_neighbour(c, location="other"),
                                                 "unrecognised or missing fields: locationId"),
            "more than 20 other sites": (self.add_many, "more than 20 cannot be checked"),
            "token reader refused": (lambda c: setattr(c, "token_refuse", lambda url: True),
                                     "token read was refused with status 401"),
            "token reader refused on lookup": (
                lambda c: (self.add_neighbour(c), setattr(c, "token_refuse", lambda url: "lookup/list" in url)),
                "token read was refused with status 401"),
            "missing setup approval": (lambda c: c.profile["target"].pop("setupApprovalRef"),
                                       "saved setup approval"),
        }
        for name, (change, message) in cases.items():
            client = self.client()
            change(client)
            with self.subTest(name), self.owner_tab(), self.assertRaisesRegex(InstallationBlocked, message):
                domain.record_domain_api(client, self.plan, self.bindings)
            self.assertEqual(self.saved(), {})
            self.assertNotIn("funnel-domain", client.profile.get("pageOperations", {}))
        client = self.client()
        with self.owner_tab():
            del os.environ["AD_TO_TEXT_CRM_CAPTURE_REGISTRY"]
            with self.assertRaisesRegex(InstallationBlocked, "no private capture registry"):
                domain.record_domain_api(client, self.plan, self.bindings)
        self.assertEqual(self.saved(), {})

    def test_mode_off_refuses_the_owner_tab_record(self):
        client = self.client()
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": ""}), \
                patch.object(domain, "_load", side_effect=AssertionError("browser _load called")):
            with self.assertRaisesRegex(InstallationBlocked, "only for owner-tab mode"):
                domain.record_domain_api(client, self.plan, self.bindings)
        self.assertEqual((self.saved(), client.token_calls, client.api_calls), ({}, [], []))

    def test_builder_with_page_none_never_touches_the_ui(self):
        class RefusingUi:
            def __getattr__(self, name):
                raise AssertionError(f"browser ui.{name} called in owner-tab mode")
        client = self.client()
        with self.owner_tab():
            value = domain._build_domain(client, None, RefusingUi(), self.plan, self.bindings)
        self.assertEqual(value["inventory"]["evidenceRef"], "in-run:token-inventory")
        self.assertEqual(value["routeChecks"][PATH]["evidenceRef"], "in-run:token-lookups")

    def test_attach_domain_records_from_tokens_then_asks_for_the_click(self):
        client = self.client()
        with self.owner_tab(), open_journal(Path(self.state_root) / "journal.json", SCOPE) as state:
            for name, key in (("step", "stepId"), ("page-shell", "pageId"), ("page-content", "pageId")):
                state.state["operations"][name] = {"state": "observed", "id": self.bindings[key]}
            with self.assertRaises(WriteRefused) as refused:
                owner_tab_attach_domain(client, self.plan, self.bindings, state)
        self.assertIn(f'choose "{HOST}"', str(refused.exception))
        value = self.saved()["install/pageOperations/funnel-domain"]["value"]
        self.assertEqual(set(value["routeChecks"]), {"/root-abc", PATH})
        self.assertNotIn("funnel-domain", state.state["operations"])
