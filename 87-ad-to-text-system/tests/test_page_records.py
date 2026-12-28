"""Page records built during a run: synthetic recipe, fake CRM, real Skill 6 step validator."""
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
from crm.journal import InstallationBlocked, open_journal
from crm.native import _load_skill6
from crm.plan import FOLDER
from crm.publication import ready

SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": "loc",
         "campaignId": "campaign", "revision": 1}
ORIGIN, HOST, PATH = "https://app.example.test", "site.example.test", "/text-test"
CONTENT, PAUSED = "a" * 64, "b" * 64
SEEN = {"action": "expect_text", "value": "Saved", "target": {"by": "text", "value": "Saved"}}


def recipe(name, values):
    """Same contract as crm.templates.recipe."""
    if name == "funnel-domain":
        host, location = values["url"].split("/")[2], values["scope"]["locationId"]
        backend = "https://backend.leadconnectorhq.com/funnels/"
        value = {key: values[key] for key in (
            "scope", "url", "funnelFolderId", "funnelId", "stepId", "pageId", "domainId", "approvalRef",
            "evidenceRef", "observedAt", "permissionRevision", "installationId")}
        value.update(
            approved=True, host=host, path="/" + values["url"].split("/", 3)[3],
            settingsUrl=f"{values['appOrigin']}/v2/location/{location}/funnels-websites/funnels/funnel/settings",
            canonicalRead=backend + "funnel/fetch/funnel",
            fields={"routes": ["data"], "funnel": ["data"], "funnelPath": values["funnelPath"]},
            inventory={**values["inventoryReview"], "domains": f"{backend}domain/?locationId={location}",
                       "lookup": f"{backend}lookup/list?funnelId=funnel&locationId={location}"},
            readback=[SEEN], before=[SEEN],
            mutation=[{"action": "select", "value": host,
                       "target": {"by": "label", "value": "Domain", "scope": "#add-remove-domain"}},
                      {"action": "click", "target": {"by": "role", "role": "button", "value": "Save"}}, SEEN])
        if "routeChecks" in values:
            value["routeChecks"] = values["routeChecks"]
        return value
    value = {"canonicalRead": f"https://backend.leadconnectorhq.com/funnels/page/{values['pageId']}",
             "fields": {key: [key] for key in
                        ("page_id", "location_id", "page_version", "page_type", "url", "fragment")},
             "readback": [SEEN], "before": [SEEN],
             "terminal": {"by": "role", "role": "button", "value": "Publish"}}
    if name == "page-pause":
        value["pausedContentDigest"] = PAUSED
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
        self.others, self.redirects = [], []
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

        def publish_approval(client, plan, bindings):
            return {"approvalRef": "owner-ok", "evidenceRoot": str(client.state_root / "evidence")}

        def require_publish(ref, *, location_id, page_id, evidence_root):
            if page_id != self.approved_page:
                raise InstallationBlocked("approval names another page")
            return {"location_id": location_id}

        self.modules = {"crm.templates": types.SimpleNamespace(recipe=built),
                        "crm.page_evidence": types.SimpleNamespace(publish_approval=publish_approval),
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
                         ("owner-ok", "page", f"{ORIGIN}/v2/location/loc/page-builder/page"))

    def test_pause_record_is_built_for_its_command(self):
        plan = {**self.plan, "commandRevision": 2}
        ready(self.client(), "page-pause", plan, self.bindings)
        self.assertEqual(list(self.saved()), ["2/pageOperations/page-pause"])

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

    # -- funnel-domain ---------------------------------------------------

    def bind(self, client, *, click=None, clicks=None):
        """Run the real bind_domain against a fake CRM browser."""
        _, real = _load_skill6()
        clicks = [] if clicks is None else clicks

        def options(page, step):
            for action in step["steps"]:
                if action["action"] == "click" and action["target"]["value"] in ("Save", "button#save-funnel"):
                    clicks.append(1)
                    (click or (lambda: client.funnel.update(domainId="domain")))()

        ui = types.SimpleNamespace(validate_job=real.validate_job, options=options,
                                   assert_tenant=lambda *a: None,
                                   option_locator=lambda *a: Mock(count=lambda: 1))
        page = Mock()

        def load(page, ui, workspace, sources):
            page.url = workspace["start_url"]
            data = {"domains": {"domains": [{"id": "domain", "url": HOST, "deleted": False,
                                             "locationId": "loc", "companyId": "agency"}]},
                    "funnel": {"data": client.funnel},
                    "routes": {"data": [{"locationId": "loc", "funnelId": "funnel", "type": "step",
                                         "typeId": "step", "domain": HOST, "path": PATH, "deleted": False}]}}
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

    def test_domain_refusals_save_and_write_nothing(self):
        cases = {
            "setup approval": lambda c: c.profile["target"].pop("setupApprovalRef"),
            "conflicts": lambda c: c.redirects.append(
                {"_id": "r", "locationId": "loc", "deleted": False, "type": "redirect",
                 "domain": HOST, "path": PATH}),
            "other sites": lambda c: c.others.append(
                {**c.funnel, "_id": "taken", "domainId": "domain", "steps": [{"url": PATH}]}),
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


if __name__ == "__main__":
    unittest.main()
