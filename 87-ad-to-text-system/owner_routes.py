"""Read-only Cloudflare inventory checks. No Cloudflare token is persisted."""
import json
import os
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler
from urllib.parse import urlsplit, urlencode

from isolation import ACTIONS, LANES, private
from owner_binding import require, unique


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


def check_service_apps(apps, host, records):
    verified = []
    for lane, credential in records.items():
        destinations = service_destinations(host, lane)
        app, = [item for item in apps if item.get("domain") in destinations]
        require(app["type"] == "self_hosted" and sorted(app["self_hosted_domains"]) == sorted(destinations))
        require(len(app["destinations"]) == len(destinations) and all(
            {"type":"public","uri":name} in app["destinations"] for name in destinations))
        policy, = app["policies"]
        require(policy["decision"] == "non_identity" and not policy.get("exclude") and not policy.get("require"))
        require(policy["include"] == [{"service_token":{"token_id":credential["tokenId"]}}])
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
    require(owner["type"] == "self_hosted" and owner.get("self_hosted_domains") == [host])
    require(owner["destinations"] == [{"type":"public","uri":host}])
    require("portal" in access and access["portal"]["role"] == "PORTAL")
    service_apps = check_service_apps(apps, host, access)
    for app in apps:
        if app == owner or app in service_apps:
            continue
        destinations = [app.get("domain"), *(app.get("self_hosted_domains") or [])] + [r.get("uri") for r in (app.get("destinations") or [])]
        require(not any(str(d).split("/")[0] in (host, "*."+plan["zone"]) for d in destinations))
    require(owner["aud"] and owner["aud"] != old["audience"])
    policy, = owner["policies"]
    require(policy["decision"] == "allow" and not policy.get("exclude"))
    require(policy["include"] == [{"email":{"email":subject}}])
    return owner["aud"]
