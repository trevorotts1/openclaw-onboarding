"""Read the controlled contact's Conversation AI assignment without editing it.

A configured agent can be switched off. Neither value establishes SMS consent,
ownership of a new delivery, or permission to replace an existing responder.
"""
from dataclasses import dataclass
from urllib.parse import parse_qs, urlencode, urlsplit

from .highlevel import native_id, owner_tab_mode
from .journal import InstallationBlocked
from .sms_primary import _permitted


@dataclass(frozen=True)
class Assignment:
    employee_id: str
    status: str
    mode: str


def _check(condition):
    if not condition:
        raise InstallationBlocked("Pilot conversation or assigned agent could not be verified")


def _matches(response, path, params):
    url = urlsplit(response.url)
    return (url.scheme == "https" and url.netloc == "services.leadconnectorhq.com"
            and response.request.method == "GET" and url.path == path and not url.fragment
            and parse_qs(url.query, keep_blank_values=True) == params)


def _payload(response):
    _check(response.status == 200 and not response.from_service_worker)
    row = response.json()
    _check(isinstance(row, dict))
    return row


def _assignment(row, location, contact, conversation):
    for key, value in (("locationId", location), ("contactId", contact), ("conversationId", conversation)):
        _check(row.get(key, value) == value)
    _check(row.get("status") in ("active", "inactive", "sleep"))
    _check(isinstance(row.get("assignedEmployee"), dict))
    return native_id(row["assignedEmployee"].get("id")), row["status"]


def _verify(row, location, identifier):
    _check(row.get("id") == identifier and row.get("locationId", location) == location
           and row.get("deleted", False) is False and row.get("isDeleted", False) is False
           and row.get("mode") in ("off", "suggestive", "auto-pilot"))
    return row["mode"]


def _thread(api, location, contact):
    record = api.request("GET", "/contacts/" + contact).get("contact")
    _check(isinstance(record, dict) and record.get("id") == contact and record.get("locationId") == location)
    result = api.request("GET", "/conversations/search", query={"locationId": location, "contactId": contact})
    rows = result.get("conversations")
    _check(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict))
    for key in ("total", "totalCount"):
        if key in result:
            _check(type(result[key]) is int and result[key] == 1)
    _check(rows[0].get("contactId") == contact and rows[0].get("locationId") == location)
    return native_id(rows[0].get("id"))


def observe(client, pilot, proof):
    """Inspect a pinned pilot contact in the leased browser. No write or claim path."""
    location = native_id(client.location)
    _check(pilot.get("pilotOnly") is True and pilot.get("locationId") == location
           and pilot.get("locationName") == client.location_name and bool(client.location_name)
           and proof.get("locationId") == location and pilot.get("pilotContactIds") == [proof.get("contactId")]
           and client.origin in {"https://app.gohighlevel.com", "https://app.convertandflow.com"}
           and client.api.location == location)
    contact = native_id(proof["contactId"])
    client.check_location()
    conversation = _thread(client.api, location, contact)
    destination = f"{client.origin}/v2/location/{location}/contacts/detail/{contact}"
    query = {"locationId": [location], "contactId": [contact],
             "conversationId": [conversation], "includeWorkingHours": ["true"]}

    def config(r):
        return _matches(r, "/conversations-ai/employeeConfigs", query)

    def restrict(route):
        if _permitted(route.request, destination):
            route.fallback()
        else:
            route.abort()

    if owner_tab_mode():
        from . import token_read
        base = "https://services.leadconnectorhq.com"
        query_text = urlencode({"locationId": location, "contactId": contact,
                                "conversationId": conversation, "includeWorkingHours": "true"})
        response = token_read.get(client, base + "/conversations-ai/employeeConfigs?" + query_text)
        _check(config(response))
        identifier, status = _assignment(_payload(response), location, contact, conversation)
        response = token_read.get(client, base + "/ai-employees/employees/" + identifier)
        _check(_matches(response, "/ai-employees/employees/" + identifier, {}))
        detail = _payload(response)
        _check(detail.get("locationId") == location and "SMS" in detail.get("channels", [])
               and isinstance(detail.get("channels"), list))
        modes = {_verify(detail, location, identifier)}
        _check(len(modes) == 1)
    else:
        try:
            with client.browser({}) as page:
                responses = []

                def collect(r):
                    if config(r) or urlsplit(r.url).path.startswith("/ai-employees/employees/"):
                        responses.append(r)

                page.route("**/*", restrict)
                page.route_web_socket("**/*", lambda ws: ws.close())
                page.on("response", collect)
                with page.expect_response(config, timeout=25000) as event:
                    page.goto(destination, wait_until="domcontentloaded", timeout=25000)
                page.get_by_text(client.location_name, exact=True).filter(visible=True).first.wait_for(
                    state="visible", timeout=12000)
                identifier, status = _assignment(_payload(event.value), location, contact, conversation)

                def employee(r):
                    return _matches(r, "/ai-employees/employees/" + identifier, {})

                if not any(employee(r) for r in responses):
                    with page.expect_response(employee, timeout=12000):
                        pass
                modes = set()
                for response in responses:
                    if config(response):
                        _check(_assignment(_payload(response), location, contact, conversation) == (identifier, status))
                    if employee(response):
                        detail = _payload(response)
                        _check(detail.get("locationId") == location and "SMS" in detail.get("channels", [])
                               and isinstance(detail.get("channels"), list))
                        modes.add(_verify(detail, location, identifier))
                final = urlsplit(page.url)
                _check(len(modes) == 1 and final._replace(query="").geturl().rstrip("/") == destination
                       and set(parse_qs(final.query, keep_blank_values=True)) <= {"center"})
                page.remove_listener("response", collect)
        except InstallationBlocked:
            raise
        except Exception:
            raise InstallationBlocked("Managed conversation assignment read failed") from None
    agents = [a for a in client.api.search_agents() if a.get("id") == identifier]
    _check(len(agents) == 1 and _verify(agents[0], location, identifier) in modes)
    detail = client.api.request("GET", "/conversation-ai/agents/" + identifier)
    mode = _verify(detail, location, identifier)
    _check(mode in modes)
    return Assignment(identifier, status, mode)


def inspect_owner(client, owner_folder, observation_file):
    """Reconcile the disabled host, pilot roster and exact account before opening a page."""
    from isolation import private
    from pilot_scope import checked_edge
    from provision import read
    folder = private(owner_folder, True)
    checked_edge(folder, private(observation_file))
    pilot = read(folder / "identity.json")
    proof = read(folder.parent / "contact-ref.json")
    account = read(folder.parent / "account.json")
    _check(account["providerCompanyId"] == client._section("target")["providerCompanyId"])
    _check(account["locationId"] == client.location and account["locationName"] == client.location_name)
    return observe(client, pilot, proof)
