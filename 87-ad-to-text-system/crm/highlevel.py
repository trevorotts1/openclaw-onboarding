"""Official, location-scoped HighLevel operations."""
from __future__ import annotations

import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from .fence import require_fence
from .guard import NoRedirect
from .journal import InstallationBlocked


def native_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", value):
        raise InstallationBlocked("Invalid native CRM identifier")
    return value


def owner_tab_mode():
    """Writer setting AD_TO_TEXT_CRM_SCREEN=owner-tab: reads use the saved token, nothing opens a browser."""
    return os.environ.get("AD_TO_TEXT_CRM_SCREEN") == "owner-tab"


def _stop_switch(method, path, body):
    """The one write outside the install fence: a contact's SMS Do Not Disturb."""
    return (method == "PUT" and bool(re.fullmatch(r"/contacts/[A-Za-z0-9_-]{1,160}", path))
            and isinstance(body, dict) and set(body) == {"dndSettings"}
            and isinstance(body["dndSettings"], dict) and set(body["dndSettings"]) == {"sms"})


class ProviderRejected(InstallationBlocked):
    def __init__(self, operation, status, entitlement=False, retry_after=None):
        self.status = status
        self.entitlement = entitlement
        self.retry_after = retry_after
        detail = " (location entitlement unavailable)" if entitlement else ""
        if retry_after:
            detail += f" (retry after {retry_after} seconds)"
        super().__init__(f"{operation}: provider status {status}{detail}")


class HighLevel:
    def __init__(self, location):
        self.location = native_id(location)
        configured = os.environ.get("GOHIGHLEVEL_LOCATION_ID") or os.environ.get("CAF_LOCATION_ID")
        if configured != location:
            raise InstallationBlocked("Client CRM connection does not match the approved location")
        self.token = os.environ.get("GOHIGHLEVEL_API_KEY") or os.environ.get("CAF_API_KEY")
        if not self.token:
            raise InstallationBlocked("Client CRM sub-account connection is unavailable")
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, path, *, version="v3", query=None, body=None, multipart=None):
        if version != "v3":
            raise InstallationBlocked("Only expressly supported Convert and Flow Go High Level v3 operations are enabled")
        if query and any(query.get(k, self.location) != self.location for k in ("locationId", "altId")):
            raise InstallationBlocked("Provider read is outside the approved account")
        if isinstance(body, dict) and any(body.get(k, self.location) != self.location for k in ("locationId", "altId")):
            raise InstallationBlocked("Provider write is outside the approved account")
        target = "https://services.leadconnectorhq.com" + path
        if query:
            target += "?" + urlencode(query)
        headers = {
            "Authorization": "Bearer " + self.token, "Version": version,
            "Accept": "application/json", "User-Agent": "AdToText-CRM/1",
        }
        data = None
        if multipart:
            data, headers["Content-Type"] = multipart
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            headers["Content-Type"] = "application/json"
        if method not in ("GET", "HEAD") and (method, path) not in (
            ("POST", "/workflows/search"), ("POST", "/workflows/definition/validate"),
        ) and not _stop_switch(method, path, body):
            require_fence()
        request = Request(target, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=45) as response:
                result = json.loads(response.read(8 * 1024 * 1024 + 1))
        except HTTPError as exc:
            entitlement = exc.code == 403 and b"WORKFLOW_API_NOT_ENABLED_FOR_LOCATION" in exc.read(8192)
            retry = exc.headers.get("Retry-After", "") if exc.code == 429 else ""
            raise ProviderRejected(path, exc.code, entitlement, retry if retry.isdecimal() else None) from None
        except (URLError, TimeoutError, OSError, ValueError):
            raise InstallationBlocked(f"{path}: provider outcome is uncertain; reconcile before another mutation") from None
        if isinstance(result, dict) and result.get("locationId", self.location) != self.location:
            raise InstallationBlocked("Provider response is outside the approved account")
        if not isinstance(result, dict):
            raise InstallationBlocked(f"{path}: unexpected provider response")
        return result

    def active_number(self, number, *, pilot=None):
        if not isinstance(number, str) or not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
            raise InstallationBlocked("Require one E.164 business number")
        from .registered_lines import registered_number
        registered = registered_number(self.location, number, pilot=pilot)
        if registered is not None:
            return registered
        # This v3 response can omit total and ignore searchFilter. Read the
        # complete bounded inventory, and never infer a match from row order.
        rows, seen, total = [], set(), None
        for page in range(100):
            response = self.request("GET", f"/phone-system/numbers/location/{self.location}",
                                    query={"page": page, "pageSize": 20,
                                           "skipNumberPool": "false", "includeRcsSenderIds": "false"})
            data = response.get("data", {})
            if not isinstance(data,dict):
                raise InstallationBlocked("Missing active SMS inventory")
            items = data.get("numbers")
            count = data.get("total")
            if (response.get("status")!="success" or data.get("accountStatus")!="active"
                    or not isinstance(items,list) or len(items)>20
                    or data.get("page",page)!=page or data.get("pageSize",20)!=20
                    or (count is not None and (type(count) is not int or count<0))
                    or (page and total!=count)):
                raise InstallationBlocked("Incomplete active SMS inventory")
            total = count
            for item in items:
                line = item.get("phoneNumber") if isinstance(item,dict) else None
                if (not isinstance(line,str) or not line or line in seen
                        or item.get("locationId",self.location)!=self.location):
                    raise InstallationBlocked("Ambiguous SMS inventory")
                seen.add(line)
                rows.append(item)
            if total is not None:
                if len(rows)>total or (not items and len(rows)<total):
                    raise InstallationBlocked("Active SMS inventory changed")
                if len(rows)==total:
                    break
            elif len(items)<20:
                break
        else:
            raise InstallationBlocked("Active SMS number inventory exceeds the read limit")
        matches = [row for row in rows if row.get("phoneNumber") == number
                   and isinstance(row.get("capabilities"),dict) and row["capabilities"].get("sms") is True]
        if len(matches) != 1:
            raise InstallationBlocked("No unique active SMS line matches the campaign")
        if matches[0].get("locationId", self.location) != self.location:
            raise InstallationBlocked("The SMS line belongs to another location")
        return matches[0]

    def workflow(self, method, path, body=None, **query):
        return self.request(method, path, version="v3", query={**query, "locationId": self.location}, body=body)

    def workflow_definition(self, workflow_id):
        definition = self.workflow("GET", f"/workflows/{native_id(workflow_id)}/definition")
        if (definition.get("workflowId") != workflow_id or definition.get("status") not in ("draft", "published")
                or not isinstance(definition.get("definition"), dict)):
            raise InstallationBlocked("Workflow definition readback does not name the expected resource")
        return definition

    def workflow_status(self, workflow_id, status):
        if status not in ("published", "draft"):
            raise InstallationBlocked("Unknown workflow status")
        return self.workflow("PUT", f"/workflows/{native_id(workflow_id)}/status", {"status": status})

    def workflow_catalog(self):
        offset = 0
        catalog = {}
        total = None
        while offset <= 10000:
            page = self.workflow("GET", "/workflows/step-types", limit=20, skip=offset)
            steps = page.get("stepTypes")
            if (not isinstance(steps, list) or page.get("count") != len(steps)
                    or page.get("skip") != offset or page.get("locationId") != self.location
                    or type(page.get("total")) is not int or (total is not None and total != page["total"])):
                raise InstallationBlocked("The location's step catalog changed or is incomplete")
            total = page["total"]
            for step in steps:
                key = (step.get("kind"), step.get("type"))
                if key in catalog or key[0] not in ("action", "trigger") or not isinstance(key[1], str):
                    raise InstallationBlocked("Workflow step catalog has ambiguous identities")
                catalog[key] = step
            offset += len(steps)
            if offset == total:
                return catalog
            if not steps or offset > total:
                break
        raise InstallationBlocked("The location's step catalog is incomplete")

    def search_agents(self):
        after = None
        agents = []
        seen = set()
        total = None
        while len(agents) < 10000:
            query = {"limit": 50}
            if after is not None:
                query["startAfter"] = after
            raw = self.request("GET", "/conversation-ai/agents/search", query=query)
            rows = raw.get("agents")
            if (not isinstance(rows, list) or type(raw.get("count")) is not int
                    or len(rows) != raw["count"] or type(raw.get("totalCount")) is not int
                    or raw["totalCount"] < len(agents) + len(rows)
                    or (total is not None and total != raw["totalCount"])):
                break
            total = raw["totalCount"]
            for row in rows:
                if not isinstance(row, dict):
                    raise InstallationBlocked("Invalid native agent record")
                identifier = native_id(row.get("id"))
                if identifier in seen or row.get("locationId", self.location) != self.location:
                    raise InstallationBlocked("Agent inventory contains duplicate identities")
                seen.add(identifier)
                agents.append(row)
                after = identifier
            if len(agents) == raw.get("totalCount"):
                return agents
            if not rows:
                break
        raise InstallationBlocked("The client's agent inventory is incomplete")
