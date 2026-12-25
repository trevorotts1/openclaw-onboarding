"""Read-only Cloudflare inventory checks. No Cloudflare token is persisted."""
import json
import os
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit, urlencode

from isolation import ACTIONS, LANES, private
from owner_binding import require, unique


SERVICE_LANES = tuple(LANES) + ("portal",)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def inventory(path, **query):
    # Account Access and zone DNS may be separately authorized. Never
    # send one credential to the other API after an authorization error.
    if re.fullmatch(r"zones/[a-f0-9]{32}/dns_records", path):
        token = os.environ.get("CLOUDFLARE_ZHW_DNS_API_TOKEN") or os.environ["CLOUDFLARE_ZHW_APPS_API_TOKEN"]
    else:
        require(re.fullmatch(r"accounts/[a-f0-9]{32}/access/(apps|service_tokens)", path))
        token = os.environ["CLOUDFLARE_ZHW_APPS_API_TOKEN"]
    require(token and token.strip() == token)
    client = build_opener(ProxyHandler({}), NoRedirect())
    records = []
    for page in range(1, 101):
        search = urlencode(dict(query, page=page, per_page=100))
        req = Request("https://api.cloudflare.com/client/v4/"+path+"?"+search,
                      headers={"Accept":"application/json", "Authorization":"Bearer "+token},
                      method="GET")
        with client.open(req, timeout=12) as response:
            require(response.status == 200)
            data = json.loads(response.read(8*1024*1024), object_pairs_hook=unique)
        require(data["success"] is True and isinstance(data["result"], list))
        records.extend(data["result"])
        info = data["result_info"]
        require(info["page"] == page)
        if info["total_pages"] == 0:
            require(page == 1 and info["total_count"] == 0 and info["count"] == 0 and not records)
            return []
        if info["total_pages"] == page:
            require(len(records) == info["total_count"])
            return records
    raise ValueError("Incomplete provider inventory")


def tunnel_route(plan, direct):
    # Accept only this installation's literal ingress format. Refuse aliases,
    # rewrites, wildcards, ambiguous duplicates and a premature fallback.
    lines = [line for line in private(plan["tunnelFile"]).read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    match = re.fullmatch(r"tunnel: ([a-f0-9-]{36})", lines[0])
    require(match and lines[1].startswith("credentials-file: ") and lines[2] == "ingress:")
    require(lines[-1] == "  - service: http_status:404" and len(lines)%2 == 0)
    routes = {}
    for i in range(3, len(lines)-1, 2):
        key = re.fullmatch(r"  - hostname: ([a-z0-9.-]+)", lines[i])
        service = re.fullmatch(r"    service: (http://(?:localhost|127\.0\.0\.1):[0-9]+)", lines[i+1])
        require(key and service and key[1] not in routes)
        routes[key[1]] = service[1]
    require(direct in routes)
    require(routes[plan["requestedHost"]] == "http://127.0.0.1:"+str(plan["port"]))
    require(all(urlsplit(v).port != plan["port"] for k,v in routes.items() if k != plan["requestedHost"]))
    return match[1] + ".cfargotunnel.com"


def service_destinations(host, lane):
    role = "PORTAL" if lane == "portal" else LANES[lane]
    return [host + "/api/ad-to-text/" + action for action in ACTIONS[role]]


def service_destinations_map(host):
    """The exact seven-service / twenty-one-destination plan for one host.

    Destinations are derived from the shared action table, never from operator
    input. Repeating the arithmetic here catches accidental plan drift.
    """
    result = {lane: service_destinations(host, lane) for lane in SERVICE_LANES}
    uris = [uri for values in result.values() for uri in values]
    require(len(result) == 7 and len(uris) == 21 and len(set(uris)) == 21)
    return result


def hosted_uris(app):
    """Return the exact public destination URIs an application secures.

    The destinations field is canonical. The deprecated self_hosted_domains
    field is accepted only as a legacy fallback; when both are present they
    must agree.
    Public-path overrides are never accepted for a service application.
    """
    items = app.get("destinations")
    legacy = app.get("self_hosted_domains")
    if items:
        require(isinstance(items, list))
        uris = []
        for item in items:
            require(isinstance(item, dict) and item.get("type") == "public"
                    and isinstance(item.get("uri"), str) and item["uri"])
            require(set(item) <= {"type", "uri", "overrides"} and not item.get("overrides"))
            uris.append(item["uri"])
        require(len(uris) == len(set(uris)))
        if legacy:
            require(isinstance(legacy, list) and sorted(legacy) == sorted(uris))
        return uris
    require(isinstance(legacy, list) and legacy
            and all(isinstance(uri, str) and uri for uri in legacy)
            and len(legacy) == len(set(legacy)))
    return list(legacy)


def app_targets(app):
    """Every host/path an application claims, for host-overlap checks."""
    targets = []
    if isinstance(app.get("domain"), str):
        targets.append(app["domain"])
    targets += [v for v in (app.get("self_hosted_domains") or []) if isinstance(v, str)]
    targets += [item["uri"] for item in (app.get("destinations") or [])
                if isinstance(item, dict) and isinstance(item.get("uri"), str)]
    return targets


def candidate_service_apps(apps, destinations):
    """Applications that claim at least one exact destination URI."""
    wanted = set(destinations)
    matched = []
    for app in apps:
        if app.get("domain") in wanted:
            matched.append(app)
            continue
        if any(isinstance(item, dict) and item.get("type") == "public"
               and item.get("uri") in wanted for item in (app.get("destinations") or [])):
            matched.append(app)
            continue
        if wanted & set(app.get("self_hosted_domains") or []):
            matched.append(app)
    return matched


def check_service_apps(apps, host, records, names=None):
    verified = []
    for lane, credential in records.items():
        destinations = service_destinations(host, lane)
        app, = candidate_service_apps(apps, destinations)
        require(app.get("type") == "self_hosted"
                and app.get("domain") in destinations
                and sorted(hosted_uris(app)) == sorted(destinations))
        if names is not None:
            require(app.get("name") == names[lane])
        policy, = app["policies"]
        require(policy["decision"] == "non_identity" and not policy.get("exclude") and not policy.get("require"))
        require(policy["include"] == [{"service_token":{"token_id":credential["tokenId"]}}])
        verified.append(app)
    return verified


def verify_service_binding(apps, tokens, host, records, names, enabled=False):
    """Fail-closed verification of the 7 services, 21 destinations and tokens.

    A missing, extra, renamed, overlapping or wrong-status object is refused.
    Token status is read from the live inventory response, never assumed.
    `enabled=False` is the pre-activation staging gate (disabled tokens);
    `enabled=True` is the post-activation check (all seven enabled).
    """
    require(type(enabled) is bool)
    require(set(records) == set(SERVICE_LANES) and set(names) == set(SERVICE_LANES))
    expected = service_destinations_map(host)
    verified = []
    for lane in SERVICE_LANES:
        destinations = expected[lane]
        app, = candidate_service_apps(apps, destinations)
        require(app.get("name") == names[lane] and app.get("type") == "self_hosted")
        require(app.get("domain") in destinations)
        require(sorted(hosted_uris(app)) == sorted(destinations))
        policy, = app["policies"]
        require(policy["decision"] == "non_identity" and not policy.get("exclude")
                and not policy.get("require"))
        require(policy["include"] == [{"service_token":{"token_id":records[lane]["tokenId"]}}])
        token, = [item for item in tokens if item.get("name") == names[lane]]
        require(token.get("enabled") is enabled
                and token.get("id") == records[lane]["tokenId"]
                and token.get("client_id") == records[lane]["clientId"])
        verified.append(app)
    return verified


def verify_routes(plan, direct, old, subject, access):
    account, zone = plan["accountId"], plan["zoneId"]
    require(all(re.fullmatch("[a-f0-9]{32}", v) for v in (account,zone)))
    host = plan["requestedHost"]
    cname = tunnel_route(plan, direct)
    for name in (host, direct):
        record, = inventory(f"zones/{zone}/dns_records", name=name)
        require(record["name"] == name and record["type"] == "CNAME")
        require(record["content"] == cname and record["proxied"] is True)
    apps = inventory(f"accounts/{account}/access/apps")
    source, = [a for a in apps if a.get("domain") == direct]
    require(source["aud"] == old["audience"] and source["type"] == "self_hosted")
    require(re.fullmatch(r"https://[a-z0-9-]+\.cloudflareaccess\.com", old["issuer"]))
    owner, = [a for a in apps if a.get("domain") == host]
    require(owner["type"] == "self_hosted")
    require(sorted(hosted_uris(owner)) == [host])
    require("portal" in access and access["portal"]["role"] == "PORTAL")
    names = {lane: "Skill87-" + plan["installationId"] + "-" + lane for lane in LANES}
    names["portal"] = "Skill87-" + plan["installationId"] + "-portal"
    service_apps = check_service_apps(apps, host, access,
                                      {lane: names[lane] for lane in access if lane in names})
    for app in apps:
        if app == owner:
            continue
        for dest in app_targets(app):
            base = str(dest).split("/")[0]
            require(base != "*."+plan["zone"])
            if app in service_apps:
                require(base == host)
            else:
                require(base != host)
    require(owner["aud"] and owner["aud"] != old["audience"])
    policy, = owner["policies"]
    require(policy["decision"] == "allow" and not policy.get("exclude"))
    require(policy["include"] == [{"email":{"email":subject}}])
    return owner["aud"]
