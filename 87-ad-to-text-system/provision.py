"""Offline Skill 87 preparation. No provider calls, launches or activation."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
from urllib.parse import urlsplit
from relay_edge import visit_settings
from owner_binding import read_environment, verify_host, plugin_entry, unique, verify_pilot_line
from crm.registered_lines import RECORD, ROLES, provision_lines
from isolation import ACTIONS, EDGE_FILE, FIELDS, LANES, access_record, check_lane, private, scope

PROFILE = {"companyName","locationName","ownerSubject","ownerChatId","domain","lines",
           "calendars","publicBase","pilotOnly","commandOrigin","tenantId","companyId",
           "installationId","locationId","workspaceId","permissionRevision"}
CASES = {f"{letter}{i+1}" for letter,n in zip("ABCD",(6,6,10,7)) for i in range(n)}


def require(value):
    if not value:
        raise ValueError("Incomplete or conflicting installation input")


class SettingError(ValueError):
    """A refusal whose message names settings only, never values, so it may be shown."""


def private_0600(path):
    """The conditions the pilot launcher puts on a private file."""
    found = private(path).stat()
    require(found.st_mode & 0o7777 == 0o600 and found.st_nlink == 1)
    return Path(path)


def keyring_path(receiver):
    """The one keyring file the receiver writes and Command Center reads."""
    try:
        path = receiver["AD_TO_TEXT_GHL_KEYRING"]
        private_0600(path)
        require("\n" not in path)
    except (KeyError, TypeError, OSError, ValueError):
        raise SettingError("Set AD_TO_TEXT_GHL_KEYRING in the receiver settings to the absolute path "
                           "of the existing private keyring file (mode 0600).") from None
    return path


def require_board_keyring(env_file, pilot, keyring):
    """Command Center refuses every signed text unless it reads the receiver's keyring."""
    env_file = private(env_file)
    try:
        if pilot:
            # Pilot host settings are frozen byte for byte, so the path travels in this file.
            pointer = private_0600(env_file.with_name("ghl-keyring-path.txt"))
            require(pointer.read_bytes() == (keyring + "\n").encode())
        else:
            require(read_environment(env_file, keyring=True)["AD_TO_TEXT_GHL_KEYRING"] == keyring)
    except (OSError, ValueError):
        raise SettingError(
            "registration/ghl-keyring-path.txt is missing, damaged or differs from the receiver's "
            "AD_TO_TEXT_GHL_KEYRING. Remove that one file if it exists, then run owner_install.py "
            "bind again with these receiver settings." if pilot else
            "Add AD_TO_TEXT_GHL_KEYRING to the Command Center settings file (commandCenterEnvFile) "
            "with the same path as the receiver's AD_TO_TEXT_GHL_KEYRING.") from None


def guard_fields(value):
    """The three merge tags, as the exact text Command Center reads. No default: none is confirmed yet."""
    names = ("messageId", "contactId", "conversationId")
    try:
        if type(value) is str:
            value = json.loads(value, object_pairs_hook=unique)
        require(isinstance(value, dict) and set(value) == set(names)
                and all(type(v) is str and v.strip() for v in value.values())
                and len(set(value.values())) == 3)
    except (TypeError, ValueError):
        raise SettingError(
            "AD_TO_TEXT_GUARD_MESSAGE_FIELDS is missing or malformed. For an external responder, correct "
            "any value in Command Center's settings and set guardMessageFields in the provisioning input to the operator-reviewed merge tags: distinct "
            "non-empty messageId, contactId and conversationId. There is no default.") from None
    return encode({name: value[name] for name in names})


def command_settings(config, profile, writer):
    """Settings Command Center needs outside the signed packet. Writes nothing.

    Returns (file, what it holds now, what to add). A different existing value refuses.
    """
    url = writer.get("AD_TO_TEXT_GUARD_URL")
    external = profile.get("conversationResponder") in ("openclaw", "crm_sender_pro")
    # Command Center accepts only the canonical form for the external responders it checks.
    if not (type(url) is str and secure(url) and url.endswith("/v1/guard")
            and (not external or url == "https://" + urlsplit(url).hostname + "/v1/guard")):
        raise SettingError("Set AD_TO_TEXT_GUARD_URL in the writer settings to the receiver route, "
                           "https://HOST/v1/guard with no port or query.")
    target = private(config["commandCenterEnvFile"])
    fields = "AD_TO_TEXT_GUARD_MESSAGE_FIELDS"
    wanted = {"AD_TO_TEXT_GUARD_URL": url}
    if profile["pilotOnly"]:
        # Pilot host settings are frozen byte for byte, so these travel beside them.
        target = target.with_name("server-settings.json")
        present = read(target) if target.exists() else {}
    else:
        present = {}
        for line in target.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().removeprefix("export ").partition("=")
            key, value = key.strip(), value.strip()
            if key in ("AD_TO_TEXT_GUARD_URL", fields, "AD_TO_TEXT_GUIDE_LIBRARY"):
                if not sep or key in present:
                    raise SettingError(key + " is repeated or unreadable in Command Center's settings.")
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                present[key] = value
    if external:
        wanted[fields] = guard_fields(config.get("guardMessageFields", present.get(fields)))
    elif "guardMessageFields" in config:
        raise SettingError("Remove guardMessageFields: only an external responder uses "
                           "AD_TO_TEXT_GUARD_MESSAGE_FIELDS.")
    # Only a server that serves its own videos sets these, matching its release record.
    if "guideRoot" in config or "guideSha256" in config:
        try:
            root = private(config["guideRoot"], True)
            require(hashlib.sha256(private(root/"manifest.json").read_bytes()).hexdigest()
                    == config["guideSha256"])
        except (KeyError, TypeError, OSError, ValueError):
            raise SettingError("AD_TO_TEXT_GUIDE_LIBRARY needs guideRoot, the private guide library folder, "
                               "and guideSha256 of its manifest.json. Leave both out on a client box.") from None
        wanted["AD_TO_TEXT_GUIDE_LIBRARY"] = str(root)
    missing = {}
    for name, value in wanted.items():
        # The settings file is single-quoted literals, one per line.
        if not value.isprintable() or "'" in value or "$" in value:
            raise SettingError(name + " holds a quote, dollar sign or control character.")
        if name not in present:
            missing[name] = value
            continue
        if (guard_fields(present[name]) if name == fields else present[name]) != value:
            raise SettingError(name + " already has a different value in Command Center's settings. "
                               "Nothing was changed. Correct the installer input or that setting.")
    return target, present, missing


def add_command_settings(target, pilot, present, missing):
    """Add only what is absent. Existing lines and values are never rewritten."""
    if not missing:
        return
    if pilot:
        partial = target.with_name(target.name + ".new")
        partial.unlink(missing_ok=True)
        save(partial, {**present, **missing})
        os.replace(partial, target)
        return
    text = target.read_text(encoding="utf-8")
    with target.open("a", encoding="utf-8") as stream:
        stream.write(("\n" if text and not text.endswith("\n") else "")
                     + "".join(f"{k}='{v}'\n" for k, v in missing.items()))
        stream.flush()
        os.fsync(stream.fileno())


def require_responder(value):
    from crm.responder import RESPONDERS
    require(type(value) is str and value in RESPONDERS)


def secure(url):
    u = urlsplit(url)
    return u.scheme=="https" and u.hostname and not (u.username or u.password or u.fragment)


def identity(p):
    require(PROFILE<=set(p)<=PROFILE|{"prefill","pilotContactIds","pilotEveryMessage","conversationResponder","openclawAgentId"})
    env = {v:p["commandOrigin" if k=="origin" else k] for k,v in FIELDS.items()}
    target = scope(env)
    require(type(p["pilotOnly"]) is bool and p["ownerSubject"]!="operator:api")
    require(type(p.get("pilotEveryMessage", False)) is bool and (not p.get("pilotEveryMessage", False) or p["pilotOnly"] is True))
    if "conversationResponder" in p:
        require_responder(p["conversationResponder"])
    if "openclawAgentId" in p:
        require(p.get("conversationResponder")=="openclaw"
                and re.fullmatch("[a-zA-Z0-9_-]{1,160}",p["openclawAgentId"]))
    contacts = p.get("pilotContactIds",[])
    # shortcut: without the opt-out screen a pilot is one test contact. Drop with the pilot-only commit once SC is in.
    if p["pilotOnly"] and not (isinstance(contacts,list) and len(contacts)==1):
        raise SettingError("Without the opt-out screen, a pilot can have only one contact.")
    require(isinstance(contacts,list) and bool(contacts)==p["pilotOnly"] and len(set(contacts))==len(contacts))
    require(not p.get("pilotEveryMessage", False) or len(contacts)==1)
    require(all(re.fullmatch("[a-zA-Z0-9_-]{1,100}",v) for v in contacts))
    for field in ("ownerSubject","ownerChatId","companyName","locationName"):
        v = p[field]
        require(isinstance(v,str) and v.strip()==v and 0<len(v)<=256)
    require(re.fullmatch(r"[a-z0-9.-]+",p["domain"]) and "." in p["domain"])
    relay = urlsplit(p["publicBase"])
    require(secure(p["publicBase"]) and p["publicBase"]=="https://"+relay.netloc+"/api/ad-to-text"
            and relay.hostname!=urlsplit(target["origin"]).hostname)
    require(isinstance(p["lines"],list) and p["lines"] and len(set(p["lines"]))==len(p["lines"]))
    for line in p["lines"]:
        require(re.fullmatch(r"\+[1-9]\d{7,14}",line))
    require(isinstance(p["calendars"],list))
    for row in p["calendars"]:
        require(set(row)=={"id","name","url"} and row["id"] and row["name"] and secure(row["url"]))
    require(len({x["id"] for x in p["calendars"]})==len(p["calendars"]))
    require(all(k in {"founder","offer","audience","facts","timeZone","voice","objection"} and
                isinstance(v,str) for k,v in p.get("prefill",{}).items()))
    return env,target


def roster(rows):
    require(isinstance(rows,list) and rows)
    used = set()
    for row in rows:
        _,account = identity(row)
        # Separate Command Center databases can use the same local company
        # and workspace slugs. Never share tenant, install, CRM or host authority.
        attrs = [(k,account[k]) for k in ("tenantId","installationId","locationId")]
        attrs += [("line",v) for v in row["lines"]]
        attrs += [("host",urlsplit(v).hostname) for v in (row["publicBase"],row["commandOrigin"])]
        attrs += [("host",row["domain"])]
        for pair in attrs:
            if pair[0]=="host":
                hostname=pair[1].lower()
                require(len(hostname)<=253 and "." in hostname and all(
                    re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label)
                    for label in hostname.split(".")))
                pair=("host",hostname)
            require(pair not in used)
            used.add(pair)
    return rows


def encode(data):
    return json.dumps(data,ensure_ascii=False,separators=(",",":"),allow_nan=False)


def save(path,data):
    with path.open("x",encoding="utf-8") as stream:
        stream.write(encode(data)+"\n")
        stream.flush()
        os.fsync(stream.fileno())


def read(path):
    return json.loads(private(path).read_text(encoding="utf-8"), object_pairs_hook=unique)


def responder_binding(profile, bound):
    record = {"schema":"ats.responder-binding.v1","scope":dict(bound)}
    if "conversationResponder" in profile:
        record["conversationResponder"] = profile["conversationResponder"]
    return record


def write_responder_binding(state, profile, bound):
    state = private(state, True)
    record = responder_binding(profile, bound)
    path = state / "installation-responder.json"
    payload = (encode(record) + "\n").encode("utf-8")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        require(read(path) == record and private(path).stat().st_nlink == 1)
        return path
    try:
        os.fchmod(fd, 0o600)
        view = memoryview(payload)
        while view:
            written = os.write(fd, view)
            require(written > 0)
            view = view[written:]
        os.fsync(fd)
        os.close(fd)
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
    return path


def state_path(path, target, socket_path):
    state = private(path, True)
    require((state.stat().st_mode & 0o7777) == 0o700)
    sock = Path(socket_path)
    require(sock.parent == state and str(sock) == socket_path and sock.name not in ("",".",".."))
    require("\x00" not in socket_path and len(os.fsencode(socket_path)) <= 103)
    require(not os.path.lexists(socket_path))
    bound = {k:v for k,v in target.items() if k!="permissionRevision"}
    marker = state/"identity.json"
    if marker.exists():
        require(read(marker)==bound and marker.stat().st_nlink == 1)
    else:
        require(not any(state.iterdir()))
    return state, marker, bound


def nonpilot_session_anchor(config, profile, inputs, grant):
    """Bind an optional approved session capture into writer settings."""
    if 'nonpilotSessionScope' not in config:
        return None
    require(profile['pilotOnly'] is False and grant is None)
    from crm.registry import approved_session_binding
    from crm.principal_binding import validate_session
    from crm.journal import digest
    selected=config['nonpilotSessionScope']
    require(isinstance(selected,dict) and all(selected.get(k)==profile[k] for k in ('companyId','workspaceId','locationId')))
    session,approval_id=approved_session_binding(Path(inputs['writer']['AD_TO_TEXT_CRM_CAPTURE_REGISTRY']),selected,profile['permissionRevision'],with_approval=True)
    from crm.session_decision import verify
    board=read_environment(Path(config['commandCenterEnvFile']),pilot_pin=True)['DATABASE_PATH']
    verify(board,approval_id,session,profile['tenantId'],profile['ownerSubject'])
    validate_session(session,scope=selected,permission=profile['permissionRevision'],company=session['observed']['providerCompanyId'],
                     tenant=profile['tenantId'],installation=profile['installationId'],owner=profile['ownerSubject'])
    session_hash=digest(session)
    require(config.get('nonpilotSessionSha256')==session_hash)
    return {'AD_TO_TEXT_MANAGED_SESSION_SHA256':session_hash,
            'AD_TO_TEXT_SESSION_APPROVAL_ID':approval_id,'AD_TO_TEXT_SESSION_BOARD_DB':board}


def stage(config,root,*,check_only=False):
    """Validate and stage. check_only stops after every pre-write gate."""
    central=config["centralOrigin"]
    require(secure(central) and central=="https://"+urlsplit(central).hostname)
    rows = roster(read(config["rosterFile"]))
    require(all(central not in (a["commandOrigin"],"https://"+a["domain"],a["publicBase"].split("/api/")[0]) for a in rows))
    selected = [p for p in rows if p["installationId"]==config["installationId"]]
    require(len(selected)==1)
    p = selected[0]
    env,target = identity(p)
    require(all(config["registration"].get(k)==target[k] for k in ("tenantId","companyId","installationId")))
    require(config["registration"]["kind"]=="self" and config["registration"]["host"]==urlsplit(target["origin"]).hostname)
    require(config["registration"]["ownerSubject"]==p["ownerSubject"])
    grant = None
    if p["pilotOnly"]:
        if p.get("pilotEveryMessage") is True or "pilotGrantDir" in config:
            from pilot_grant import reviewed_directory, validate_candidate
            evidence = private(config["ownerEvidenceDir"],True)
            grant_dir = reviewed_directory(evidence)
            require(str(grant_dir) == config["pilotGrantDir"])
            services = read(grant_dir/"pilot-services.json")
            grant = validate_candidate(evidence,grant_dir,services,private(config["pilotBoardDir"],True))
            from owner_install import service_roster, fingerprint
            require(config["pilotGrantSha256"] == fingerprint(grant))
            require(service_roster(read(evidence/"install-plan.json"),read(evidence/"identity.json"),services) == p)
        verify_pilot_line(config["pilotLineFile"],p)
        # The owner installer freezes the roster beside the host registration.
        profile = private(config["commandCenterEnvFile"]).with_name("profile-fields.json")
        require(read(profile)==p)
        require(read(profile.with_name("service-access.json")) == config.get("accessFiles", {}))
    else:
        require("pilotLineFile" not in config)
    verify_host(config["commandCenterEnvFile"],p)
    # No silent initialization of an unknown existing state volume.
    inputs = {name:read(path) for name,path in config["settings"].items()}
    require(set(inputs)<=set(LANES))
    visits = visit_settings(p,central,inputs.get("visits",{}))
    socket_path = inputs["receiver"]["AD_TO_TEXT_RECEIVER_SOCKET"]
    state, marker, bound = state_path(config["stateDir"],target,socket_path)
    if p["pilotOnly"]:
        pinned = read(profile.with_name("state-paths.json"))
        require(pinned == {"stateDir":str(state),"receiverSocket":socket_path})
    require_board_keyring(config["commandCenterEnvFile"],p["pilotOnly"],keyring_path(inputs["receiver"]))
    server_target, server_present, server_missing = command_settings(config,p,inputs.get("writer",{}))
    session_anchor = nonpilot_session_anchor(config,p,inputs,grant)
    for lane in ("writer","receiver","backfill"):
        require(inputs[lane].get("AD_TO_TEXT_CRM_STATE_DIR",str(state)) == str(state))
    if check_only:
        # Every pre-write gate has passed. Key generation, lane signing and
        # digest checks run only in a real staging directory.
        return {"schema":"ats.provision-check.v1","ok":True,
                "installationId":p["installationId"],
                "permissionRevision":p["permissionRevision"],
                "pilotOnly":p["pilotOnly"],
                "centralOrigin":central,
                "stateDir":str(state),
                "stateMarker":"present" if marker.exists() else "absent",
                "grantBound":grant is not None,
                "releasableRevision":not p["permissionRevision"].startswith("setup-")}
    if not marker.exists():
        save(marker,bound)
    write_responder_binding(state,p,bound)
    keys = {role:secrets.token_hex(32) for role in ACTIONS}
    settings = {}
    reserved = {RECORD,"AD_TO_TEXT_LINE_VERIFY_KEY","AD_TO_TEXT_PILOT_ONLY","AD_TO_TEXT_PILOT_CONTACT_IDS",
                "AD_TO_TEXT_PILOT_GRANT_SHA256","AD_TO_TEXT_MANAGED_SESSION_SHA256","AD_TO_TEXT_SESSION_BOARD_DB","AD_TO_TEXT_SESSION_APPROVAL_ID"}
    access = config.get("accessFiles", {})
    require(isinstance(access,dict) and set(access)<=set(LANES))
    seen_tokens, seen_clients, seen_secrets = set(), set(), set()
    for name,role in LANES.items():
        custom = inputs.get(name,{})
        require(not set(custom).intersection(set(env)|reserved|{"AD_TO_TEXT_"+k+"_SECRET" for k in ACTIONS}))
        require(EDGE_FILE not in custom)
        lane = {**custom,**env,"AD_TO_TEXT_"+role+"_SECRET":keys[role]}
        if name == "writer" and session_anchor is not None:
            lane.update(session_anchor)
        if name == "writer" and grant is not None:
            from crm.journal import digest
            lane["AD_TO_TEXT_PILOT_GRANT_SHA256"] = digest(grant)
        if name in access:
            lane[EDGE_FILE] = access[name]
            record = access_record(lane, role)
            for field, previous in (("tokenId",seen_tokens),("clientId",seen_clients),("clientSecret",seen_secrets)):
                require(record[field] not in previous)
                previous.add(record[field])
        if name in ("writer","receiver","backfill"):
            require(lane.get("AD_TO_TEXT_CRM_STATE_DIR",str(state))==str(state))
            lane["AD_TO_TEXT_CRM_STATE_DIR"]=str(state)
        if role in ROLES:
            contacts = p.get("pilotContactIds",[])
            lane["AD_TO_TEXT_PILOT_ONLY"]="1" if p["pilotOnly"] else "0"
            if role!="WRITER":
                lane["AD_TO_TEXT_PILOT_CONTACT_IDS"]=encode(contacts)
            pin,public,lane[RECORD] = provision_lines(lane,target,p["lines"],role,p["pilotOnly"],contacts)
            save(pin,public)
        if name=="visits":
            lane.update(visits)
        check_lane(name,lane)
        settings[name]=lane
    writer,receiver,reader = (settings[k] for k in ("writer","receiver","backfill"))
    for lane in (writer,receiver):
        require(lane.get("GOHIGHLEVEL_API_KEY") and lane["GOHIGHLEVEL_LOCATION_ID"]==p["locationId"])
    for k in ("AD_TO_TEXT_CRM_CAPTURE_REGISTRY","AD_TO_TEXT_CHROME_PROFILE","GHL_MANAGED_CDP_URL",
              "LAUNCH_APPROVAL_STORE","GHL_BROWSER_LOCK_DIR"):
        require(writer.get(k))
    require(receiver["AD_TO_TEXT_PROVIDER"]=="ghl" and (not receiver.get("AD_TO_TEXT_READBACK_URL") or secure(receiver["AD_TO_TEXT_READBACK_URL"])))
    for k in ("AD_TO_TEXT_GHL_KEYRING","AD_TO_TEXT_GHL_ROUTES","AD_TO_TEXT_SYNC_SCOPES"):
        private(receiver[k])
    routes = read(receiver["AD_TO_TEXT_GHL_ROUTES"])
    require(routes["scope"]==target)
    for route in routes["campaigns"]:
        require(route["locationId"]==p["locationId"] and route["pilot"] is p["pilotOnly"] and route["number"] in p["lines"])
    for item in read(receiver["AD_TO_TEXT_SYNC_SCOPES"]):
        require(item["locationId"]==p["locationId"] and item["pilot"] is p["pilotOnly"] and item["provider"]=="ghl")
    require(Path(receiver["AD_TO_TEXT_RECEIVER_SOCKET"]).parent==state)
    for k in ("AD_TO_TEXT_SYNC_SCOPES","AD_TO_TEXT_SOURCE_RETENTION_DAYS"):
        require(receiver[k]==reader[k])
    if reader.get("AD_TO_TEXT_READBACK_URL"):
        for k in ("AD_TO_TEXT_READBACK_URL","AD_TO_TEXT_SOURCE_SECRET"):
            require(reader[k]==receiver[k])
    guard,source = receiver["AD_TO_TEXT_GUARD_SECRET"],receiver["AD_TO_TEXT_SOURCE_SECRET"]
    require(len(guard)>=32 and len(source)>=32 and guard!=source)
    require(not set(writer.values()).intersection({guard,source}))
    for k,settings_file in settings.items():
        save(root/(k+".json"),settings_file)
    if "openclaw" in config:
        digest=hashlib.sha256((root/"dispatch.json").read_bytes()).hexdigest()
        entry=plugin_entry(config["openclaw"],p,settings["dispatch"],digest)
        save(root/"openclaw-entry.json",entry)
    server = {"AD_TO_TEXT_CENTRAL_ORIGIN":central,"AD_TO_TEXT_ENABLED":"0","AD_TO_TEXT_STOP_BUILDS":"1",
              "AD_TO_TEXT_LOCATIONS":encode([{**p,"enabled":False,"guideBase":""}]),
              "AD_TO_TEXT_SERVICE_KEYS":encode([{"scope":target,"keys":keys}])}
    add_command_settings(server_target,p["pilotOnly"],server_present,server_missing)
    save(root/"server.json",server)
    save(root/"staged.json",{"schema":"ats.install.v2","scope":target,"pilot":p["pilotOnly"],
                             "sha256":hashlib.sha256(encode(server).encode()).hexdigest()})


def preflight(config):
    """Run the pre-write provisioning gates and return a non-secret summary.

    Nothing is written: no state marker, keys, pins, lane files or staged.json.
    Per-lane validation, key generation and the staged digest still run only in
    a real provision.py invocation into a new destination directory.
    """
    return stage(config,None,check_only=True)


def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    ap.add_argument("input",type=Path)
    ap.add_argument("destination",type=Path,nargs="?")
    ap.add_argument("--check",action="store_true",
                    help="validate the pre-write provisioning gates; print JSON; write nothing")
    args=ap.parse_args()
    if args.check:
        if args.destination is not None:
            sys.exit("--check writes nothing and takes no destination directory.")
        try:
            print(json.dumps(preflight(read(args.input)),sort_keys=True,separators=(",",":")))
        except Exception as exc:
            report = {"schema":"ats.provision-check.v1","ok":False,"error":type(exc).__name__}
            if isinstance(exc,SettingError):
                report["detail"] = str(exc)
            print(json.dumps(report,sort_keys=True,separators=(",",":")))
            raise SystemExit(2)
        return
    if args.destination is None:
        sys.exit("A new destination directory is required.")
    private(args.destination.parent,True)
    args.destination.mkdir(mode=0o700,exist_ok=False)
    stage(read(args.input),args.destination)
    print("Disabled configuration staged. Install each role separately only after release approval.")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("Provisioning stopped. Discard incomplete staging after preserving state. "
                 +(str(exc) if isinstance(exc,SettingError) else type(exc).__name__))
