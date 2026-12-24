"""One location's Automations folder. Run separately from any campaign worker."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlencode, urlsplit

from isolation import ACTIONS, private
from owner_binding import read_environment, verify_host
from provision import identity, read
from .highlevel import HighLevel, native_id
from .journal import InstallationBlocked, digest, open_journal
from .plan import FOLDER
from .skill44 import load_engine, require

ACTION = "workflow-folder-create"
KIND = "automation_write"


def directory(op, paths, scope):
    """Use the observed managed directory list, never the public workflows list."""
    loc, company = scope["locationId"], scope["providerCompanyId"]
    seen, matches, total = set(), [], None
    for offset in range(0, 10000, 100):
        query = urlencode(dict(type="directory", limit=100, offset=offset, sortBy="name", sortOrder="asc",
                               includeCustomObjects="true", includeObjectiveBuilder="true"))
        page = op.transport.request("GET", paths.folder(loc) + "/list?" + query)
        require(isinstance(page, dict) and not page.get("_error") and isinstance(page.get("rows"), list)
                and type(page.get("count")) is int and 0 <= page["count"] <= 10000
                and page.get("locationId", loc) == loc and page.get("companyId", company) == company
                and page.get("offset", offset) == offset and (total is None or total == page["count"])
                and len(page["rows"]) == min(100, page["count"] - offset), "incomplete directory inventory")
        total = page["count"]
        for row in page["rows"]:
            require(isinstance(row, dict) and row.get("locationId") == loc
                    and row.get("companyId", company) == company and row.get("type") == "directory"
                    and row.get("deleted") is False and isinstance(row.get("name"), str)
                    and row["name"].strip(), "unverified native directory")
            identifier = native_id(row.get("id"))
            require(identifier not in seen, "duplicate directory ID")
            seen.add(identifier)
            if " ".join(row["name"].split()).casefold() == FOLDER.casefold():
                require(row["name"] == FOLDER and row.get("parentId") in (None, "") and not matches,
                        "ambiguous or nested workflow folder")
                matches.append(identifier)
        if len(seen) == total:
            return matches[0] if matches else None
    raise InstallationBlocked("Directory inventory limit reached")


def request_fields(scope):
    intent = {"schema": "ats.skill44.workflow-folder.v1", "scope": scope, "action": ACTION,
              "body": {"type": "directory", "name": FOLDER}, "precondition": "missing"}
    return {"action": ACTION, "kind": KIND, "object_key": FOLDER, "plan_sha256": digest(intent),
            "location_id": scope["locationId"], "title": "Create the Ad to Text workflow folder",
            "summary": f"Create one empty folder named {FOLDER} in Automations for {scope['locationName']} "
                       "in Convert and Flow Go High Level. This leaves workflows and phone settings unchanged "
                       "and sends no messages."}


def authorize(gate, scope, fields, config):
    env = os.environ
    require(env.get("CAF_WRITE_ACTION") == ACTION and env.get("CAF_OBJECT_KEY") == FOLDER
            and env.get("CAF_PLAN_SHA256") == fields["plan_sha256"]
            and env.get("CAF_ALLOWED_LOCATION_IDS") == scope["locationId"]
            and env.get("CAF_DRY_RUN", "").strip().lower() in ("", "0", "false")
            and re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", env.get("CAF_APPROVAL_ID", "")),
            "require a separate approval for this folder")
    base = env.get("MISSION_CONTROL_URL", "")
    if base != scope["origin"]:
        pins = [line.partition("=")[2].strip().strip("'\"") for line in private(config).read_text().splitlines()
                if line.startswith("MISSION_CONTROL_URL=")]
        require(pins == [base] and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}", base)
                and gate._cc_host_header(base) == {"Host": urlsplit(scope["origin"]).hostname},
                "wrong Command Center origin")
    row = gate._require_approval(KIND, scope["locationId"], ACTION, FOLDER, fields["plan_sha256"])
    owner = scope["ownerSubject"]
    request_id = row.get("request_id")
    require(row.get("active") is True and row.get("revoked") is False
            and row.get("approval_id") == env["CAF_APPROVAL_ID"] and row.get("tenant_id") == scope["tenantId"]
            and row.get("client_identity_ref") == row.get("approver") == owner
            and row.get("verification_class") == "authenticated_platform_record"
            and row.get("plan_hash") == "sha256:" + fields["plan_sha256"]
            and all(row.get(k) == fields[k] for k in ("action", "kind", "object_key", "plan_sha256", "location_id"))
            and isinstance(request_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", request_id)
            and row.get("source_message_ref", "").split(":")[:2] == ["approval-request", request_id],
            "unverified folder owner or approval")
    # The operator may read but never mint or decide an approval. Bind the
    # live record to the exact request shown to the owner on this installation.
    db = Path(read_environment(config, pilot_pin=True)["DATABASE_PATH"])
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=5)) as connection:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        rows = connection.execute("""SELECT kind, location_id, action, object_key, plan_sha256, title, summary
            FROM approval_requests WHERE request_id=? AND tenant_id=? AND approval_id=?
            AND status='approved' AND decided_by=?""",
            (request_id, scope["tenantId"], row["approval_id"], owner)).fetchall()
    require(rows == [(KIND, scope["locationId"], ACTION, FOLDER, fields["plan_sha256"],
                      fields["title"], fields["summary"])], "wrong folder approval request")


def reconcile(op, paths, scope, journal, gate, degrade, apply, config):
    fields = request_fields(scope)

    def observe(expected, _key):
        current = directory(op, paths, scope)
        if current is None:
            require(apply and expected is None, "missing folder needs reconciliation")
            require(not degrade.is_write_disabled(), "workflow writes are disabled")
            authorize(gate, scope, fields, config)
            return None
        require(current == expected, "unbound folder or conflicting allocation")
        return {"id": current, "folderEvidenceRef": "sha256:" + digest([scope, current, FOLDER]),
                "observedAt": int(time.time())}

    def write(_key):
        # The adapter repeats the live approval lookup at the write boundary.
        created = op.create_folder(FOLDER)
        require(created.ok and isinstance(created.data, dict)
                and created.data.get("locationId", scope["locationId"]) == scope["locationId"]
                and created.data.get("companyId", scope["providerCompanyId"]) == scope["providerCompanyId"]
                and created.data.get("type", "directory") == "directory" and created.data.get("name", FOLDER) == FOLDER,
                "reconcile the folder allocation")
        return native_id(created.data.get("id"))

    entries = journal.state["operations"]
    require(isinstance(entries, dict) and set(entries) <= {ACTION}, "invalid folder journal")
    if ACTION in entries:
        entry = entries[ACTION]
        require(isinstance(entry, dict) and entry.get("state") in ("intent", "observed")
                and native_id(entry.get("id")), "unconfirmed allocation needs reconciliation")
    else:
        existing = directory(op, paths, scope)
        if not existing and not apply:
            return {"status": "missing", "approvalRequest": fields}
        if existing:
            return {"status": "observed", "workflowFolderName": FOLDER, "workflowFolderId": existing,
                    "folderEvidenceRef": "sha256:" + digest([scope, existing, FOLDER]), "observedAt": int(time.time())}
    result = journal.apply(ACTION, fields, write, observe, ("folderEvidenceRef", "observedAt"))
    return {"status": "observed", "workflowFolderName": FOLDER, "workflowFolderId": result["id"],
            "folderEvidenceRef": result["folderEvidenceRef"], "observedAt": result["observedAt"]}


@contextmanager
def reviewed_operator(registration, profile, account, company, transport):
    """Bind the operator to independently reviewed owner evidence, not CLI claims."""
    from .principal_binding import bind_transport, from_reviewed, validate_session
    config=read(registration/'provision-fields.json')
    require(config.get('installationId')==account['installationId']
            and all(config.get('registration',{}).get(k)==account[k] for k in ('tenantId','companyId','installationId'))
            and config['registration'].get('ownerSubject')==profile['ownerSubject'], 'wrong installation evidence')
    if profile['pilotOnly']:
        from pilot_grant import reviewed_directory
        from owner_install import fingerprint, service_roster
        evidence=private(config['ownerEvidenceDir'],True);board=private(config['pilotBoardDir'],True)
        reviewed=reviewed_directory(evidence)
        require(str(reviewed)==config['pilotGrantDir'], 'wrong reviewed pilot directory')
        binding=from_reviewed(evidence,board);grant=binding['grant']
        require(fingerprint(grant)==config['pilotGrantSha256']
                and service_roster(read(evidence/'install-plan.json'),read(evidence/'identity.json'),read(reviewed/'pilot-services.json'))==profile,
                'reviewed pilot identity changed')
        anchor='AD_TO_TEXT_PILOT_GRANT_SHA256';mode='1';value=digest(grant)
    else:
        from .registry import approved_session_binding
        selected=config.get('nonpilotSessionScope')
        require(isinstance(selected,dict) and all(selected.get(k)==profile[k] for k in ('companyId','workspaceId','locationId')),
                'missing reviewed campaign scope')
        registry=os.environ.get('AD_TO_TEXT_CRM_CAPTURE_REGISTRY','')
        binding,approval_id=approved_session_binding(Path(registry),selected,account['permissionRevision'],with_approval=True)
        from .session_decision import verify
        board=read_environment(registration/'command-center.env',pilot_pin=True)['DATABASE_PATH']
        verify(board,approval_id,binding,account['tenantId'],profile['ownerSubject'])
        validate_session(binding,scope=selected,permission=account['permissionRevision'],company=company,
                         tenant=account['tenantId'],installation=account['installationId'],owner=profile['ownerSubject'])
        anchor='AD_TO_TEXT_MANAGED_SESSION_SHA256';mode='0';value=digest(binding)
        require(config.get('nonpilotSessionSha256')==value, 'reviewed session differs from the provisioned account anchor')
    scope=binding['scope']
    require(all(scope.get(k)==profile[k] for k in ('companyId','workspaceId','locationId'))
            and binding['ownerSubject'].casefold()==profile['ownerSubject'].casefold()
            and binding['permissionRevision']==account['permissionRevision'], 'reviewed session belongs to another owner or account')
    updates={'AD_TO_TEXT_PILOT_ONLY':mode,anchor:value,'AD_TO_TEXT_COMPANY_ID':account['companyId'],
             'AD_TO_TEXT_WORKSPACE_ID':account['workspaceId'],'AD_TO_TEXT_TENANT_ID':account['tenantId'],
             'AD_TO_TEXT_INSTALLATION_ID':account['installationId']}
    if mode=='0':updates.update(AD_TO_TEXT_SESSION_BOARD_DB=board,AD_TO_TEXT_SESSION_APPROVAL_ID=approval_id)
    saved={k:os.environ.get(k) for k in updates}
    try:
        os.environ.update(updates)
        bind_transport(transport,binding,scope=scope,permission=account['permissionRevision'],company=company,
                       tenant=account['tenantId'],installation=account['installationId'])
        yield
    finally:
        for key,old in saved.items():
            if old is None:os.environ.pop(key,None)
            else:os.environ[key]=old


def run(registration, apply=False):
    folder = private(registration, True)
    profile = read(folder / "profile-fields.json")
    _, account = identity(profile)
    require(not apply or not account["permissionRevision"].startswith("setup-"),
            "Setup can inspect folders but cannot create them")
    verify_host(folder / "command-center.env", profile)
    loc = native_id(account["locationId"])
    require(not any("AD_TO_TEXT_" + role + "_SECRET" in os.environ for role in ACTIONS)
            and os.environ.get("GOHIGHLEVEL_LOCATION_ID") == loc
            and os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION") == account["permissionRevision"],
            "use the isolated operator for this registration")
    root = private(os.environ["CAF_DATA_DIR"], True)
    adapter, paths, _, locks, _, gate, degrade = load_engine()
    op = adapter.InternalAdapter(loc)
    api = HighLevel(loc)
    path = root / ("ats-folder-" + loc + ".json")
    for item in (path, path.with_name(path.name + ".lock"), root / "locks" / (loc + ".lock")):
        if os.path.lexists(item):
            require(private(item).stat().st_nlink == 1, "unsafe journal or lock")
    if os.path.lexists(root / "locks"):
        private(root / "locks", True)
    with locks.WriteLock(loc):
        location = api.request("GET", "/locations/" + loc)["location"]
        require(location["id"] == loc and location["name"] == profile["locationName"], "wrong CRM location")
        scope = dict(account, providerCompanyId=native_id(location["companyId"]),
                     locationName=location["name"], ownerSubject=profile["ownerSubject"])

        with reviewed_operator(folder, profile, account, scope["providerCompanyId"], op.transport):
            with open_journal(path, {"locationId": loc, "tenantId": account["tenantId"],
                                     "installationId": account["installationId"]}) as journal:
                return reconcile(op, paths, scope, journal, gate, degrade, apply, folder / "command-center.env")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registration", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.registration, args.apply)))
    except Exception:
        raise SystemExit("Folder setup blocked. Verify the registration, directory inventory, owner approval and journal.") from None
