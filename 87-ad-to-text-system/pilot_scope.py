"""Offline operator receipt for a disabled, non-booking pilot. Never grants execution."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys

from isolation import private
from owner_binding import require, verify_host
from owner_install import line_receipt, prepared_inputs, require_reservation
from provision import read, roster, save
from relay_edge import host, visit_settings


def digest(record):
    raw = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def reference(value):
    require(isinstance(value,str) and value == value.strip() and 0 < len(value) <= 512 and value.isprintable())
    return value


def compile_scope(profile, central, observation, decision, evidence):
    require(profile["pilotOnly"] is True and len(profile["pilotContactIds"]) == len(profile["lines"]) == 1)
    require(profile["calendars"] == [] and "permissionRevision" not in profile)
    visit_settings(profile, central, {})
    require(observation["locationId"] == profile["locationId"] and observation["connected"] is True)
    require(host(observation["domain"]) == profile["domain"])
    observed = datetime.fromisoformat(observation["observedAt"])
    require(observed.utcoffset() is not None and observed <= datetime.now(timezone.utc))
    receipt = {
        "schema":"ats.pilot-setup.v1", "pilotOnly":True, "enabled":False,
        "activationApproved":False, "releaseAuthorized":False,
        "allowed":["private-setup"], "crmOperations":[],
        "crmWrites":False, "publishing":False, "sending":False, "booking":False,
        "consentRecheckRequired":True,
        "scope":{k:profile[k] for k in ("tenantId","installationId","companyId","workspaceId",
                                         "locationId","ownerSubject","pilotContactIds","lines",
                                         "commandOrigin","domain","publicBase")},
        "centralOrigin":central,
        "ownerDecision":{"ref":reference(decision),"domain":profile["domain"],"purpose":"private-setup"},
        "domainObservation":{"evidenceRef":reference(observation["evidenceRef"]),
                             "observedAt":observation["observedAt"], "sha256":digest(observation)},
        "evidenceSha256":{k:digest(v) for k,v in evidence.items()},
    }
    revision = "setup-" + digest(receipt)
    roster([{**profile, "permissionRevision":revision}])
    services = {"domain":profile["domain"], "publicBase":profile["publicBase"],
                "calendars":[], "permissionRevision":revision}
    return {**receipt, "permissionRevision":revision}, services


def write_pair(folder, receipt, services):
    # A partially written receipt cannot be used as services. Only complete
    # identical inputs may finish an interrupted pair. Never adopt an orphan.
    first, second = folder/"pilot-scope.json", folder/"pilot-services.json"
    require(first.exists() or not second.exists())
    for path, record in ((first,receipt), (second,services)):
        if path.exists():
            require(private(path).stat().st_nlink == 1 and digest(read(path)) == digest(record))
        else:
            save(path,record)


def stage(folder, domain, observation_file, decision):
    folder = private(folder,True)
    board = private(folder/"isolated-owner",True)
    with private(board/"service-paths.json").open("rb") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        inputs, marker, _ = prepared_inputs(folder,board)
        plan, who, _, _, direct, _ = inputs
        require(not (board/"registration").exists())
        line = read(board/"registered-line.json")
        require(digest(line) == digest(line_receipt(folder,board,inputs,marker)))
        reservation = read(board/"network"/"reservation.json")
        pending = read(board/"disabled-host"/"receipt.json")
        require(pending["schema"] == "ats.disabled-host.v1")
        partial = read(folder.parent/"service-inputs"/"provision.partial.json")
        require(partial["installationId"] == plan["installationId"])
        profile = {k:v for k,v in who.items() if k not in ("ownerName","workspaceName")}
        profile.update(tenantId=plan["tenantId"], installationId=plan["installationId"],
                       commandOrigin="https://" + plan["requestedHost"], domain=host(domain),
                       publicBase="https://" + host(reservation["visits"]) + "/api/ad-to-text", calendars=[])
        require(direct not in (domain,reservation["visits"]))
        require_reservation(board,plan,profile)
        verify_host(board/"disabled-host"/"command-center.env",profile)
        observation = read(observation_file)
        evidence = {"owner":who, "destination":line, "reservation":reservation, "host":pending,
                    "account":read(folder.parent/"account.json"), "contact":read(folder.parent/"contact-ref.json")}
        receipt, services = compile_scope(profile,partial["centralOrigin"],observation,decision,evidence)
        write_pair(folder,receipt,services)


def checked_edge(folder, observation_file):
    """Rebuild the recorded setup from local, disabled evidence only."""
    from owner_binding import verify_pilot_line
    from owner_install import host_receipt, setting_text
    from relay_edge import plan as ingress_plan
    board = private(folder/"isolated-owner", True)
    require(not (board/"blocked.json").exists() and not (board/"registration").exists())
    plan = read(folder/"install-plan.json")
    require(plan["schema"] == "ats.owner-plan.v1" and plan["enabled"] is False)
    who = read(folder/"identity.json")
    contact = read(folder.parent/"contact-ref.json")
    account = read(folder.parent/"account.json")
    require(contact["enabled"] is False and account["enabled"] is False and account["pilotOnly"] is True)
    require(who["locationId"] == account["locationId"] == contact["locationId"])
    require(who["pilotContactIds"] == [contact["contactId"]])
    verify_pilot_line(folder.parent/"line-ref.json",who,plan["requiredLineSuffix"])
    marker, = [p for p in (board/"owner-only.json",board/"prepared.json") if p.exists()]
    line = read(board/"registered-line.json")
    require(digest(line) == digest(line_receipt(folder,board,(plan,who),marker)))
    reservation = read(board/"network"/"reservation.json")
    pending = read(board/"disabled-host"/"receipt.json")
    partial = read(folder.parent/"service-inputs"/"provision.partial.json")
    require(partial["installationId"] == plan["installationId"])
    saved = read(folder/"pilot-scope.json")
    services = read(folder/"pilot-services.json")
    profile = {k:v for k,v in who.items() if k not in ("ownerName","workspaceName")}
    profile.update(tenantId=plan["tenantId"], installationId=plan["installationId"],
                   commandOrigin="https://" + plan["requestedHost"], domain=host(services["domain"]),
                   publicBase=services["publicBase"], calendars=[])
    require_reservation(board,plan,profile)
    env = private(board/"disabled-host"/"command-center.env")
    raw = env.read_text(encoding="utf-8")
    settings = {}
    for row in raw.splitlines():
        key, value = row.split("=",1)
        require(key not in settings and value.startswith("'") and value.endswith("'"))
        settings[key] = value[1:-1]
    require(raw == setting_text(settings))
    require(digest(pending) == digest(host_receipt(plan,board,settings)))
    require(settings["PORT"] == str(plan["port"]) and settings["HOSTNAME"] == "127.0.0.1")
    require(settings["MISSION_CONTROL_URL"] == "http://127.0.0.1:" + settings["PORT"])
    require(settings["AD_TO_TEXT_ENABLED"] == "0" and settings["AD_TO_TEXT_STOP_BUILDS"] == "1")
    require(settings["REQUIRE_CF_ACCESS"] == "true")
    require(settings["DATABASE_PATH"] == str(private(board/"mission-control.db")))
    verify_host(env,profile)
    evidence = {"owner":who, "destination":line, "reservation":reservation, "host":pending,
                "account":account, "contact":contact}
    expected, fields = compile_scope(profile,partial["centralOrigin"],read(observation_file),
                                     saved["ownerDecision"]["ref"],evidence)
    require(digest(saved) == digest(expected) and digest(services) == digest(fields))
    settings_visit = visit_settings(profile,partial["centralOrigin"],{})
    output = ingress_plan(profile,partial["centralOrigin"],{},plan["port"])
    route = output["ingress"]
    fragment = f'  - hostname: {route["hostname"]}\n    service: {route["service"]}\n'
    combined = (f'  - hostname: {reservation["command"]}\n'
                f'    service: http://127.0.0.1:{plan["port"]}\n' + fragment)
    require(private(board/"network"/"ingress.yaml.disabled").read_bytes() == combined.encode("ascii"))
    output.update(permissionRevision=fields["permissionRevision"], pilotOnly=True, activationApproved=False,
                  scopeReceiptSha256=digest(saved), disabledHostSha256=digest(pending))
    return output, fragment, settings_visit


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("owner",type=Path)
    parser.add_argument("--domain",required=True)
    parser.add_argument("--observation",type=Path,required=True)
    parser.add_argument("--owner-decision-ref",required=True)
    args = parser.parse_args()
    try:
        stage(args.owner,args.domain,args.observation,args.owner_decision_ref)
        print("Private non-booking setup recorded. Activation, publishing, CRM writes and sending remain disabled.")
    except Exception as exc:
        sys.exit("Pilot scope refused. Preserve the existing evidence. " + type(exc).__name__)
