"""Read the exact active or inactive responder before releasing traffic."""
from __future__ import annotations

from .captured import run_capture
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .provider import native_agent_body, _matches


def check_actions(client, plan, readiness):
    capture = client.agent_action_capture(plan, None)
    actions = capture.get("actions")
    if (capture.get("schema") != "ats.ghl.actions-capture.v1"
            or capture.get("locationId") != client.location or capture.get("revision") != plan["revision"]
            or capture.get("goal") != plan["goal"] or not capture.get("translationReceipt")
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
    hours = capture.get("workingHours")
    if (not isinstance(hours, dict) or hours.get("channels") != ["SMS"]
            or hours.get("offHoursAutoReply", {}).get("enabled") is not False):
        raise InstallationBlocked("Working hours cannot introduce another opener")
    return capture


def verify_agent(client, plan, bindings, readiness, *, armed):
    identifier = native_id(bindings["agentId"])
    capture = check_actions(client, plan, readiness)
    if bindings["translationReceipt"] != capture["translationReceipt"]:
        raise InstallationBlocked("The agent translation has changed")
    expected = native_agent_body(plan, readiness)
    if armed:
        expected["mode"] = "auto-pilot"
    if client.routes["agentApi"] == "v3":
        _, agent = client._agent(bindings)
        if not _matches(agent, expected):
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
    snapshot = client._section("rollbackSnapshot")
    expected = {k: bindings[k] for k in ("funnelFolderId", "funnelId", "stepId", "pageId",
                "agentId", "workflowId", "mediaFolderId", "workflowFolderId", "url",
                "workflowDigest", "pageContentDigest", "skill44Receipt", "translationReceipt")}
    if (snapshot.get("scope") != client.scope or snapshot.get("commandRevision") != plan["commandRevision"]
            or not snapshot.get("evidenceRef") or snapshot.get("bindings") != expected
            or snapshot.get("sourceRunId") != plan.get("sourceRunId") or not plan.get("sourceRunId")):
        raise InstallationBlocked("The paused restore target must match the last verified Command Center deployment")
    return expected
