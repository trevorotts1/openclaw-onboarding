"""Page records built during a run: synthetic recipe, fake CRM, real Skill 6 step validator."""
import contextlib
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crm import domain, registry
from crm.domain import bind_domain
from crm.journal import InstallationBlocked, NoRecipe, open_journal
from crm.native import _load_skill6
from crm.plan import FOLDER
from crm.publication import ready

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc",
         "campaignId": "campaign", "revision": 1}
ORIGIN, HOST, PATH = "https://app.example.test", "site.example.test", "/text-test"
CONTENT = "a" * 64
SEEN = {"action": "expect_text", "value": "Saved", "target": {"by": "text", "value": "Saved"}}


def recipe(name, values):
    """Same contract as crm.templates.recipe: the control part only."""
    if name == "funnel-domain":
        backend, location = "https://backend.leadconnectorhq.com/funnels/", values["locationId"]
        value = {key: values[key] for key in ("evidenceRef", "url", "host", "path", "funnelFolderId",
                                              "funnelId", "stepId", "pageId", "domainId")}
        value.update(
            settingsUrl=f"{values['appOrigin']}/v2/location/{location}/funnels-websites/funnels/funnel/settings",
            canonicalRead=backend + "funnel/fetch/funnel",
            fields={"routes": ["data"], "funnel": ["data"], "funnelPath": values["funnelPath"]},
            inventory={"domains": f"{backend}domain/?locationId={location}",
                       "lookup": f"{backend}lookup/list?funnelId=funnel&locationId={location}",
                       "complete": True, "redirectsClear": True, "noReplacement": True, "draftSafe": True,
                       "evidenceRef": values["evidenceRef"]},
            readback=[SEEN], before=[SEEN],
            mutation=[{"action": "select", "value": values["host"],
                       "target": {"by": "label", "value": "Domain", "scope": "#add-remove-domain"}},
                      {"action": "click", "target": {"by": "role", "role": "button", "value": "Save"}}, SEEN])
        return value
    value = {"canonicalRead": f"https://backend.leadconnectorhq.com/funnels/page/{values['pageId']}",
             "fields": {key: [key] for key in
                        ("page_id", "location_id", "page_version", "page_type", "url", "fragment")},
             "readback": [SEEN], "before": [SEEN],
             "terminal": {"by": "role", "role": "button", "value": "Publish"}}
    return value


class Client:
    def __init__(self, directory, state_root):
        self.scope, self.origin, self.location, self.location_name = SCOPE, ORIGIN, "loc", "Account"
        self.state_root = Path(state_root)
        stored, _ = registry.profile(Path(directory), SCOPE, "grant", allow_empty=True)
        self.profile = {**stored, "target": {"providerCompanyId": "agency", "setupApprovalRef": "setup-ok"}}
        self.funnel = {"_id": "funnel", "locationId": "loc", "name": "Approved", "deleted": False,
                       "type": "funnel", "domainId": "", "parentId": "folder", "url": "root-abc",
                       "steps": [{"id": "step", "url": PATH, "pages": ["page"]}]}
        self.others, self.redirects, self.lookups, self.viewed = [], [], {}, []
        self.answer, self.domains = {}, None
        self.own_rows, self.saved_on = [], []
        self.api = Mock(request=self.request)

    def request(self, _method, route, query):
        key, rows = (("data", self.redirects) if "redirect" in route
                     else ("funnels", [self.funnel, *self.others]))
        return {"count": len(rows), key: rows}

    def _section(self, name):
        if not isinstance(self.profile.get(name), dict):
            raise InstallationBlocked(f"missing {name}")
        return self.profile[name]


class PageRecordTests(unittest.TestCase):
    def setUp(self):
        self.directory, self.state_root = tempfile.mkdtemp(), tempfile.mkdtemp()
        env = patch.dict(os.environ, {"AD_TO_TEXT_CRM_CAPTURE_REGISTRY": self.directory,
                                      "GOHIGHLEVEL_DRAFT_ONLY": ""})
        env.start()
        self.addCleanup(env.stop)
        self.built, self.approved_page = [], "page"

        def built(name, values):
            self.built.append(name)
            return recipe(name, values)

        def binding(state_root, location, page_id, url, content):
            return "owner-ok", state_root / "evidence"

        def require_approval(client, plan, capture):
            if capture["pageId"] != self.approved_page:
                raise InstallationBlocked("approval names another page")

        def require_publish(ref, *, location_id, page_id, evidence_root):
            return {"location_id": location_id}

        self.modules = {"crm.templates": types.SimpleNamespace(recipe=built),
                        "crm.page_evidence": types.SimpleNamespace(binding=binding, require_approval=require_approval),
                        "ghl_publish_approval": types.SimpleNamespace(require_publish=require_publish)}
        fakes = patch.dict(sys.modules, self.modules)
        fakes.start()
        self.addCleanup(fakes.stop)
        self.plan = {**SCOPE, "url": f"https://{HOST}{PATH}", "name": "Approved", "folder": FOLDER,
                     "permissionRevision": "grant", "installationId": "install", "publish": True}
        self.bindings = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step",
                         "pageId": "page", "pageContentDigest": CONTENT, "url": self.plan["url"]}

    def client(self):
        return Client(self.directory, self.state_root)

    def saved(self):
        files = list(Path(self.directory).glob("*.json"))
        return registry.private_read(files[0])["entries"] if files else {}

    # -- page-publish and page-pause ------------------------------------

    def test_publish_record_is_built_once_then_reused(self):
        ready(self.client(), "page-publish", self.plan, self.bindings)
        first = self.saved()
        ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved(), first)
        self.assertEqual(self.built, ["page-publish"])
        value = first["install/pageOperations/page-publish"]["value"]
        self.assertEqual((value["approvalRef"], value["pageId"], value["editorUrl"]),
                         ("owner-ok", "page", f"{ORIGIN}/location/loc/page-builder/page"))

    def test_pause_stays_capture_only(self):
        with self.assertRaises(InstallationBlocked):
            ready(self.client(), "page-pause", {**self.plan, "commandRevision": 2}, self.bindings)
        self.assertEqual((self.built, self.saved()), ([], {}))

    def test_unfilled_recipe_value_is_refused(self):
        def made(name, values):
            return {**recipe(name, values), "canonicalRead": "${unknown}"}
        with patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=made)}):
            with self.assertRaisesRegex(InstallationBlocked, "does not have"):
                ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved(), {})

    def test_built_record_still_needs_the_owner_on_every_later_check(self):
        ready(self.client(), "page-publish", self.plan, self.bindings)
        self.approved_page = "another"
        with self.assertRaisesRegex(InstallationBlocked, "another page"):
            ready(self.client(), "page-publish", self.plan, self.bindings)

    def test_missing_approval_is_refused(self):
        with patch.dict(sys.modules, {"crm.page_evidence": None}):
            with self.assertRaisesRegex(InstallationBlocked, "publish approval for page page"):
                ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved(), {})

    def test_wrong_page_host_or_button_saves_nothing(self):
        def wrong(change):
            def made(name, values):
                return {**recipe(name, values), **change}
            return patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=made)})

        self.approved_page = "another"
        with self.assertRaisesRegex(InstallationBlocked, "another page"):
            ready(self.client(), "page-publish", self.plan, self.bindings)
        self.approved_page = "page"
        with self.assertRaisesRegex(InstallationBlocked, "target-bound"):
            ready(self.client(), "page-publish", self.plan, {**self.bindings, "url": "https://other.test/x"})
        for change in ({"terminal": {"by": "role", "role": "button", "value": "Publish Workflow"}},
                       {"canonicalRead": "https://other.test/funnels/page/page"},
                       {"before": [{"action": "click", "target": SEEN["target"]}]}):
            with self.subTest(change=change), wrong(change), self.assertRaises(Exception):
                ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved(), {})
        ready(self.client(), "page-publish", self.plan, self.bindings)

    def test_recipe_cannot_redirect_the_account_or_page(self):
        def made(name, values):
            return {**recipe(name, values), "pageId": "elsewhere",
                    "editorUrl": f"{ORIGIN}/v2/location/other/page-builder/elsewhere"}
        with patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=made)}):
            ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved()["install/pageOperations/page-publish"]["value"]["pageId"], "page")

    def test_stored_record_path_is_unchanged(self):
        ready(self.client(), "page-publish", self.plan, self.bindings)
        captured = self.client()
        captured.profile["pageOperations"]["page-publish"]["evidenceRef"] = "captured-by-operator"
        del os.environ["AD_TO_TEXT_CRM_CAPTURE_REGISTRY"]
        self.built.clear()
        ready(captured, "page-publish", self.plan, self.bindings)
        with self.assertRaisesRegex(InstallationBlocked, "target-bound"):
            ready(captured, "page-publish", self.plan, {**self.bindings, "pageId": "another"})
        self.assertEqual(self.built, [])

    def test_stale_operator_capture_is_never_rebuilt(self):
        old = time.time() - 90000
        value = {"scope": SCOPE, "pageId": "page", "url": self.plan["url"], "editorUrl": self.plan["url"],
                 "evidenceRef": "operator", "approvalRef": "owner-ok", "evidenceRoot": self.state_root,
                 "pageContentDigest": CONTENT, "fields": recipe("page-publish", {"pageId": "p"})["fields"]}
        registry.assemble(Path(self.directory), {
            "schema": registry.PATCH, "scope": SCOPE, "permissionRevision": "grant",
            "observations": [{"section": "pageOperations", "operation": "page-publish", "value": value,
                              "evidenceRef": "operator", "approvalRef": "owner-ok",
                              "observedAt": old, "approved": True}]}, now=old)
        with self.assertRaisesRegex(InstallationBlocked, "never rebuilt"):
            ready(self.client(), "page-publish", self.plan, self.bindings)

    def test_owner_tab_mode_refuses_a_shipped_page_recipe(self):
        shipped = types.SimpleNamespace(recipe=lambda name, values: {"terminal": {
            "by": "role", "role": "button", "value": "Publish"}})
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch.dict(sys.modules, {"crm.templates": shipped}):
            with self.assertRaisesRegex(InstallationBlocked, "Owner-tab mode refuses a stored page click recipe"):
                ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.saved(), {})

    def test_owner_tab_mode_refuses_a_stored_page_record(self):
        ready(self.client(), "page-publish", self.plan, self.bindings)
        self.built.clear()

        def no_recipe(name, values):
            raise NoRecipe("No reviewed click recipe for page-publish ships yet.")

        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=no_recipe)}):
            with self.assertRaisesRegex(InstallationBlocked, "Owner-tab mode refuses a stored page click recipe"):
                ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual(self.built, [])

    def test_owner_tab_mode_returns_the_by_hand_record_when_no_page_recipe_exists(self):
        def no_recipe(name, values):
            raise NoRecipe("No reviewed click recipe for page-publish ships yet.")

        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=no_recipe)}):
            hand = ready(self.client(), "page-publish", self.plan, self.bindings)
        self.assertEqual((hand["pageId"], hand["approvalRef"]), ("page", "owner-ok"))
        self.assertEqual((self.built, self.saved()), ([], {}))

    # -- funnel-domain ---------------------------------------------------

    def bind(self, client, *, click=None, clicks=None):
        """Run the real bind_domain against a fake CRM browser."""
        _, real = _load_skill6()
        clicks = [] if clicks is None else clicks

        def options(page, step):
            for action in step["steps"]:
                if action["action"] == "click" and action["target"]["value"] in ("Save", "button#save-funnel"):
                    clicks.append(1)
                    client.saved_on.append(page.url)
                    (click or (lambda: client.funnel.update(domainId="domain")))()

        ui = types.SimpleNamespace(validate_job=real.validate_job, options=options,
                                   assert_tenant=lambda *a: None,
                                   option_locator=lambda *a: Mock(count=lambda: 1))
        page = Mock()

        def load(page, ui, workspace, sources):
            page.url = workspace["start_url"]
            client.viewed.append(page.url)
            site = sources.get("routes", "").partition("funnelId=")[2].partition("&")[0]
            if site and site != "funnel":
                if site not in client.lookups:
                    raise TimeoutError
                return {"routes": {"data": client.lookups[site], **client.answer}}
            data = {"domains": {"domains": [{"id": "domain", "url": HOST, "deleted": False,
                                             "locationId": "loc", "companyId": "agency"}]},
                    "funnel": {"data": client.funnel},
                    "routes": {"data": [{"locationId": "loc", "funnelId": "funnel", "type": "step",
                                         "typeId": "step", "domain": HOST, "path": PATH, "deleted": False},
                                        *client.own_rows]}}
            if client.domains is not None:
                data["domains"] = client.domains
            return {name: data[name] for name in sources}

        observed = {name: {"state": "observed", "id": self.bindings[key]} for name, key in
                    (("step", "stepId"), ("page-shell", "pageId"), ("page-content", "pageId"))}
        with patch.object(domain, "_load", load), patch.object(domain, "require_fence", lambda: None), \
                open_journal(Path(self.state_root) / "journal.json", SCOPE) as state:
            state.state["operations"].update(observed)
            bind_domain(client, page, ui, self.plan, self.bindings, state)
        return clicks

    def test_domain_record_is_built_and_bound(self):
        self.assertEqual(self.bind(self.client()), [1])
        value = self.saved()["install/pageOperations/funnel-domain"]["value"]
        self.assertEqual((value["approvalRef"], value["domainId"], value["path"], value["fields"]["funnelPath"]),
                         ("setup-ok", "domain", PATH, "root-abc"))

    @staticmethod
    def neighbour(client, kind="funnel", path="/elsewhere", alias=None):
        """Another site already on the chosen domain, with the lookups the app would show."""
        client.others.append({**client.funnel, "_id": "near", "type": kind, "domainId": "domain",
                              "url": "near-root", "steps": [{"id": "near-step", "url": path}]})
        row = {"locationId": "loc", "funnelId": "near", "domain": HOST, "deleted": False}
        client.lookups["near"] = [{**row, "_id": "l1", "type": "step", "typeId": "near-step", "path": path}]
        if alias:
            client.lookups["near"].append({**row, "_id": "l2", "type": "step", "typeId": "old", "path": alias})

    def test_domain_shared_with_other_sites_is_observed_then_bound(self):
        for kind, view in (("funnel", "funnels/near/steps/near-step/overview"), ("website", "websites/near/pages")):
            with self.subTest(kind):
                self.setUp()
                client = self.client()
                self.neighbour(client, kind)
                self.assertEqual(self.bind(client), [1])
                self.assertIn(f"{ORIGIN}/v2/location/loc/funnels-websites/{view}", client.viewed)
                checks = self.saved()["install/pageOperations/funnel-domain"]["value"]["routeChecks"]
                self.assertEqual(checks[PATH]["linkedInventory"][kind], 1)

    def test_linked_site_limits_stop_before_loading(self):
        for name, message in (("MAX_LINKED_SITES", "more than 0 cannot"), ("MAX_LOOKUP_SECONDS", "took more than")):
            client = self.client()
            self.neighbour(client)
            with self.subTest(name), patch.object(domain, name, 0 if name == "MAX_LINKED_SITES" else -1), \
                    self.assertRaisesRegex(InstallationBlocked, message):
                self.bind(client)
            self.assertFalse([url for url in client.viewed if "/near/" in url])
            self.assertEqual(self.saved(), {})

    def test_unobservable_website_is_named(self):
        client = self.client()
        self.neighbour(client, "website")
        client.lookups.clear()
        with self.assertRaisesRegex(InstallationBlocked, 'website "Approved" on this domain cannot be observed'):
            self.bind(client)

    def test_domain_refusals_save_and_write_nothing(self):
        cases = {
            "setup approval": lambda c: c.profile["target"].pop("setupApprovalRef"),
            "conflicts": lambda c: c.redirects.append(
                {"_id": "r", "locationId": "loc", "deleted": False, "type": "redirect",
                 "domain": HOST, "path": PATH}),
            "route conflicts": lambda c: self.neighbour(c, path=PATH),
            "cannot be observed": lambda c: (self.neighbour(c), c.lookups.clear()),
            "already answers /text-test": lambda c: self.neighbour(c, alias=PATH),
            "route evidence requires": lambda c: (self.neighbour(c), c.lookups["near"].pop(0)),
            "identity, domain or step": lambda c: c.funnel.update(domainId="someone-else"),
        }
        for message, change in cases.items():
            client, clicks = self.client(), []
            change(client)
            with self.subTest(message), self.assertRaisesRegex(InstallationBlocked, message):
                self.bind(client, clicks=clicks)
            self.assertEqual((clicks, self.saved()), ([], {}))
        self.plan["url"] = self.bindings["url"] = f"https://unconnected.example.test{PATH}"
        with self.assertRaisesRegex(InstallationBlocked, "connected domain"):
            self.bind(self.client())
        self.assertEqual(self.saved(), {})

    def refused(self, client, message):
        clicks = []
        with self.assertRaisesRegex(InstallationBlocked, message):
            self.bind(client, clicks=clicks)
        self.assertEqual((clicks, self.saved()), ([], {}))

    def test_unrecognised_lookup_answer_is_never_no_match(self):
        row = {"locationId": "loc", "funnelId": "near", "deleted": False, "_id": "l9", "type": "step"}
        rows = {"B null path": {**row, "path": None}, "blank path": {**row, "path": " "}, "missing path": row,
                "C other key": {**row, "url": PATH}, "D catch-all": {**row, "path": "/o", "routeAllRequests": True}}
        answers = {"K meta.total": {"meta": {"total": 50}}, "L next page": {"hasMore": True, "nextPageUrl": "x"},
                   "M totalCount": {"totalCount": 50}, "count": {"count": 50}, "total": {"total": "1"}}
        named = {"B null path": "path", "blank path": "path", "missing path": "path",
                 "C other key": "unknown url", "D catch-all": "unknown routeAllRequests", "K meta.total": "unknown meta",
                 "L next page": "unknown hasMore", "M totalCount": "unknown totalCount", "count": "count",
                 "total": "total"}
        for case, message in named.items():
            with self.subTest(case):
                client = self.client()
                self.neighbour(client)
                if case in rows:
                    client.lookups["near"].append(rows[case])
                client.answer = answers.get(case, {})
                self.refused(client, f"unrecognised or missing fields: .*{message}")

    def test_collision_names_the_site_and_path(self):
        client = self.client()
        self.neighbour(client, path=PATH)
        self.refused(client, 'funnel "Approved" already answers /text-test')
        client = self.client()
        self.neighbour(client, path=PATH)
        client.lookups["near"][0]["path"] = "/elsewhere"
        self.refused(client, 'funnel "Approved" at /text-test')

    def test_draft_safe_is_saved_as_an_assumption(self):
        self.bind(self.client())
        value = self.saved()["install/pageOperations/funnel-domain"]["value"]
        self.assertEqual(value["inventory"]["draftSafe"], domain.ASSUMED)
        captured = {**value, "evidenceRef": "captured-by-operator"}
        with self.assertRaisesRegex(InstallationBlocked, "safe draft"):
            domain._sources(self.client(), captured)
        domain._sources(self.client(), {**captured, "inventory": {**value["inventory"], "draftSafe": True}})

    def test_bad_recipe_saves_nothing_and_a_fixed_one_is_accepted(self):
        for part, steps in (("mutation", [{"action": "click", "target": {"by": "text", "value": "Publish"}}]),
                            ("before", [{"action": "click", "target": SEEN["target"]}])):
            def made(name, values):
                return {**recipe(name, values), part: steps}
            with self.subTest(part), patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=made)}):
                with self.assertRaises(Exception):
                    self.bind(self.client())
                self.assertEqual(self.saved(), {})
        self.assertEqual(self.bind(self.client()), [1])

    def test_domains_answer_of_the_wrong_type_is_refused(self):
        for payload in ([], 5):
            client = self.client()
            client.domains = payload
            with self.subTest(payload=payload):
                self.refused(client, "Connected domain inventory is unavailable")

    def test_resume_after_interrupted_save_writes_and_records_once(self):
        client, clicks = self.client(), []

        def applied_then_lost():
            client.funnel.update(domainId="domain")
            raise ConnectionError

        with self.assertRaises(ConnectionError):
            self.bind(client, click=applied_then_lost, clicks=clicks)
        first = self.saved()
        resumed = self.client()
        resumed.funnel.update(domainId="domain")
        self.bind(resumed, clicks=clicks)
        self.assertEqual((clicks, self.saved(), self.built), ([1], first, ["funnel-domain"]))

    def test_resume_never_repeats_a_write_with_unknown_result(self):
        clicks = []

        def lost():
            raise ConnectionError

        with self.assertRaises(ConnectionError):
            self.bind(self.client(), click=lost, clicks=clicks)
        with self.assertRaisesRegex(InstallationBlocked, "reconciliation"):
            self.bind(self.client(), clicks=clicks)
        self.assertEqual(clicks, [1])

    # -- a catch-all on another site: pilot only, proved again after the Save

    def pilot(self, mode="1"):
        env = patch.dict(os.environ, {"AD_TO_TEXT_PILOT_ONLY": mode})
        env.start()
        self.addCleanup(env.stop)

    def catch_all(self):
        client = self.client()
        self.neighbour(client)
        client.others[0]["steps"][0]["routeAllRequests"] = True
        return client

    def test_pilot_accepts_another_sites_catch_all_and_proves_both_after_the_save(self):
        self.pilot()
        client = self.catch_all()
        self.assertEqual(self.bind(client), [1])
        self.assertEqual(client.saved_on, [f"{ORIGIN}/v2/location/loc/funnels-websites/funnels/funnel/settings"])
        self.assertIn(f"{ORIGIN}/v2/location/loc/funnels-websites/funnels/funnel/steps/step/overview", client.viewed)

    def test_another_site_changed_during_the_attach_is_reported(self):
        cases = {"catch-all flag lost": lambda site: site["steps"][0].pop("routeAllRequests"),
                 "address changed": lambda site: site["steps"][0].update(url="/moved"),
                 "domain changed": lambda site: site.update(domainId="someone-else")}
        for name, change in cases.items():
            self.setUp()
            self.pilot()
            client, clicks = self.catch_all(), []

            def click():
                client.funnel.update(domainId="domain")
                change(client.others[0])

            with self.subTest(name):
                with self.assertRaisesRegex(InstallationBlocked, "Another site on this domain changed"):
                    self.bind(client, click=click, clicks=clicks)
                self.assertEqual(clicks, [1])

    def test_catch_all_outside_the_pilot_is_refused(self):
        for mode in ("0", ""):
            self.pilot(mode)
            with self.subTest(mode=mode):
                self.refused(self.catch_all(), "catch-all routes")
        del os.environ["AD_TO_TEXT_PILOT_ONLY"]
        self.refused(self.catch_all(), "catch-all routes")

    def test_pilot_still_refuses_aliases_our_path_and_our_own_catch_all(self):
        self.pilot()

        def near(**change):
            client = self.client()
            self.neighbour(client)
            client.others[0]["steps"][0].update(change)
            return client

        self.refused(near(additionalRoutes=["/also"]), "catch-all routes")
        for url in (PATH, "/TeXt-Test/", "/%74ext-test", "/ROOT-ABC", "/*"):
            with self.subTest(url):
                self.refused(near(url=url), "conflicts with the approved path")
        client = self.client()
        client.funnel["steps"][0]["routeAllRequests"] = True
        self.refused(client, "exact single campaign step")

    def test_the_catch_all_site_is_still_checked_for_everything_else(self):
        self.pilot()
        for change, message in (({"url": PATH}, "conflicts with the approved path"),
                                ({"additionalRoutes": ["/also"]}, "catch-all routes"),
                                ({"routeAllRequests": "yes"}, "catch-all routes")):
            client = self.catch_all()
            client.others[0]["steps"][0].update(change)
            with self.subTest(change=change):
                self.refused(client, message)

    def test_a_step_added_to_another_site_during_the_attach_is_not_refused(self):
        self.pilot()
        client = self.client()
        self.neighbour(client)

        def click():
            client.funnel.update(domainId="domain")
            client.others[0]["steps"].append({"id": "added", "url": "/added"})

        self.assertEqual(self.bind(client, click=click), [1])

    # -- the shape saved from the CRM, on a busy shared domain -----------

    def busy(self):
        """9 funnels, 1 website and 39 pages already on the host. All values are made up."""
        client, stamp = self.client(), "2026-01-01T00:00:00.000Z"
        client.answer = {"traceId": "trace"}
        for number, pages in enumerate([3] * 9 + [12]):
            site, kind = f"site{number}", "website" if number == 9 else "funnel"
            steps = [{"id": f"{site}-s{n}", "url": f"/{site}-p{n}"} for n in range(pages)]
            client.others.append({**client.funnel, "_id": site, "type": kind, "name": site, "domainId": "domain",
                                  "url": f"{site}-root", "steps": steps})
            client.lookups[site] = [{
                "_id": f"l-{step['id']}", "locationId": "loc", "funnelId": site, "type": "step", "typeId": step["id"],
                "domain": HOST, "path": step["url"], "pathLowercase": step["url"], "deleted": False, "steps": [],
                "dateAdded": stamp, "dateUpdated": stamp, "updatedAt": stamp} for step in steps]
            client.lookups[site][0].update(publishStatus="published", publishStatusUpdatedAt=stamp,
                                           publishStatusUpdatedBy="someone", action=None, target="made-up")
        return client

    def test_busy_shared_domain_is_accepted_with_one_save_on_the_new_funnel(self):
        client = self.busy()
        self.assertEqual(sum(len(site["steps"]) for site in client.others), 39)
        self.assertEqual(self.bind(client), [1])
        self.assertEqual(client.saved_on, [f"{ORIGIN}/v2/location/loc/funnels-websites/funnels/funnel/settings"])
        checks = self.saved()["install/pageOperations/funnel-domain"]["value"]["routeChecks"]
        self.assertEqual((checks[PATH]["linkedInventory"], checks[PATH]["inventorySteps"],
                          checks[PATH]["stepsWithIdenticalLookupPath"]), ({"website": 1, "funnel": 9}, 39, 39))

    def test_busy_shared_domain_refusals_click_nothing(self):
        cases = {
            "used path": ({"path": PATH, "pathLowercase": PATH}, "already answers /text-test"),
            "used lowercase path": ({"path": PATH.upper(), "pathLowercase": PATH}, "already answers /text-test"),
            "lowercase path disagrees": ({"pathLowercase": "/another"}, "fields: pathLowercase"),
            "used path, deleted row": ({"path": PATH, "pathLowercase": PATH, "deleted": True},
                                       "already answers /text-test"),
            "used path, unpublished": ({"path": PATH.upper(), "pathLowercase": PATH, "publishStatus": "draft"},
                                       "already answers /text-test"),
            "action on our path": ({"path": PATH, "pathLowercase": PATH, "action": "url",
                                    "target": "https://elsewhere.example.test"}, "already answers /text-test"),
            "target on our root": ({"path": "/root-abc", "pathLowercase": "/root-abc",
                                    "target": "https://elsewhere.example.test"}, "already answers /root-abc"),
            "action on a pattern": ({"path": "/*", "pathLowercase": "/*", "action": "url"}, "requires reconciliation"),
            "redirect type": ({"type": "Redirect"}, "could be a redirect"),
            "unknown row name": ({"redirectTo": None}, "unknown redirectTo"),
            "lowercase path not text": ({"pathLowercase": [PATH]}, "fields: pathLowercase"),
        }
        for name, (change, message) in cases.items():
            client = self.busy()
            client.lookups["site9"][5].update(change)
            with self.subTest(name):
                self.refused(client, message)
        client = self.busy()
        client.answer["cursor"] = None
        self.refused(client, "unknown cursor")

    def test_measured_names_with_the_wrong_value_type_are_refused(self):
        wrong = {"steps": "x", "action": 1, "target": {}, "publishStatus": True, "publishStatusUpdatedBy": [],
                 "dateAdded": {}, "dateUpdated": True, "updatedAt": [], "publishStatusUpdatedAt": {}}
        for name, value in wrong.items():
            client = self.busy()
            client.lookups["site9"][5][name] = value
            with self.subTest(name):
                self.refused(client, f"fields: {name}$")
        client = self.busy()
        client.answer["traceId"] = {}
        self.refused(client, "fields: traceId$")

    def test_rows_shaped_as_the_live_read_are_accepted(self):
        """11 funnels and 1 website, 108 rows, `steps` on 107, five more names on 48. Values are made up."""
        client, stamp, number = self.client(), "2026-01-01T00:00:00.000Z", 0
        client.answer = {"traceId": "trace"}
        for index in range(12):
            site, kind = f"site{index}", "website" if index == 11 else "funnel"
            steps = [{"id": f"{site}-s{n}", "url": f"/{site}-p{n}"} for n in range(9)]
            client.others.append({**client.funnel, "_id": site, "type": kind, "name": site, "domainId": "domain",
                                  "url": f"{site}-root", "steps": steps})
            client.lookups[site] = []
            for step in steps:
                row = {"_id": f"l-{step['id']}", "dateAdded": stamp, "dateUpdated": stamp, "deleted": False,
                       "domain": HOST, "funnelId": site, "locationId": "loc", "path": step["url"],
                       "pathLowercase": step["url"], "type": "step", "typeId": step["id"], "updatedAt": stamp}
                if number != 107:
                    row["steps"] = []
                if number < 48:
                    row.update(action="made-up", target="made-up", publishStatus="made-up",
                               publishStatusUpdatedAt=stamp, publishStatusUpdatedBy="made-up")
                client.lookups[site].append(row)
                number += 1
        rows = [row for found in client.lookups.values() for row in found]
        self.assertEqual((len(rows), sum("steps" in r for r in rows), sum("action" in r for r in rows)), (108, 107, 48))
        self.assertEqual(self.bind(client), [1])
        checks = self.saved()["install/pageOperations/funnel-domain"]["value"]["routeChecks"]
        self.assertEqual((checks[PATH]["inventorySteps"], checks[PATH]["stepsWithIdenticalLookupPath"]), (108, 108))

    # -- a lookup the screen filtered by typeId is not the full list -----

    @staticmethod
    def screen(*urls):
        """A browser page that only answers the given GET addresses."""
        page = Mock()

        @contextlib.contextmanager
        def expect_response(predicate, timeout):
            event = types.SimpleNamespace()
            yield event
            for url in urls:
                response = Mock(url=url, status=200, from_service_worker=False)
                response.request = Mock(method="GET", redirected_from=None)
                response.json.return_value = {"data": [], "traceId": "trace"}
                if predicate(response):
                    event.value = response
                    return
            raise TimeoutError

        page.expect_response = expect_response
        page.goto = lambda url, **kwargs: setattr(page, "url", url)
        return page

    def test_a_typeid_filtered_lookup_is_never_the_full_list(self):
        full = domain._BACKEND + "lookup/list?funnelId=near&locationId=loc"
        ui = types.SimpleNamespace(assert_tenant=lambda *a: None)
        client = self.client()
        self.neighbour(client)

        def observe(*urls):
            return domain._observe_routes(client, self.screen(*urls), ui, "domain", HOST, (PATH,), client.others)

        for filtered in (full + "&typeId=near-step",
                         domain._BACKEND + "lookup/list?typeId=near-step&funnelId=near&locationId=loc"):
            with self.subTest(filtered), self.assertRaisesRegex(
                    InstallationBlocked, 'funnel "Approved".*only with a typeId filter'):
                observe(filtered)
        # Another funnel's filtered request says nothing about this one.
        with self.assertRaisesRegex(InstallationBlocked, "cannot be observed$"):
            observe(domain._BACKEND + "lookup/list?funnelId=other&locationId=loc&typeId=x")
        self.assertEqual(observe(full + "&typeId=near-step", full)[PATH]["matchingRouteCount"], 0)

    def test_own_route_readback_refuses_a_redirect_or_second_user_of_the_path(self):
        row = {"locationId": "loc", "funnelId": "funnel", "type": "redirect", "typeId": "x", "domain": HOST,
               "path": "/o", "deleted": False}
        cases = {"second path": {**row, "path": PATH}, "second lowercase path": {**row, "pathLowercase": PATH},
                 "redirect action": {**row, "type": "step", "typeId": "step", "path": PATH, "action": "url"},
                 "lowercase path disagrees": {**row, "pathLowercase": "/another"}}
        for name, extra in cases.items():
            self.setUp()
            client = self.busy()
            client.own_rows = [extra]
            with self.subTest(name), self.assertRaisesRegex(InstallationBlocked, "exact selected hostname and path"):
                self.bind(client)


if __name__ == "__main__":
    unittest.main()
