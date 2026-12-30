"""Read the exact active or inactive responder before releasing traffic."""
from __future__ import annotations

import re

from .captured import run_capture
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .plan import CLOSING_MESSAGE, STOP_TRIGGER
from .provider import agent_matches, native_agent_body, _matches, captured_working_hours


_RESPONDER_SCOPE_FIELDS = ("origin", "tenantId", "companyId", "installationId",
                           "workspaceId", "locationId")
_RESPONDER_BINDING_SCHEMA = "ats.responder-binding.v1"
_RESPONDER_BINDING_KEYS = frozenset(("schema", "scope", "conversationResponder"))
_HEX64 = re.compile(r"[0-9a-f]{64}")
_AGENT_BINDING_KEYS = ("agentId", "agentName", "translationReceipt")
_EXTERNAL_BINDING_DIGEST_FIELDS = (
    "funnelId", "funnelFolderId", "pageId", "stepId", "conversationResponder",
    "responderDigest", "workflowId", "url", "pageContentDigest", "workflowDigest",
    "skill44Receipt", "workflowApi", "workflowDriver",
)
_ROLLBACK_BINDING_FIELDS = (
    "funnelFolderId", "funnelId", "stepId", "pageId", "workflowId",
    "mediaFolderId", "workflowFolderId", "url", "workflowDigest",
    "pageContentDigest", "skill44Receipt", "conversationResponder", "responderDigest",
)
_ROLLBACK_CORE_FIELDS = (
    "funnelFolderId", "funnelId", "stepId", "pageId", "workflowId", "url",
    "workflowDigest", "pageContentDigest", "skill44Receipt", "conversationResponder",
    "responderDigest",
)


def _responder_names():
    try:
        from .plan import EXTERNAL_RESPONDERS
    except ImportError:
        return ("openclaw", "crm_sender_pro")
    return tuple(EXTERNAL_RESPONDERS)


def _is_external(plan, bindings=None):
    try:
        from .plan import is_external
    except ImportError:
        is_external = None
    if is_external is not None:
        return bool(is_external(plan, bindings))
    names = _responder_names()
    for source in (plan, bindings):
        if isinstance(source, dict) and source.get("conversationResponder") in names:
            return True
    return False


def _valid_digest(value):
    return type(value) is str and _HEX64.fullmatch(value) is not None


def _validate_responder_record(record, responder=None, responder_digest=None):
    if not isinstance(record, dict) or set(record) != _RESPONDER_BINDING_KEYS:
        raise InstallationBlocked("The verified responder binding record is incomplete")
    if record.get("schema") != _RESPONDER_BINDING_SCHEMA:
        raise InstallationBlocked("The verified responder binding schema is invalid")
    scope = record.get("scope")
    if (not isinstance(scope, dict)
            or set(scope) != set(_RESPONDER_SCOPE_FIELDS)):
        raise InstallationBlocked("The verified responder binding scope fields differ")
    if any(type(scope[field]) is not str or not scope[field]
           or scope[field].strip() != scope[field] for field in _RESPONDER_SCOPE_FIELDS):
        raise InstallationBlocked("The verified responder binding scope is malformed")
    names = _responder_names()
    actual = record.get("conversationResponder")
    if type(actual) is not str or actual not in names:
        raise InstallationBlocked("The verified responder binding names an unsupported responder")
    if responder is not None and actual != responder:
        raise InstallationBlocked("The verified responder binding conflicts with the approved responder")
    if responder_digest is not None:
        if not _valid_digest(responder_digest) or digest(record) != responder_digest:
            raise InstallationBlocked("The verified responder binding digest does not match")
    return record


def _validate_external_fields(plan, bindings=None, *, readiness=None):
    names = _responder_names()
    plan_dict = plan if isinstance(plan, dict) else {}
    for key in _AGENT_BINDING_KEYS:
        if key in plan_dict:
            raise InstallationBlocked(
                "External plan must omit native agent and translation fields")
    if "conversationResponder" in plan_dict:
        plan_responder = plan_dict.get("conversationResponder")
        if type(plan_responder) is not str or plan_responder not in names:
            raise InstallationBlocked("External plan names an unsupported conversation responder")
    else:
        plan_responder = None
    plan_binding = plan_dict.get("responderBinding")
    if "responderDigest" in plan_dict:
        plan_digest = plan_dict.get("responderDigest")
        if not _valid_digest(plan_digest):
            raise InstallationBlocked("External plan responder digest is invalid")
    else:
        plan_digest = None
    target_responder = plan_responder
    target_digest = plan_digest

    if bindings is not None:
        if not isinstance(bindings, dict):
            raise InstallationBlocked("External deployment bindings are missing")
        for key in _AGENT_BINDING_KEYS:
            if key in bindings:
                raise InstallationBlocked(
                    "External deployment bindings must omit native agent and translation fields")
        responder = bindings.get("conversationResponder")
        if type(responder) is not str or responder not in names:
            raise InstallationBlocked("External bindings name an unsupported conversation responder")
        if plan_responder is not None and responder != plan_responder:
            raise InstallationBlocked("External responder differs from the frozen plan")
        responder_digest = bindings.get("responderDigest")
        if not _valid_digest(responder_digest):
            raise InstallationBlocked("External bindings require a valid responder digest")
        if plan_digest is not None and responder_digest != plan_digest:
            raise InstallationBlocked("External responder digest differs from the frozen plan")
        if target_responder is None:
            target_responder = responder
        if target_digest is None:
            target_digest = responder_digest
        if "bindingDigest" in bindings and all(
                key in bindings for key in _EXTERNAL_BINDING_DIGEST_FIELDS):
            from .plan import external_binding_digest
            if bindings["bindingDigest"] != external_binding_digest(bindings):
                raise InstallationBlocked("External binding digest does not match the approved deployment")

    if plan_binding is not None:
        if isinstance(plan_binding, str):
            if not _valid_digest(plan_binding) or (
                    plan_digest is not None and plan_binding != plan_digest):
                raise InstallationBlocked("External plan responder binding differs from the responder digest")
        else:
            _validate_responder_record(plan_binding, responder=target_responder,
                                       responder_digest=plan_digest)

    if isinstance(readiness, dict) and readiness.get("responderBinding") is not None:
        observed = readiness["responderBinding"]
        if isinstance(observed, str):
            if not _valid_digest(observed):
                raise InstallationBlocked("Certification responder binding evidence is malformed")
            if isinstance(plan_binding, dict):
                if observed != digest(plan_binding):
                    raise InstallationBlocked("Certification responder binding differs from the frozen plan")
            elif isinstance(plan_binding, str):
                if observed != plan_binding:
                    raise InstallationBlocked("Certification responder binding differs from the frozen plan")
            elif target_digest is not None and observed != target_digest:
                raise InstallationBlocked("Certification responder binding differs from the responder digest")
        elif (isinstance(observed, dict)
              and set(observed) == {"conversationResponder", "responderDigest"}):
            # managed.preflight may report the compact verified responder evidence
            # when the frozen plan predates responderBinding.
            if (observed.get("conversationResponder") != target_responder
                    or not _valid_digest(observed.get("responderDigest"))
                    or (target_digest is not None
                        and observed.get("responderDigest") != target_digest)):
                raise InstallationBlocked(
                    "Certification responder binding differs from the responder digest")
        else:
            _validate_responder_record(observed, responder=target_responder,
                                       responder_digest=target_digest)
            if isinstance(plan_binding, dict) and observed != plan_binding:
                raise InstallationBlocked("Certification responder binding differs from the frozen plan")
            if isinstance(plan_binding, str) and digest(observed) != plan_binding:
                raise InstallationBlocked("Certification responder binding differs from the frozen plan")
    return target_responder, target_digest


def check_actions(client, plan, readiness):
    if _is_external(plan):
        _validate_external_fields(plan, None, readiness=readiness)
        return None
    capture = client.agent_action_capture(plan, None)
    captured_working_hours(capture)
    actions = capture.get("actions")
    receipt = capture.get("translationReceipt")
    if (capture.get("schema") != "ats.ghl.actions-capture.v1"
            or capture.get("locationId") != client.location or capture.get("revision") != plan["revision"]
            or capture.get("goal") != plan["goal"]
            or type(receipt) is not str or not receipt.strip()
            or capture.get("promptDigest") != digest(plan["prompt"])
            or not capture.get("playbookRef") or not capture.get("buildPromptRef")
            or not isinstance(actions, list) or not all(isinstance(a, dict) for a in actions)
            or not client.validate_agent_actions(plan, readiness, actions)):
        raise InstallationBlocked("Skill 38 must bind the exact prompt, playbook, human owners and approved actions")
    required = {"stopBot", "humanHandOver"}
    if plan["goal"] != "guide" or readiness.get("guidanceNeedsNativeAction"):
        required.add({"book": "appointmentBooking", "qualify": "updateContactField",
                      "guide": "triggerWorkflow", "close": "triggerWorkflow"}[plan["goal"]])
    if (len(actions) != len(required) or {a.get("type") for a in actions} != required
            or len({a.get("name") for a in actions}) != len(actions)
            or any(not isinstance(a.get("details"), dict) or not a["details"] for a in actions)):
        raise InstallationBlocked("The approved Skill 38 action set is incomplete or contains an extra writer")
    stop = next(a["details"] for a in actions if a["type"] == "stopBot")
    if (stop.get("enabled") is not True or stop.get("reactivateEnabled") is True
            or stop.get("finalMessage") != CLOSING_MESSAGE
            or stop.get("stopBotTriggerCondition") != STOP_TRIGGER):
        raise InstallationBlocked(
            f'The stop action must be enabled and never reactivate, with the closing message "{CLOSING_MESSAGE}" and the trigger "{STOP_TRIGGER}"')
    return capture


def verify_agent(client, plan, bindings, readiness, *, armed):
    if _is_external(plan, bindings):
        if not isinstance(bindings, dict):
            raise InstallationBlocked("External deployment bindings are missing")
        _validate_external_fields(plan, bindings, readiness=readiness)
        from .plan import validate_external_bindings
        validate_external_bindings(bindings, plan, complete=True)
        return None
    identifier = native_id(bindings["agentId"])
    capture = check_actions(client, plan, readiness)
    if bindings["translationReceipt"] != capture["translationReceipt"]:
        raise InstallationBlocked("The agent translation has changed")
    expected = native_agent_body(plan, readiness)
    if armed:
        expected["mode"] = "auto-pilot"
    if client.routes["agentApi"] == "v3":
        _, agent = client._agent(bindings)
        if not agent_matches(agent, expected):
            raise InstallationBlocked("Native agent settings no longer match the approved playbook")
    if client.routes["agentActionsApi"] == "managed":
        current = run_capture(client, "agent-arm" if armed else "agent-actions", plan, bindings)
        if (not current or current.get("id") != identifier or not _matches(current.get("settings"), expected)
                or current.get("runtime") != "native_ghl"
                or current.get("translationReceipt") != bindings["translationReceipt"]
                or not _matches(current.get("workingHours"), capture["workingHours"])
                or not _matches(current.get("actions"), capture["actions"])):
            raise InstallationBlocked("Reopen the complete native responder, hours and actions before activation")
        return
    settings = client.agent_settings(plan, identifier)
    if (settings.get("workingHoursVerified") is not True or settings.get("mode") != expected["mode"]
            or settings.get("nonPrimary") is not True):
        raise InstallationBlocked("Native working hours or assigned agent mode differs")
    path = f"/conversation-ai/agents/{identifier}/actions"
    listing = client.api.request("GET", path)
    inventory = listing.get("data")
    if (listing.get("success") is not True or not isinstance(inventory, list)
            or len(inventory) != len(capture["actions"])):
        raise InstallationBlocked("Unexpected action inventory on the scoped native responder")
    for action in capture["actions"]:
        rows = [row for row in inventory if row.get("name") == action.get("name")]
        if len(rows) != 1:
            raise InstallationBlocked("A native action was removed or duplicated")
        action_id = native_id(rows[0].get("id"))
        raw = client.api.request("GET", path + "/" + action_id)
        record = raw.get("data", {})
        if (raw.get("success") is not True or record.get("id") != action_id
                or record.get("agentId", identifier) != identifier
                or record.get("locationId", client.location) != client.location
                or not _matches(record, action)):
            raise InstallationBlocked("Native action readback no longer matches the approved references")


def rollback_target(client, plan, bindings):
    if _is_external(plan, bindings):
        if not isinstance(bindings, dict):
            raise InstallationBlocked("External deployment bindings are missing")
        _validate_external_fields(plan, bindings)
        from .plan import validate_external_bindings
        validate_external_bindings(bindings, plan, complete=True)
        if any(key in bindings for key in _AGENT_BINDING_KEYS):
            raise InstallationBlocked(
                "External deployment bindings must omit native agent and translation fields")
        expected = {key: bindings[key] for key in _ROLLBACK_BINDING_FIELDS if key in bindings}
        if any(key not in expected for key in _ROLLBACK_CORE_FIELDS):
            raise InstallationBlocked("External restore bindings are incomplete")
        snapshot = client._section("rollbackSnapshot")
        if (snapshot.get("scope") != client.scope or snapshot.get("commandRevision") != plan["commandRevision"]
                or not snapshot.get("evidenceRef") or snapshot.get("bindings") != expected
                or snapshot.get("sourceRunId") != plan.get("sourceRunId") or not plan.get("sourceRunId")):
            raise InstallationBlocked("The paused restore target must match the last verified Command Center deployment")
        return expected
    snapshot = client._section("rollbackSnapshot")
    expected = {k: bindings[k] for k in ("funnelFolderId", "funnelId", "stepId", "pageId",
                "agentId", "workflowId", "mediaFolderId", "workflowFolderId", "url",
                "workflowDigest", "pageContentDigest", "skill44Receipt", "translationReceipt")}
    if (snapshot.get("scope") != client.scope or snapshot.get("commandRevision") != plan["commandRevision"]
            or not snapshot.get("evidenceRef") or snapshot.get("bindings") != expected
            or snapshot.get("sourceRunId") != plan.get("sourceRunId") or not plan.get("sourceRunId")):
        raise InstallationBlocked("The paused restore target must match the last verified Command Center deployment")
    return expected
