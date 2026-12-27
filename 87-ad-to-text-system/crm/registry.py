"""Private, exact-scope registry for observed managed CRM capabilities."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import sys
import time

from .domain import write_intent as domain_intent
from .journal import InstallationBlocked, digest, write_json
from .highlevel import native_id
from .plan import identity, resolved_text, valid_page_fields, _valid_hex_digest

LIFETIME = 24 * 60 * 60
LIMIT = 4 * 1024 * 1024
PROFILE = "ats.ghl.managed.v1"
RECORD = "ats.ghl.capture-registry.v1"
PATCH = "ats.ghl.approved-capture.v1"
SECTIONS = {
    "appOrigin", "locationName", "target", "routes", "guard", "seo", "calendar",
    "agentActionCapture", "workflowCapture", "skill44",
}
OPERATION_SECTIONS = {"nativeOperations", "pageOperations"}
COMMAND_SECTIONS = OPERATION_SECTIONS | {"rollbackSnapshot"}
NATIVE_OPERATIONS = {
    "agent-create", "agent-actions", "agent-arm", "workflow-create", "workflow-definition", "workflow-revise",
    "workflow-draft", "workflow-published", "handoff-active", "deployment-rollback", "import-reconcile", "prior-workflow-draft",
}
PAGE_OPERATIONS = {"funnel-domain", "page-publish", "page-pause", "page-resume"}
WRITE_FIELDS = {"scope", "targetDigest", "bindingRole", "mutation", "transition", "editorUrl", "pageId",
                "pageContentDigest", "url", "approvalRef", "terminal", "before", "pausedContentDigest",
                "evidenceRoot", "canonicalRead", "fields",
                "funnelId", "funnelFolderId", "stepId", "domainId", "settingsUrl", "inventory",
                "host", "path", "permissionRevision", "installationId"}


def _permission(value):
    if not isinstance(value, str) or not value or len(value) > 256:
        raise InstallationBlocked("CRM capture registry requires the current permission revision")
    return value


def private_read(path):
    if not path.is_absolute():
        raise InstallationBlocked("CRM capture inputs and registry files require absolute paths")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(stream.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                raise InstallationBlocked("CRM capture file must be private and owned by this account")
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise InstallationBlocked("CRM capture file exceeds its size limit")
        value = json.loads(raw)
    except (OSError, ValueError):
        raise InstallationBlocked("CRM capture file cannot be read") from None
    if not isinstance(value, dict):
        raise InstallationBlocked("CRM capture file must contain a JSON object")
    return value


def _record_path(directory, scope, permission):
    if not directory.is_absolute() or directory.is_symlink():
        raise InstallationBlocked("Capture registry requires an absolute private directory")
    try:
        meta = directory.stat()
    except OSError:
        raise InstallationBlocked("CRM capture registry directory is unavailable") from None
    if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
        raise InstallationBlocked("CRM capture registry directory must be owner-only")
    return directory / (digest({"scope": scope, "permissionRevision": permission}) + ".json")


@contextmanager
def _lock(path):
    lockfile = path.with_suffix(".lock")
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(lockfile, flags, 0o600)
    with os.fdopen(fd, "r+") as lock:
        meta = os.fstat(lock.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise InstallationBlocked("CRM capture registry lock must be owner-only")
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _fresh(stamp, now):
    return type(stamp) in (int, float) and 0 <= now - stamp <= LIFETIME


def _record(path, scope, permission, *, create=False):
    if create and not path.exists():
        return {"schema": RECORD, "scope": scope, "permissionRevision": permission, "entries": {}}
    record = private_read(path)
    if (record.get("schema") != RECORD or record.get("scope") != scope
            or record.get("permissionRevision") != permission or not isinstance(record.get("entries"), dict)):
        raise InstallationBlocked("CRM capture registry record belongs to another job or permission revision")
    return record


def _key(section, operation, command):
    return "/".join((str(command or "install"), section, operation or "-"))


def _well_known(section, operation, command):
    accepted = COMMAND_SECTIONS if command is not None else SECTIONS | OPERATION_SECTIONS
    if section not in accepted:
        raise InstallationBlocked("Unknown or wrongly scoped CRM capture section")
    if section in OPERATION_SECTIONS:
        options = NATIVE_OPERATIONS if section == "nativeOperations" else PAGE_OPERATIONS
        if operation not in options:
            raise InstallationBlocked("Unknown captured CRM operation")
    elif operation is not None:
        raise InstallationBlocked("Only operation sections take a native operation name")


def _review(old, value, new):
    if old is None:
        return
    if new["observedAt"] < old["observedAt"]:
        raise InstallationBlocked("A newer observed capture already occupies this registry section")
    if old["value"] == value:
        return
    if new.get("replacesDigest") != digest(old["value"]):
        raise InstallationBlocked("Capture replacement needs the exact prior capture digest")
    if old["section"] == "pageOperations" and old.get("operation") == "funnel-domain":
        if domain_intent(old["value"]) != domain_intent(value):
            raise InstallationBlocked("The approved domain, native page and save controls cannot change on retry")
        return
    if old["section"] in OPERATION_SECTIONS and isinstance(old["value"], dict):
        if digest({k: v for k, v in old["value"].items() if k in WRITE_FIELDS}) != digest(
                {k: v for k, v in value.items() if k in WRITE_FIELDS}):
            raise InstallationBlocked("Previously approved provider write controls are immutable for this operation. Use a new approved revision or command.")


def _domain_entry(entry, scope, permission):
    """An approved wrapper and its domain record must describe a single observation."""
    value = entry["value"]
    revision = entry.get("commandRevision")
    if (not isinstance(value, dict) or digest(value.get("scope")) != digest(scope)
            or value.get("permissionRevision") != permission or entry.get("approved") is not True
            or value.get("approved") is not True or digest(value.get("commandRevision")) != digest(revision)
            or any(entry.get(k) != value.get(k) for k in ("approvalRef", "evidenceRef", "observedAt"))
            or any(not isinstance(value.get(k), str) or not value[k].strip()
                   for k in ("installationId", "approvalRef", "evidenceRef", "funnelFolderId", "funnelId",
                             "stepId", "pageId", "domainId", "host", "path", "url", "settingsUrl", "canonicalRead"))
            or any(not isinstance(value.get(k), dict) or not value[k] for k in ("fields", "inventory"))
            or not isinstance(value.get("readback"), list) or not value["readback"]
            or (revision is not None and "mutation" in value)):
        raise InstallationBlocked("The native domain observation differs from its exact approval or page binding")


def _page_entry(entry, scope, operation):
    """A Skill 6 page operation observation must bind this campaign and digest."""
    value = entry["value"]
    revision = entry.get("commandRevision")
    fields = value.get("fields") if isinstance(value, dict) else None
    if (not isinstance(value, dict)
            or digest(value.get("scope")) != digest(scope)
            or digest(value.get("commandRevision")) != digest(revision)
            or not resolved_text(value.get("pageId"))
            or not all(resolved_text(value.get(key)) for key in
                       ("url", "editorUrl", "evidenceRef", "approvalRef", "evidenceRoot"))
            or not _valid_hex_digest(value.get("pageContentDigest"))
            or not valid_page_fields(fields)):
        raise InstallationBlocked("The native page observation differs from its exact approval, campaign or digest")
    native_id(value["pageId"])
    if operation == "page-pause":
        paused = value.get("pausedContentDigest")
        if not _valid_hex_digest(paused) or paused == value["pageContentDigest"]:
            raise InstallationBlocked("The paused page observation requires a distinct approved content digest")


def assemble(directory, packet, *, now=None):
    """Persist approved observations only. This function does not contact the CRM."""
    now = time.time() if now is None else now
    if packet.get("schema") != PATCH or not isinstance(packet.get("scope"), dict):
        raise InstallationBlocked("Use a scoped approved observation packet")
    scope = identity(packet["scope"])
    if packet["scope"] != scope:
        raise InstallationBlocked("Observation scope contains unsupported fields")
    permission = _permission(packet.get("permissionRevision"))
    path = _record_path(directory, scope, permission)
    patches = packet.get("observations")
    if not isinstance(patches, list) or not patches:
        raise InstallationBlocked("The packet has no approved observed captures")
    with _lock(path):
        record = _record(path, scope, permission, create=True)
        entries = dict(record["entries"])
        seen = set()
        for new in patches:
            if not isinstance(new, dict) or set(new) - {
                "section", "operation", "commandRevision", "value", "evidenceRef", "approvalRef",
                "observedAt", "approved", "replacesDigest",
            }:
                raise InstallationBlocked("Observation fields exceed the private capture registry contract")
            section, operation, command = new.get("section"), new.get("operation"), new.get("commandRevision")
            if command is not None and (type(command) is not int or command < 1):
                raise InstallationBlocked("CRM command capture requires a positive command revision")
            _well_known(section, operation, command)
            value = new.get("value")
            expected_type = str if section in ("appOrigin", "locationName") else dict
            if (not isinstance(value, expected_type) or not value or new.get("approved") is not True
                    or any(not isinstance(new.get(key), str) or not new[key] for key in ("evidenceRef", "approvalRef"))
                    or not _fresh(new.get("observedAt"), now)):
                raise InstallationBlocked("CRM observation lacks current evidence or scoped approval")
            if isinstance(value, dict) and "scope" in value and value["scope"] != scope:
                raise InstallationBlocked("Observed capture belongs to another campaign")
            if operation == "funnel-domain":
                _domain_entry(new, scope, permission)
            elif section == "pageOperations" and operation in PAGE_OPERATIONS:
                _page_entry(new, scope, operation)
            key = _key(section, operation, command)
            if key in seen:
                raise InstallationBlocked("Multiple captures target the same registry key in one packet")
            seen.add(key)
            _review(entries.get(key), value, new)
            entries[key] = dict(new)
        next_record = {**record, "entries": entries}
        if len(json.dumps(next_record, ensure_ascii=False).encode()) > LIMIT:
            raise InstallationBlocked("CRM capture registry record exceeds its size limit")
        write_json(path, next_record)
    return path


def approved_session_binding(directory, scope, permission, *, now=None, with_approval=False):
    """Return only an explicitly approved, current installation capture."""
    now=time.time() if now is None else now
    if identity(scope)!=scope:
        raise InstallationBlocked("Managed session scope is malformed")
    record=_record(_record_path(directory,scope,_permission(permission)),scope,permission)
    entry=record['entries'].get(_key('skill44',None,None))
    if (not isinstance(entry,dict) or entry.get('section')!='skill44' or entry.get('approved') is not True
            or entry.get('operation') is not None or entry.get('commandRevision') is not None
            or not _fresh(entry.get('observedAt'),now)
            or not isinstance(entry.get('approvalRef'),str) or not entry['approvalRef'].strip()
            or not isinstance(entry.get('evidenceRef'),str) or not entry['evidenceRef'].strip()
            or not isinstance(entry.get('value'),dict)):
        raise InstallationBlocked("Managed session capture is not approved or current")
    binding=entry['value'].get('principalBinding')
    if (not isinstance(binding,dict) or binding.get('scope')!=scope
            or binding.get('observedAt')!=entry['observedAt'] or binding.get('evidenceRef')!=entry['evidenceRef']):
        raise InstallationBlocked("Managed session evidence differs from approved capture")
    return (binding,entry['approvalRef']) if with_approval else binding


def profile(directory, scope, permission, command_revision=None, *, now=None, allow_empty=False):
    """Select one revision, composing only currently observed sections."""
    now = time.time() if now is None else now
    normalized = identity(scope)
    if normalized != scope:
        raise InstallationBlocked("Managed capture scope has unsupported fields")
    record = _record(_record_path(directory, scope, _permission(permission)), scope, permission, create=allow_empty)
    value = {"schema": PROFILE, "scope": scope, "permissionRevision": permission}
    expired = []
    # Apply shared installation captures first. A current command can overlay
    # only its own page/native controls, after the approved campaign binding.
    entries = sorted(record["entries"].items(), key=lambda item: (item[1].get("commandRevision") is not None, item[0]))
    for key, entry in entries:
        command = entry.get("commandRevision")
        if command is not None and command != command_revision:
            continue
        section = entry["section"]
        operation = entry.get("operation")
        if not _fresh(entry.get("observedAt"), now):
            expired.append(key)
            if command is not None and operation:
                value.get(section, {}).pop(operation, None)
            continue
        if operation == "funnel-domain":
            # A resume may never inherit the original picker or a stale command.
            if command != command_revision:
                continue
            _domain_entry(entry, scope, permission)
        elif section == "pageOperations" and operation in PAGE_OPERATIONS:
            _page_entry(entry, scope, operation)
        if operation:
            value.setdefault(section, {})[operation] = entry["value"]
        else:
            value[section] = entry["value"]
    return value, expired


def _skill44_early_inputs(profile):
    """Check the managed preflight's reference and structural capture inputs.

    This is an inventory check, not authorization or a replacement for the
    plan-bound preflight and independent provider readback.
    """
    from .plan import FOLDER
    from .skill44 import bind_reference, ROLES
    problems = set()
    capture, proof = profile.get("workflowCapture"), profile.get("skill44")
    if not isinstance(capture, dict) or not capture:
        problems.add("workflowCapture")
    if not isinstance(proof, dict) or not proof:
        problems.add("skill44")
    if problems:
        return problems
    try:
        scope = profile["scope"]
        target = profile["target"]
        if not isinstance(scope, dict) or identity(scope) != scope or not isinstance(target, dict):
            raise ValueError("invalid scope")
        if not isinstance(capture.get("offer"), str) or not capture["offer"].strip():
            raise ValueError("missing offer")
        for key in ("line", "prefix"):
            if not isinstance(proof.get(key), str) or not proof[key].strip():
                raise ValueError("missing plan binding")
        nodes = capture.get("nodes")
        if not isinstance(nodes, dict) or any(
            not isinstance(nodes.get(role), dict)
            or not isinstance(nodes[role].get("type"), str) or not nodes[role]["type"].strip()
            or not isinstance(nodes[role].get("attributes"), dict)
            for role in ROLES if role != "assignment"
        ):
            raise ValueError("incomplete workflow nodes")
        class CheckClient:
            location = scope["locationId"]
            def __init__(self): self.scope = scope
            def _section(self, key): return {"skill44": proof, "target": target}[key]
        plan = {"locationId": scope["locationId"], "number": proof["line"],
                "prefix": proof["prefix"], "folder": FOLDER}
        if capture.get("scope") != scope:
            raise ValueError("wrong scope")
        bind_reference(CheckClient(), plan, capture)
    except (InstallationBlocked, KeyError, TypeError, ValueError, AttributeError):
        problems.add("workflowCapture/skill44")
    return problems


def missing_inputs(profile, *, goal, phase, command=None):
    required = {"appOrigin", "locationName", "target", "routes", "guard", "seo"}
    if goal == "book":
        required.add("calendar")
    if phase in ("workflow", "publish"):
        required |= {"workflowCapture", "skill44"}
    missing = {name for name in required if name not in profile}
    routes = profile.get("routes", {})
    if not isinstance(routes, dict):
        routes = {}
    if not command and routes.get("workflowDriver") == "skill44-draft":
        missing |= _skill44_early_inputs(profile)
    if "agentActionCapture" not in profile:
        missing.add("agentActionCapture")
    if phase in ("agent", "workflow", "publish"):
        if routes.get("agentApi") != "v3":
            if "agent-create" not in profile.get("nativeOperations", {}):
                missing.add("nativeOperations/agent-create")
        if routes.get("agentActionsApi") != "v3" and "agent-actions" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/agent-actions")
    if (phase in ("workflow", "publish") and routes.get("workflowApi") != "v3"
            and routes.get("workflowDriver") != "skill44-draft"):
        for name in ("workflow-create", "workflow-definition"):
            if name not in profile.get("nativeOperations", {}):
                missing.add("nativeOperations/" + name)
    if (not command and phase != "page") or command == "resume":
        domain = profile.get("pageOperations", {}).get("funnel-domain")
        command_revision = domain.get("commandRevision") if isinstance(domain, dict) else None
        if (not isinstance(domain, dict) or not domain or not domain.get("readback")
                or (not command and command_revision is not None)
                or (command == "resume" and (type(command_revision) is not int or command_revision < 1
                                             or "mutation" in domain))):
            missing.add("pageOperations/funnel-domain")
    if not command and phase == "publish" and "page-publish" not in profile.get("pageOperations", {}):
        missing.add("pageOperations/page-publish")
    if command in ("pause", "archive", "restore", "rollback"):
        missing = {k for k in ("appOrigin", "locationName", "target", "routes") if k not in profile}
        if routes.get("workflowDriver") == "skill44-draft" and "skill44" not in profile:
            missing.add("skill44")
        if "page-pause" not in profile.get("pageOperations", {}):
            missing.add("pageOperations/page-pause")
        if "handoff-active" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/handoff-active")
        if routes.get("workflowApi") != "v3" and "workflow-draft" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/workflow-draft")
    if command == "rollback":
        if "rollbackSnapshot" not in profile:
            missing.add("rollbackSnapshot")
        if "deployment-rollback" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/deployment-rollback")
    if command == "resume" or (phase == "publish" and not command):
        if command == "resume" and "page-resume" not in profile.get("pageOperations", {}):
            missing.add("pageOperations/page-resume")
        if routes.get("workflowApi") != "v3" and "workflow-published" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/workflow-published")
        if routes.get("agentApi") != "v3" and "agent-arm" not in profile.get("nativeOperations", {}):
            missing.add("nativeOperations/agent-arm")
    return sorted(missing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--packet", required=True, type=Path,
                        help="Owner-only JSON scope/permission or approved observation packet")
    parser.add_argument("--apply", action="store_true", help="Save approved observations locally")
    parser.add_argument("--goal", required=True, choices=("book", "qualify", "guide", "close"))
    parser.add_argument("--phase", default="publish", choices=("page", "agent", "workflow", "publish"))
    parser.add_argument("--command-revision", type=int)
    parser.add_argument("--command", choices=("pause", "resume", "archive", "restore", "rollback"))
    args = parser.parse_args()
    try:
        packet = private_read(args.packet)
        if args.apply:
            assemble(args.registry, packet)
        value, expired = profile(args.registry, identity(packet["scope"]), packet["permissionRevision"],
                                 args.command_revision, allow_empty=True)
        print(json.dumps({"missing": missing_inputs(value, goal=args.goal, phase=args.phase,
                                                   command=args.command), "expired": expired}))
        return 0
    except (InstallationBlocked, KeyError, OSError, ValueError, TypeError):
        print(json.dumps({"status": "blocked", "reason": "Private capture input is unavailable or conflicted"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
