"""Create only disabled, per-role Access resources for a prepared pilot.

Offline unless --create-disabled is accompanied by the reviewed plan digest.
No installation, DNS, tunnel, account policy edits or token activation.
"""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
from urllib.request import Request, build_opener, ProxyHandler

from isolation import LANES, private
from owner_binding import require, unique
from owner_install import collect, fingerprint, line_receipt, require_reservation, service_roster
from owner_routes import NoRedirect, check_service_apps, inventory, service_destinations
from provision import encode, identity, read, save

ROLES = {**LANES, "portal":"PORTAL"}
UUID = r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}"
DURATION = "720h"


def immutable(path, value):
    if path.exists():
        require(read(path) == value)
    else:
        save(path, value)


def plan_inputs(folder, target, operator, applying):
    require(target.parent == folder and not (target/"blocked.json").exists())
    require(not operator.is_relative_to(folder) and not folder.is_relative_to(operator))
    require(not operator.is_relative_to(Path(__file__).resolve().parent))
    data = collect(folder, owner_only=not applying)
    plan, who, _, _, direct, source = data
    marker, = [p for p in [target/"owner-only.json",target/"prepared.json"] if p.exists()]
    expected = {"schema":"ats.owner-prepared.v2","enabled":False,"inputHash":fingerprint(data),
                "lineProofPending":marker.name=="owner-only.json","registrationPending":True,
                "database":str(private(target/"mission-control.db")),"installationId":plan["installationId"]}
    require(read(marker) == expected)
    if applying and (marker.name == "owner-only.json" or (target/"registered-line.json").exists()):
        require(read(target/"registered-line.json")==line_receipt(folder,target,data,marker))
    require(all(re.fullmatch("[a-f0-9]{32}",plan[k]) for k in ("zoneId","accountId")))
    host = plan["requestedHost"]
    require(re.fullmatch(r"[a-z0-9.-]+",host) and host != direct)
    paths = read(target/"service-paths.json")
    require(paths["schema"]=="ats.access-plan.v1" and paths["enabled"] is False and
            paths["registered"] is False and paths["host"]==host and
            paths["installationId"]==plan["installationId"] and set(paths["actions"])==set(ROLES))
    for lane, role in ROLES.items():
        require(paths["actions"][lane] == {
            "role":role,"method":"POST","requiresUniqueServiceToken":True,"decision":"non_identity",
            "destinations":[{"type":"public","uri":d} for d in service_destinations(host,lane)],
            "requireScope":True,"requireSignature":True,"denySubpaths":True,"denyQuery":True})
    fields = read(folder/"pilot-services.json")
    require_reservation(target,plan,fields)
    # Issued credentials cannot silently move to a later permission revision.
    require(not applying or not fields["permissionRevision"].startswith("setup-"))
    grant_hash = None
    if not fields["permissionRevision"].startswith("setup-") and ((folder/"pilot-scope.json").exists() or fields.get("pilotEveryMessage") is True):
        from pilot_grant import reviewed_directory, validate_candidate
        grant_hash = fingerprint(validate_candidate(folder,reviewed_directory(folder),fields,target))
    profile = service_roster(plan, who, fields)
    _, scope = identity(profile)
    digest = fingerprint([expected,paths,fields,DURATION,str(operator),str(target),grant_hash])
    return plan, direct, source["audience"], paths["actions"], scope, digest


def create(account, resource, body, marker):
    require(resource in ("apps","service_tokens") and re.fullmatch("[a-f0-9]{32}",account))
    if resource == "service_tokens":
        require(body.get("enabled") is False and body["duration"] == DURATION)
    else:
        rule, = body["policies"]
        grant, = rule["include"]
        require(rule["decision"] == "non_identity" and set(grant) == {"service_token"})
        require(re.fullmatch(UUID,grant["service_token"]["token_id"]))
    req = Request(f"https://api.cloudflare.com/client/v4/accounts/{account}/access/{resource}",
                  method="POST", data=encode(body).encode(),
                  headers={"Content-Type":"application/json","Accept":"application/json",
                           "Authorization":"Bearer "+os.environ["CLOUDFLARE_ZHW_APPS_API_TOKEN"]})
    # Exclusive marker precedes each POST. Never repeat a request after an
    # ambiguous timeout, missing one-time secret or incomplete write.
    save(marker, {"resource":resource,"requestHash":fingerprint(body)})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=25) as response:
        require(response.status in (200,201))
        data = json.loads(response.read(2*1024*1024), object_pairs_hook=unique)
    require(data["success"] is True)
    return data["result"]


def reserved_apps(plan, target, direct, dns, apps):
    """Accept only an exact, protected reservation still behind a closed tunnel."""
    path = target/"network"/"reservation.json"
    host = plan["requestedHost"]
    if not path.exists():
        require(not any(row["name"]==host for row in dns))
        return None
    receipt = read(path)
    visitor = receipt["visits"]
    require(receipt["schema"]=="ats.edge-reservation.v1" and receipt["enabled"] is False
            and receipt["installationId"]==plan["installationId"] and receipt["command"]==host
            and visitor != host and visitor not in (direct,plan["zone"])
            and re.fullmatch(r"[a-z0-9-]+\."+re.escape(plan["zone"]),visitor))
    lines = [line for line in private(plan["tunnelFile"]).read_text().splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    require(re.fullmatch(r"tunnel: [a-f0-9-]{36}",lines[0]) and lines[1].startswith("credentials-file: ")
            and lines[2]=="ingress:" and lines[-1]=="  - service: http_status:404" and len(lines)%2==0)
    hosts = set()
    for i in range(3,len(lines)-1,2):
        match = re.fullmatch(r"  - hostname: ([a-z0-9.-]+)", lines[i])
        require(match and match[1] not in hosts and match[1] not in (host,visitor)
                and re.fullmatch(r"    service: http://(?:localhost|127\.0\.0\.1):[0-9]+",lines[i+1]))
        hosts.add(match[1])
    require(direct in hosts)
    for name,lane in ((host,"command"),(visitor,"visits"),(direct,None)):
        row, = [r for r in dns if r["name"]==name]
        require(row["type"]=="CNAME" and row["proxied"] is True
                and row["content"]==lines[0].split()[1]+".cfargotunnel.com")
        if lane:
            require(row["id"]==receipt["dns"][lane])
    app, = [a for a in apps if a["id"]==receipt["ownerAppId"]]
    owner = read(target.parent/"identity.json")["ownerSubject"]
    policy, = app["policies"]
    require(app["domain"]==host and app["type"]=="self_hosted" and app["self_hosted_domains"]==[host]
            and app["destinations"]==[{"type":"public","uri":host}]
            and policy["decision"]=="allow" and not policy.get("exclude")
            and policy["include"]==[{"email":{"email":owner}}])
    return app


def guard_inactive(plan, direct, audience, names, target):
    account, zone, host = plan["accountId"],plan["zoneId"],plan["requestedHost"]
    dns = inventory(f"zones/{zone}/dns_records")
    require(not any(row["name"]=="*."+plan["zone"] for row in dns))
    require(any(row["name"]==direct and row["type"]=="CNAME" and row["proxied"] is True for row in dns))
    apps = inventory(f"accounts/{account}/access/apps")
    previous, = [a for a in apps if a.get("domain")==direct]
    require(previous["aud"]==audience and previous["type"]=="self_hosted")
    reservation = reserved_apps(plan,target,direct,dns,apps)
    for app in apps:
        if app is reservation:
            continue
        targets = [app.get("domain"),*(app.get("self_hosted_domains") or [])]
        targets += [item.get("uri") for item in app.get("destinations") or []]
        for dest in targets:
            base = str(dest).split("/")[0]
            require(base != "*."+plan["zone"])
            if base == host:
                require(app["name"] in names.values())
    tokens = inventory(f"accounts/{account}/access/service_tokens")
    return apps,tokens


def verify_credential(record, role, scope, token):
    require(set(record)=={"scope","role","tokenId","clientId","clientSecret"})
    require(record["scope"]==scope and record["role"]==role and token["enabled"] is False)
    require(record["tokenId"]==token["id"] and re.fullmatch(UUID,record["tokenId"]))
    require(record["clientId"]==token["client_id"] and re.fullmatch(r"[a-zA-Z0-9_-]{8,128}\.access",record["clientId"]))
    require(re.fullmatch(r"(?:[a-fA-F0-9]{64}|cfast_[a-zA-Z0-9]{48})",record["clientSecret"]))


def provision(folder,target,operator,inputs):
    plan,direct,audience,actions,scope,digest = inputs
    host = plan["requestedHost"]
    names = {lane:"Skill87-"+plan["installationId"]+"-"+lane for lane in ROLES}
    work = target/"access-staging"
    work.mkdir(mode=0o700,exist_ok=True)
    private(work,True)
    immutable(work/"scope.json",{"digest":digest,"enabled":False})
    credentials = {name:(operator if name=="portal" else work)/(name+".json") for name in ROLES}
    for path in [folder/"service-access.json",folder/"portal-access.json"]:
        require(not path.exists() or (work/"portal.application").is_file())
    apps,tokens = guard_inactive(plan,direct,audience,names,target)
    records = {}
    for lane,role in ROLES.items():
        name, dest = names[lane],credentials[lane]
        token_marker, app_marker = work/(lane+".token-intent"),work/(lane+".app-intent")
        app_receipt = work/(lane+".application")
        matches = [t for t in tokens if t["name"]==name]
        matches_app = [a for a in apps if a["name"]==name]
        require(dest.exists()==bool(matches)==token_marker.exists())
        require(app_receipt.exists()==bool(matches_app)==app_marker.exists())
        if matches:
            token, = matches
            record = read(dest)
            verify_credential(record,role,scope,token)
            records[lane] = record
        if matches_app:
            app, = matches_app
            require(read(app_receipt)=={"id":app["id"],"digest":digest})
            check_service_apps(apps,host,{lane:records[lane]})
    for lane,role in ROLES.items():
        name = names[lane]
        if lane not in records:
            token = create(plan["accountId"],"service_tokens",
                           {"name":name,"duration":DURATION,"enabled":False},work/(lane+".token-intent"))
            record = dict(scope=scope,role=role,tokenId=token["id"],
                          clientId=token["client_id"],clientSecret=token["client_secret"])
            save(credentials[lane],record)
            verify_credential(record,role,scope,token)
            records[lane] = record
    for key in ("tokenId","clientId","clientSecret"):
        require(len({r[key] for r in records.values()}) == len(ROLES))
    for lane in ROLES:
        receipt = work/(lane+".application")
        if receipt.exists():
            continue
        destinations = actions[lane]["destinations"]
        policy = {"decision":"non_identity","name":names[lane],"precedence":1,
                  "include":[{"service_token":{"token_id":records[lane]["tokenId"]}}]}
        application = {"name":names[lane],"type":"self_hosted","domain":destinations[0]["uri"],
                       "destinations":destinations,"policies":[policy],"app_launcher_visible":False}
        result = create(plan["accountId"],"apps",application,work/(lane+".app-intent"))
        save(receipt,{"id":result["id"],"digest":digest})
        check_service_apps([result],host,{lane:records[lane]})
    apps,tokens = guard_inactive(plan,direct,audience,names,target)
    verified = check_service_apps(apps,host,records)
    for lane, app in zip(records,verified):
        require(read(work/(lane+".application")) == {"id":app["id"],"digest":digest})
        token, = [t for t in tokens if t["name"]==names[lane]]
        verify_credential(records[lane],ROLES[lane],scope,token)
    immutable(folder/"portal-access.json",{"portalTokenId":records["portal"]["tokenId"]})
    immutable(folder/"service-access.json",{lane:str(credentials[lane]) for lane in LANES})
    immutable(work/"complete.json",{"digest":digest,"enabled":False,"activationApproved":False})


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    for arg in ("evidence","installation","operator"):
        parser.add_argument(arg,type=Path)
    parser.add_argument("--create-disabled",metavar="REVIEWED_SHA256")
    args = parser.parse_args()
    folder,target,operator = (private(p,True) for p in (args.evidence,args.installation,args.operator))
    inputs = plan_inputs(folder,target,operator,args.create_disabled is not None)
    if args.create_disabled is None:
        print("Offline only. Disabled Access plan SHA256",inputs[-1])
        return
    require(args.create_disabled == inputs[-1])
    # Serialize all invocations for this installation without persisting secrets.
    with private(target/"service-paths.json").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        provision(folder,target,operator,inputs)
    print("Disabled Service Auth staging complete. Activation and routing remain separate.")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("Service Auth setup stopped. Preserve all private receipts for reconciliation. "+type(exc).__name__)
