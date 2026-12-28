"""Prepare an isolated pilot from verified local records. Never edit the source host.

prepare-owner creates a fresh local board pending line proof, without authority.
prepare additionally requires independently established routing at creation.
register-line records later proof for a previously prepared board without enabling it.
stage-host freezes a disabled host behind a closed reservation without binding workers.
bind reads the installed tunnel and Cloudflare inventory before creating a
disabled installation. Neither command starts a service, enables Skill 87 or
creates a DNS record. Run in the protected operator environment.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import urlsplit

from isolation import EDGE_FILE, LANES, access_record, check_lane, private
from owner_binding import plugin_entry, read_environment, require, unique, verify_host, verify_owner_line, verify_pilot_line
from provision import (SettingError, encode, identity, keyring_path, private_0600, read, roster as validate_roster,
                       save, state_path)


def read_db(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    return db


def require_responder(value):
    from crm.responder import RESPONDERS
    require(type(value) is str and value in RESPONDERS)


def collect(folder, *, owner_only=False):
    plan = read(folder/"install-plan.json")
    require(plan["schema"] == "ats.owner-plan.v1" and plan["enabled"] is False)
    host = plan["requestedHost"]
    require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]", host.split(".")[0]))
    require(host.partition(".")[2] == plan["zone"] and 1024 < plan["port"] < 65536)
    source = read_environment(plan["sourceEnvFile"])
    direct = urlsplit(source["CC_PUBLIC_URL"]).hostname
    registry = json.loads(source["MC_TENANT_REGISTRY_JSON"], object_pairs_hook=unique)
    old = registry[direct]
    require(old["kind"] == "self" and host not in registry and direct != host)
    require(old["installationId"] == source["MC_INSTALLATION_ID"])
    require(old["companyId"] == source["MC_COMPANY_ID"])
    require(direct.endswith("." + plan["zone"]))
    require(all(plan["installationId"] != v["installationId"] and plan["tenantId"] != v["tenantId"]
                for v in registry.values()))
    require(re.fullmatch(r"[a-z0-9-]{8,100}", plan["tenantId"]))
    require(re.fullmatch(r"[a-f0-9-]{36}", plan["installationId"]))
    who = read(folder/"identity.json")
    if "conversationResponder" in who:
        require_responder(who["conversationResponder"])
    transport = read(folder/"transport.json")
    agent = Path(plan["sourceAgent"])
    config = read(agent/"openclaw.json")
    onboarding = read(agent/"onboarding-identity.json")
    subject = who["ownerSubject"]
    sender = who["ownerChatId"]
    account = transport["accountId"]
    require(who["pilotOnly"] is True and who["ownerName"] == onboarding["ownerName"])
    require(who["companyId"] == onboarding["companySlug"])
    require(subject in old["subjects"] and subject.casefold() == config["env"]["vars"]["BLACKCEO_EMAIL_USER"].casefold())
    require(sender == source["OPENCLAW_OWNER_CHAT_ID"] == transport["senderId"] == transport["ownerChatId"])
    require(config["commands"]["ownerAllowFrom"] == ["telegram:" + sender])
    tg = config["channels"]["telegram"]
    require(tg["enabled"] and tg["defaultAccount"] == account and tg["accounts"][account].get("enabled", True))
    require(sender in list(map(str, tg["accounts"][account]["allowFrom"])))
    with closing(read_db(agent/"agents/main/agent/openclaw-agent.sqlite")) as db:
        rows = db.execute("""SELECT delivery_target FROM conversations WHERE channel='telegram'
                  AND account_id=? AND peer_id=? AND kind='direct' AND parent_conversation_id IS NULL
                  AND thread_id IS NULL""", (account, sender)).fetchall()
        require(rows == [(transport["privateFrom"],)])
    crm, line, contact = (read(folder.parent/(item+".json")) for item in ("account", "line-ref", "contact-ref"))
    require(crm["pilotOnly"] is True and all(r["enabled"] is False for r in (crm, line, contact)))
    require(who["locationId"] == crm["locationId"] == line["locationId"] == contact["locationId"])
    require(who["companyName"] == who["locationName"] == crm["locationName"])
    if owner_only:
        verify_owner_line(folder.parent/"line-ref.json", who, plan["requiredLineSuffix"])
    else:
        verify_pilot_line(folder.parent/"line-ref.json", who, plan["requiredLineSuffix"])
    require(who["pilotContactIds"] == [contact["contactId"]])
    with closing(read_db(Path(source["DATABASE_PATH"]))) as db:
        item = db.execute("""SELECT c.id,c.name,c.slug,w.id,w.name,w.slug,w.department_group
                        FROM companies c JOIN workspaces w ON c.id=w.company_id
                        WHERE c.id=? AND w.id=? AND w.archived_at IS NULL""",
                          (who["companyId"], who["workspaceId"])).fetchone()
        require(item and item[1] == onboarding["companyName"] and item[4] == who["workspaceName"])
        for pair in db.execute("SELECT company_id,ghl_location_id FROM company_ghl_bindings WHERE company_id=? OR ghl_location_id=?",
                               (who["companyId"], who["locationId"])):
            require(pair == (who["companyId"], who["locationId"]))
    return plan, who, transport, item, direct, old


def fingerprint(inputs):
    return hashlib.sha256(encode(inputs).encode()).hexdigest()


def prepare(folder, target, *, owner_only=False):
    inputs = collect(folder, owner_only=owner_only)
    plan, who, _, item, _, _ = inputs
    private(target.parent, True)
    target.mkdir(mode=0o700, exist_ok=False)
    private(target, True)
    repo = Path(plan["ccSource"])
    require(repo.is_absolute() and repo.resolve() == repo)
    require(repo != Path(plan["sourceEnvFile"]).parent and not any(repo.glob(".env*local")))
    require((repo/"node_modules/tsx/package.json").is_file())
    require((repo/"src/lib/db/migrate.ts").is_file())
    node = Path(plan["node"])
    require(node.is_absolute() and os.access(node, os.X_OK))
    for sub in ("home", "tmp", "cache", "state", "gateway"):
        (target/sub).mkdir(mode=0o700)
    db_path = target/"mission-control.db"
    env = {"DATABASE_PATH": str(db_path), "HOME": str(target/"home"),
           "TMPDIR": str(target/"tmp"), "XDG_CACHE_HOME": str(target/"cache"),
           "TSX_DISABLE_CACHE": "1", "NODE_ENV": "production",
           "MC_COMPANY_ID": who["companyId"], "MC_INSTALLATION_ID": plan["installationId"],
           "MC_TENANT_ID": plan["tenantId"], "AD_TO_TEXT_ENABLED": "0",
           "AD_TO_TEXT_STOP_BUILDS": "1", "PATH": str(node.parent)+":/usr/bin:/bin"}
    with (target/"migration.log").open("xb") as log:
        subprocess.run([str(node), "--import", "tsx", "src/lib/db/migrate.ts"], cwd=repo, env=env,
                       check=True, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                       timeout=300)
    private(db_path)
    require(db_path.stat().st_nlink == 1)
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=rw", uri=True)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE")
        # This file was created by the migrations above. Never adopt an existing
        # board. Quarantine only fresh structural seed rows, without deleting them.
        require(not db.execute("SELECT 1 FROM tasks LIMIT 1").fetchone())
        # Command Center creates this table on first location use rather
        # than in db:push. Use the installed schema in the new DB only.
        db.execute("""CREATE TABLE IF NOT EXISTS company_ghl_bindings (
                    company_id TEXT PRIMARY KEY, ghl_location_id TEXT NOT NULL,
                    updated_at TEXT DEFAULT (datetime('now')))""")
        require(not db.execute("SELECT 1 FROM company_ghl_bindings LIMIT 1").fetchone())
        db.execute("UPDATE agents SET is_active=0")
        db.execute("""INSERT INTO companies(id,name,slug) VALUES(?,?,?)
                  ON CONFLICT(id) DO UPDATE SET name=excluded.name,slug=excluded.slug""", item[:3])
        db.execute("""UPDATE workspaces SET archived_at=datetime('now'), archived_reason='isolated pilot seed'
                    WHERE archived_at IS NULL AND id<>?""", (item[3],))
        db.execute("""INSERT INTO workspaces(id,name,slug,department_group,company_id) VALUES(?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET name=excluded.name,slug=excluded.slug,
                   department_group=excluded.department_group,company_id=excluded.company_id,
                   archived_at=NULL,archived_reason=NULL,head_agent_id=NULL,user_md=NULL""", (*item[3:], item[0]))
        db.execute("INSERT INTO company_ghl_bindings(company_id,ghl_location_id) VALUES(?,?)",
                   (item[0], who["locationId"]))
        db.commit()
    owner_plans(folder, target, plan)
    marker = "owner-only.json" if owner_only else "prepared.json"
    save(target/marker, {"schema":"ats.owner-prepared.v2", "enabled":False,
         "lineProofPending":owner_only,
         "inputHash":fingerprint(inputs), "database":str(db_path),
         "registrationPending":True, "installationId":plan["installationId"]})


def owner_plans(folder, target, plan):
    from owner_routes import service_destinations
    host = plan["requestedHost"]
    paths = {"schema":"ats.access-plan.v1", "enabled":False, "installationId":plan["installationId"],
             "host":host, "registered":False, "actions":{}}
    for name,role in {**LANES,"portal":"PORTAL"}.items():
        paths["actions"][name] = {
            "role":role,"method":"POST","requiresUniqueServiceToken":True,"decision":"non_identity",
            "destinations":[{"type":"public","uri":v} for v in service_destinations(host,name)],
            "requireScope":True,"requireSignature":True,"denySubpaths":True,"denyQuery":True}
    save(target/"service-paths.json",paths)
    source = Path(__file__).resolve().parent
    names = ["openclaw-plugin/"+f for f in ("index.js","conversation.mjs","dispatch.mjs",
                                            "package.json","openclaw.plugin.json","intent.mjs")]
    names += ["ad-to-text-entry.sh","worker.py","connection.py","isolation.py"]
    save(target/"gateway-plan.json", {
        "schema":"ats.gateway-plan.v1","enabled":False,"installed":False,
        "installationId":plan["installationId"],"origin":"https://"+host,
        "dispatchFile":str(target/"gateway/dispatch.json"),"requiresStagedDispatch":True,
        "plugin":"ad-to-text-owner","transportEvidenceSha256":hashlib.sha256(
            private(folder/"transport.json").read_bytes()).hexdigest(),
        "sourceSha256":{name:hashlib.sha256((source/name).read_bytes()).hexdigest() for name in names}})


def prepared_inputs(folder, target):
    private(target, True)
    inputs = collect(folder)
    plan, who, _, _, direct, old = inputs
    require(not (target/"blocked.json").exists())
    marker, = [p for p in (target/"prepared.json",target/"owner-only.json") if p.exists()]
    prepared = read(marker)
    database = private(target/"mission-control.db")
    require(prepared["schema"] == "ats.owner-prepared.v2" and prepared["enabled"] is False)
    require(prepared["lineProofPending"] is (marker.name == "owner-only.json"))
    require(prepared["registrationPending"] is True)
    require(prepared["database"] == str(database))
    if prepared["inputHash"] != fingerprint(inputs):
        raise SettingError("The preparation inputs changed since prepare ran. Put them back as they were, "
                           "or prepare again into a new destination.")
    require(prepared["installationId"] == plan["installationId"] and database.stat().st_nlink == 1)
    return inputs, marker, database


def line_receipt(folder, target, inputs, marker):
    plan, who, *_ = inputs
    reference = read(folder.parent/"line-ref.json")
    evidence = read(reference["providerEvidenceFile"])
    files = {"preparation":marker, "line":folder.parent/"line-ref.json",
             "designation":reference["ownerDirectiveFile"],"route":reference["providerEvidenceFile"]}
    return {"schema":"ats.pilot-line-registration.v1", "enabled":False, "pilotOnly":True,
            "installationId":plan["installationId"], "scopeSha256":fingerprint(who),
            "evidenceSha256":{k:hashlib.sha256(private(v).read_bytes()).hexdigest() for k,v in files.items()},
            "kind":evidence["kind"], "destinationRegistered":True, "deliveryVerified":False,
            "workflowVerified":False, "liveSendAuthorized":False, "registrationPending":True}


def register_line(folder, target):
    inputs, marker, _ = prepared_inputs(folder, target)
    require(not (target/"registration").exists())
    receipt = line_receipt(folder, target, inputs, marker)
    path = target/"registered-line.json"
    if path.exists():
        require(read(path) == receipt)
    else:
        save(path, receipt)


def host_settings(plan, who, old, database, audience):
    host = plan["requestedHost"]
    require(audience and audience != old["audience"])
    require(re.fullmatch(r"https://[a-z0-9-]+\.cloudflareaccess\.com", old["issuer"]))
    scope = {"tenantId":plan["tenantId"], "companyId":who["companyId"],
             "installationId":plan["installationId"], "kind":"self"}
    entry = {**scope, "issuer":old["issuer"], "audience":audience,
             "subjects":[who["ownerSubject"]], "allowedEmails":[who["ownerSubject"]]}
    origin = "https://" + host
    port = str(plan["port"])
    settings = {"CC_PUBLIC_URL":origin, "MC_TENANT_PUBLIC_URL":origin, "DATABASE_PATH":str(database),
                "MISSION_CONTROL_URL":"http://127.0.0.1:"+port, "PORT":port, "HOSTNAME":"127.0.0.1",
                "OPENCLAW_OWNER_CHAT_ID":who["ownerChatId"], "MC_TENANT_ID":scope["tenantId"],
                "MC_COMPANY_ID":scope["companyId"], "MC_INSTALLATION_ID":scope["installationId"],
                "MC_TENANT_REGISTRY_JSON":encode({host:entry}),
                "REQUIRE_CF_ACCESS":"true", "AD_TO_TEXT_ENABLED":"0",
                "AD_TO_TEXT_STOP_BUILDS":"1", "AD_TO_TEXT_PILOT_ONLY":"1"}
    return scope, settings


def setting_text(settings):
    result = []
    for key, value in settings.items():
        require(not any(c in value for c in ("'", "\n", "\r", "$", "\x00")))
        result.append(f"{key}='{value}'\n")
    return "".join(result)


def write_host(path, settings):
    write_text(path, setting_text(settings))


def write_text(path, content):
    with path.open("x", encoding="utf-8") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())


def write_pointer(path, keyring):
    """Replace in one step, so a cut-off write never leaves a partial pointer."""
    temporary = path.with_name(".ghl-keyring-path.tmp")
    temporary.unlink(missing_ok=True)
    write_text(temporary, keyring + "\n")
    os.replace(temporary, path)


def restore_pointer(output, files, keyring):
    """A registration bound before the pointer existed, or cut off: add only the pointer."""
    for name, text in files.items():
        if not os.path.lexists(output/name) or private(output/name).read_bytes() != text.encode():
            raise SettingError(f"registration/{name} is missing or differs from what bind writes "
                               "from these inputs. Nothing was written.")
    pointer = output/"ghl-keyring-path.txt"
    if not os.path.lexists(pointer):
        write_pointer(pointer, keyring)
        return
    try:
        require(private_0600(pointer).read_bytes() == (keyring + "\n").encode())
    except (OSError, ValueError):
        raise SettingError("registration/ghl-keyring-path.txt is damaged, not mode 0600 or names "
                           "another keyring. Remove that one file, then run bind again. "
                           "Nothing was written.") from None


def host_receipt(plan, target, settings):
    return {"schema":"ats.disabled-host.v1", "enabled":False, "bound":False,
            "installationId":plan["installationId"], "settingsSha256":fingerprint(settings),
            "reservationSha256":fingerprint(read(target/"network"/"reservation.json"))}


def require_reservation(target, plan, services):
    path = target/"network"/"reservation.json"
    if not path.exists():
        return
    receipt = read(path)
    require(receipt["schema"] == "ats.edge-reservation.v1" and receipt["enabled"] is False)
    require(receipt["installationId"] == plan["installationId"])
    require(receipt["command"] == plan["requestedHost"])
    require(services["publicBase"] == "https://"+receipt["visits"]+"/api/ad-to-text")
    require(private(target/"disabled-host",True).is_dir())
    pending = read(target/"disabled-host"/"receipt.json")
    require(pending["installationId"] == plan["installationId"] and pending["bound"] is False
            and pending["enabled"] is False and pending["reservationSha256"] == fingerprint(receipt))


def stage_host(folder, target):
    """Prepare the owner environment before ingress, without giving any worker access."""
    from owner_service_access import reserved_apps
    from owner_routes import inventory
    inputs, marker, database = prepared_inputs(folder,target)
    plan, who, _, _, direct, old = inputs
    require(target.parent == folder and not (target/"registration").exists())
    require(who["pilotOnly"] is True and not (target/"access-staging").exists())
    require(read(target/"registered-line.json")==line_receipt(folder,target,inputs,marker))
    host = plan["requestedHost"]
    dns = inventory("zones/"+plan["zoneId"]+"/dns_records")
    apps = inventory("accounts/"+plan["accountId"]+"/access/apps")
    owner = reserved_apps(plan,target,direct,dns,apps)
    require(owner is not None and not any(r["name"]=="*."+plan["zone"] for r in dns))
    source, = [x for x in apps if x.get("domain")==direct]
    require(source["aud"]==old["audience"] and source["type"]=="self_hosted")
    for app in apps:
        if app is owner:
            continue
        domains = [app.get("domain"), *(app.get("self_hosted_domains") or [])]
        domains += [d.get("uri") for d in app.get("destinations") or []]
        require(not any(str(d).split("/")[0] in (host,"*."+plan["zone"]) for d in domains))
    scope, settings = host_settings(plan,who,old,database,owner["aud"])
    staged = target/"disabled-host"
    staged.mkdir(mode=0o700, exist_ok=False)
    path = staged/"command-center.env"
    write_host(path,settings)
    verify_host(path, {**who,**scope,"commandOrigin":"https://"+host})
    save(staged/"receipt.json",host_receipt(plan,target,settings))


def service_roster(plan, who, services):
    """Bind reviewed pilot options without changing the frozen owner identity."""
    required = {"domain", "publicBase", "calendars", "permissionRevision"}
    require(required <= set(services) <= required | {"prefill", "pilotEveryMessage", "conversationResponder"})
    if "pilotEveryMessage" in services:
        require(not services["permissionRevision"].startswith("setup-"))
        require(who.get("pilotOnly") is True and len(who.get("pilotContactIds", [])) == 1)
        require(type(services["pilotEveryMessage"]) is bool)
        require("pilotEveryMessage" not in who or who["pilotEveryMessage"] is services["pilotEveryMessage"])
    if "conversationResponder" in services:
        require_responder(services["conversationResponder"])
    if "conversationResponder" in who:
        require_responder(who["conversationResponder"])
        if "conversationResponder" in services:
            require(who["conversationResponder"] == services["conversationResponder"])
    profile = {k:v for k,v in who.items() if k not in ("ownerName","workspaceName")}
    profile.update(tenantId=plan["tenantId"], installationId=plan["installationId"],
                   commandOrigin="https://" + plan["requestedHost"], **services)
    validate_roster([profile])
    return profile


def bind(folder, target, *, state_dir=None, receiver_settings=None):
    from owner_routes import verify_routes
    if receiver_settings is None:
        raise SettingError("Pass --receiver-settings with the private receiver settings file "
                           "that provision.py will use. It names AD_TO_TEXT_GHL_KEYRING.")
    if Path(receiver_settings).resolve() != Path(receiver_settings):
        raise SettingError("Give --receiver-settings the file's full path, starting with / and with no links "
                           "or '..' in it. Nothing was written.")
    try:
        receiver = read(receiver_settings)
    except (OSError, ValueError):
        raise SettingError("The --receiver-settings file is missing, not private (mode 0600) "
                           "or not valid JSON. Nothing was written.") from None
    keyring = keyring_path(receiver)
    inputs, marker, database = prepared_inputs(folder, target)
    plan, who, _, _, direct, old = inputs
    if marker.name == "owner-only.json" or (target/"registered-line.json").exists():
        require(read(target/"registered-line.json") == line_receipt(folder, target, inputs, marker))
    host = plan["requestedHost"]
    services = read(folder/"pilot-services.json")
    require_reservation(target,plan,services)
    require(not services["permissionRevision"].startswith("setup-"))
    output = target/"registration"
    env_path = output/"command-center.env"
    registered = output.exists()
    grant_fields = {}
    if (folder/"pilot-scope.json").exists() or services.get("pilotEveryMessage") is True:
        from pilot_grant import reviewed_directory, validate_candidate
        grant_dir = reviewed_directory(folder)
        # A rerun adds only the pointer, so a grant that has expired since must not block it.
        grant = (read(grant_dir/"grant.json") if registered
                 else validate_candidate(folder,grant_dir,services,target))
        grant_fields = {"ownerEvidenceDir":str(folder), "pilotBoardDir":str(target),
                        "pilotGrantDir":str(grant_dir), "pilotGrantSha256":fingerprint(grant)}
    roster = service_roster(plan, who, services)
    access_paths = folder/"service-access.json"
    access_files = read(access_paths) if access_paths.exists() else {}
    require(isinstance(access_files, dict) and set(access_files) <= set(LANES))
    env, account = identity(roster)
    state_dir = state_dir if state_dir is not None else target/"state"
    socket_path = str(state_dir/"rx.sock")
    if registered:
        # Keep the audience the first bind verified. A rerun contacts nothing.
        private(output, True)
        try:
            registry = json.loads(read_environment(env_path)["MC_TENANT_REGISTRY_JSON"])
            audience = registry[plan["requestedHost"]]["audience"]
        except (OSError, ValueError, KeyError):
            raise SettingError("registration/command-center.env is missing or damaged. "
                               "Nothing was written.") from None
    else:
        state_path(state_dir, account, socket_path)
        require(state_dir.stat().st_dev == target.stat().st_dev)
        access = {name:access_record({**env, EDGE_FILE:path}, LANES[name]) for name,path in access_files.items()}
        for field in ("tokenId","clientId","clientSecret"):
            require(len({item[field] for item in access.values()}) == len(access))
        # Only the operator handling central registration has the portal secret.
        # This installation needs the policy UUID and nothing else.
        portal = read(folder/"portal-access.json")
        require(set(portal) == {"portalTokenId"})
        token_id = portal["portalTokenId"]
        require(re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}",token_id))
        require(all(item["tokenId"] != token_id for item in access.values()))
        access["portal"] = {"role":"PORTAL","tokenId":token_id}
        audience = verify_routes(plan, direct, old, who["ownerSubject"], access)
    scope, settings = host_settings(plan, who, old, database, audience)
    staged = target/"disabled-host"
    if staged.exists():
        private(staged, True)
        require(read(staged/"receipt.json") == host_receipt(plan,target,settings))
        require(private(staged/"command-center.env").read_text() == setting_text(settings))
    def stored(data):
        return encode(data) + "\n"
    files = {
        "command-center.env": setting_text(settings),
        "pilot-roster.json": stored([roster]),
        "service-access.json": stored(access_files),
        "state-paths.json": stored({"stateDir":str(state_dir),"receiverSocket":socket_path}),
        "profile-fields.json": stored(roster),
        "dispatch-settings.json": stored({"AD_TO_TEXT_PYTHON":plan["python"],"TMPDIR":str(target/"tmp")}),
        "provision-fields.json": stored({"commandCenterEnvFile":str(env_path),
            "rosterFile":str(output/"pilot-roster.json"), "accessFiles":access_files,
            "pilotLineFile":str(folder.parent/"line-ref.json"),
            "installationId":scope["installationId"], "stateDir":str(state_dir),
            **grant_fields,
            "registration":{**scope,"host":host,"ownerSubject":who["ownerSubject"]},
            "openclaw":{"transportFile":str(folder/"transport.json"),"dispatchFile":str(target/"gateway/dispatch.json")},
            "settings":{"dispatch":str(output/"dispatch-settings.json")}}),
    }
    if registered:
        restore_pointer(output, files, keyring)
        return
    output.mkdir(mode=0o700, exist_ok=False)
    write_text(env_path, files.pop("command-center.env"))
    verify_host(env_path, roster)
    for name, text in files.items():
        write_text(output/name, text)
    # The pilot launcher hands this path to Command Center as AD_TO_TEXT_GHL_KEYRING.
    # Written last, so a bind cut off before this point can be run again.
    write_pointer(output/"ghl-keyring-path.txt", keyring)


def gateway(folder, target, stage):
    """Copy only the verified dispatch file. Never write live gateway settings."""
    plan, who, _, _, _, _ = collect(folder)
    private(target, True)
    require(not (target/"blocked.json").exists())
    registration = private(target/"registration",True)
    profile = read(registration/"profile-fields.json")
    require(all(profile[k] == v for k,v in who.items() if k not in ("ownerName","workspaceName")))
    require(profile["installationId"] == plan["installationId"] and profile["tenantId"] == plan["tenantId"])
    require(profile["commandOrigin"] == "https://"+plan["requestedHost"])
    verify_host(registration/"command-center.env", profile)
    _, account = identity(profile)
    receipt, server = read(stage/"staged.json"), read(stage/"server.json")
    require(receipt["schema"] == "ats.install.v2" and receipt["pilot"] is True and receipt["scope"] == account)
    require(receipt["sha256"] == fingerprint(server) and server["AD_TO_TEXT_ENABLED"] == "0")
    require(json.loads(server["AD_TO_TEXT_LOCATIONS"],object_pairs_hook=unique)
            == [{**profile, "enabled":False, "guideBase":""}])
    keys, = json.loads(server["AD_TO_TEXT_SERVICE_KEYS"],object_pairs_hook=unique)
    payload = private(stage/"dispatch.json").read_bytes()
    lane = json.loads(payload,object_pairs_hook=unique)
    require(len(payload) <= 16384 and check_lane("dispatch", lane) == account)
    require(lane["AD_TO_TEXT_PYTHON"] == plan["python"])
    require(lane.get(EDGE_FILE) == read(registration/"service-access.json").get("dispatch"))
    require(keys["scope"] == account and keys["keys"]["DISPATCH"] == lane["AD_TO_TEXT_DISPATCH_SECRET"])
    directory = private(target/"gateway", True)
    require(not any(directory.iterdir()))
    options = {"transportFile":str(folder/"transport.json"), "dispatchFile":str(directory/"dispatch.json")}
    entry = plugin_entry(options, profile, lane, hashlib.sha256(payload).hexdigest())
    require(entry == read(stage/"openclaw-entry.json"))
    with (directory/"dispatch.json").open("xb") as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    save(directory/"openclaw-entry.json",entry)
    save(directory/"gateway-staged.json",{"enabled":False,"installed":False,
         "installationId":plan["installationId"],"stageSha256":receipt["sha256"],
         "dispatchSha256":entry["config"]["dispatchSha256"]})


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=("prepare-owner", "prepare", "register-line", "stage-host", "bind", "gateway"))
    parser.add_argument("evidence", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--receiver-settings", type=Path)
    args = parser.parse_args()
    try:
        folder = private(args.evidence, True)
        require((args.stage is not None) == (args.phase == "gateway"))
        require(args.state_dir is None or args.phase == "bind")
        require(args.receiver_settings is None or args.phase == "bind")
        if args.phase == "gateway":
            gateway(folder, args.destination, private(args.stage,True))
        elif args.phase == "register-line":
            register_line(folder, args.destination)
        elif args.phase == "stage-host":
            stage_host(folder, args.destination)
        elif args.phase == "bind":
            bind(folder, args.destination, state_dir=args.state_dir,
                 receiver_settings=args.receiver_settings)
        else:
            prepare(folder, args.destination, owner_only=args.phase == "prepare-owner")
        print("Private installation phase complete. Skill 87 remains disabled.")
    except Exception as exc:
        sys.exit("Installation stopped. Preserve incomplete files for review. "
                 + (str(exc) if isinstance(exc, SettingError) else type(exc).__name__))
