"""Controlled conversation lookup and negative cases."""
import copy
import os
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from crm.journal import InstallationBlocked
from crm.pilot_assignment import Assignment, observe

HOST = "https://services.leadconnectorhq.com"
CONFIG = HOST + "/conversations-ai/employeeConfigs?contactId=contact&locationId=loc&conversationId=thread&includeWorkingHours=true"


def reply(url, data):
    return SimpleNamespace(url=url, request=SimpleNamespace(method="GET"), status=200,
                           from_service_worker=False, json=lambda: data)


class Page:
    def __init__(self, replies):
        self.replies = replies

    def on(self, name, listen):
        self.listen = listen

    def remove_listener(self, name, listen):
        assert self.listen == listen

    def expect_response(self, predicate, timeout):
        return nullcontext(SimpleNamespace(value=next(r for r in self.replies if predicate(r))))

    def goto(self, url, **opts):
        self.url = url + "?center=conversation"
        for response in self.replies:
            self.listen(response)

    def route(self, glob, callback):
        self.guard = callback

    def route_web_socket(self, glob, callback):
        pass

    def get_by_text(self, label, exact):
        return Mock()


class PilotAssignmentTests(unittest.TestCase):
    def setUp(self):
        self.pilot = dict(locationId="loc", locationName="Workshop", pilotOnly=True,
                          pilotContactIds=["contact"])
        self.proof = dict(locationId="loc", contactId="contact")
        self.config = dict(assignedEmployee={"id":"agent"}, status="active")
        self.detail = dict(id="agent", mode="off", locationId="loc", channels=["SMS"])
        self.public = dict(self.detail)
        self.thread = dict(id="thread", contactId="contact", locationId="loc")
        self.replies = [reply(CONFIG,self.config), reply(HOST+"/ai-employees/employees/agent",self.detail)]
        self.page = Page(self.replies)
        api = Mock(location="loc")
        api.search_agents.return_value = [dict(self.detail)]
        lookup = {"/contacts/contact":{"contact":{"id":"contact","locationId":"loc"}},
                  "/conversations/search":{"conversations":[self.thread]},
                  "/conversation-ai/agents/agent":self.public}

        def read(method, path, **opts):
            self.assertEqual(method,"GET")
            return lookup[path]

        api.request.side_effect = read
        self.client = Mock(location="loc", location_name="Workshop", origin="https://app.convertandflow.com", api=api)
        self.client.browser.return_value = nullcontext(self.page)

    def check(self):
        return observe(self.client,self.pilot,self.proof)

    def test_assignment_and_operating_mode_are_distinct(self):
        self.assertEqual(self.check(),Assignment("agent","active","off"))
        self.client.check_location.assert_called_once()
        route = Mock()
        route.request.url = CONFIG
        route.request.is_navigation_request.return_value = False
        route.request.method = "POST"
        self.page.guard(route)
        route.abort.assert_called_once()
        route.fallback.assert_not_called()

    def test_wrong_contact_never_opens_a_page(self):
        self.proof["contactId"] = "someoneElse"
        with self.assertRaises(InstallationBlocked):
            self.check()
        self.client.browser.assert_not_called()
        self.client.api.request.assert_not_called()

    def test_wrong_thread_never_opens_a_page(self):
        self.thread["locationId"] = "foreign"
        with self.assertRaises(InstallationBlocked):
            self.check()
        self.client.browser.assert_not_called()

    def test_reject_wrong_location_id_origin_or_method(self):
        for value in (CONFIG.replace("loc&","else&"), CONFIG.replace("thread","other"),
                      CONFIG + "&contactId=contact", CONFIG.replace(".com/",".com.example/")):
            self.replies[0].url = value
            with self.subTest(value=value), self.assertRaises(InstallationBlocked):
                self.check()
        self.replies[0].url = CONFIG
        self.replies[0].request.method = "POST"
        with self.assertRaises(InstallationBlocked):
            self.check()

    def test_no_owner_inference_on_ambiguous_or_missing_data(self):
        for record, field, new in ((self.config,"assignedEmployee",{}),(self.detail,"locationId","wrong"),
                                   (self.detail,"channels",["Email"]),(self.public,"mode","auto-pilot"),
                                   (self.config,"status","unknown"),(self.public,"id","wrong"),
                                   (self.config,"status","inactive-unknown")):
            old = record[field]
            record[field] = new
            with self.subTest(field=field), self.assertRaises(InstallationBlocked):
                self.check()
            record[field] = old
        self.replies.append(reply(CONFIG,dict(self.config,status="inactive")))
        with self.assertRaises(InstallationBlocked):
            self.check()

    def test_refuse_cached_or_failed_employee_details(self):
        self.replies[1].from_service_worker = True
        with self.assertRaises(InstallationBlocked):
            self.check()
        self.replies[1].from_service_worker = False
        self.replies[1].status = 401
        with self.assertRaises(InstallationBlocked):
            self.check()


class OwnerTabAssignmentTests(unittest.TestCase):
    """Owner-tab mode reads the two screen answers by saved token; no browser."""

    def setUp(self):
        self.pilot = dict(locationId="loc", locationName="Workshop", pilotOnly=True,
                          pilotContactIds=["contact"])
        self.proof = dict(locationId="loc", contactId="contact")
        self.config = dict(assignedEmployee={"id": "agent"}, status="active")
        self.detail = dict(id="agent", mode="off", locationId="loc", channels=["SMS"])
        self.thread = dict(id="thread", contactId="contact", locationId="loc")
        self.token_config = dict(self.config)
        self.token_detail = dict(self.detail)
        self.status = 200
        self.reads = []
        api = Mock(location="loc")
        api.search_agents.return_value = [dict(self.detail)]
        api.request.side_effect = lambda method, path, **opts: (
            dict(self.detail) if path.startswith("/conversation-ai/agents/") else
            {"/contacts/contact": {"contact": {"id": "contact", "locationId": "loc"}},
             "/conversations/search": {"conversations": [self.thread]}}[path])
        self.client = Mock(location="loc", location_name="Workshop",
                           origin="https://app.convertandflow.com", api=api)

    def answer(self, client, url):
        path = urlsplit(url).path
        data = copy.deepcopy(self.token_config if path == "/conversations-ai/employeeConfigs"
                             else self.token_detail)
        self.reads.append(url)
        return SimpleNamespace(url=url, status=self.status, from_service_worker=False,
                               request=SimpleNamespace(method="GET"), json=lambda: data)

    def observe(self):
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch("crm.token_read.get", self.answer):
            return observe(self.client, self.pilot, self.proof)

    def test_owner_tab_reads_config_and_employee_by_saved_token(self):
        self.assertEqual(self.observe(), Assignment("agent", "active", "off"))
        self.client.browser.assert_not_called()
        self.assertEqual([urlsplit(url).path for url in self.reads],
                         ["/conversations-ai/employeeConfigs", "/ai-employees/employees/agent"])
        self.assertEqual(parse_qs(urlsplit(self.reads[0]).query),
                         {"locationId": ["loc"], "contactId": ["contact"],
                          "conversationId": ["thread"], "includeWorkingHours": ["true"]})
        self.assertEqual(urlsplit(self.reads[1]).query, "")

    def test_owner_tab_refuses_unproven_answers(self):
        cases = {"wrong status": lambda: self.token_config.update(status="unknown"),
                 "wrong location": lambda: self.token_detail.update(locationId="else"),
                 "no SMS channel": lambda: self.token_detail.update(channels=["Email"]),
                 "mode differs from the v3 read": lambda: self.token_detail.update(mode="auto-pilot"),
                 "not assigned": lambda: self.token_config.update(assignedEmployee={})}
        for name, change in cases.items():
            self.setUp()
            change()
            with self.subTest(name), self.assertRaises(InstallationBlocked):
                self.observe()
        self.setUp()
        self.status = 401
        with self.subTest("status 401"), self.assertRaises(InstallationBlocked):
            self.observe()
