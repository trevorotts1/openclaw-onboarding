"""Synthetic offline tests for the GET-only CRM token reader; no live calls."""
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from crm import token_read
from crm.journal import InstallationBlocked
from crm.native import _answer

LOCATION, OTHER = "location1", "location2"
TOKEN = "synthetic-token-5c1d-never-logged"
CLIENT = types.SimpleNamespace(location=LOCATION)
SERVICES, BACKEND = "https://services.leadconnectorhq.com", "https://backend.leadconnectorhq.com"
ROUTES = (
    f"{SERVICES}/ai-employees/employees/dashboard/search?locationId={LOCATION}&limit=50",
    f"{SERVICES}/conversations-ai/employeeConfigs?locationId={LOCATION}&contactId=contact1"
    "&conversationId=conversation1&includeWorkingHours=true",
    f"{SERVICES}/ai-employees/employees/employee1",
    f"{BACKEND}/funnels/funnel/list?locationId={LOCATION}&limit=100&offset=0",
    f"{BACKEND}/funnels/funnel/fetch/funnel1",
    f"{BACKEND}/funnels/page/page1",
    f"{BACKEND}/funnels/builder/page/data?pageId=page1",
    f"{BACKEND}/funnels/domain/?locationId={LOCATION}",
    f"{BACKEND}/funnels/lookup/list?funnelId=funnel1&locationId={LOCATION}",
)


class FakeTransport:
    def __init__(self, token=TOKEN):
        self.token = token
        self.calls = 0

    def get_token(self):
        self.calls += 1
        return self.token


class FakeSession:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.error is not None:
            raise self.error
        return self.reply


def reply_for(url, status=200, body=b'{"ok": true}'):
    return types.SimpleNamespace(status_code=status, url=url, content=body,
                                 headers={"Location": "https://elsewhere.example/"})


class TokenReadTests(unittest.TestCase):
    def refused_before_auth(self, url, *, method="GET"):
        transport, session = FakeTransport(), FakeSession()
        with patch.object(token_read, "_bound", return_value=transport) as bound, \
                patch.object(token_read, "_SESSION", session):
            with self.assertRaises(InstallationBlocked) as caught:
                token_read.get(CLIENT, url, method=method)
        self.assertEqual(bound.call_count, 0)
        self.assertEqual(session.calls, [])
        self.assertEqual(transport.calls, 0)
        self.assertNotIn(TOKEN, str(caught.exception))
        return caught.exception

    def refused_after_token(self, url, response=None, *, error=None):
        transport, session = FakeTransport(), FakeSession(response, error)
        with patch.object(token_read, "_bound", return_value=transport) as bound, \
                patch.object(token_read, "_SESSION", session):
            with self.assertRaises(InstallationBlocked) as caught:
                token_read.get(CLIENT, url)
        self.assertEqual(bound.call_count, 1)
        self.assertEqual(transport.calls, 1)
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(session.calls[0][0], "GET")
        self.assertIs(session.calls[0][2]["allow_redirects"], False)
        self.assertNotIn(TOKEN, str(caught.exception))
        return caught.exception, session.calls[0]

    def test_refuses_post(self):
        error = self.refused_before_auth(ROUTES[0], method="POST")
        self.assertIn("GET", str(error))

    def test_refuses_other_host(self):
        for url in (
            f"https://evil.example/funnels/funnel/list?locationId={LOCATION}",
            f"https://services.leadconnectorhq.com.evil.example/ai-employees/employees/employee1",
            f"http://backend.leadconnectorhq.com/funnels/funnel/list?locationId={LOCATION}",
            f"https://user:pass@backend.leadconnectorhq.com/funnels/funnel/list?locationId={LOCATION}",
            f"https://backend.leadconnectorhq.com:8443/funnels/funnel/list?locationId={LOCATION}",
        ):
            with self.subTest(url=url):
                self.refused_before_auth(url)

    def test_refuses_unlisted_path(self):
        for url in (
            f"{BACKEND}/workflow/{LOCATION}/list?locationId={LOCATION}",
            f"{BACKEND}/funnels/lookup/redirect/list?locationId={LOCATION}",
            f"{BACKEND}/funnels/page/page1/extra",
            f"{BACKEND}/funnels/domain?locationId={LOCATION}",
            f"{BACKEND}/funnels/page/..%2Fsecret",
            f"{SERVICES}/contacts/contact1?locationId={LOCATION}",
        ):
            with self.subTest(url=url):
                self.refused_before_auth(url)

    def test_refuses_other_missing_or_repeated_location(self):
        for url in (
            f"{BACKEND}/funnels/funnel/list?locationId={OTHER}",
            f"{BACKEND}/funnels/funnel/list?locationId={LOCATION}&locationId={OTHER}",
            f"{BACKEND}/funnels/funnel/list",
            f"{BACKEND}/funnels/domain/",
            f"{BACKEND}/funnels/lookup/list?funnelId=funnel1",
            f"{BACKEND}/funnels/funnel/fetch/funnel1?locationId={OTHER}",
            f"{SERVICES}/ai-employees/employees/dashboard/search?locationId={OTHER}",
            f"{SERVICES}/conversations-ai/employeeConfigs?locationId={OTHER}",
            f"{SERVICES}/ai-employees/employees/employee1?locationId={OTHER}",
        ):
            with self.subTest(url=url):
                self.refused_before_auth(url)

    def test_allowed_routes_return_screen_shaped_reply(self):
        for url in ROUTES:
            with self.subTest(url=url):
                transport, session = FakeTransport(), FakeSession(reply_for(url))
                with patch.object(token_read, "_bound", return_value=transport), \
                        patch.object(token_read, "_SESSION", session):
                    reply = token_read.get(CLIENT, url)
                self.assertEqual(reply.status, 200)
                self.assertEqual(reply.url, url)
                self.assertEqual(reply.request.method, "GET")
                self.assertIsNone(reply.request.redirected_from)
                self.assertIs(reply.from_service_worker, False)
                self.assertEqual(reply.json(), {"ok": True})
                self.assertEqual(_answer(reply), {"ok": True})
                method, sent_url, kwargs = session.calls[0]
                self.assertEqual((method, sent_url), ("GET", url))
                self.assertIs(kwargs["allow_redirects"], False)
                self.assertEqual(kwargs["timeout"], 30)
                self.assertEqual(kwargs["headers"]["token-id"], TOKEN)
                self.assertEqual(kwargs["headers"]["User-Agent"], token_read.USER_AGENT)
                for label in ("mozilla", "chrome", "safari", "applewebkit", "gecko", "browser"):
                    self.assertNotIn(label, token_read.USER_AGENT.lower())
                self.assertNotIn(TOKEN, repr(vars(reply)))
                self.assertNotIn(TOKEN, repr(reply))

    def test_folder_list_route(self):
        url = f"{BACKEND}/funnels/funnel/folder/list?locationId={LOCATION}&type=funnel"
        transport, session = FakeTransport(), FakeSession(reply_for(url))
        with patch.object(token_read, "_bound", return_value=transport), \
                patch.object(token_read, "_SESSION", session):
            reply = token_read.get(CLIENT, url)
        self.assertEqual((reply.status, reply.url), (200, url))
        self.assertEqual(reply.json(), {"ok": True})
        self.assertEqual(session.calls[0][1], url)
        for refused in (
            f"{BACKEND}/funnels/funnel/folder/list?type=funnel",
            f"{BACKEND}/funnels/funnel/folder/list?locationId={OTHER}&type=funnel",
        ):
            with self.subTest(url=refused):
                self.refused_before_auth(refused)

    def test_refuses_redirect_without_following(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                error, call = self.refused_after_token(ROUTES[4], reply_for(ROUTES[4], status=status))
                self.assertIn("redirect", str(error).lower())
                self.assertIs(call[2]["allow_redirects"], False)

    def test_refuses_non_200_and_other_address(self):
        for status in (400, 401, 403, 404, 429, 500):
            with self.subTest(status=status):
                error, _ = self.refused_after_token(ROUTES[4], reply_for(ROUTES[4], status=status))
                self.assertIn(str(status), str(error))
        error, _ = self.refused_after_token(
            ROUTES[4], reply_for(f"{BACKEND}/funnels/page/other", status=200))
        self.assertIn("address", str(error).lower())

    def test_network_error_does_not_leak_token(self):
        error, _ = self.refused_after_token(ROUTES[4], error=RuntimeError(f"reset while sending {TOKEN}"))
        self.assertNotIn(TOKEN, str(error))
        self.assertIn("completed", str(error).lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
