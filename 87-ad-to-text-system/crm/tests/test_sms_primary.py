import copy
import unittest
from crm.journal import InstallationBlocked
from crm.sms_primary import validate_sms_inventory


class SmsInventoryTests(unittest.TestCase):
    def setUp(self):
        self.agents = [{"id":"one", "locationId":"loc", "isPrimary":True},
                       {"id":"two", "isPrimary":False}, {"id":"voice"}]
        self.payload = {"count":3, "totalCount":3, "employees":[
            {"id":"one", "locationId":"loc", "channels":[{"name":"sms","isPrimary":True}]},
            {"id":"two", "locationId":"loc", "channels":[{"name":"SMS","isPrimary":False}]},
            {"id":"voice", "locationId":"loc"}]}

    def check(self):
        return validate_sms_inventory("loc", self.agents, self.payload)

    def test_valid_inventory_and_optional_voice_channels(self):
        self.assertEqual(self.check(), ("one", frozenset({"one","two"})))
        self.agents[2]["isPrimary"] = True  # A primary on another channel is not an SMS claim.
        self.assertEqual(self.check()[0], "one")

    def test_incomplete_counts_and_ids(self):
        mutations = [lambda a,p: p.update(count=True), lambda a,p: p.update(totalCount=4),
                     lambda a,p: a.pop(), lambda a,p: a.append(copy.deepcopy(a[0])),
                     lambda a,p: p["employees"].append(copy.deepcopy(p["employees"][0])),
                     lambda a,p: p["employees"][0].update(id=""),
                     lambda a,p: p["employees"][1].update(id="other")]
        for mutate in mutations:
            a,p=copy.deepcopy(self.agents),copy.deepcopy(self.payload); mutate(a,p)
            with self.subTest(mutate=mutate), self.assertRaises(InstallationBlocked):
                validate_sms_inventory("loc",a,p)

    def test_location_deleted_and_flag_conflicts(self):
        mutations = [lambda a,p: a[0].update(locationId="other"),
                     lambda a,p: p["employees"][0].update(locationId="other"),
                     lambda a,p: a[0].update(deleted=True),
                     lambda a,p: p["employees"][0].update(isDeleted=True),
                     lambda a,p: a[0].update(isPrimary=False),
                     lambda a,p: a[0].update(isPrimary="true")]
        for mutate in mutations:
            a,p=copy.deepcopy(self.agents),copy.deepcopy(self.payload); mutate(a,p)
            with self.subTest(mutate=mutate), self.assertRaises(InstallationBlocked):
                validate_sms_inventory("loc",a,p)

    def test_missing_multiple_or_malformed_primary(self):
        mutations = [lambda p: p["employees"][0]["channels"][0].update(isPrimary=False),
                     lambda p: p["employees"][1]["channels"][0].update(isPrimary=True),
                     lambda p: p["employees"][0]["channels"][0].pop("isPrimary"),
                     lambda p: p["employees"][0]["channels"][0].update(isPrimary=1),
                     lambda p: p["employees"][0]["channels"].append({"name":"SMS","isPrimary":False}),
                     lambda p: p["employees"][1].update(channels=None),
                     lambda p: p["employees"][1].update(channels=[{"name":None}])]
        for mutate in mutations:
            p=copy.deepcopy(self.payload); mutate(p)
            with self.subTest(mutate=mutate), self.assertRaises(InstallationBlocked):
                validate_sms_inventory("loc",self.agents,p)



class ManagedSmsTests(unittest.TestCase):
    def test_dashboard_request_and_scoped_navigation(self):
        from types import SimpleNamespace
        from crm.sms_primary import _permitted, _search_response
        destination = "https://app.convertandflow.com/v2/location/loc/ai-agents/conversation-ai"
        base = "https://services.leadconnectorhq.com/ai-employees/employees/dashboard/search"
        q = SimpleNamespace(method="GET", url=destination, is_navigation_request=lambda: True,
                            frame=SimpleNamespace(parent_frame=None))
        self.assertTrue(_permitted(q, destination))
        q.url = destination.replace("/loc/", "/else/")
        self.assertFalse(_permitted(q, destination))
        q.is_navigation_request = lambda: False
        q.url = base + "?locationId=loc&limit=50"
        r = SimpleNamespace(request=q, url=q.url)
        self.assertTrue(_search_response(r, "loc"))
        for bad in (r.url.replace("https:", "http:"), r.url.replace(".com/", ".com.evil/"),
                    r.url+"&locationId=loc", r.url+"&filter=voice", base+"?locationId=other"):
            self.assertFalse(_search_response(SimpleNamespace(request=q,url=bad), "loc"))
        q.method = "POST"
        self.assertFalse(_search_response(r, "loc"))
        self.assertFalse(_permitted(q, destination))
        q.url = "https://backend.leadconnectorhq.com/oauth/2/login/signin/refresh"
        self.assertTrue(_permitted(q, destination))
        q.url += "-other"
        self.assertFalse(_permitted(q, destination))

    def test_explicit_single_channel_nonprimary_only(self):
        from crm.sms_primary import _observed
        fixture = SmsInventoryTests()
        fixture.setUp()
        for row in fixture.agents:
            row.pop("isPrimary", None)
        def check(target):
            return _observed("loc",fixture.agents,fixture.payload,target)
        self.assertEqual(check("two")[0], "one")
        for bad in ("voice","one","foreign"):
            with self.assertRaises(InstallationBlocked):
                check(bad)
        fixture.payload["employees"][1]["channels"].append({"name":"chat"})
        with self.assertRaises(InstallationBlocked):
            check("two")

    def test_readback_requires_independent_evidence_and_preserves_other_fields(self):
        from crm.managed import ManagedClient
        from unittest.mock import Mock
        c = object.__new__(ManagedClient)
        c.location = "loc"
        c.sms_primary = Mock(return_value="one")
        raw = {"id":"two", "mode":"off"}
        result = c.checked_responder({}, "two", raw, "one")
        self.assertEqual(result, dict(raw, channels=["SMS"], isPrimary=False))
        c.sms_primary.assert_called_once_with({}, target_id="two")
        for bad in (dict(raw,channels=[]),dict(raw,isPrimary=True),dict(raw,id="one"),
                    dict(raw,locationId="else"),dict(raw,isPrimary=None)):
            with self.assertRaises(InstallationBlocked):
                c.checked_responder({}, "two", bad, "one")
        with self.assertRaises(InstallationBlocked):
            c.checked_responder({}, "two", raw, "different")
        c.sms_primary.side_effect = InstallationBlocked("unavailable")
        with self.assertRaises(InstallationBlocked):
            c.checked_responder({}, "two", raw)

    def test_no_agent_creation_on_primary_drift(self):
        from crm.provider import _create_agent
        from crm.journal import open_journal
        from unittest.mock import Mock
        from tempfile import TemporaryDirectory
        from pathlib import Path
        api, bridge = Mock(), Mock()
        api.search_agents.return_value = [{"name":"existing"}]
        bridge.sms_primary.return_value = "other"
        with TemporaryDirectory() as d, open_journal(Path(d)/"j",{}) as state:
            with self.assertRaisesRegex(InstallationBlocked,"primary changed"):
                _create_agent(api, state, {}, {"smsPrimaryId":"one"}, bridge, {}, "new")
        api.request.assert_not_called()

    def test_v3_totals_and_page_sizes_must_remain_consistent(self):
        from crm.highlevel import HighLevel
        from unittest.mock import Mock
        api = object.__new__(HighLevel)
        api.location = "loc"
        def page(i, n):
            return {"agents":[{"id":i}],"count":1,"totalCount":n}
        for series in ([page("one",True)], [dict(page("one",1), count=True)],
                       [page("one",3),page("two",2)]):
            api.request = Mock(side_effect=series)
            with self.assertRaises(InstallationBlocked):
                api.search_agents()
        api.request = Mock(side_effect=[page("one",2),page("two",2)])
        self.assertEqual([i["id"] for i in api.search_agents()], ["one","two"])


class OwnerTabModeTests(unittest.TestCase):
    """Owner-tab mode: no browser, row 1 cross-checks v3 agents against saved-token dashboard, default untouched."""

    DASHBOARD = "https://services.leadconnectorhq.com/ai-employees/employees/dashboard/search"
    PAYLOAD = {"count": 2, "totalCount": 2, "employees": [
        {"id": "one", "locationId": "loc", "channels": [{"name": "SMS", "isPrimary": True}]},
        {"id": "two", "locationId": "loc", "channels": [{"name": "SMS", "isPrimary": False}]}]}
    AGENTS = [{"id": "one", "locationId": "loc", "isPrimary": True},
              {"id": "two", "locationId": "loc", "isPrimary": False}]

    def reply(self, url=None, payload=None, status=200):
        from types import SimpleNamespace
        url = url or self.DASHBOARD + "?locationId=loc&limit=50"
        data = self.PAYLOAD if payload is None else payload
        return SimpleNamespace(url=url, status=status, from_service_worker=False,
                               request=SimpleNamespace(method="GET"), json=lambda: copy.deepcopy(data))

    def client(self, agents=None):
        from types import SimpleNamespace
        from crm.managed import ManagedClient
        c = object.__new__(ManagedClient)
        c.location = "loc"
        c.search_calls = 0
        source = agents or (lambda: self.AGENTS)
        def search():
            c.search_calls += 1
            return copy.deepcopy(source())
        c.api = SimpleNamespace(search_agents=search)
        return c

    def test_owner_tab_closes_the_browser_door(self):
        import os
        from unittest.mock import patch
        from crm.managed import ManagedClient
        c = object.__new__(ManagedClient)
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}):
            with self.assertRaisesRegex(InstallationBlocked, "owner-tab mode: the build has no browser"):
                with c.browser({}):
                    pass
        for env in ({}, {"AD_TO_TEXT_CRM_SCREEN": "other"}):
            with patch.dict(os.environ, env, clear=True):
                with self.assertRaisesRegex(InstallationBlocked, "authenticated managed loopback browser"):
                    with c.browser({}):
                        pass

    def test_owner_tab_reads_dashboard_by_saved_token(self):
        import os
        from unittest.mock import patch
        c = self.client()
        reads = []

        def get(client, url):
            reads.append(url)
            return self.reply()

        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch("crm.token_read.get", get):
            self.assertEqual(c.sms_primary({}), "one")
            self.assertEqual(c.sms_primary({}, target_id="two"), "one")
            for target in ("one", "voice"):
                with self.assertRaises(InstallationBlocked):
                    c.sms_primary({}, target_id=target)
        self.assertEqual(reads, [self.DASHBOARD + "?locationId=loc&limit=50"] * 4)
        self.assertEqual(c.search_calls, 4)  # Two sources: official v3 agents, not dashboard rows fed twice.

    def test_owner_tab_refuses_unproven_dashboard_answers(self):
        import os
        from unittest.mock import patch
        c = self.client()
        for reply in (
                self.reply(self.DASHBOARD + "?locationId=else&limit=50"),
                self.reply(status=401),
                self.reply(payload={"count": 3, "totalCount": 2, "employees": self.PAYLOAD["employees"]}),
                self.reply(payload={"count": 1, "totalCount": 1, "employees": self.PAYLOAD["employees"]}),
                self.reply(payload={"count": 2, "totalCount": 2, "employees": [
                    {"id": "one", "locationId": "loc", "channels": [{"name": "SMS", "isPrimary": False}]},
                    {"id": "two", "locationId": "loc", "channels": [{"name": "SMS", "isPrimary": False}]}]})):
            with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                    patch("crm.token_read.get", lambda client, url, r=reply: r):
                with self.assertRaises(InstallationBlocked):
                    c.sms_primary({})

    def test_owner_tab_refuses_agents_vs_dashboard_mismatch(self):
        import os
        from unittest.mock import patch
        mismatches = (
            [{"id": "one", "locationId": "loc", "isPrimary": True},
             {"id": "three", "locationId": "loc", "isPrimary": False}],
            [{"id": "one", "locationId": "loc", "isPrimary": True}],
            self.AGENTS + [{"id": "voice", "locationId": "loc"}],
            [{"id": "one", "locationId": "loc", "isPrimary": False},
             {"id": "two", "locationId": "loc", "isPrimary": True}],
            [{"id": "one", "locationId": "loc", "isPrimary": True},
             {"id": "two", "locationId": "loc", "isPrimary": True}],
            [{"id": "one", "locationId": "loc", "isPrimary": False},
             {"id": "two", "locationId": "loc", "isPrimary": False}],
        )
        for rows in mismatches:
            c = self.client(agents=lambda r=rows: r)
            with self.subTest(rows=rows), patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                    patch("crm.token_read.get", lambda client, url: self.reply()):
                with self.assertRaises(InstallationBlocked):
                    c.sms_primary({})
                self.assertEqual(c.search_calls, 1)
        def unavailable():
            raise InstallationBlocked("The client's agent inventory is incomplete")
        c = self.client(agents=unavailable)
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "owner-tab"}), \
                patch("crm.token_read.get", side_effect=AssertionError("dashboard read after agent failure")):
            with self.assertRaises(InstallationBlocked):
                c.sms_primary({})

    def test_other_setting_keeps_the_browser_path(self):
        import os
        from unittest.mock import patch
        c = self.client(agents=lambda: [])
        with patch.dict(os.environ, {"AD_TO_TEXT_CRM_SCREEN": "other"}), \
                patch("crm.token_read.get", side_effect=AssertionError("token reader used")):
            with self.assertRaisesRegex(InstallationBlocked, "authenticated managed loopback browser"):
                c.sms_primary({})


if __name__ == "__main__":
    unittest.main()
