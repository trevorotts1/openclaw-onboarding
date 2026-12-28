"""Owner evidence for a local Command Center and its private Telegram connector."""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from isolation import private


def require(value):
    if not value:
        raise ValueError("Owner installation evidence is missing or inconsistent")


def unique(items):
    result = dict(items)
    require(len(result) == len(items))
    return result


def read_environment(path, *, pilot_pin=False, keyring=False):
    # Never source executable shell text or include unrelated settings in output.
    names = {"MC_TENANT_ID", "MC_COMPANY_ID", "MC_INSTALLATION_ID", "MC_TENANT_REGISTRY_JSON",
             "DATABASE_PATH", "CC_PUBLIC_URL", "OPENCLAW_OWNER_CHAT_ID"}
    if pilot_pin:
        names.add("AD_TO_TEXT_PILOT_ONLY")
    if keyring:
        names.add("AD_TO_TEXT_GHL_KEYRING")
    result = {}
    for line in private(path).read_text(encoding="utf-8").splitlines():
        key, sep, raw = line.strip().removeprefix("export ").partition("=")
        key = key.strip()
        if key not in names:
            continue
        require(sep and key not in result)
        value = raw.strip()
        if value and value[0] in ("'", '"'):
            require(len(value) >= 2 and value[-1] == value[0])
            value = value[1:-1]
        require(value and "$" not in value and "\x00" not in value)
        result[key] = value
    require(set(result) == names)
    return result


def verify_host(path, profile):
    env = read_environment(path, pilot_pin=True)
    require(env["AD_TO_TEXT_PILOT_ONLY"] == ("1" if profile["pilotOnly"] else "0"))
    origin = profile["commandOrigin"]
    host = urlsplit(origin).hostname
    require(env["CC_PUBLIC_URL"] == origin)
    require(env["OPENCLAW_OWNER_CHAT_ID"] == profile["ownerChatId"])
    registrations = json.loads(env["MC_TENANT_REGISTRY_JSON"], object_pairs_hook=unique)
    entry = registrations[host]
    require(entry["kind"] == "self")
    for field, key in (("tenantId", "MC_TENANT_ID"), ("companyId", "MC_COMPANY_ID"),
                       ("installationId", "MC_INSTALLATION_ID")):
        require(entry[field] == env[key] == profile[field])
    require(isinstance(entry.get("subjects"), list) and profile["ownerSubject"] in entry["subjects"])
    require(profile["ownerSubject"] not in ("development:local", "operator:api"))
    if entry.get("allowedEmails") and "@" in profile["ownerSubject"]:
        require(profile["ownerSubject"].casefold() in [v.casefold() for v in entry["allowedEmails"]])
    # A separate database is essential for the pilot. Never silently transfer
    # ownership of an existing workspace or location to make a roster fit.
    database = Path(env["DATABASE_PATH"])
    require(database.is_absolute() and database.resolve() == database and database.is_file())
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        company, workspace, location = (profile[k] for k in ("companyId", "workspaceId", "locationId"))
        active = db.execute("""SELECT w.company_id FROM workspaces w JOIN companies c ON c.id=w.company_id
                                WHERE w.id=? AND w.archived_at IS NULL""", (workspace,)).fetchall()
        require(active == [(company,)])
        bindings = db.execute("""SELECT company_id,ghl_location_id FROM company_ghl_bindings
                                  WHERE company_id=? OR ghl_location_id=?""", (company, location)).fetchall()
        require(bindings == [(company, location)])
        if profile["pilotOnly"]:
            require(not db.execute("SELECT 1 FROM company_ghl_bindings WHERE company_id<>? LIMIT 1",
                                   (company,)).fetchone())
            require(not db.execute("SELECT 1 FROM workspaces WHERE archived_at IS NULL AND company_id IS NOT ? LIMIT 1",
                                   (company,)).fetchone())


def plugin_entry(options, profile, lane, dispatch_digest):
    transport = json.loads(private(options["transportFile"]).read_text(encoding="utf-8"),
                           object_pairs_hook=unique)
    require(set(transport) == {"accountId", "privateFrom", "ownerChatId", "senderId"})
    require(all(isinstance(v, str) and v.strip() == v and 0 < len(v) <= 240 for v in transport.values()))
    sender = transport["senderId"]
    require(re.fullmatch(r"[1-9][0-9]{3,19}", sender))
    require(sender == transport["ownerChatId"] == profile["ownerChatId"])
    require(transport["privateFrom"] in (sender, "telegram:" + sender, "telegram:direct:" + sender))
    path = Path(options["dispatchFile"])
    require(path.is_absolute() and path.resolve() == path and path.name == "dispatch.json")
    python = Path(lane["AD_TO_TEXT_PYTHON"])
    require(python.is_absolute() and python.is_file() and os.access(python, os.X_OK))
    return {"enabled": False, "config": {**transport, "origin": profile["commandOrigin"],
            "dispatchFile": str(path), "dispatchSha256": dispatch_digest}}


def verify_owner_line(path, profile, required_suffix=None):
    # An available number in a provider list is never an owner designation.
    # Operator-reviewed independent records must establish the same full line.
    def receipt(file):
        return json.loads(private(file).read_text(encoding="utf-8"), object_pairs_hook=unique)
    reference = receipt(path)
    require(reference["enabled"] is False and reference["ownerConfirmed"] is True)
    directive = receipt(reference["ownerDirectiveFile"])
    require(directive["fullNumberConfirmed"] is True and directive["ownerSubject"] == profile["ownerSubject"])
    require(directive["source"].strip())
    require(reference["locationId"] == directive["locationId"] == profile["locationId"])
    suffix = reference["requiredSuffix"]
    require(re.fullmatch("[0-9]{4}", suffix) and suffix == directive["requiredSuffix"])
    require(required_suffix is None or suffix == required_suffix)
    line = directive["line"]
    require(re.fullmatch(r"\+[1-9][0-9]{7,14}", line) and line.endswith(suffix))
    require(line == reference["line"] and profile["lines"] == [line])
    return reference, directive


def verify_pilot_line(path, profile, required_suffix=None):
    reference, directive = verify_owner_line(path, profile, required_suffix)
    require(reference["stagingBlocked"] is False and reference["providerConfirmed"] is True)
    require(reference["requiresRoutingReview"] is False and reference.get("routeVerified", True) is True)
    evidence = json.loads(private(reference["providerEvidenceFile"]).read_text(encoding="utf-8"),
                          object_pairs_hook=unique)
    require(not os.path.samefile(reference["ownerDirectiveFile"], reference["providerEvidenceFile"]))
    require(evidence["sourceRef"].strip())
    # An independently reviewed destination registration is sufficient before
    # the first message. It does not prove delivery or authorize an outbound SMS.
    require(evidence["kind"] in ("verified-inbound-route", "verified-conversation-route",
                                 "verified-registered-destination"))
    require(evidence["inboundSms"] is True and evidence["existingRoute"] is True)
    require(directive["locationId"] == evidence["locationId"] and directive["line"] == evidence["line"])
