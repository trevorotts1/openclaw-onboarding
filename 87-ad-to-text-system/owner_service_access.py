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

from isolation import EDGE_FILE, FIELDS, LANES, access_record, private
from owner_binding import require, unique
from owner_install import collect, fingerprint, line_receipt, require_reservation, service_roster
from owner_routes import (NoRedirect, app_targets, check_service_apps, hosted_uris, inventory,
                          service_destinations, service_destinations_map, verify_routes,
                          verify_service_binding)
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
    require(app["domain"]==host and app["type"]=="self_hosted"
            and sorted(hosted_uris(app))==[host]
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
        for dest in app_targets(app):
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


def service_names(plan):
    return {lane:"Skill87-"+plan["installationId"]+"-"+lane for lane in ROLES}


def provision(folder,target,operator,inputs):
    plan,direct,audience,actions,scope,digest = inputs
    host = plan["requestedHost"]
    names = service_names(plan)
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


def _optional(path):
    try:
        return read(path)
    except Exception:
        return None


def access_state(folder, target, operator, digest):
    """Local Access preparation state; never returns a credential value."""
    work = target / "access-staging"
    state = {
        "installationReceipt": next((p.name for p in (target/"owner-only.json", target/"prepared.json")
                                     if p.exists()), None),
        "registeredLine": (target/"registered-line.json").exists(),
        "pilotScope": (folder/"pilot-scope.json").exists(),
        "pilotGrantPointer": (folder/"pilot-grant-path.json").exists(),
        "reservation": (target/"network"/"reservation.json").exists(),
        "disabledHost": (target/"disabled-host"/"receipt.json").exists(),
        "accessStaging": ("absent" if not work.exists()
                          else "complete" if (work/"complete.json").exists() else "partial"),
        "serviceAccessFile": (folder/"service-access.json").exists(),
        "portalAccessFile": (folder/"portal-access.json").exists(),
        "portalCredential": (operator/"portal.json").exists(),
        "workerCredentials": sum(1 for lane in LANES if (work/(lane+".json")).exists()),
        "applicationReceipts": sum(1 for lane in ROLES if (work/(lane+".application")).exists()),
        "tokenIntents": sum(1 for lane in ROLES if (work/(lane+".token-intent")).exists()),
        "applicationIntents": sum(1 for lane in ROLES if (work/(lane+".app-intent")).exists()),
        "registration": (target/"registration").exists(),
    }
    fields = _optional(folder/"pilot-services.json")
    revision = fields.get("permissionRevision") if isinstance(fields, dict) else None
    state["permissionRevisionClass"] = ("setup" if isinstance(revision, str) and revision.startswith("setup-")
                                        else "reviewed" if isinstance(revision, str) else None)
    state["pilotEveryMessage"] = isinstance(fields, dict) and fields.get("pilotEveryMessage") is True
    if work.exists():
        record = _optional(work/"scope.json")
        state["stagingDigest"] = ("match" if isinstance(record, dict) and record.get("digest") == digest
                                  else "missing" if record is None else "mismatch")
    else:
        state["stagingDigest"] = None
    return state


def resolve(folder, target, operator):
    """Offline resolution: the exact seven services, 21 destinations and state."""
    inputs = plan_inputs(folder, target, operator, applying=False)
    plan, direct, audience, actions, scope, digest = inputs
    host = plan["requestedHost"]
    names = service_names(plan)
    expected = service_destinations_map(host)
    services = []
    for lane, role in ROLES.items():
        destinations = [item["uri"] for item in actions[lane]["destinations"]]
        require(destinations == expected[lane])
        services.append({"lane": lane, "role": role, "applicationName": names[lane],
                         "destinationCount": len(destinations), "destinations": destinations})
    require(len(services) == 7 and sum(row["destinationCount"] for row in services) == 21)
    state = access_state(folder, target, operator, digest)
    try:
        plan_inputs(folder, target, operator, applying=True)
        strict = {"ok": True}
    except Exception as exc:
        strict = {"ok": False, "error": (type(exc).__name__ + ": " + str(exc))[:300]}
    token_env = bool(os.environ.get("CLOUDFLARE_ZHW_APPS_API_TOKEN"))
    blockers = []
    if state["accessStaging"] != "absent":
        blockers.append("access-staging already exists: run --readiness; never delete intent records")
    if state["permissionRevisionClass"] == "setup":
        blockers.append("permissionRevision is setup-: a reviewed pilot grant with a non-setup revision is required")
    if state["installationReceipt"] == "owner-only.json" and not state["registeredLine"]:
        blockers.append("line proof pending: complete owner_install.py register-line first")
    if (state["pilotScope"] or state["pilotEveryMessage"]) and not state["pilotGrantPointer"]:
        blockers.append("pilot grant pointer pilot-grant-path.json is absent: a reviewed candidate is required")
    if not token_env:
        blockers.append("CLOUDFLARE_ZHW_APPS_API_TOKEN is not set in this operator environment")
    if not strict["ok"]:
        blockers.append("strict applying plan does not validate: " + strict["error"])
    report = {
        "schema": "ats.access-resolution.v1",
        "installationId": plan["installationId"],
        "host": host,
        "planDigest": digest,
        "enabled": False,
        "serviceCount": 7,
        "destinationCount": 21,
        "services": services,
        "state": state,
        "strictPlanValid": strict["ok"],
        "createReady": bool(strict["ok"] and state["accessStaging"] == "absent" and token_env),
        "blockers": blockers,
    }
    if report["createReady"]:
        report["nextAction"] = ("Review all 7 services and 21 destinations, then run --create-disabled "
                                + digest + " with CLOUDFLARE_ZHW_APPS_API_TOKEN in the protected operator environment.")
    elif state["accessStaging"] == "complete":
        report["nextAction"] = "Staging exists: run --readiness for read-only live verification of the 7 bindings and 21 destinations."
    elif state["accessStaging"] == "partial":
        report["nextAction"] = "access-staging is partial: preserve every intent marker and credential file, reconcile first, never delete intents."
    else:
        report["nextAction"] = "Resolve the blockers above, then re-run --resolve."
    return report


def _verify_access(folder, target, operator, post_activation=False):
    """Shared read-only gate for the 7 bound services.

    post_activation=False is the pre-activation readiness gate (tokens disabled);
    post_activation=True is the post-activation gate (all seven tokens enabled).
    """
    report = {"schema": ("ats.access-post-activation.v1" if post_activation
                         else "ats.access-readiness.v1"),
              "ready": False, "stage": "plan", "checks": [], "blockers": []}
    if post_activation:
        report["postActivation"] = True
    mode = "--verify-enabled" if post_activation else "--readiness"
    token_state = "enabled" if post_activation else "disabled"

    def step(name, ok):
        report["checks"].append({"id": name, "ok": bool(ok)})
        return bool(ok)

    try:
        inputs = plan_inputs(folder, target, operator, applying=True)
    except Exception as exc:
        step("local.plan", False)
        report["blockers"].append("local.plan: strict applying plan failed (" + type(exc).__name__ + ": " + str(exc)[:200] + ")")
        report["nextAction"] = "Fix the local prerequisites shown by --resolve, then re-run " + mode + "."
        return report
    plan, direct, audience, actions, scope, digest = inputs
    report["planDigest"] = digest
    host = plan["requestedHost"]
    names = service_names(plan)
    expected = service_destinations_map(host)
    for lane in ROLES:
        if [item["uri"] for item in actions[lane]["destinations"]] != expected[lane]:
            step("local.services", False)
            report["blockers"].append("local.services: service-paths.json does not match the 7-service/21-destination table")
            return report
    step("local.plan", True)
    step("local.services", True)

    work = target / "access-staging"
    try:
        require(read(work/"scope.json") == {"digest": digest, "enabled": False})
        require(read(work/"complete.json") == {"digest": digest, "enabled": False, "activationApproved": False})
        step("staging.complete", True)
    except Exception as exc:
        step("staging.complete", False)
        report["stage"] = "staging"
        report["blockers"].append("staging.complete: no complete access-staging receipt for this plan digest ("
                                   + ("absent" if not work.exists() else "partial or digest mismatch")
                                   + ", " + type(exc).__name__ + ")")
        report["nextAction"] = ("Restore the preserved access-staging evidence for this plan digest, then re-run --verify-enabled."
                                if post_activation else
                                "Run --create-disabled after the offline review when all prerequisites are valid; "
                                "if staging is partial, preserve intent markers and reconcile before any retry.")
        return report

    try:
        access_paths = read(folder/"service-access.json")
        require(isinstance(access_paths, dict) and set(access_paths) == set(LANES))
        env = {key: scope[field] for field, key in FIELDS.items()}
        records = {}
        for lane in LANES:
            records[lane] = access_record({**env, EDGE_FILE: str(private(access_paths[lane]))}, LANES[lane])
        portal = read(folder/"portal-access.json")
        require(set(portal) == {"portalTokenId"} and re.fullmatch(UUID, portal["portalTokenId"]))
        portal_record = read(operator/"portal.json")
        require(set(portal_record) == {"scope","role","tokenId","clientId","clientSecret"}
                and portal_record["scope"] == scope and portal_record["role"] == "PORTAL"
                and portal_record["tokenId"] == portal["portalTokenId"])
        require(re.fullmatch(UUID, portal_record["tokenId"])
                and re.fullmatch(r"[a-zA-Z0-9_-]{8,128}[.]access", portal_record["clientId"])
                and re.fullmatch(r"(?:[a-fA-F0-9]{64}|cfast_[a-zA-Z0-9]{48})", portal_record["clientSecret"]))
        records["portal"] = portal_record
        for field in ("tokenId","clientId","clientSecret"):
            require(len({records[lane][field] for lane in ROLES}) == 7)
        step("credentials.valid", True)
    except Exception as exc:
        step("credentials.valid", False)
        report["credentialError"] = type(exc).__name__
        report["stage"] = "credentials"
        report["blockers"].append("credentials.valid: service-access.json, portal-access.json or a credential file is missing or invalid")
        report["nextAction"] = "Restore the exact staged credential files from access-staging (never invent token values), then re-run " + mode + "."
        return report

    if not os.environ.get("CLOUDFLARE_ZHW_APPS_API_TOKEN"):
        step("live.binding", False)
        report["stage"] = "binding"
        report["blockers"].append("live.binding: CLOUDFLARE_ZHW_APPS_API_TOKEN is not set in this protected operator environment")
        report["nextAction"] = "Run " + mode + " in the protected operator environment with the Access API token exported; no GET was made."
        return report

    try:
        apps = inventory(f"accounts/{plan['accountId']}/access/apps")
        tokens = inventory(f"accounts/{plan['accountId']}/access/service_tokens")
        verify_service_binding(apps, tokens, host, records, names, enabled=post_activation)
        step("live.binding", True)
    except Exception as exc:
        step("live.binding", False)
        report["bindingError"] = type(exc).__name__
        report["stage"] = "binding"
        report["blockers"].append("live.binding: the live Cloudflare inventory does not match the 7 applications, 21 destinations and " + token_state + " token bindings")
        if post_activation:
            report["nextAction"] = ("Read the live inventory again in the protected operator environment and reconcile any mismatch; "
                                    "--verify-enabled requires all seven tokens enabled. This check changes nothing.")
        else:
            report["nextAction"] = ("Read the live inventory again in the protected operator environment and reconcile any mismatch; "
                                    "never enable a token, repeat a create intent or invent token status.")
        return report

    try:
        _, who, _, _, _, old = collect(folder)
        access = {lane: records[lane] for lane in LANES}
        access["portal"] = {"role": "PORTAL", "tokenId": portal["portalTokenId"]}
        verify_routes(plan, direct, old, who["ownerSubject"], access)
        dns = inventory(f"zones/{plan['zoneId']}/dns_records")
        require(not any(row.get("name") == "*." + plan["zone"] for row in dns))
        step("routes.verified", True)
    except Exception as exc:
        step("routes.verified", False)
        report["routeError"] = type(exc).__name__
        report["stage"] = "routes"
        report["blockers"].append("routes.verified: host DNS, tunnel ingress or the owner-only Access application is not yet in the exact verified state")
        if post_activation:
            report["nextAction"] = "Complete the separately authorized host route and owner application, then re-run --verify-enabled."
        else:
            report["nextAction"] = "Complete the separately authorized host route and owner application, then re-run --readiness; do not bind on partial proof."
        return report

    report["ready"] = True
    report["stage"] = "ready"
    report["verified"] = ({"services": 7, "destinations": 21, "tokensEnabled": 7} if post_activation
                          else {"services": 7, "destinations": 21, "tokensDisabled": 7})
    if post_activation:
        report["nextAction"] = ("Post-activation Access state verified: seven enabled service tokens bound to the "
                                "seven required applications and 21 destinations. Record this report as "
                                "post-activation access evidence; no change was made.")
    else:
        report["nextAction"] = ("Access is bound and verified. Run owner_install.py bind --receiver-settings, then provision.py; "
                                "keep every service disabled until separate release approval.")
    return report


def readiness(folder, target, operator):
    """Read-only, fail-closed install readiness for the 7 bound services.

    Requires every service token to still be disabled (pre-activation gate).
    """
    return _verify_access(folder, target, operator, post_activation=False)


def verify_enabled(folder, target, operator):
    """Read-only post-activation gate: same state, all seven tokens enabled."""
    return _verify_access(folder, target, operator, post_activation=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    for arg in ("evidence","installation","operator"):
        parser.add_argument(arg,type=Path)
    parser.add_argument("--create-disabled",metavar="REVIEWED_SHA256")
    parser.add_argument("--resolve",action="store_true",
                        help="Offline: print the exact 7 services, 21 destinations and prerequisite state as JSON.")
    parser.add_argument("--readiness",action="store_true",
                        help="Read-only fail-closed gate: verify the staged bindings against live inventory.")
    parser.add_argument("--verify-enabled",action="store_true",
                        help="Read-only post-activation gate: same state, all seven Access tokens must be enabled.")
    args = parser.parse_args()
    if sum((args.resolve, args.readiness, args.verify_enabled, args.create_disabled is not None)) > 1:
        parser.error("choose at most one of --resolve, --readiness, --verify-enabled, --create-disabled")
    folder,target,operator = (private(p,True) for p in (args.evidence,args.installation,args.operator))
    if args.resolve:
        try:
            report = resolve(folder,target,operator)
        except Exception as exc:
            print(json.dumps({"schema":"ats.access-resolution.v1","resolved":False,
                              "error":(type(exc).__name__+": "+str(exc))[:400]},sort_keys=True))
            sys.exit(2)
        print(json.dumps(report,sort_keys=True))
        return
    if args.readiness:
        report = readiness(folder,target,operator)
        print(json.dumps(report,sort_keys=True))
        if not report["ready"]:
            sys.exit(2)
        return
    if args.verify_enabled:
        report = verify_enabled(folder,target,operator)
        print(json.dumps(report,sort_keys=True))
        if not report["ready"]:
            sys.exit(2)
        return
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
