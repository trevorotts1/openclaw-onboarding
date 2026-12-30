"""GET-only reader for the CRM routes the owner-tab build is allowed to read.

Token minting and principal binding come from Skill 44's engine transport.
Its Chrome-labelled sender is never called: this module sends one GET with an
honest tool User-Agent and returns a reply shaped like the screen's.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import parse_qs, urlsplit

import requests

from .highlevel import native_id
from .journal import InstallationBlocked
from .native import CRM_API_HOSTS

USER_AGENT = "openclaw-onboarding/87-ad-to-text-system token-read"

_SESSION = requests.Session()
_SESSION.max_redirects = 0

_SERVICES, _BACKEND = "services.leadconnectorhq.com", "backend.leadconnectorhq.com"
_ID = r"[A-Za-z0-9_-]{1,160}"
_ROUTES = (
    (_SERVICES, re.compile(r"/ai-employees/employees/dashboard/search")),
    (_SERVICES, re.compile(r"/conversations-ai/employeeConfigs")),
    (_SERVICES, re.compile(rf"/ai-employees/employees/{_ID}")),
    (_BACKEND, re.compile(r"/funnels/funnel/list")),
    (_BACKEND, re.compile(r"/funnels/funnel/folder/list")),
    (_BACKEND, re.compile(rf"/funnels/funnel/fetch/{_ID}")),
    (_BACKEND, re.compile(rf"/funnels/page/{_ID}")),
    (_BACKEND, re.compile(r"/funnels/builder/page/data")),
    (_BACKEND, re.compile(r"/funnels/domain/")),
    (_BACKEND, re.compile(r"/funnels/lookup/list")),
)
_LOCATION_ROUTES = {
    (_SERVICES, "/ai-employees/employees/dashboard/search"),
    (_SERVICES, "/conversations-ai/employeeConfigs"),
    (_BACKEND, "/funnels/funnel/list"),
    (_BACKEND, "/funnels/funnel/folder/list"),
    (_BACKEND, "/funnels/domain/"),
    (_BACKEND, "/funnels/lookup/list"),
}


class _Request:
    method = "GET"
    redirected_from = None


class _Reply:
    """The parts of the screen's reply that the existing checkers read."""

    from_service_worker = False

    def __init__(self, url, status, body):
        self.url = url
        self.status = status
        self.request = _Request()
        self._body = body

    def json(self):
        return json.loads(self._body)


def _route(url, location):
    if not isinstance(url, str) or not url:
        raise InstallationBlocked("A CRM read address is required")
    parts = urlsplit(url)
    host = parts.hostname
    if (parts.scheme != "https" or not host or parts.username is not None or parts.password is not None
            or parts.port is not None or parts.fragment):
        raise InstallationBlocked("The CRM read address is outside the approved routes")
    if host not in CRM_API_HOSTS:
        raise InstallationBlocked("The CRM read host is not approved")
    if not any(host == route_host and pattern.fullmatch(parts.path) for route_host, pattern in _ROUTES):
        raise InstallationBlocked("The CRM read path is not approved")
    query = parse_qs(parts.query, keep_blank_values=True)
    if "locationId" in query:
        if query["locationId"] != [location]:
            raise InstallationBlocked("The CRM read names another location")
    elif (host, parts.path) in _LOCATION_ROUTES:
        raise InstallationBlocked("The CRM read is missing the approved location")
    return url


def _bound(client, operator=None):
    """The reviewed principal's Skill 44 transport, used only to mint the token."""
    from .principal_binding import bind_transport
    from .skill44 import load_engine
    adapter = load_engine()[0]
    op = operator if operator is not None else adapter.InternalAdapter(client.location)
    bind_transport(op.transport, client._section("skill44").get("principalBinding"),
                   scope=client.scope, permission=client.profile["permissionRevision"],
                   company=client._section("target")["providerCompanyId"],
                   tenant=os.environ.get("AD_TO_TEXT_TENANT_ID"),
                   installation=client.routes["installationId"])
    return op.transport


def get(client, url, *, method="GET", operator=None):
    """One allowed GET as the reviewed principal; returns a screen-shaped reply."""
    if method != "GET":
        raise InstallationBlocked("The CRM token reader only allows GET")
    location = native_id(client.location)
    target = _route(url, location)
    token = _bound(client, operator).get_token()
    if not isinstance(token, str) or not token:
        raise InstallationBlocked("The CRM token is unavailable")
    headers = {
        "token-id": token.encode("ascii", "ignore").decode("ascii").strip(),
        "channel": "APP",
        "source": "WEB_USER",
        "version": "2021-07-28",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    try:
        response = _SESSION.request("GET", target, headers=headers, allow_redirects=False, timeout=30)
    except Exception:
        raise InstallationBlocked("The CRM token read could not be completed") from None
    status = response.status_code
    if 300 <= status < 400:
        raise InstallationBlocked("The CRM token read refused a redirect")
    if status != 200:
        raise InstallationBlocked(f"The CRM token read was refused with status {status}")
    if urlsplit(response.url) != urlsplit(target):
        raise InstallationBlocked("The CRM token read answered from another address")
    return _Reply(target, status, response.content)
