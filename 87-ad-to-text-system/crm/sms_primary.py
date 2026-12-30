"""Reconcile complete v3 and dashboard inventories for the native SMS channel."""
from urllib.parse import parse_qs, urlsplit

from .highlevel import native_id
from .journal import InstallationBlocked


def validate_sms_inventory(location, agents, payload):
    """Return the unique SMS primary and IDs with an explicit SMS channel.

    The caller is responsible for obtaining independently complete, fresh inputs.
    A top-level v3 primary flag is compared only for explicit SMS agents: a
    non-SMS agent may be primary for a different channel.
    """
    location = native_id(location)
    if not isinstance(agents, list) or not isinstance(payload, dict):
        raise InstallationBlocked("Invalid agent inventories")
    rows = payload.get("employees")
    if not isinstance(rows, list):
        raise InstallationBlocked("Missing dashboard employee inventory")
    for key in ("count", "totalCount"):
        if type(payload.get(key)) is not int or payload[key] != len(rows):
            raise InstallationBlocked("Incomplete dashboard employee inventory")

    def inventory(items, dashboard):
        result = {}
        for row in items:
            if not isinstance(row, dict):
                raise InstallationBlocked("Invalid agent record")
            identifier = native_id(row.get("id"))
            if identifier in result:
                raise InstallationBlocked("Duplicate agent ID")
            if (dashboard and row.get("locationId") != location) or (
                not dashboard and "locationId" in row and row["locationId"] != location
            ):
                raise InstallationBlocked("Agent belongs to another location")
            for field in ("deleted", "isDeleted"):
                if field in row and row[field] is not False:
                    raise InstallationBlocked("Deleted or uncertain agent")
            if not dashboard and "isPrimary" in row and type(row["isPrimary"]) is not bool:
                raise InstallationBlocked("Invalid v3 primary flag")
            result[identifier] = row
        return result

    v3 = inventory(agents, False)
    dashboard = inventory(rows, True)
    if not v3 or set(v3) != set(dashboard):
        raise InstallationBlocked("Agent inventories do not match")
    sms_ids, primary = set(), []
    for identifier, row in dashboard.items():
        channels = row.get("channels", [])
        if not isinstance(channels, list):
            raise InstallationBlocked("Malformed channel inventory")
        sms = []
        for channel in channels:
            if not isinstance(channel, dict) or not isinstance(channel.get("name"), str) or not channel["name"] or channel["name"] != channel["name"].strip():
                raise InstallationBlocked("Malformed channel")
            if channel["name"].casefold() == "sms":
                if type(channel.get("isPrimary")) is not bool:
                    raise InstallationBlocked("Malformed SMS primary flag")
                sms.append(channel["isPrimary"])
        if len(sms) > 1:
            raise InstallationBlocked("Duplicate SMS channel")
        if sms:
            sms_ids.add(identifier)
            if "isPrimary" in v3[identifier] and v3[identifier]["isPrimary"] != sms[0]:
                raise InstallationBlocked("Conflicting SMS primary flags")
            if sms[0]:
                primary.append(identifier)
    if len(primary) != 1:
        raise InstallationBlocked("Exactly one primary SMS agent is required")
    return primary[0], frozenset(sms_ids)


# The dashboard resolves the default independently for each channel.
_SEARCH = "/ai-employees/employees/dashboard/search"
_SESSION = {
    ("backend.leadconnectorhq.com", "/oauth/2/login/signin/refresh"),
    ("firestore.googleapis.com", "/google.firestore.v1.Firestore/Listen/channel"),
    ("identitytoolkit.googleapis.com", "/v1/accounts:signInWithCustomToken"),
    ("identitytoolkit.googleapis.com", "/v1/accounts:lookup"),
    ("identitytoolkit.googleapis.com", "/identitytoolkit/v3/relyingparty/getAccountInfo"),
    ("identitytoolkit.googleapis.com", "/identitytoolkit/v3/relyingparty/verifyCustomToken"),
    ("securetoken.googleapis.com", "/v1/token"),
}


def _permitted(request, destination):
    u = urlsplit(request.url)
    if u.scheme != "https" or not u.hostname or u.username is not None:
        return False
    if request.is_navigation_request() and request.frame.parent_frame is None:
        return request.method == "GET" and request.url == destination
    return (request.method in ("GET", "HEAD", "OPTIONS")
            or (request.method == "POST" and (u.netloc, u.path) in _SESSION))


def _search_response(response, location):
    u = urlsplit(response.url)
    query = parse_qs(u.query, keep_blank_values=True)
    return (response.request.method == "GET" and u.scheme == "https"
            and u.netloc == "services.leadconnectorhq.com" and u.path == _SEARCH
            and query.get("locationId") == [location] and not u.fragment
            and set(query) <= {"limit", "locationId"})


def _observed(location, agents, payload, target_id):
    primary, sms_ids = validate_sms_inventory(location, agents, payload)
    if target_id is not None:
        native_id(target_id)
        if target_id not in sms_ids or target_id == primary:
            raise InstallationBlocked("Responder lacks an explicit non-primary SMS channel")
        row = next(r for r in payload["employees"] if r["id"] == target_id)
        if len(row["channels"]) != 1:
            raise InstallationBlocked("Responder also has another channel")
    return primary, sms_ids


def read_sms_dashboard_api(client, target_id=None):
    """Owner-tab mode: v3 agent inventory cross-checked against one saved-token dashboard GET.

    The official agents route lacks the channel facts _observed needs, so agents come from
    search_agents() (as mode-off does) and the dashboard payload supplies channels; _observed
    keeps the set-equality, isPrimary cross-check and exactly-one-primary rules live.
    """
    from . import token_read
    location = native_id(client.location)
    agents = client.api.search_agents()
    reply = token_read.get(client, f"https://services.leadconnectorhq.com{_SEARCH}?locationId={location}&limit=50")
    if not _search_response(reply, location) or reply.status != 200 or reply.from_service_worker:
        raise InstallationBlocked("Dashboard inventory cannot be confirmed")
    return _observed(location, agents, reply.json(), target_id)[0]


def read_sms_dashboard(page, origin, location, location_name, agents, target_id=None):
    """Use one disposable page within the existing tenant and browser lease."""
    if origin not in {"https://app.gohighlevel.com", "https://app.convertandflow.com"} or not location_name:
        raise InstallationBlocked("Invalid CRM dashboard scope")
    destination = f"{origin}/v2/location/{native_id(location)}/ai-agents/conversation-ai"
    responses = []

    def collect(response):
        if _search_response(response, location):
            responses.append(response)

    def read_only(route):
        if _permitted(route.request, destination):
            route.fallback()  # Keep the global endpoint lease and write fence in force.
        else:
            route.abort()

    try:
        page.route("**/*", read_only)
        page.route_web_socket("**/*", lambda ws: ws.close())
        page.on("response", collect)
        with page.expect_response(lambda r: _search_response(r, location), timeout=25000):
            page.goto(destination, wait_until="domcontentloaded", timeout=25000)
        page.get_by_text("Agent Name", exact=True).first.wait_for(state="attached", timeout=25000)
        page.get_by_text(location_name, exact=True).filter(visible=True).first.wait_for(state="visible", timeout=12000)
        seen = set()
        for response in responses:
            if response.status != 200 or response.from_service_worker:
                raise InstallationBlocked("Dashboard inventory cannot be confirmed")
            seen.add(_observed(location, agents, response.json(), target_id))
        if len(seen) != 1 or page.url.rstrip("/") != destination:
            raise InstallationBlocked("Dashboard inventory changed or left its expected location")
        return seen.pop()[0]
    except InstallationBlocked:
        raise
    except Exception:
        raise InstallationBlocked("Unable to verify the location's native SMS agent inventory") from None
    finally:
        page.remove_listener("response", collect)
