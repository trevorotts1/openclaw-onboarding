"""Strict generic per-client conversation responder routing resolver.

The resolver is deterministic and offline. It selects only one verified current
responder from per-installation evidence, fails closed on conflicts, and emits
a routing-only action contract only after an authenticated claim matches the
validated scope exactly.
"""
from __future__ import annotations

import json
import inspect
import os
from pathlib import Path
import re
import stat
import time

from . import contact_agent
from .journal import InstallationBlocked


RESPONDERS = ("native_ghl", "openclaw", "crm_sender_pro")
EVIDENCE_SCHEMA = "ats.responder.evidence.v1"
RESULT_SCHEMA = "ats.responder.route.v1"
ACTION_SCHEMA = "ats.responder.route-action.v1"
BINDING_SCHEMA = "ats.responder-binding.v1"
HANDOFF_SCHEMA = "ats.responder-handoff.v1"
BINDING_FILE = "installation-responder.json"

_E164 = re.compile(r"\+[1-9][0-9]{7,14}")
_IDENTITY_FIELDS = ("origin", "tenantId", "companyId", "installationId", "workspaceId", "locationId")
_OWNERS = frozenset(("none", "human", "native_ghl", "openclaw", "other-bot", "suppressed", "crm_sender_pro"))
_AGENT_MODES = frozenset(("auto-pilot", "off", "suggestive", "paused"))
_PAUSED_MODES = frozenset(("off", "suggestive", "paused"))
_AGENT_STATUSES = frozenset(("active", "paused"))
_EVIDENCE_REQUIRED = frozenset((
    "schema", "observedAtMs", "evidenceRef", "scope", "installation",
    "ownership", "permission", "agents",
))
_EVIDENCE_METADATA = frozenset(("phoneProvider", "carrier", "smsProvider"))
_EVIDENCE_SECTIONS = frozenset(("openclaw", "crm_sender_pro"))
_SCOPE_REQUIRED = frozenset((
    "locationId", "installationId", "campaignId", "revision", "receivingLine", "contactId",
))
_SCOPE_OPTIONAL = frozenset((
    "conversationId", "companyId", "workspaceId", "messageId",
    "phone", "messageBody", "releaseDigest",
))
_INSTALLATION_OPTIONAL = frozenset(("companyId", "workspaceId"))
_OWNERSHIP_REQUIRED = frozenset(("locationId", "contactId", "conversationId", "receivingNumber", "owner"))
_OWNERSHIP_OPTIONAL = frozenset(("activeAgentId", "evidenceRef", "observedAtMs"))
_AGENT_REQUIRED = frozenset(("id", "locationId", "installationId", "responder", "status"))
_AGENT_OPTIONAL = frozenset(("mode", "tag", "subaccount"))
_MANDATORY_SCOPE_KEYS = ("companyId", "workspaceId", "locationId", "installationId")
_OPTIONAL_SCOPE_KEYS = ("origin", "tenantId")
_CLAIM_EXACT_FIELDS = (
    "locationId", "installationId", "campaignId", "receivingLine",
    "contactId", "conversationId", "messageId",
)
_HANDOFF_BOOLEAN_FIELDS = (
    "activeClaim", "permissionVerified",
    "receivingNumberVerified", "ownershipVerified",
)
_HANDOFF_STRING_FIELDS = (
    "installationId", "companyId", "workspaceId", "locationId",
    "campaignId", "contactId", "conversationId", "messageId",
    "phone", "messageBody", "releaseDigest",
)
_MISSING = object()
_CRM_DECISION_MESSAGE = (
    "An explicit existing CRM Sender Pro contact-tag or default AI decision is required; no forced default"
)


def _require(condition, message):
    if not condition:
        raise InstallationBlocked(message)


def _nonempty(value):
    return type(value) is str and len(value) > 0 and value.strip() != ""


def _require_nonempty(value, name):
    _require(_nonempty(value), f"Missing verified {name}")
    return value


def _require_e164(value, name):
    _require(type(value) is str and _E164.fullmatch(value) is not None,
             f"Verified {name} must be a valid E.164 number")
    return value


def _positive_int(value):
    return type(value) is int and value > 0


def _exact_keys(mapping, required, optional=(), name="record"):
    _require(isinstance(mapping, dict), f"{name} must be a JSON object")
    keys = set(mapping)
    allowed = set(required) | set(optional)
    _require(set(required) <= keys <= allowed,
             f"{name} has missing or unexpected fields")


def _fresh_ms(value, now, name):
    _require(type(value) is int and value > 0,
             f"{name} must be a positive integer millisecond timestamp")
    _require(now - 120_000 <= value <= now + 5_000,
             f"{name} is stale or outside the live routing window")
    return value


def _reject_json_constant(token):
    raise ValueError(f"invalid JSON constant: {token}")


def _pairs_no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def validate_responder(value):
    """Return a supported responder name or fail closed."""
    if type(value) is not str or value not in RESPONDERS:
        raise InstallationBlocked(
            "Unsupported conversation responder; expected native_ghl, openclaw, or crm_sender_pro"
        )
    return value


def profile_responder(profile):
    """Read the optional trusted profile field without silently defaulting."""
    if not isinstance(profile, dict):
        raise InstallationBlocked("Installation profile must be a JSON object")
    if "conversationResponder" not in profile:
        return None
    return validate_responder(profile["conversationResponder"])


def _profile_scope(profile):
    if "scope" in profile:
        record = profile["scope"]
        _require(isinstance(record, dict), "Installation profile scope must be a JSON object")
        return record
    return profile


def require_native_install(profile, scope=None):
    """Prove a verified installation profile explicitly selects native_ghl."""
    if not isinstance(profile, dict):
        raise InstallationBlocked("Installation profile must be a JSON object")
    if scope is not None:
        _require(isinstance(scope, dict), "Caller installation scope must be a JSON object")
        record = _profile_scope(profile)
        for key in _MANDATORY_SCOPE_KEYS:
            expected = scope.get(key)
            actual = record.get(key)
            _require(_nonempty(expected), f"Caller installation scope requires {key}")
            _require(_nonempty(actual) and actual == expected,
                     f"Installation scope {key} conflicts with the verified profile")
        for key in _OPTIONAL_SCOPE_KEYS:
            if key in scope:
                expected = scope.get(key)
                actual = record.get(key)
                _require(_nonempty(expected) and _nonempty(actual) and actual == expected,
                         f"Installation scope {key} conflicts with the verified profile")
    responder = profile_responder(profile)
    if responder is None:
        raise InstallationBlocked(
            "Verified installation profile has no conversationResponder; "
            "no silent default permits native CRM install"
        )
    if responder != "native_ghl":
        raise InstallationBlocked(
            "Verified responder does not permit native CRM install; "
            "an external runtime cannot be treated as native"
        )
    return "native_ghl"


def _require_https_origin(value):
    _require(_nonempty(value) and len(value) <= 256,
             "Verified installation origin must be a nonempty string up to 256 characters")
    _require(value.startswith("https://"),
             "Verified installation origin must use https")
    rest = value[len("https://"):]
    host = rest.split("/", 1)[0]
    _require(bool(host) and not any(c.isspace() or ord(c) < 32 for c in value),
             "Verified installation origin must be a valid https origin")


def _check_private_directory(state_dir):
    if not isinstance(state_dir, (str, Path)):
        raise InstallationBlocked("Verified installation state directory must be a string or Path")
    try:
        path = Path(state_dir)
    except (TypeError, ValueError):
        raise InstallationBlocked("Verified installation state directory path is invalid") from None
    _require(path.is_absolute(), "Verified installation state directory must be absolute")
    try:
        info = os.lstat(path)
    except OSError:
        raise InstallationBlocked("Verified installation state directory is missing or unreadable") from None
    _require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode),
             "Verified installation state directory must be an existing non-symlink directory")
    _require(info.st_uid == os.getuid(),
             "Verified installation state directory must be owned by the current user")
    _require((stat.S_IMODE(info.st_mode) & 0o077) == 0,
             "Verified installation state directory permissions are too broad")
    return path


def _read_private_json(directory, filename, missing_message=None):
    path = directory / filename
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_message is not None:
            raise InstallationBlocked(missing_message) from None
        raise InstallationBlocked(f"Verified installation state file is missing: {filename}") from None
    except OSError:
        raise InstallationBlocked(f"Verified installation state file is unreadable: {filename}") from None
    _require(not stat.S_ISLNK(info.st_mode) and stat.S_ISREG(info.st_mode),
             f"Verified installation state file must be a regular non-symlink file: {filename}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        if missing_message is not None:
            raise InstallationBlocked(missing_message) from None
        raise InstallationBlocked(f"Verified installation state file is missing: {filename}") from None
    except OSError:
        raise InstallationBlocked(
            f"Verified installation state file is unreadable or unsafe: {filename}"
        ) from None
    try:
        opened = os.fstat(descriptor)
        _require(stat.S_ISREG(opened.st_mode),
                 f"Verified installation state file must be a regular file: {filename}")
        _require(opened.st_uid == os.getuid(),
                 f"Verified installation state file must be owned by the current user: {filename}")
        _require((stat.S_IMODE(opened.st_mode) & 0o077) == 0,
                 f"Verified installation state file permissions are too broad: {filename}")
        _require(opened.st_size <= 65_536,
                 f"Verified installation state file exceeds 65536 bytes: {filename}")
        chunks = []
        total = 0
        while True:
            chunk = os.read(descriptor, 65_537 - total)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            _require(total <= 65_536,
                     f"Verified installation state file exceeds 65536 bytes: {filename}")
    finally:
        os.close(descriptor)
    try:
        value = json.loads(
            b"".join(chunks).decode("utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_pairs_no_duplicates,
        )
    except (UnicodeDecodeError, ValueError, TypeError, RecursionError):
        raise InstallationBlocked(f"Verified installation state file is not strict JSON: {filename}") from None
    _require(isinstance(value, dict),
             f"Verified installation state file must contain a JSON object: {filename}")
    return value


def load_installation_binding(state_dir, scope=None):
    """Load a private, strict per-installation responder binding record.

    Absence of the binding file is explicit and never silently defaulted.
    """
    directory = _check_private_directory(state_dir)
    identity = _read_private_json(
        directory, "identity.json",
        "Verified installation identity source is absent: identity.json is missing",
    )
    _exact_keys(identity, _IDENTITY_FIELDS, name="Verified installation identity")
    for key in _IDENTITY_FIELDS:
        value = identity[key]
        _require(_nonempty(value) and len(value) <= 256,
                 f"Verified installation identity {key} must be a nonempty string up to 256 characters")
    _require_https_origin(identity["origin"])
    identity_scope = {key: identity[key] for key in _IDENTITY_FIELDS}

    binding = _read_private_json(
        directory, BINDING_FILE,
        "Verified installation responder binding source is absent: installation-responder.json is missing",
    )
    _exact_keys(binding, frozenset(("schema", "scope")), frozenset(("conversationResponder",)),
                name="Verified installation responder binding")
    _require(type(binding["schema"]) is str and binding["schema"] == BINDING_SCHEMA,
             "Verified installation responder binding schema is invalid")
    _require(isinstance(binding["scope"], dict) and binding["scope"] == identity_scope,
             "Verified installation responder binding scope does not match identity")

    result = {"schema": BINDING_SCHEMA, "scope": dict(identity_scope)}
    if "conversationResponder" in binding:
        result["conversationResponder"] = validate_responder(binding["conversationResponder"])

    if scope is not None:
        _require(isinstance(scope, dict), "Caller installation scope must be a JSON object")
        for key in _MANDATORY_SCOPE_KEYS:
            expected = scope.get(key)
            _require(_nonempty(expected) and expected == result["scope"][key],
                     f"Caller installation scope {key} does not match the verified binding")
        for key in _OPTIONAL_SCOPE_KEYS:
            if key in scope:
                expected = scope.get(key)
                _require(type(expected) is str and expected == result["scope"][key],
                         f"Caller installation scope {key} does not match the verified binding")
    return result


def _paused(agent):
    return agent["status"] != "active" or agent.get("mode") in _PAUSED_MODES


def _reject_explicit_responder_conflict(container, configured, name):
    if not isinstance(container, dict):
        return
    for key in ("conversationResponder", "responder"):
        if key not in container:
            continue
        value = container[key]
        _require(type(value) is str and value == configured,
                 f"{name} explicitly selects a conflicting conversation responder")


def _trusted_handoff_value(sources, aliases, field):
    found = []
    for source_name, source in sources:
        if not isinstance(source, dict):
            continue
        for key in aliases:
            if key in source:
                found.append((f"{source_name}.{key}", source[key]))
    _require(found, f"Trusted routing job is missing {field} required for OpenClaw handoff")
    first_site, first = found[0]
    _require(_nonempty(first), f"Trusted routing job {field} must be a nonempty string")
    for site, value in found[1:]:
        _require(type(value) is str and value == first,
                 f"Trusted routing job {field} conflicts between {first_site} and {site}")
    return first


def _trusted_handoff_revision(sources):
    found = []
    for source_name, source in sources:
        if not isinstance(source, dict):
            continue
        if "revision" in source:
            found.append((source_name, source["revision"]))
    _require(found, "Trusted routing job is missing revision required for OpenClaw handoff")
    first_site, first = found[0]
    _require(_positive_int(first),
             "Trusted routing job revision must be a positive integer")
    for site, value in found[1:]:
        _require(_positive_int(value) and value == first,
                 f"Trusted routing job revision conflicts between {first_site} and {site}")
    return first


def _pick_callback_arg(name, job, event, response, claim_id):
    lowered = name.lower()
    if lowered in ("id", "claimid", "claim_id", "handoffid", "handoff_id",
                   "responseid", "response_id") or "claim_id" in lowered:
        return claim_id
    if "job" in lowered or "trusted" in lowered:
        return job
    if "event" in lowered:
        return event
    return response


def _invoke_readback_callback(callback, job, event, response, claim_id):
    """Invoke the caller-supplied authenticated readback hook.

    The responder itself performs no network access.  The hook is expected to
    read the service-authenticated handoff back and return either the verified
    decision object or an exact boolean attestation for the supplied decision.
    """
    _require(callable(callback),
             "OpenClaw handoff requires an authenticated readback callback")
    try:
        signature = inspect.signature(callback)
    except (TypeError, ValueError):
        return callback(response)
    positional = [p for p in signature.parameters.values()
                  if p.kind in (inspect.Parameter.POSITIONAL_ONLY,
                                inspect.Parameter.POSITIONAL_OR_KEYWORD)]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL
                      for p in signature.parameters.values())
    names = [p.name for p in positional]
    if not positional:
        if has_varargs:
            return callback(response)
        return callback()
    if len(positional) == 1:
        return callback(_pick_callback_arg(names[0], job, event, response, claim_id))
    if len(positional) == 2:
        first, second = names[0].lower(), names[1].lower()
        if "job" in first and "event" in second:
            return callback(job, event)
        if "event" in first and "job" in second:
            return callback(event, job)
        if "job" in first or "trusted" in first:
            return callback(job, _pick_callback_arg(names[1], job, event, response, claim_id))
        if "event" in first:
            return callback(event, _pick_callback_arg(names[1], job, event, response, claim_id))
        if second in ("id", "claimid", "claim_id", "handoffid", "handoff_id") or "claim_id" in second:
            return callback(_pick_callback_arg(names[0], job, event, response, claim_id), claim_id)
        if first in ("id", "claimid", "claim_id", "handoffid", "handoff_id") or "claim_id" in first:
            return callback(claim_id, _pick_callback_arg(names[1], job, event, response, claim_id))
        return callback(response, job)
    defaults = (job, event, response, claim_id)
    args = []
    for index, name in enumerate(names):
        lowered = name.lower()
        if "job" in lowered or "trusted" in lowered or "event" in lowered \
                or "response" in lowered or "decision" in lowered or "claim" in lowered \
                or "handoff" in lowered or lowered in ("id", "claimid", "claim_id"):
            args.append(_pick_callback_arg(name, job, event, response, claim_id))
        else:
            args.append(defaults[index] if index < len(defaults) else response)
    return callback(*args)


def valid_openclaw_entry(proof):
    """One fresh code, or an explicitly verified existing thread. Never both."""
    return ((proof.get("priorityCodeMatched") is True and "continuationVerified" not in proof)
            or (proof.get("priorityCodeMatched") is False and proof.get("continuationVerified") is True))


def _resolve_openclaw_handoff(job, event, evidence_scope, installation,
                              ownership, claim, callback, now_ms):
    if claim is not None:
        _require(isinstance(claim, dict),
                 "OpenClaw handoff decision must be a JSON object")
        _require(claim.get("decision") != "claimed"
                 and not (claim.get("authenticated") is True
                          and claim.get("decision") != "handoff"),
                 "OpenClaw does not accept a legacy claimed decision")
    response_hint = claim if isinstance(claim, dict) else None
    hinted_claim_id = response_hint.get("claimId") if response_hint is not None else None
    if type(hinted_claim_id) is not str:
        hinted_claim_id = None
    readback = _invoke_readback_callback(
        callback, job, event, response_hint, hinted_claim_id
    )
    if readback is True:
        response = response_hint
    elif isinstance(readback, dict):
        response = readback
    else:
        raise InstallationBlocked(
            "OpenClaw handoff requires authenticated readback matching a verified decision"
        )
    _require(isinstance(response, dict),
             "OpenClaw handoff decision must be a JSON object")
    if response_hint is not None and response is not response_hint:
        for key in set(response_hint) & set(response):
            if key in ("authenticated",):
                continue
            if response_hint[key] != response[key]:
                raise InstallationBlocked(
                    "OpenClaw handoff response conflicts with authenticated readback"
                )
    _require(response.get("decision") == "handoff" and type(response.get("decision")) is str,
             "OpenClaw requires an authenticated decision of handoff")
    _require(type(response.get("schema")) is str and response.get("schema") == HANDOFF_SCHEMA,
             "OpenClaw handoff schema is invalid")
    _require(type(response.get("conversationResponder")) is str
             and response.get("conversationResponder") == "openclaw",
             "OpenClaw handoff responder is invalid")
    _require(_nonempty(response.get("claimId")),
             "OpenClaw handoff requires a nonempty claimId")
    _require(type(response.get("direction")) is str
             and response.get("direction") == "inbound",
             "OpenClaw handoff direction must be inbound")
    _require(type(response.get("channel")) is str
             and response.get("channel") == "sms",
             "OpenClaw handoff channel must be sms")
    expires = response.get("expiresAtUnix")
    _require(type(expires) is int and not isinstance(expires, bool) and expires > 0,
             "OpenClaw handoff expiresAtUnix must be a positive integer")
    _require(now_ms < expires * 1000,
             "OpenClaw handoff decision has expired")
    _require(valid_openclaw_entry(response), "An authorized code or confirmed active session is required")
    for field in _HANDOFF_BOOLEAN_FIELDS:
        value = response.get(field)
        _require(type(value) is bool and value is True,
                 f"OpenClaw handoff requires {field} to be true")
    _reject_explicit_responder_conflict(response, "openclaw", "OpenClaw handoff response")

    sources = (("job", job), ("event", event), ("scope", evidence_scope),
               ("installation", installation), ("ownership", ownership))
    trusted = {}
    for field in _HANDOFF_STRING_FIELDS:
        aliases = ("releaseDigest",) if field == "releaseDigest" else (field,)
        trusted[field] = _trusted_handoff_value(sources, aliases, field)
    trusted["revision"] = _trusted_handoff_revision(sources)
    trusted["receivingNumber"] = job["number"]
    for source_name, source in (("job", job), ("event", event),
                                ("scope", evidence_scope), ("ownership", ownership)):
        if isinstance(source, dict) and "receivingNumber" in source:
            _require(source["receivingNumber"] == job["number"],
                     f"{source_name} receivingNumber conflicts with the routing job number")
    _require_e164(trusted["phone"], "trusted routing job phone")
    for field in _HANDOFF_STRING_FIELDS:
        expected = trusted[field]
        actual = response.get(field)
        _require(type(actual) is str and actual == expected,
                 f"OpenClaw handoff {field} does not match the trusted routing job")
    _require(_nonempty(response.get("releaseDigest"))
             and response.get("releaseDigest") == trusted["releaseDigest"],
             "OpenClaw handoff releaseDigest is not current")
    receiving = response.get("receivingNumber")
    _require(type(receiving) is str and receiving == trusted["receivingNumber"],
             "OpenClaw handoff receivingNumber does not match the trusted routing job")
    _require_e164(receiving, "OpenClaw handoff receivingNumber")
    actual_revision = response.get("revision")
    _require(type(actual_revision) is int and not isinstance(actual_revision, bool)
             and actual_revision == trusted["revision"],
             "OpenClaw handoff revision does not match the trusted routing job")
    _require_e164(response.get("phone"), "OpenClaw handoff phone")
    return response


def _crm_section_value(inner, outer, aliases, default=_MISSING):
    found = _MISSING
    for mapping in (inner, outer):
        if not isinstance(mapping, dict):
            continue
        for key in aliases:
            if key in mapping:
                if found is not _MISSING and mapping[key] != found:
                    raise InstallationBlocked(
                        "CRM Sender Pro evidence contains conflicting field values"
                    )
                found = mapping[key]
    return default if found is _MISSING else found


def _crm_scope_field(record, aliases, default=None):
    found = _MISSING
    for key in aliases:
        if key in record:
            if found is not _MISSING and record[key] != found:
                raise InstallationBlocked(
                    "CRM Sender Pro snapshot scope contains conflicting fields"
                )
            found = record[key]
    return default if found is _MISSING else found


def _crm_trusted_subaccount(job, event, scope, installation, ownership):
    sources = (("job", job), ("event", event), ("scope", scope),
               ("installation", installation), ("ownership", ownership))
    explicit = _MISSING
    workspace = _MISSING
    company = _MISSING
    for source_name, source in sources:
        if not isinstance(source, dict):
            continue
        for key in ("subaccount", "subaccountId"):
            if key in source:
                value = source[key]
                _require(_nonempty(value),
                         f"{source_name} subaccount must be a nonempty string")
                if explicit is not _MISSING and explicit != value:
                    raise InstallationBlocked("Trusted routing scope subaccount conflicts")
                explicit = value
        if "workspaceId" in source:
            value = source["workspaceId"]
            _require(_nonempty(value), f"{source_name} workspaceId must be a nonempty string")
            if workspace is not _MISSING and workspace != value:
                raise InstallationBlocked("Trusted routing scope workspaceId conflicts")
            workspace = value
        if "companyId" in source:
            value = source["companyId"]
            _require(_nonempty(value), f"{source_name} companyId must be a nonempty string")
            if company is not _MISSING and company != value:
                raise InstallationBlocked("Trusted routing scope companyId conflicts")
            company = value
    candidates = []
    if explicit is not _MISSING:
        candidates.append(explicit)
    else:
        if workspace is not _MISSING:
            candidates.append(workspace)
        if company is not _MISSING:
            candidates.append(company)
    candidates.append(scope["locationId"])
    return candidates


def _resolve_crm_sender_pro(job, event, evidence, scope, installation,
                            ownership, permission, agents, owner, now_ms):
    section = evidence.get("crm_sender_pro")
    if not isinstance(section, dict):
        raise InstallationBlocked(_CRM_DECISION_MESSAGE)
    inner = section.get("snapshot", _MISSING)
    if inner is not _MISSING:
        if not isinstance(inner, dict):
            raise InstallationBlocked("CRM Sender Pro snapshot evidence must be a JSON object")
        inner_map = inner
    else:
        inner_map = {}
    outer_map = section
    _reject_explicit_responder_conflict(
        outer_map, "crm_sender_pro", "CRM Sender Pro evidence"
    )
    _reject_explicit_responder_conflict(
        inner_map, "crm_sender_pro", "CRM Sender Pro snapshot evidence"
    )

    legacy_decision = _crm_section_value(
        inner_map, outer_map, ("decision",), _MISSING
    )
    if legacy_decision is not _MISSING:
        _require(type(legacy_decision) is str
                 and legacy_decision in ("contact_tag", "default_ai"),
                 _CRM_DECISION_MESSAGE)
    legacy_status = _crm_section_value(
        inner_map, outer_map, ("status",), _MISSING
    )
    legacy_paused = False
    if legacy_decision is not _MISSING and legacy_status is not _MISSING:
        _require(type(legacy_status) is str and legacy_status in _AGENT_STATUSES,
                 "CRM Sender Pro status is invalid")
        legacy_paused = legacy_status != "active"

    trusted_subaccounts = _crm_trusted_subaccount(
        job, event, scope, installation, ownership
    )
    explicit_snapshot_scope = _crm_section_value(
        inner_map, outer_map, ("scope",), _MISSING
    )
    snapshot_scope_record = None
    if explicit_snapshot_scope is not _MISSING:
        if not isinstance(explicit_snapshot_scope, dict):
            raise InstallationBlocked("CRM Sender Pro snapshot scope must be a JSON object")
        snapshot_scope_record = explicit_snapshot_scope
    elif any(key in inner_map or key in outer_map for key in (
            "installation", "installationId", "location", "locationId",
            "subaccount", "subaccountId", "contact", "contactId",
            "message", "messageId", "destination", "receivingNumber")):
        snapshot_scope_record = {**outer_map, **inner_map}
    snapshot_scope_raw = None
    if snapshot_scope_record is not None:
        snapshot_scope_raw = contact_agent.ContactScope(
            installation=_crm_scope_field(
                snapshot_scope_record, ("installation", "installationId")),
            location=_crm_scope_field(
                snapshot_scope_record, ("location", "locationId")),
            subaccount=_crm_scope_field(
                snapshot_scope_record,
                ("subaccount", "subaccountId", "workspaceId", "companyId")),
            contact=_crm_scope_field(
                snapshot_scope_record, ("contact", "contactId")),
            message=_crm_scope_field(
                snapshot_scope_record, ("message", "messageId")),
            destination=_crm_scope_field(
                snapshot_scope_record,
                ("destination", "receivingNumber", "receivingLine", "number", "to")),
        )
    if snapshot_scope_raw is not None and snapshot_scope_raw.subaccount in trusted_subaccounts:
        expected_subaccount = snapshot_scope_raw.subaccount
    else:
        expected_subaccount = trusted_subaccounts[0]
    if snapshot_scope_raw is not None and snapshot_scope_raw.subaccount is None:
        snapshot_scope_raw = contact_agent.ContactScope(
            installation=snapshot_scope_raw.installation,
            location=snapshot_scope_raw.location,
            subaccount=expected_subaccount,
            contact=snapshot_scope_raw.contact,
            message=snapshot_scope_raw.message,
            destination=snapshot_scope_raw.destination,
        )
    expected_scope = contact_agent.ContactScope(
        installation=scope["installationId"],
        location=scope["locationId"],
        subaccount=expected_subaccount,
        contact=event["contactId"],
        message=event["messageId"],
        destination=event["to"],
    )
    snapshot_scope = (snapshot_scope_raw if snapshot_scope_raw is not None
                      else expected_scope)

    observed_ms = _crm_section_value(
        inner_map, outer_map, ("observed_ms", "observedAtMs"),
        evidence.get("observedAtMs"),
    )
    complete = _crm_section_value(
        inner_map, outer_map, ("complete",), True
    )
    suppressed_section = _crm_section_value(
        inner_map, outer_map, ("suppressed",), False
    )
    human_section = _crm_section_value(
        inner_map, outer_map, ("human_takeover", "humanTakeover"), False
    )
    competing_section = _crm_section_value(
        inner_map, outer_map, ("competing_responder", "competingResponder"), False
    )
    enabled_section = _crm_section_value(
        inner_map, outer_map, ("contact_ai_enabled", "contactAiEnabled"), _MISSING
    )
    if suppressed_section is not False and type(suppressed_section) is not bool:
        suppressed_section = True
    if human_section is not False and type(human_section) is not bool:
        human_section = True
    if competing_section is not False and type(competing_section) is not bool:
        competing_section = True
    if enabled_section is not _MISSING and type(enabled_section) is not bool:
        enabled_section = False
    suppressed = bool(suppressed_section or permission["suppressed"]
                      or owner == "suppressed")
    human_takeover = bool(human_section or owner == "human")
    competing_responder = bool(
        competing_section or owner not in ("none", "crm_sender_pro")
        or (owner == "none" and "activeAgentId" in ownership)
    )
    if enabled_section is _MISSING:
        contact_ai_enabled = bool(
            permission["replyPermitted"] and not permission["optOut"]
            and not permission["suppressed"]
        )
    else:
        contact_ai_enabled = bool(
            enabled_section and permission["replyPermitted"]
            and not permission["optOut"] and not permission["suppressed"]
        )

    agents_evidence = _crm_section_value(
        inner_map, outer_map, ("agents",), _MISSING
    )
    if agents_evidence is _MISSING:
        raw_agents = list(agents)
        old_style = True
    else:
        _require(isinstance(agents_evidence, (list, tuple)),
                 "CRM Sender Pro evidence agents must be a list")
        raw_agents = list(agents_evidence)
        old_style = False

    legacy_tag_id = _MISSING
    if legacy_decision == "contact_tag":
        legacy_tag_id = _crm_section_value(
            inner_map, outer_map, ("tagId", "tag_id"), _MISSING
        )
        if legacy_tag_id is not _MISSING:
            _require_nonempty(legacy_tag_id, "CRM Sender Pro contact-tag tagId")
    legacy_default_id = _MISSING
    if legacy_decision == "default_ai":
        legacy_default_id = _crm_section_value(
            inner_map, outer_map, ("defaultAiId", "default_ai_id", "defaultId", "default_id"),
            _MISSING,
        )
        _require_nonempty(legacy_default_id, "CRM Sender Pro default AI defaultAiId")

    snapshot_agents = []
    for record in raw_agents:
        if isinstance(record, dict):
            if "locationId" in record and record["locationId"] != scope["locationId"]:
                raise InstallationBlocked(
                    "CRM Sender Pro agent belongs to another location"
                )
            if "installationId" in record and record["installationId"] != scope["installationId"]:
                raise InstallationBlocked(
                    "CRM Sender Pro agent belongs to another installation"
                )
            if "responder" in record and record["responder"] != "crm_sender_pro":
                raise InstallationBlocked(
                    "CRM Sender Pro agent responder conflicts with configured responder"
                )
            subaccount = _crm_section_value(
                record, {}, ("subaccount", "subaccountId"), _MISSING
            )
            if subaccount is _MISSING:
                subaccount = expected_subaccount
            agent_id = _crm_section_value(
                record, {}, ("agentId", "agent_id", "id"), ""
            )
            tag = _crm_section_value(record, {}, ("tag",), _MISSING)
            if tag is _MISSING:
                if legacy_decision == "contact_tag" and legacy_tag_id is not _MISSING:
                    tag = legacy_tag_id
                elif legacy_decision == "default_ai" or old_style:
                    tag = "__untagged__"
                else:
                    tag = ""
            status = _crm_section_value(record, {}, ("status",), "")
        else:
            subaccount = expected_subaccount
            agent_id = ""
            tag = ""
            status = ""
        if legacy_paused:
            status = "paused"
        snapshot_agents.append(contact_agent.Agent(
            subaccount=subaccount,
            agent_id=agent_id,
            tag=tag,
            status=status,
        ))

    tags_value = _crm_section_value(inner_map, outer_map, ("tags",), _MISSING)
    if tags_value is _MISSING:
        if legacy_decision == "contact_tag":
            _require(legacy_tag_id is not _MISSING,
                     "CRM Sender Pro contact-tag mapping requires tagId")
            tags_value = (legacy_tag_id,)
        else:
            tags_value = ()
    elif isinstance(tags_value, list):
        tags_value = tuple(tags_value)

    default_value = _crm_section_value(
        inner_map, outer_map,
        ("default_id", "defaultId", "defaultAiId", "default_ai_id"),
        _MISSING,
    )
    if default_value is _MISSING:
        if legacy_decision == "default_ai":
            default_value = legacy_default_id
        else:
            default_value = None

    snapshot = contact_agent.Snapshot(
        scope=snapshot_scope,
        observed_ms=observed_ms,
        complete=complete,
        agents=tuple(snapshot_agents),
        tags=tags_value if isinstance(tags_value, tuple) else tags_value,
        default_id=default_value,
        contact_ai_enabled=contact_ai_enabled,
        suppressed=suppressed,
        human_takeover=human_takeover,
        competing_responder=competing_responder,
    )
    observation = contact_agent.inspect_contact(
        expected_scope, snapshot, now_ms=now_ms
    )

    def review(reason):
        return {"schema": RESULT_SCHEMA, "decision": "review",
                "configuredResponder": "crm_sender_pro", "reason": reason}

    def record_only(reason):
        return {"schema": RESULT_SCHEMA, "decision": "record-only",
                "configuredResponder": "crm_sender_pro", "reason": reason}

    if observation.state == "suppressed":
        return review("suppressed")
    if legacy_paused:
        return review("agent-paused")
    if observation.state != "already_managed":
        if observation.reason in ("scope", "incomplete-scope"):
            raise InstallationBlocked(
                "CRM Sender Pro snapshot scope conflicts with the trusted routing scope"
            )
        if observation.reason in ("incomplete-or-stale", "tag-data", "agent-data",
                                  "ambiguous-tags"):
            raise InstallationBlocked(
                f"CRM Sender Pro evidence was rejected: {observation.reason}"
            )
        if observation.reason == "inactive":
            return review("agent-paused")
        if observation.reason == "ownership-conflict":
            return review("ownership-conflict")
        if observation.reason == "no-default":
            raise InstallationBlocked(
                "CRM Sender Pro requires an existing active tag or default AI mapping"
            )
        raise InstallationBlocked(
            f"CRM Sender Pro evidence was rejected: {observation.reason}"
        )

    # Verify the observation's agent is exactly the trusted active agent.
    verified_records = {}
    for item in agents:
        if item["responder"] == "crm_sender_pro":
            verified_records[item["id"]] = item
    snapshot_agent_ids = {}
    for item in snapshot_agents:
        snapshot_agent_ids[item.agent_id] = item
    active_id = ownership.get("activeAgentId")
    if active_id is not None:
        any_record = next((item for item in agents if item["id"] == active_id), None)
        record = verified_records.get(active_id)
        if record is None and any_record is not None:
            raise InstallationBlocked(
                "Active agent responder conflicts with configured crm_sender_pro"
            )
        if record is None:
            snap_record = snapshot_agent_ids.get(active_id)
            if snap_record is None:
                raise InstallationBlocked(
                    "Missing verified active agent evidence for crm_sender_pro"
                )
            if snap_record.status != "active":
                return review("agent-paused")
        else:
            if _paused(record):
                return review("agent-paused")
        if observation.agent_id != active_id:
            raise InstallationBlocked(
                "CRM Sender Pro observation does not match the exact verified active agent"
            )
        return record_only("already-managed")
    active_records = []
    paused_records = []
    for record in verified_records.values():
        if _paused(record):
            paused_records.append(record)
        else:
            active_records.append(record)
    if not verified_records:
        for item in snapshot_agents:
            if item.status == "active":
                active_records.append(item)
            elif item.status == "paused":
                paused_records.append(item)
    if len(active_records) > 1:
        raise InstallationBlocked(
            "Multiple active CRM Sender Pro agent identities conflict"
        )
    if not active_records:
        if paused_records:
            return review("agent-paused")
        return review("agent-unavailable")
    verified_id = (active_records[0]["id"] if isinstance(active_records[0], dict)
                   else active_records[0].agent_id)
    if observation.agent_id != verified_id:
        raise InstallationBlocked(
            "CRM Sender Pro observation does not match the exact verified active agent"
        )
    return record_only("already-managed")


def resolve(job, event, evidence, claim=None, *, now_ms=None, callback=None,
            authenticated_readback=None):
    """Resolve one routing decision purely from validated evidence and claim."""
    if now_ms is not None and type(now_ms) is not int:
        raise InstallationBlocked("Routing clock override must be an integer millisecond timestamp")
    now = int(time.time() * 1000) if now_ms is None else now_ms
    if callback is None:
        callback = authenticated_readback

    _require(isinstance(job, dict), "Routing job must be a JSON object")
    for key in ("locationId", "installationId", "campaignId"):
        _require_nonempty(job.get(key), f"routing job {key}")
    _require(_positive_int(job.get("revision")),
             "Routing job revision must be a positive integer")
    _require_e164(job.get("number"), "routing job receiving number")

    _require(isinstance(event, dict), "Routing event must be a JSON object")
    for key in ("locationId", "contactId", "conversationId", "messageId", "to", "owner"):
        _require_nonempty(event.get(key), f"routing event {key}")
    for key in ("replyPermitted", "suppressed", "optOut"):
        _require(type(event.get(key)) is bool,
                 f"Routing event {key} must be an exact boolean")
    if "channel" in event:
        _require(event["channel"] == "SMS", "Routing event channel must be SMS")
    if "direction" in event:
        _require(event["direction"] == "inbound", "Routing event direction must be inbound")
    if "activeAgentId" in event:
        _require_nonempty(event["activeAgentId"],
                          "routing event activeAgentId must be a nonempty string")
    _require_e164(event.get("to"), "routing event receiving number")

    _require(isinstance(evidence, dict), "Responder evidence must be a JSON object")
    _exact_keys(evidence, _EVIDENCE_REQUIRED, _EVIDENCE_METADATA | _EVIDENCE_SECTIONS,
                name="Responder evidence")
    _require(type(evidence.get("schema")) is str and evidence["schema"] == EVIDENCE_SCHEMA,
             "Responder evidence schema is invalid")
    _fresh_ms(evidence.get("observedAtMs"), now, "Responder evidence observedAtMs")
    _require_nonempty(evidence.get("evidenceRef"), "responder evidence reference")
    for key in _EVIDENCE_METADATA:
        if key in evidence:
            _require(_nonempty(evidence[key]),
                     f"Responder evidence {key} must be a nonempty string")

    scope = evidence["scope"]
    _exact_keys(scope, _SCOPE_REQUIRED, _SCOPE_OPTIONAL,
                name="Responder evidence scope")
    for key in ("locationId", "installationId", "campaignId", "receivingLine", "contactId"):
        _require_nonempty(scope.get(key), f"responder evidence scope {key}")
    _require(_positive_int(scope.get("revision")),
             "Responder evidence scope revision must be a positive integer")
    _require_e164(scope.get("receivingLine"), "responder evidence receiving line")
    if "conversationId" in scope:
        _require_nonempty(scope["conversationId"],
                          "responder evidence scope conversationId")
    for key in ("companyId", "workspaceId", "messageId", "phone",
                "messageBody", "releaseDigest"):
        if key in scope:
            _require_nonempty(scope[key], f"responder evidence scope {key}")
    if "phone" in scope:
        _require_e164(scope["phone"], "responder evidence scope phone")
    if (scope["locationId"] != job["locationId"] or scope["locationId"] != event["locationId"]
            or scope["installationId"] != job["installationId"]
            or scope["campaignId"] != job["campaignId"]
            or scope["revision"] != job["revision"]
            or scope["receivingLine"] != job["number"] or scope["receivingLine"] != event["to"]
            or scope["contactId"] != event["contactId"]):
        raise InstallationBlocked("Responder evidence scope conflicts with the routing job or event")
    if "conversationId" in scope and scope["conversationId"] != event["conversationId"]:
        raise InstallationBlocked("Responder evidence scope conversation conflicts with the event")

    installation = evidence["installation"]
    _exact_keys(installation,
                frozenset(("locationId", "installationId", "conversationResponder", "evidenceRef")),
                _INSTALLATION_OPTIONAL,
                name="Responder evidence installation")
    _require_nonempty(installation.get("locationId"), "responder installation locationId")
    _require(installation["locationId"] == scope["locationId"],
             "Responder installation location conflicts with scope")
    _require_nonempty(installation.get("installationId"), "responder installation installationId")
    _require(installation["installationId"] == scope["installationId"],
             "Responder installation identity conflicts with scope")
    _require_nonempty(installation.get("evidenceRef"), "responder installation evidence reference")
    for key in ("companyId", "workspaceId"):
        if key in installation:
            _require_nonempty(installation[key],
                              f"responder installation {key} must be a nonempty string")
    # Optional company/workspace identity must agree everywhere it is present.
    # A native route decision cannot mix one tenant's job/event with another
    # tenant's evidence scope or installation record.
    for key in ("companyId", "workspaceId"):
        found = []
        for source_name, source in (("job", job), ("event", event),
                                    ("scope", scope), ("installation", installation)):
            if key in source:
                value = source[key]
                _require(_nonempty(value),
                         f"responder {key} in {source_name} must be a nonempty string")
                found.append((source_name, value))
        if found:
            first_site, first = found[0]
            for source_name, value in found[1:]:
                _require(value == first,
                         f"responder {key} conflicts between {first_site} and {source_name}")
    responder = validate_responder(installation.get("conversationResponder"))
    if any(key in evidence and key != responder for key in _EVIDENCE_SECTIONS):
        raise InstallationBlocked("Conflicting responder configuration in installation evidence")
    _reject_explicit_responder_conflict(job, responder, "Routing job")
    _reject_explicit_responder_conflict(event, responder, "Routing event")
    _reject_explicit_responder_conflict(scope, responder, "Responder evidence scope")

    ownership = evidence["ownership"]
    _exact_keys(ownership, _OWNERSHIP_REQUIRED, _OWNERSHIP_OPTIONAL,
                name="Responder evidence ownership")
    for key in ("locationId", "contactId", "conversationId", "receivingNumber"):
        _require_nonempty(ownership.get(key), f"responder ownership {key}")
    _require(ownership["locationId"] == scope["locationId"],
             "Responder ownership location conflicts with scope")
    _require(ownership["contactId"] == scope["contactId"],
             "Responder ownership contact conflicts with scope")
    _require(ownership["conversationId"] == event["conversationId"],
             "Responder ownership conversation conflicts with the event")
    _require(ownership["receivingNumber"] == scope["receivingLine"],
             "Responder ownership receiving number conflicts with scope")
    owner = ownership["owner"]
    _require(type(owner) is str and owner in _OWNERS,
             "Verified ownership owner is unknown")
    if "activeAgentId" in ownership:
        _require_nonempty(ownership["activeAgentId"], "responder ownership activeAgentId")
    if "evidenceRef" in ownership:
        _require_nonempty(ownership["evidenceRef"], "responder ownership evidence reference")
    if "observedAtMs" in ownership:
        _fresh_ms(ownership["observedAtMs"], now, "Responder ownership observedAtMs")
    _require(event["owner"] == owner,
             "Event owner conflicts with authoritative ownership evidence")
    if "activeAgentId" in event:
        _require("activeAgentId" in ownership
                 and event["activeAgentId"] == ownership["activeAgentId"],
                 "Event active agent conflicts with authoritative ownership evidence")
    if owner == "native_ghl" and not _nonempty(ownership.get("activeAgentId")):
        raise InstallationBlocked(
            "Verified native_ghl ownership requires activeAgentId evidence; "
            "a generic owner label alone is insufficient"
        )

    permission = evidence["permission"]
    _exact_keys(permission, frozenset(("replyPermitted", "suppressed", "optOut")),
                name="Responder evidence permission")
    for key in ("replyPermitted", "suppressed", "optOut"):
        _require(type(permission.get(key)) is bool,
                 f"Responder permission {key} must be an exact boolean")
        _require(permission[key] is event[key],
                 "Responder permission conflicts with the event")

    agents_raw = evidence["agents"]
    _require(type(agents_raw) is list, "Responder evidence agents must be a list")
    agents = []
    seen_ids = set()
    for item in agents_raw:
        _exact_keys(item, _AGENT_REQUIRED, _AGENT_OPTIONAL, name="Responder agent record")
        agent_id = item.get("id")
        _require_nonempty(agent_id, "responder agent id")
        _require(agent_id not in seen_ids,
                 "Duplicate responder agent identity in evidence")
        seen_ids.add(agent_id)
        for key in ("locationId", "installationId"):
            _require_nonempty(item.get(key), f"responder agent {key}")
        _require(item["locationId"] == scope["locationId"]
                 and item["installationId"] == scope["installationId"],
                 "Responder agent belongs to another location or installation")
        validate_responder(item.get("responder"))
        status = item.get("status")
        _require(type(status) is str and status in _AGENT_STATUSES,
                 "Responder agent status is invalid")
        if "mode" in item:
            mode = item["mode"]
            _require(type(mode) is str and mode in _AGENT_MODES,
                     "Responder agent mode is invalid")
        agents.append(dict(item))

    def review(reason):
        return {"schema": RESULT_SCHEMA, "decision": "review",
                "configuredResponder": responder, "reason": reason}

    def record_only(reason):
        return {"schema": RESULT_SCHEMA, "decision": "record-only",
                "configuredResponder": responder, "reason": reason}

    if responder == "crm_sender_pro":
        return _resolve_crm_sender_pro(
            job, event, evidence, scope, installation, ownership,
            permission, agents, owner, now,
        )

    if owner == "human":
        return record_only("human-owned")
    if owner == "suppressed" or permission["suppressed"]:
        return record_only("suppressed")
    if permission["optOut"]:
        return record_only("opt-out")
    if not permission["replyPermitted"]:
        return record_only("reply-not-permitted")
    if owner == "none" and "activeAgentId" in ownership:
        # Ownership "none" together with a currently assigned active agent is
        # conflicting evidence (for example a competing default bot). Never
        # route to another agent from contradictory ownership.
        return review("conflicting-active-responder")

    allowed_owner = {"native_ghl": "native_ghl", "openclaw": "openclaw",
                     "crm_sender_pro": "crm_sender_pro"}[responder]
    if owner not in ("none", allowed_owner):
        return review("conflicting-active-responder")

    target = None
    if responder == "native_ghl":
        if owner == "native_ghl":
            active_id = ownership.get("activeAgentId")
            _require_nonempty(active_id,
                              "verified native_ghl active agent identity")
            record = next((a for a in agents if a["id"] == active_id), None)
            if record is None:
                raise InstallationBlocked("Missing verified active agent evidence for native_ghl")
            if record["responder"] != "native_ghl":
                raise InstallationBlocked("Active agent responder conflicts with configured native_ghl")
            if _paused(record):
                return review("agent-paused")
            target = {"type": "native_ghl_conversation_ai", "agentId": active_id}
        else:
            native_agents = [a for a in agents if a["responder"] == "native_ghl"]
            active_agents = [a for a in native_agents if not _paused(a)]
            if not active_agents:
                if native_agents:
                    return review("agent-paused")
                raise InstallationBlocked("Verified native_ghl configuration has no available active agent identity")
            if len(active_agents) > 1:
                raise InstallationBlocked("Multiple active native Conversation AI agent identities")
            target = {"type": "native_ghl_conversation_ai",
                      "agentId": active_agents[0]["id"]}

    elif responder == "openclaw":
        section = evidence.get("openclaw")
        _require(isinstance(section, dict),
                 "Verified OpenClaw playbook evidence section is missing")
        _exact_keys(section, frozenset(("playbookRef", "hook", "status")),
                    name="OpenClaw evidence")
        for key in ("playbookRef", "hook"):
            value = section.get(key)
            _require(_nonempty(value) and len(value) <= 256 and value.isprintable(),
                     f"OpenClaw evidence {key} must be a printable nonempty string up to 256 characters")
        status = section.get("status")
        _require(type(status) is str and status in _AGENT_STATUSES,
                 "OpenClaw evidence status is invalid")
        if status != "active":
            return review("agent-paused")
        if "activeAgentId" in ownership:
            active_id = ownership["activeAgentId"]
            record = next((a for a in agents if a["id"] == active_id), None)
            if record is None:
                raise InstallationBlocked("Missing verified active agent evidence for openclaw")
            if record["responder"] != "openclaw":
                raise InstallationBlocked("Active agent responder conflicts with configured openclaw")
            if _paused(record):
                return review("agent-paused")
        if owner == "none" or "activeAgentId" not in ownership:
            openclaw_agents = [a for a in agents if a["responder"] == "openclaw"]
            active_agents = [a for a in openclaw_agents if not _paused(a)]
            if len(active_agents) > 1:
                raise InstallationBlocked("Multiple active OpenClaw agent identities conflict")
            if not active_agents:
                if openclaw_agents:
                    return review("agent-paused")
                raise InstallationBlocked(
                    "Verified OpenClaw configuration has no available active agent identity")
        target = {"type": "openclaw_skill38_playbook",
                  "playbookRef": section["playbookRef"], "hook": section["hook"]}

    if responder == "openclaw":
        _resolve_openclaw_handoff(
            job, event, scope, installation, ownership, claim, callback, now
        )
    else:
        if claim is None:
            return review("authenticated-claim-required")
        if not isinstance(claim, dict):
            raise InstallationBlocked("Routing action requires an authenticated claimed decision")
        _reject_explicit_responder_conflict(
            claim, "native_ghl", "Authenticated routing claim"
        )
        if claim.get("authenticated") is not True:
            raise InstallationBlocked("Routing action requires an authenticated claimed decision")
        if type(claim.get("decision")) is not str or claim.get("decision") != "claimed":
            raise InstallationBlocked("Routing action requires an authenticated claimed decision")

        expected_fields = {
            "locationId": scope["locationId"],
            "installationId": scope["installationId"],
            "campaignId": scope["campaignId"],
            "receivingLine": scope["receivingLine"],
            "contactId": scope["contactId"],
            "conversationId": event["conversationId"],
            "messageId": event["messageId"],
        }
        for key in _CLAIM_EXACT_FIELDS:
            expected = expected_fields[key]
            if key not in claim or type(claim[key]) is not str or claim[key] != expected:
                raise InstallationBlocked(
                    "Authenticated routing claim does not match the verified scope or event"
                )
        if ("revision" not in claim or type(claim["revision"]) is not int
                or claim["revision"] != scope["revision"]):
            raise InstallationBlocked(
                "Authenticated routing claim revision does not match the verified scope"
            )

    action = {
        "schema": ACTION_SCHEMA,
        "responder": responder,
        "locationId": scope["locationId"],
        "installationId": scope["installationId"],
        "campaignId": scope["campaignId"],
        "revision": scope["revision"],
        "receivingLine": scope["receivingLine"],
        "contactId": scope["contactId"],
        "conversationId": event["conversationId"],
        "messageId": event["messageId"],
        "target": target,
    }
    return {
        "schema": RESULT_SCHEMA,
        "decision": "route",
        "configuredResponder": responder,
        "action": action,
    }


def route_action(job, event, evidence, claim=None, *, now_ms=None, callback=None,
                 authenticated_readback=None):
    result = resolve(job, event, evidence, claim, now_ms=now_ms,
                     callback=callback, authenticated_readback=authenticated_readback)
    if (not isinstance(result, dict) or result.get("decision") != "route"
            or not isinstance(result.get("action"), dict)):
        raise InstallationBlocked("No authenticated responder route action is available")
    return result["action"]


resolve_responder = resolve
resolve_route = resolve
