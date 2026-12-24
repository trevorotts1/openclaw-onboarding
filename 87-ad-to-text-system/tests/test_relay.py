"""Deferred visitor ingress coverage. No network or credentials required."""
from http.client import HTTPMessage
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay import Budget, Visits, event, request_fields
from relay_edge import PATH, PER_ADDRESS, PER_INSTALLATION, WINDOW_SECONDS, plan, visit_settings
from isolation import check_lane

PAGE = "https://page.example.org"
PUBLIC = "visits.example.org"
COMMAND = "https://board.example.org"
CENTRAL = "https://central.example.org"
LINE = f"POST {PATH} HTTP/1.1\r\n".encode()
PROFILE = dict(publicBase="https://" + PUBLIC + "/api/ad-to-text", domain="page.example.org",
               installationId="install", commandOrigin=COMMAND)
DATA = dict(visitScope="a"*48, code="ABCD-A-23456789AB", kind="view",
            eventId="31aa83cd-0178-43d8-b8ec-4da0df58ee08")
BODY = json.dumps(DATA).encode()


def headers():
    message = HTTPMessage()
    for name, value in [("Host",PUBLIC), ("Origin",PAGE), ("CF-Connecting-IP","192.0.2.5"),
                        ("X-Forwarded-Proto","https"), ("Content-Type","text/plain;charset=UTF-8"),
                        ("Content-Length",str(len(BODY)))]:
        message[name] = value
    return message


class RelayTests(unittest.TestCase):
    def test_visit_lane_has_no_owner_credentials_and_no_host_override(self):
        settings = visit_settings(PROFILE, CENTRAL, {})
        env = dict(settings, AD_TO_TEXT_VISIT_SECRET="a"*64, CC_PUBLIC_URL=COMMAND,
                   AD_TO_TEXT_TENANT_ID="tenant", AD_TO_TEXT_LOCATION_ID="location",
                   AD_TO_TEXT_INSTALLATION_ID="install", AD_TO_TEXT_WORKSPACE_ID="workspace",
                   AD_TO_TEXT_COMPANY_ID="company", AD_TO_TEXT_CRM_PERMISSION_REVISION="1")
        self.assertEqual(check_lane("visits", env)["origin"], COMMAND)
        for change in (dict(AD_TO_TEXT_RELAY_HOST="board.example.org"), dict(AD_TO_TEXT_RELAY_HOST=""),
                       dict(AD_TO_TEXT_PAGE_ORIGINS=PAGE+",https://more.example.org"),
                       dict(AD_TO_TEXT_RELAY_PORT="80"), dict(MC_API_TOKEN="denied")):
            with self.assertRaises(ValueError):
                check_lane("visits", dict(env, **change))
        with self.assertRaises(ValueError):
            visit_settings(PROFILE, CENTRAL, {"AD_TO_TEXT_RELAY_HOST":PUBLIC})

    def test_disabled_ingress_uses_a_unique_host_and_loopback_port(self):
        output = plan(PROFILE, CENTRAL, {}, 4087)
        self.assertFalse(output["enabled"])
        self.assertFalse(output["installed"])
        self.assertEqual(output["ingress"], dict(hostname=PUBLIC, service="http://127.0.0.1:8763"))
        self.assertEqual(output["accept"]["origin"], PAGE)
        self.assertEqual(output["accept"]["path"], PATH)
        self.assertNotIn(COMMAND, json.dumps(output))
        for host in ("board.example.org", "page.example.org", "central.example.org", "127.0.0.1",
                     "visits.example.org:443", "user@visits.example.org", "bad.example.org\nhost", "*.example.org"):
            with self.assertRaises(ValueError):
                plan(dict(PROFILE,publicBase="https://"+host+"/api/ad-to-text"), CENTRAL, {}, 4087)
        with self.assertRaises(ValueError):
            plan(PROFILE,CENTRAL,{"AD_TO_TEXT_RELAY_PORT":"4087"},4087)

    def test_exact_request(self):
        self.assertEqual(request_fields(LINE, headers(), PUBLIC, PAGE)[1], len(BODY))
        for target in ("/"+PATH, PATH+"/", PATH+"?x=1", PATH+"/../launch", "/api/ad-to-text/portal"):
            with self.assertRaises(ValueError):
                request_fields(f"POST {target} HTTP/1.1\r\n".encode(), headers(), PUBLIC, PAGE)
        for key in ("Authorization","Cookie","Transfer-Encoding","Content-Encoding","X-ATS-Signature",
                    "CF-Access-Client-Secret","Host","Origin","CF-Connecting-IP","Content-Length"):
            h = headers()
            h[key] = h.get(key,"")
            with self.assertRaises(ValueError):
                request_fields(LINE,h,PUBLIC,PAGE)
        for key, value in (("Host","board.example.org"), ("X-Forwarded-Proto","http"),
                           ("Origin",PAGE+".invalid"), ("CF-Connecting-IP","untrusted"),
                           ("Content-Type","application/json")):
            h = headers()
            h.replace_header(key,value)
            with self.assertRaises(ValueError):
                request_fields(LINE,h,PUBLIC,PAGE)
        for length in ("513","0","-1","1,1","01"):
            h = headers()
            h.replace_header("Content-Length",length)
            with self.assertRaises(OverflowError):
                request_fields(LINE,h,PUBLIC,PAGE)

    def test_anonymous_events_only(self):
        self.assertEqual(event(BODY),DATA)
        for change in (dict(kind="inbound"),dict(kind=[]),dict(eventId="-"*36),dict(visitScope="a"*49),
                       dict(code="ABCD-A-1234567890"),dict(locationId="client"),dict(phone="private")):
            with self.assertRaises(ValueError):
                event(json.dumps(dict(DATA,**change)).encode())
        with self.assertRaises(ValueError):
            event(BODY[:-1]+b',"kind":"tap"}')

    def test_signed_calls_receive_no_public_headers(self):
        mock = SimpleNamespace(raw_requestline=LINE,headers=headers(),rfile=io.BytesIO(BODY),deadline=Mock(),
                               server=SimpleNamespace(relay=PUBLIC,page=PAGE,budget=Budget()),reply=Mock())
        with patch("relay.post",return_value={"accepted":True}) as post:
            Visits.do_POST(mock)
            post.assert_called_once_with("visits",dict(DATA,origin=PAGE),signed=True,timeout=5)
            mock.reply.assert_called_once_with(204,True)
            mock.headers["Cookie"] = ""
            Visits.do_POST(mock)
            post.assert_called_once()
            mock.reply.assert_called_with(403)

    def test_rate_limits_expire_and_ipv6_aliases_share_a_budget(self):
        h = headers()
        h.replace_header("CF-Connecting-IP","2001:db8::a")
        addr, _ = request_fields(LINE,h,PUBLIC,PAGE)
        h.replace_header("CF-Connecting-IP","2001:db8::b")
        self.assertEqual(addr, request_fields(LINE,h,PUBLIC,PAGE)[0])
        budget = Budget()
        with patch("relay.time.monotonic",return_value=42) as now:
            for _ in range(PER_ADDRESS):
                self.assertTrue(budget.allow(addr))
            self.assertFalse(budget.allow(addr))
            for i in range(PER_INSTALLATION-PER_ADDRESS):
                self.assertTrue(budget.allow(i.to_bytes(4,"big")))
            self.assertFalse(budget.allow(b"more"))
            now.return_value += WINDOW_SECONDS
            self.assertTrue(budget.allow(addr))
