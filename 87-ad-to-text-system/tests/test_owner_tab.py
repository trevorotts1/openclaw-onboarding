"""Owner-tab mode, plan 1.3: rows 1 to 8 pass on recorded-shape answers and refuse by name.

The mode is on for every check here (AD_TO_TEXT_CRM_SCREEN=owner-tab). The CRM,
the saved-token reader, the managed browser and the owner's yes are fakes. No
live calls, no browser launch, no Chrome profile or cookies.
"""
import contextlib
import copy
import hashlib
import json
import os
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crm import domain as domain_module, native, owner_tab_page, publication, token_read
from crm.domain import read_domain_api
from crm.highlevel import owner_tab_mode
from crm.journal import InstallationBlocked, Journal, WriteRefused, digest
from crm.managed import ManagedClient
from crm.plan import FOLDER, https
from crm.tests import test_page_evidence as base

LOC = "loc"
MODE = {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}


def token_reply(url, body, status=200):
    """The screen-shaped reply the token reader returns, as a Recorded answer."""
    return token_read._Reply(url, status, json.dumps(body).encode())


def plain_reply(url, body, status=200):
    return types.SimpleNamespace(url=url, status=status, from_service_worker=False,
                                 request=types.SimpleNamespace(method="GET", redirected_from=None),
                                 json=lambda: copy.deepcopy(body))


class BrowserDoorTests(unittest.TestCase):
    """Plan 1.3: with the mode on, ManagedClient.browser raises; other values keep the old guard."""

    def test_mode_on_browser_raises_and_other_values_keep_the_default_guard(self):
        client = object.__new__(ManagedClient)
        with patch.dict(os.environ, MODE):
            with self.assertRaisesRegex(InstallationBlocked, "owner-tab mode: the build has no browser"):
                with client.browser({}):
                    pass
        for env in ({}, {"AD_TO_TEXT_CRM_SCREEN": "other"}):
            with patch.dict(os.environ, env, clear=True), \
                    self.assertRaisesRegex(InstallationBlocked, "authenticated managed loopback browser"):
                with client.browser({}):
                    pass

    def test_owner_tab_mode_reads_the_writer_setting_by_name(self):
        with patch.dict(os.environ, MODE):
            self.assertTrue(owner_tab_mode())
        for env in ({}, {"AD_TO_TEXT_CRM_SCREEN": "other"}):
            with patch.dict(os.environ, env, clear=True):
                self.assertFalse(owner_tab_mode())


# -- Row 1: SMS primary dashboard read ---------------------------------------

DASHBOARD = "https://services.leadconnectorhq.com/ai-employees/employees/dashboard/search"
SMS_AGENTS = [{"id": "one", "locationId": LOC, "isPrimary": True},
              {"id": "two", "locationId": LOC, "isPrimary": False}]
SMS_DASH = {"count": 2, "totalCount": 2, "employees": [
    {"id": "one", "locationId": LOC, "channels": [{"name": "SMS", "isPrimary": True}]},
    {"id": "two", "locationId": LOC, "channels": [{"name": "SMS", "isPrimary": False}]}]}


class Row1SmsPrimaryTests(unittest.TestCase):
    def client(self, agents=None):
        c = object.__new__(ManagedClient)
        c.location = LOC
        source = SMS_AGENTS if agents is None else agents
        c.api = types.SimpleNamespace(search_agents=lambda: copy.deepcopy(source))
        return c

    def read(self, client, dash=None, url=None):
        url = url or DASHBOARD + f"?locationId={LOC}&limit=50"
        body = SMS_DASH if dash is None else dash
        reads = []

        def get(_client, address):
            reads.append(address)
            return plain_reply(url or address, body)

        with patch.dict(os.environ, MODE), patch("crm.token_read.get", get):
            result = client.sms_primary({})
            return result, reads

    def test_row1_passes_on_recorded_shape_answers(self):
        result, reads = self.read(self.client())
        self.assertEqual(result, "one")
        self.assertEqual(reads, [DASHBOARD + f"?locationId={LOC}&limit=50"])
        with patch.dict(os.environ, MODE), \
                patch("crm.token_read.get", lambda c, u: plain_reply(u, SMS_DASH)):
            self.assertEqual(self.client().sms_primary({}, target_id="two"), "one")

    def test_row1_refuses_wrong_location_and_mismatched_inventories(self):
        wrong_location = copy.deepcopy(SMS_DASH)
        wrong_location["employees"][1]["locationId"] = "other"
        for case, dash, url in (
                ("employee row location", wrong_location, None),
                ("dashboard answer location", SMS_DASH, DASHBOARD + "?locationId=other&limit=50"),
                ("missing count", {"count": 3, "totalCount": 2, "employees": SMS_DASH["employees"]}, None),
                ("two primaries", {"count": 2, "totalCount": 2, "employees": [
                    {"id": "one", "locationId": LOC, "channels": [{"name": "SMS", "isPrimary": True}]},
                    {"id": "two", "locationId": LOC, "channels": [{"name": "SMS", "isPrimary": True}]}]}, None)):
            with self.subTest(case), self.assertRaises(InstallationBlocked):
                self.read(self.client(), dash=dash, url=url)
        agents = [{"id": "one", "locationId": LOC, "isPrimary": True},
                  {"id": "three", "locationId": LOC, "isPrimary": False}]
        with self.subTest("v3 agents differ from dashboard"), self.assertRaises(InstallationBlocked):
            self.read(self.client(agents=agents))
        with patch.dict(os.environ, MODE), \
                patch("crm.token_read.get", lambda c, u: plain_reply(u, SMS_DASH)), \
                self.assertRaises(InstallationBlocked):
            self.client().sms_primary({}, target_id="one")  # the primary is not a responder


# -- Row 2: conversation assignment -----------------------------------------

CLIENT_ORIGIN = "https://app.convertandflow.com"


class Row2AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.pilot = dict(locationId=LOC, locationName="Workshop", pilotOnly=True,
                          pilotContactIds=["contact"])
        self.proof = dict(locationId=LOC, contactId="contact")
        self.config = dict(id="thread", contactId="contact", conversationId="thread",
                           locationId=LOC, assignedEmployee={"id": "agent"}, status="active")
        self.detail = dict(id="agent", mode="off", locationId=LOC, channels=["SMS"])
        self.reads = []

        def request(method, path, **opts):
            if path.startswith("/conversation-ai/agents/"):
                return dict(self.detail)
            return {"/contacts/contact": {"contact": {"id": "contact", "locationId": LOC}},
                    "/conversations/search": {"conversations": [
                        {"id": "thread", "contactId": "contact", "locationId": LOC}]}}[path]

        api = Mock(location=LOC)
        api.search_agents.return_value = [dict(self.detail)]
        api.request.side_effect = request
        self.client = Mock(location=LOC, location_name="Workshop", origin=CLIENT_ORIGIN, api=api)

    def answer(self, _client, url):
        path = urlsplit(url).path
        data = copy.deepcopy(self.config if path == "/conversations-ai/employeeConfigs" else self.detail)
        self.reads.append(url)
        return plain_reply(url, data)

    def observe(self):
        from crm.pilot_assignment import observe
        with patch.dict(os.environ, MODE), patch("crm.token_read.get", self.answer):
            return observe(self.client, self.pilot, self.proof)

    def test_row2_passes_on_recorded_shape_answers(self):
        result = self.observe()
        self.assertEqual((result.employee_id, result.status, result.mode), ("agent", "active", "off"))
        self.client.browser.assert_not_called()
        self.assertEqual([urlsplit(url).path for url in self.reads],
                         ["/conversations-ai/employeeConfigs", "/ai-employees/employees/agent"])

    def test_row2_refuses_wrong_location_and_unproven_answers(self):
        cases = {
            "detail location": lambda: self.detail.update(locationId="other"),
            "config location": lambda: self.config.update(locationId="other"),
            "no SMS channel": lambda: self.detail.update(channels=["Email"]),
            "unknown status": lambda: self.config.update(status="unknown"),
            "not assigned": lambda: self.config.update(assignedEmployee={}),
            "mode not read back by v3": lambda: self.detail.update(mode="auto-pilot"),
        }
        for name, change in cases.items():
            self.setUp()
            change()
            with self.subTest(name), self.assertRaises(InstallationBlocked):
                self.observe()


# -- Row 3: hand-made page adoption read -------------------------------------

BACKEND = "https://backend.leadconnectorhq.com"
FRAGMENT = ('<section class="ats-live"><div class="ats-hero"><p>Text Me Now</p>'
            '<p>Here is your priority code: ZX1</p></div></section>')
SEO = {"title": "Approved title", "description": "Approved description", "author": "Founder",
       "canonical": "https://example.test/sms", "canonical_host": "example.test",
       "page_copy": "Text Me Now", "keywords": ["text me now", "priority code", "sms"]}
FUNNEL_FETCH = BACKEND + "/funnels/funnel/fetch/funnel1"
FOLDER_LIST = BACKEND + "/funnels/funnel/folder/list?locationId=loc&type=funnel"
PAGE_RECORD = BACKEND + "/funnels/page/page1"
PAGE_DATA = BACKEND + "/funnels/builder/page/data?pageId=page1"


class Row3Api:
    def __init__(self, funnel_rows, folder_answer):
        self.funnel_rows = funnel_rows
        self.folder_answer = folder_answer
        self.calls = []

    def request(self, method, path, **opts):
        self.calls.append((method, path))
        if path == "/funnels/funnel/list":
            return {"count": len(self.funnel_rows), "funnels": copy.deepcopy(self.funnel_rows)}
        if path == "/funnels/funnel/folder/list":
            return copy.deepcopy(self.folder_answer)
        raise AssertionError((method, path))


class Row3PageAdoptionTests(unittest.TestCase):
    """owner_tab_page.draft_page: recorded answers pass every readable check; refusals are named."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []

    def plan(self, **changes):
        return {"locationId": LOC, "companyId": "co", "workspaceId": "ws", "campaignId": "camp",
                "revision": 1, "name": "Ad Name", "folder": "Folder Name",
                "url": "https://example.test/sms", "founder": "Founder", "publish": False,
                "permissionRevision": "grant", "installationId": "install",
                "fragmentDigest": digest(FRAGMENT), **changes}

    def folder_answer(self, **changes):
        row = {"id": "folder1", "name": "Folder Name", "locationId": LOC, "type": "funnel", "deleted": False}
        return [{**row, **changes}]

    def funnel_row(self, **changes):
        return {"_id": "funnel1", "locationId": LOC, "deleted": False, "type": "funnel",
                "parentId": "folder1", "name": "Ad Name", "url": "/container", "domainId": "",
                "steps": [{"id": "step1", "url": "/sms", "pages": ["page1"]}], **changes}

    def funnel_answer(self, **changes):
        data = {"_id": "funnel1", "locationId": LOC, "name": "Ad Name", "deleted": False,
                "type": "funnel", "parentId": "folder1", "url": "/container",
                "steps": [{"id": "step1", "name": "Ad Name SMS", "url": "/sms", "pages": ["page1"]}]}
        if "steps" in changes:
            data["steps"] = changes.pop("steps")
        return {"data": {**data, **changes}}

    def record_answer(self, **changes):
        meta = {"title": SEO["title"], "description": SEO["description"], "author": SEO["author"],
                "canonicalMeta": [{"content": SEO["canonical"]}], "keywords": ", ".join(SEO["keywords"])}
        return {"_id": "page1", "locationId": LOC, "funnelId": "funnel1", "stepId": "step1",
                "deleted": False, "pageVersion": 2, "versionHistory": [{"pageType": "draft"}],
                "meta": meta, **changes}

    def builder_answer(self, code=FRAGMENT, **changes):
        data = base.page_data()
        element = next(item for item in data["sections"][0]["elements"] if item.get("meta") == "custom-code")
        element.update(id="code1", extra={"customCode": {"value": {"rawCustomCode": code}}})
        return {**data, "pageId": "page1", "stepId": "step1", "funnelId": "funnel1",
                "locationId": LOC, "traceId": "t", **changes}

    def run_draft(self, *, funnel=None, record=None, builder=None, funnel_row=None,
                  folder=None, patch_seo=False, plan=None, fragment=FRAGMENT):
        plan = plan or self.plan()
        replies = {
            FOLDER_LIST: self.folder_answer() if folder is None else folder,
            FUNNEL_FETCH: self.funnel_answer() if funnel is None else funnel,
            PAGE_RECORD: self.record_answer() if record is None else record,
            PAGE_DATA: self.builder_answer() if builder is None else builder,
        }
        bridge = types.SimpleNamespace(
            location=LOC, origin=CLIENT_ORIGIN,
            api=Row3Api([self.funnel_row() if funnel_row is None else funnel_row],
                        self.folder_answer() if folder is None else folder))

        def token_get(_client, url):
            self.calls.append(url)
            return token_reply(url, replies[url])

        self.state = Journal(Path(self.tmp.name) / "crm.json", {"scope": None, "operations": {}})
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, MODE))
        stack.enter_context(patch.object(owner_tab_page, "mobile_copy_offline", lambda *a: None))
        stack.enter_context(patch("crm.token_read.get", token_get))
        if patch_seo:
            stack.enter_context(patch.object(owner_tab_page, "_compare_seo", lambda *a: None))
        return owner_tab_page.draft_page(
            bridge, plan, fragment, SEO, self.state, location=LOC, origin=CLIENT_ORIGIN,
            names={"funnel": plan["name"], "step": plan["name"] + " SMS"},
            page_target=https(plan["url"]))

    def operations(self):
        return self.state.state["operations"]

    def test_row3_recorded_shape_answers_pass_the_readable_checks(self):
        result = self.run_draft()
        self.assertEqual(self.calls, [FOLDER_LIST, FUNNEL_FETCH] * 4 + [PAGE_RECORD, PAGE_DATA])
        ops = self.operations()
        self.assertEqual((ops["step"]["state"], ops["step"]["id"]), ("observed", "step1"))
        self.assertEqual((ops["page-shell"]["state"], ops["page-shell"]["id"]), ("observed", "page1"))
        self.assertEqual((ops["page-content"]["state"], ops["page-content"]["id"]), ("observed", "page1"))
        self.assertEqual(result["funnelFolderId"], "folder1")
        self.assertEqual(result["codeElementId"], "code1")
        fragment_file = Path(self.tmp.name) / "approved-page-fragment.html"
        self.assertEqual(fragment_file.read_text(), FRAGMENT)
        self.assertEqual(fragment_file.stat().st_mode & 0o077, 0)

    def test_row3_refuses_changed_seo_fields(self):
        record = self.record_answer()
        record["meta"] = {**record["meta"], "title": "Other title"}
        with self.assertRaisesRegex(InstallationBlocked, "SEO title differs"):
            self.run_draft(record=record)
        self.setUp()
        record = self.record_answer()
        record["meta"] = {**record["meta"], "keywords": "text me now, priority code, other"}
        with self.assertRaisesRegex(InstallationBlocked, "SEO keywords differs"):
            self.run_draft(record=record)
        self.setUp()
        record = self.record_answer()
        del record["meta"]
        with self.assertRaisesRegex(InstallationBlocked, "no readable SEO fields"):
            self.run_draft(record=record)

    def test_row3_first_click_card_names_folder_funnel_step_and_path(self):
        with self.assertRaises(WriteRefused) as caught:
            self.run_draft(funnel=self.funnel_answer(steps=[]))
        words = str(caught.exception)
        self.assertTrue(words.startswith("Make the page: "), words)
        self.assertIn('make folder "Folder Name" and funnel "Ad Name" with one step "Ad Name SMS" '
                      "at path /sms", words)
        self.assertIn("press Retry in Command Center", words)
        self.assertEqual(self.operations(), {})

    def test_row3_second_click_card_says_create_from_blank(self):
        no_page = [{"id": "step1", "name": "Ad Name SMS", "url": "/sms", "pages": []}]
        with self.assertRaises(WriteRefused) as caught:
            self.run_draft(funnel=self.funnel_answer(steps=no_page), funnel_row=self.funnel_row(
                steps=[{"id": "step1", "url": "/sms", "pages": []}]))
        words = str(caught.exception)
        self.assertTrue(words.startswith("Make the page: "), words)
        self.assertIn('folder "Folder Name", funnel "Ad Name", step "Ad Name SMS", press Edit, '
                      "then Create from blank", words)
        self.assertEqual(self.operations()["step"]["state"], "observed")
        self.assertNotIn("page-shell", self.operations())

    def test_row3_refuses_wrong_location(self):
        with self.assertRaisesRegex(InstallationBlocked, "does not identify the approved campaign funnel"):
            self.run_draft(funnel=self.funnel_answer(locationId="other"))
        self.setUp()
        with self.assertRaisesRegex(InstallationBlocked, "saved page data is for a different page, step"):
            self.run_draft(builder=self.builder_answer(locationId="other"))

    def test_row3_refuses_wrong_page_id(self):
        with self.assertRaisesRegex(InstallationBlocked, "saved page data is for a different page, step"):
            self.run_draft(builder=self.builder_answer(pageId="page2"))
        self.setUp()
        with self.assertRaisesRegex(InstallationBlocked, "deleted or different page"):
            self.run_draft(record=self.record_answer(_id="page2"))

    def test_row3_refuses_one_changed_character_in_the_code(self):
        changed = FRAGMENT.replace("ZX1", "ZX2")
        with self.assertRaisesRegex(InstallationBlocked, "differs from the approved revision"):
            self.run_draft(builder=self.builder_answer(code=changed))

    def test_row3_refuses_an_extra_element(self):
        builder = self.builder_answer()
        builder["sections"][0]["elements"].append({"type": "element", "meta": "paragraph"})
        with self.assertRaisesRegex(InstallationBlocked, "holds more than the approved Code block") as caught:
            self.run_draft(builder=builder)
        self.assertIn("sections or items other than the one code block", str(caught.exception))

    def test_row3_refuses_tracking_code(self):
        with self.assertRaisesRegex(InstallationBlocked, r"tracking code \(head\)"):
            self.run_draft(builder=self.builder_answer(trackingCode={"head": "<script></script>"}))

    def test_row3_refuses_connected_domain_wrong_folder_and_duplicate_name(self):
        with self.assertRaisesRegex(InstallationBlocked, "no connected domain"):
            self.run_draft(funnel_row=self.funnel_row(domainId="domain1"))
        self.setUp()
        with self.assertRaisesRegex(InstallationBlocked, "absent or not unique"):
            self.run_draft(folder=self.folder_answer(name="Another folder"))
        self.setUp()
        duplicate = self.funnel_row()
        bridge_rows = [duplicate, dict(duplicate, _id="funnel2")]

        def run():
            plan = self.plan()
            bridge = types.SimpleNamespace(location=LOC, origin=CLIENT_ORIGIN,
                                           api=Row3Api(bridge_rows, self.folder_answer()))
            with patch.dict(os.environ, MODE), \
                    patch.object(owner_tab_page, "mobile_copy_offline", lambda *a: None):
                return owner_tab_page.draft_page(
                    bridge, plan, FRAGMENT, SEO, Journal(Path(self.tmp.name) / "j.json",
                                                         {"scope": None, "operations": {}}),
                    location=LOC, origin=CLIENT_ORIGIN,
                    names={"funnel": plan["name"], "step": plan["name"] + " SMS"},
                    page_target=https(plan["url"]))
        with self.assertRaisesRegex(InstallationBlocked, "campaign funnel name is not unique"):
            run()


# -- Row 4: domain connect by hand and the same token reads ------------------

D_SCOPE = {"companyId": "company", "workspaceId": "workspace", "locationId": LOC,
           "campaignId": "campaign", "revision": 1}
D_HOST, D_PATH = "site.example.test", "/text-test"
D_PLAN = {**D_SCOPE, "url": f"https://{D_HOST}{D_PATH}", "name": "Approved", "folder": FOLDER,
          "permissionRevision": "grant", "installationId": "install", "publish": True}
D_BINDINGS = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page"}
D_BACKEND = "https://backend.leadconnectorhq.com/funnels/"
D_DOMAINS = D_BACKEND + "domain/?locationId=loc"
D_FUNNEL = D_BACKEND + "funnel/fetch/funnel"
D_LOOKUP = D_BACKEND + "lookup/list?funnelId=funnel&locationId=loc"


class Row4Client:
    def __init__(self, rows, capture):
        self.scope, self.origin, self.location, self.location_name = D_SCOPE, "https://app.example.test", LOC, "Account"
        self.rows, self.capture = rows, capture
        self.api = types.SimpleNamespace(request=self.request)

    def request(self, method, path, **query):
        if path == "/funnels/funnel/list":
            return {"count": len(self.rows), "funnels": copy.deepcopy(self.rows)}
        if path == "/funnels/lookup/redirect/list":
            return {"count": 0, "data": []}
        raise AssertionError((method, path))

    def _section(self, name):
        if name == "pageOperations":
            return {"funnel-domain": copy.deepcopy(self.capture)}
        if name == "target":
            return {"providerCompanyId": "agency"}
        raise InstallationBlocked(f"missing {name}")


class Row4DomainReadTests(unittest.TestCase):
    def setUp(self):
        self.assigned = True
        self.reads = []
        self.domains = self.domains_answer()
        self.funnel = self.funnel_answer()
        self.lookup = self.lookup_answer()
        self.capture = self.capture_value()

    def funnel_row(self, **changes):
        return {"_id": "funnel", "locationId": LOC, "deleted": False, "type": "funnel",
                "parentId": "folder", "name": "Approved", "url": "/container",
                "domainId": "domain" if self.assigned else "",
                "steps": [{"id": "step", "url": D_PATH, "pages": ["page"]}], **changes}

    def site_row(self, **changes):
        return {"_id": "site", "locationId": LOC, "deleted": False, "type": "website",
                "url": "/website", "domainId": "domain" if self.assigned else "",
                "steps": [{"url": "/earlier", "pages": ["other"]}], **changes}

    def rows(self):
        return [self.funnel_row(), self.site_row()]

    def domains_answer(self, **changes):
        row = {"id": "domain", "companyId": "agency", "locationId": LOC, "deleted": False, "url": D_HOST}
        return {"domains": [{**row, **changes}]}

    def funnel_answer(self, **changes):
        return {"data": {**self.funnel_row(), **changes}}

    def lookup_answer(self, **changes):
        row = {"id": "row1", "locationId": LOC, "funnelId": "funnel", "type": "step", "typeId": "step",
               "domain": D_HOST, "path": D_PATH, "deleted": False}
        return {"data": [{**row, **changes}]}

    def capture_value(self, **changes):
        steps = 1 if self.assigned else 0
        evidence = {"schema": "ats.ghl.route-observation.v1", "locationId": LOC,
                    "providerCompanyId": "agency", "domain": D_HOST, "domainId": "domain",
                    "collisionObserved": False, "allLinkedObjectIdsCovered": True,
                    "matchingRouteCount": 0, "domainRegexCount": 0, "additionalRoutesCount": 0,
                    "inventorySteps": steps, "stepsWithIdenticalLookupPath": steps,
                    "linkedInventory": {"website": steps, "funnel": 0}, "lookupIdsDigest": "a" * 64,
                    "evidenceRef": "test", "observedAt": datetime.now(timezone.utc).isoformat()}
        value = {"funnelFolderId": "folder", "funnelId": "funnel", "stepId": "step", "pageId": "page",
                 "scope": dict(D_SCOPE), "url": D_PLAN["url"], "permissionRevision": "grant",
                 "installationId": "install", "host": D_HOST, "path": D_PATH,
                 "observedAt": time.time(), "evidenceRef": "observed", "approvalRef": "approved",
                 "approved": True, "domainId": "domain",
                 "fields": {"funnel": ["data"], "routes": ["data"], "funnelPath": "/container"},
                 "inventory": {"domains": D_DOMAINS, "lookup": D_LOOKUP, "complete": True,
                               "redirectsClear": True, "noReplacement": True, "draftSafe": True,
                               "evidenceRef": "observed"},
                 "settingsUrl": "https://app.example.test/v2/location/loc/funnels-websites/funnels/funnel/settings",
                 "canonicalRead": D_FUNNEL,
                 "routeChecks": {path: dict(evidence, path=path)
                                 for path in ("/container", D_PATH)}}
        return {**value, **changes}

    def client(self):
        return Row4Client(self.rows(), self.capture)

    def token_get(self, _client, url):
        self.reads.append(url)
        body = {D_DOMAINS: self.domains, D_FUNNEL: self.funnel, D_LOOKUP: self.lookup}[url]
        return token_reply(url, body)

    def verify(self):
        client = self.client()
        with patch.dict(os.environ, MODE), patch("crm.token_read.get", self.token_get):
            return native.verify_domain(client, D_PLAN, D_BINDINGS)

    def test_row4_verify_domain_passes_on_recorded_shape_answers(self):
        self.assertIsNone(self.verify())
        self.assertEqual(self.reads, [D_DOMAINS, D_FUNNEL, D_LOOKUP])

    def test_row4_refuses_unassigned_host(self):
        self.assigned = False
        self.domains, self.funnel, self.lookup = (self.domains_answer(), self.funnel_answer(),
                                                  self.lookup_answer())
        self.capture = self.capture_value()
        with self.assertRaisesRegex(InstallationBlocked, "no longer bound to the approved host"):
            self.verify()

    def test_row4_refuses_domain_on_another_host(self):
        self.lookup = self.lookup_answer(domain="other.example.test")
        with self.assertRaisesRegex(InstallationBlocked, "exact selected hostname and path"):
            self.verify()
        self.setUp()
        self.domains = self.domains_answer(url="other.example.test")
        with self.assertRaisesRegex(InstallationBlocked, "does not uniquely identify a connected domain"):
            self.verify()

    def test_row4_refuses_wrong_location(self):
        self.setUp()
        self.rows = lambda: [self.funnel_row(locationId="other"), self.site_row()]
        with self.assertRaisesRegex(InstallationBlocked, "out-of-scope native funnel inventory"):
            self.verify()
        self.setUp()
        self.domains = self.domains_answer(locationId="other")
        with self.assertRaisesRegex(InstallationBlocked, "does not uniquely identify a connected domain"):
            self.verify()

    def journal(self):
        return Journal(Path(tempfile.mktemp()), {"scope": dict(D_SCOPE), "operations": {
            "step": {"state": "observed", "id": "step"},
            "page-shell": {"state": "observed", "id": "page"},
            "page-content": {"state": "observed", "id": "page"}}})

    def test_row4_attach_domain_observes_assigned_and_cards_unassigned(self):
        state = self.journal()
        client = self.client()
        with patch.dict(os.environ, MODE), patch("crm.token_read.get", self.token_get):
            done = owner_tab_page.attach_domain(client, D_PLAN, D_BINDINGS, state)
        self.assertEqual(done, {"id": "funnel", "domainId": "domain", "url": D_PLAN["url"]})
        self.assertEqual(state.state["operations"]["funnel-domain"]["state"], "observed")
        self.assertEqual(state.state["operations"]["funnel-domain"]["domainId"], "domain")

        self.setUp()
        self.assigned = False
        self.domains, self.funnel, self.lookup = (self.domains_answer(), self.funnel_answer(),
                                                  self.lookup_answer())
        self.capture = self.capture_value()
        state = self.journal()
        with patch.dict(os.environ, MODE), patch("crm.token_read.get", self.token_get):
            with self.assertRaises(WriteRefused) as caught:
                owner_tab_page.attach_domain(self.client(), D_PLAN, D_BINDINGS, state)
        words = str(caught.exception)
        self.assertTrue(words.startswith("Connect the domain: "), words)
        self.assertIn(f'under Connected domain choose "{D_HOST}" and press Save', words)
        self.assertIn("press Retry in Command Center", words)
        self.assertNotIn("funnel-domain", state.state["operations"])

    def test_row4_attach_domain_keeps_approval_and_journal_guards(self):
        with patch.dict(os.environ, MODE), \
                self.assertRaisesRegex(InstallationBlocked, "publication approval is required"):
            owner_tab_page.attach_domain(self.client(), {**D_PLAN, "publish": False}, D_BINDINGS, self.journal())
        state = self.journal()
        state.state["scope"] = {"companyId": "other"}
        with patch.dict(os.environ, MODE), \
                self.assertRaisesRegex(InstallationBlocked, "original campaign installation journal"):
            owner_tab_page.attach_domain(self.client(), D_PLAN, D_BINDINGS, state)

    def test_row4_read_domain_api_is_owner_tab_only(self):
        with patch.dict(os.environ, {}, clear=True), \
                self.assertRaisesRegex(InstallationBlocked, "only for owner-tab mode"):
            read_domain_api(self.client(), D_PLAN, D_BINDINGS)


# -- Row 5: page publish readback by saved token -----------------------------

from crm.tests import test_hand_page_publish as hand  # noqa: E402


class Row5HandPublishTests(unittest.TestCase):
    """The hand-publish readback through publication.page_operation with the mode on."""

    def setUp(self):
        self.h = hand.HandPagePublishTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.owner_tab()
        self.h.yes()
        self.h.client.browser = lambda _plan: self.fail("owner-tab mode leased the managed browser")

    def test_row5_passes_on_recorded_shape_answers(self):
        with self.h.token_replies():
            done = self.h.step()
        self.assertEqual((done["id"], self.h.kept), ("page1", "observed"))
        self.assertEqual(self.h.token_calls, [hand.TOKEN_RECORD, hand.TOKEN_DRAFT])

    def test_row5_refuses_wrong_page_location_code_extras_tracking_and_unpublished(self):
        def extra_element():
            body = hand.saved_page()
            body["sections"][0]["elements"].append({"type": "element", "meta": "paragraph"})
            return body
        cases = {
            "wrong location record": ("deleted or different page", dict(record_body=hand.record(locationId="other"))),
            "wrong location saved page": ("different page", dict(draft_body=hand.saved_page(locationId="other"))),
            "wrong page id record": ("deleted or different page", dict(record_body=hand.record(_id="page2"))),
            "wrong page id saved page": ("different page", dict(draft_body=hand.saved_page(pageId="page2"))),
            "one changed character in the code": ("do not press Publish",
                                                  dict(draft_body=hand.saved_page(hand.CODE.replace("ZX1", "ZX2")))),
            "extra element": ("holds more than the approved Code block", dict(draft_body=extra_element())),
            "tracking code": (r"tracking code \(head\)",
                              dict(draft_body=hand.saved_page(trackingCode={"head": "<script></script>"}))),
            "draft not published": (hand.CLICKS, dict(record_body=hand.record("draft"))),
        }
        for name, (words, kwargs) in cases.items():
            with self.subTest(name), self.h.token_replies(**kwargs), \
                    self.assertRaisesRegex(InstallationBlocked, words):
                self.h.step()
            self.assertIsNone(self.h.kept)


# -- Row 6: Cloudflare browser check has no browser --------------------------

class Row6BrowserCheckTests(unittest.TestCase):
    def test_row6_raises_check_stuck_at_once_without_leasing_a_browser(self):
        client = types.SimpleNamespace(browser=lambda _plan: self.fail("owner-tab mode leased a browser"))
        plan = {"url": "https://example.test/sms"}
        with patch.dict(os.environ, MODE):
            with self.assertRaises(publication._CheckStuck) as caught:
                publication._browser_public(client, plan)
        self.assertIn("Cloudflare's browser check", str(caught.exception))
        self.assertIn(plan["url"], str(caught.exception))

    def test_row6_public_takes_the_stuck_exception_not_a_managed_browser(self):
        client = types.SimpleNamespace(browser=lambda _plan: self.fail("owner-tab mode leased a browser"))
        plan = {"url": "https://example.test/sms"}

        def challenge(request, timeout=15):
            raise hand.refused()

        with patch.dict(os.environ, MODE), patch("urllib.request.build_opener",
                                                 return_value=types.SimpleNamespace(open=challenge)):
            with self.assertRaises(publication._CheckStuck):
                publication._public(client, plan, "<a>Text Me Now</a>", False)


# -- Row 7: no page click recipe ships ---------------------------------------

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_page_records as records  # noqa: E402


class Row7PageRecipeTests(unittest.TestCase):
    def setUp(self):
        self.r = records.PageRecordTests()
        self.r.setUp()
        self.addCleanup(self.r.doCleanups)

    def test_row7_returns_by_hand_when_no_page_recipe_exists(self):
        from crm.journal import NoRecipe

        def no_recipe(name, values):
            raise NoRecipe("No reviewed click recipe for page-publish ships yet.")

        with patch.dict(os.environ, MODE), \
                patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=no_recipe)}):
            selfdone = publication.ready(self.r.client(), "page-publish", self.r.plan, self.r.bindings)
        self.assertEqual((selfdone["pageId"], selfdone["approvalRef"]), ("page", "owner-ok"))
        self.assertEqual((self.r.built, self.r.saved()), ([], {}))

    def test_row7_refuses_a_shipped_or_stored_page_recipe(self):
        shipped = types.SimpleNamespace(recipe=lambda name, values: {"terminal": {
            "by": "role", "role": "button", "value": "Publish"}})
        with patch.dict(os.environ, MODE), patch.dict(sys.modules, {"crm.templates": shipped}):
            with self.assertRaisesRegex(InstallationBlocked, "refuses a stored page click recipe"):
                publication.ready(self.r.client(), "page-publish", self.r.plan, self.r.bindings)
        publication.ready(self.r.client(), "page-publish", self.r.plan, self.r.bindings)  # stores a record
        from crm.journal import NoRecipe

        def no_recipe(name, values):
            raise NoRecipe("No reviewed click recipe for page-publish ships yet.")

        with patch.dict(os.environ, MODE), \
                patch.dict(sys.modules, {"crm.templates": types.SimpleNamespace(recipe=no_recipe)}):
            with self.assertRaisesRegex(InstallationBlocked, "refuses a stored page click recipe"):
                publication.ready(self.r.client(), "page-publish", self.r.plan, self.r.bindings)


# -- Row 8: automation Publish click refused with the card -------------------

class Row8AutomationPublishTests(unittest.TestCase):
    EMPTY = types.SimpleNamespace(_section=lambda _: {"nativeOperations": {}})

    def test_row8_refuses_the_automation_publish_click_with_the_card(self):
        from crm.captured import run_capture
        with patch.dict(os.environ, MODE):
            with self.assertRaisesRegex(WriteRefused, "press Publish on the automation"):
                run_capture(types.SimpleNamespace(), "workflow-published", {"name": "Sample SMS"}, {},
                            mutate=True)
            with self.assertRaisesRegex(WriteRefused, "press Publish on the automation"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS", "publish": True},
                    {"workflowId": "saved"}, "key")
            # Publication approval is still asked before the card.
            with self.assertRaisesRegex(InstallationBlocked, "publication approval"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS"}, {"workflowId": "saved"}, "key")
            # The token readback keeps its own path: the card belongs only to the click.
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-published", {"name": "Sample SMS"}, {})
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-draft", {"name": "Sample SMS"}, {}, mutate=True)

    def test_row8_other_setting_keeps_the_capture_paths_unchanged(self):
        from crm.captured import run_capture
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "other"}):
            with self.assertRaisesRegex(InstallationBlocked, "Missing independently readable scoped capture"):
                run_capture(self.EMPTY, "workflow-published", {"name": "Sample SMS"}, {}, mutate=True)
            with self.assertRaisesRegex(InstallationBlocked, "Nothing was published"):
                ManagedClient.__new__(ManagedClient).mutate(
                    "workflow-published", {"name": "Sample SMS", "publish": True},
                    {"workflowId": "saved"}, "key")


if __name__ == "__main__":
    unittest.main(verbosity=2)
