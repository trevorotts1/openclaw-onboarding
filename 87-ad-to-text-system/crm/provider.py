"""Client transport adapter and documented official agent/workflow operations."""
from __future__ import annotations

from importlib import import_module
import os
import math
import uuid

from .guard_credential import without_pinned_credential
from .highlevel import ProviderRejected, native_id
from .journal import InstallationBlocked, digest
from .plan import GOALS, identity


def _is_external(plan=None, bindings=None):
    try:
        from .plan import is_external
    except ImportError:
        is_external = None
    if callable(is_external):
        return bool(is_external(plan, bindings))
    try:
        from .plan import EXTERNAL_RESPONDERS
    except ImportError:
        responders = ("openclaw", "crm_sender_pro")
    else:
        responders = tuple(EXTERNAL_RESPONDERS)
    for source in (plan, bindings):
        if isinstance(source, dict) and source.get("conversationResponder") in responders:
            return True
    return False


def managed_client(job):
    if (not job.get("permissionRevision") or os.environ.get("AD_TO_TEXT_CRM_PERMISSION_REVISION") != job["permissionRevision"]
            or not job.get("installationId") or job.get("locationId") != os.environ.get("AD_TO_TEXT_LOCATION_ID")):
        raise InstallationBlocked("Worker is outside the approved client location or permission grant")
    module = os.environ.get("AD_TO_TEXT_CRM_BRIDGE_MODULE")
    if not module:
        from .managed import connect
        client = connect(identity(job), job.get('commandRevision'))
        if client.routes["installationId"] != job["installationId"]:
            raise InstallationBlocked("The verified provider connection is bound to a different installation")
        return client
    try:
        from .routes import supported_routes
        bridge = import_module(module).connect(identity(job))
        routes = supported_routes(bridge.routes, identity(job), job["permissionRevision"])
        if routes["installationId"] != job["installationId"]:
            raise InstallationBlocked("Client connection belongs to another installation")
        return bridge
    except Exception as exc:
        raise InstallationBlocked(f"Managed CRM connection refused setup ({type(exc).__name__})") from None


def _matches(observed, expected):
    if isinstance(expected, dict):
        return isinstance(observed, dict) and all(
            key in observed and _matches(observed[key], value) for key, value in expected.items())
    if isinstance(expected, list):
        return isinstance(observed, list) and len(observed) == len(expected) and all(
            _matches(left, right) for left, right in zip(observed, expected))
    return type(observed) is type(expected) and observed == expected


def agent_matches(observed, expected):
    # The v3 read omits personality/goal/instructions when fullPrompt carries the same text
    # (live proof Dec 30, 2026: a created agent read back without those three keys).
    # Absent is allowed only beside an equal fullPrompt; present must still match.
    # isPrimary stays required: callers pass the checked_responder result, which proves it false.
    carried = ("personality", "goal", "instructions")
    if not _matches(observed, {k: v for k, v in expected.items() if k not in carried}):
        return False
    for key in carried:
        if key in expected and key in observed and not _matches(observed, {key: expected[key]}):
            return False
    if any(key in expected and key not in observed for key in carried):
        return "fullPrompt" in expected and observed.get("fullPrompt") == expected["fullPrompt"]
    return True


def validate_working_hours(hours):
    """Validate the complete v3 capture before any provider mutation."""
    required = {"enabled", "channels", "timezoneMode", "schedule",
                "continueConversations", "offHoursAutoReply", "followUp"}
    if (not isinstance(hours, dict) or set(hours) != required
            or type(hours["enabled"]) is not bool or hours["channels"] != ["SMS"]
            or hours["timezoneMode"] not in ("contact", "business")):
        raise InstallationBlocked("The approved SMS working-hours capture is incomplete")
    schedule = hours["schedule"]
    days = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    if not isinstance(schedule, dict) or set(schedule) != days:
        raise InstallationBlocked("The complete seven-day working-hours schedule is required")
    fields = {"startHour", "startMinute", "endHour", "endMinute"}
    for day in schedule.values():
        if (not isinstance(day, dict) or set(day) != {"enabled", "slots"}
                or type(day["enabled"]) is not bool or not isinstance(day["slots"], list)):
            raise InstallationBlocked("Malformed working-hours schedule")
        for slot in day["slots"]:
            if (not isinstance(slot, dict) or set(slot) != fields
                    or any(type(slot[k]) not in (int, float) or not math.isfinite(slot[k]) for k in fields)
                    or not 0 <= slot["startHour"] <= 23 or not 0 <= slot["endHour"] <= 23
                    or not 0 <= slot["startMinute"] <= 59 or not 0 <= slot["endMinute"] <= 59):
                raise InstallationBlocked("Malformed working-hours interval")
    continuation = hours["continueConversations"]
    if (not isinstance(continuation, dict) or set(continuation) != {"enabled", "inactivityTimeout"}
            or type(continuation["enabled"]) is not bool):
        raise InstallationBlocked("The working-hours continuation setting is incomplete")
    timeout = continuation["inactivityTimeout"]
    if (not isinstance(timeout, dict) or set(timeout) != {"value", "unit"}
            or type(timeout["value"]) not in (int, float) or not math.isfinite(timeout["value"])
            or timeout["unit"] not in ("minutes", "hours")
            or not (5 <= timeout["value"] <= 1440 if timeout["unit"] == "minutes"
                    else 1 <= timeout["value"] <= 24)):
        raise InstallationBlocked("The working-hours inactivity timeout is invalid")
    reply = hours["offHoursAutoReply"]
    if (not isinstance(reply, dict) or reply.get("enabled") is not False
            or type(reply.get("message")) is not str or reply.get("sendNotification", False) is not False):
        raise InstallationBlocked("The off-hours opener and notifications must remain disabled")
    follow = hours["followUp"]
    if (not isinstance(follow, dict) or set(follow) != {"enabled", "message"}
            or follow["enabled"] is not False or type(follow["message"]) is not str
            or not follow["message"].strip()):
        raise InstallationBlocked("Follow-up must be explicitly disabled with a captured inert message")
    return hours


def captured_working_hours(capture):
    if not isinstance(capture, dict):
        raise InstallationBlocked("The approved working-hours capture is unavailable")
    return validate_working_hours(capture.get("workingHours"))


def ensure_agent(api, state, plan, readiness, bridge):
    if _is_external(plan):
        raise InstallationBlocked("External conversations have no native agent")
    captured_working_hours(bridge.agent_action_capture(plan, None))
    if readiness.get("agentApi") != "v3":
        return bridge.ensure_agent(plan, state)
    body = native_agent_body(plan, readiness)
    return _create_agent(api, state, plan, readiness, bridge, body, body["name"])


def native_agent_body(plan, readiness):
    agent_name = plan.get("agentName", plan["name"])
    return {
        "name": agent_name, "mode": "off", "channels": ["SMS"], "isPrimary": False,
        "personality": plan["personality"], "goal": GOALS[plan["goal"]], "instructions": plan["prompt"],
        "fullPrompt": plan["prompt"], "autoPilotMaxMessages": 6, "sleepOnManualMessage": True,
        "sleepOnWorkflowMessage": True, "knowledgeBaseIds": readiness.get("knowledgeBaseIds", []),
    }

def _create_agent(api, state, plan, readiness, bridge, body, agent_name):
    def observe(expected_id, operation_key):
        rows = [row for row in api.search_agents() if row.get("name") == agent_name]
        if len(rows) > 1:
            raise InstallationBlocked("Multiple native agents share the campaign's exact name")
        if not rows:
            return None
        resource_id = native_id(rows[0]["id"])
        if expected_id is None and "agent" not in state.state["operations"]:
            raise InstallationBlocked("An unbound native agent already uses the campaign name")
        agent = api.request("GET", "/conversation-ai/agents/" + resource_id, version="v3")
        if "smsPrimaryId" in readiness:
            agent = bridge.checked_responder(plan, resource_id, agent, native_id(readiness["smsPrimaryId"]))
        expected = dict(body)
        if "agent-arm" in state.state["operations"] and agent.get("mode") == "auto-pilot":
            expected["mode"] = "auto-pilot"
        if agent.get("id") != resource_id or agent.get("locationId", api.location) != api.location or not agent_matches(agent, expected):
            raise InstallationBlocked("Native agent does not match the frozen approved translation")
        return {"id": resource_id}

    def write(_key):
        if "smsPrimaryId" in readiness:
            if bridge.sms_primary(plan) != native_id(readiness["smsPrimaryId"]):
                raise InstallationBlocked("The native SMS primary changed before responder creation")
        elif not api.search_agents():
            raise InstallationBlocked("The provider may make the first agent primary; select the native control that keeps it non-primary")
        return native_id(api.request("POST", "/conversation-ai/agents", version="v3", body=body).get("id"))

    intent = {"agent": body, "smsPrimaryId": readiness["smsPrimaryId"]} if "smsPrimaryId" in readiness else body
    agent_id = state.apply("agent", intent, write, observe, ())["id"]
    if readiness.get("agentActionsApi") == "v3":
        return attach_agent_actions(api, state, plan, agent_id, readiness, bridge)
    return bridge.ensure_agent_actions(plan, agent_id, state)


def attach_agent_actions(api, state, plan, agent_id, readiness, bridge):
    capture = bridge.agent_action_capture(plan, agent_id)
    hours = captured_working_hours(capture)
    receipt = capture.get("translationReceipt")
    if (capture.get("schema") != "ats.ghl.actions-capture.v1"
            or capture.get("locationId") != api.location or capture.get("revision") != plan["revision"]
            or capture.get("goal") != plan["goal"]
            or type(receipt) is not str or not receipt.strip()):
        raise InstallationBlocked("The approved Skill 38 action capture is unavailable for this deployment")
    hours_endpoint = f"/conversation-ai/agents/{agent_id}/working-hours"

    def observe_hours(_id, _key):
        try:
            raw = api.request("GET", hours_endpoint)
        except ProviderRejected as exc:
            if exc.status == 404:
                return None
            raise
        if raw.get("success") is not True or not _matches(raw.get("data"), hours):
            raise InstallationBlocked("Native agent has different working hours; preserve them for review")
        return {"id": agent_id}

    # Reject an existing mismatched or enabled follow-up before writing actions.
    observe_hours(None, None)
    specs = capture.get("actions")
    goal_actions = {"book": "appointmentBooking", "qualify": "updateContactField",
                    "guide": "triggerWorkflow", "close": "triggerWorkflow"}
    required = {"stopBot", "humanHandOver"}
    if plan["goal"] != "guide" or readiness.get("guidanceNeedsNativeAction") is True:
        required.add(goal_actions[plan["goal"]])
    if not isinstance(specs, list) or any(not isinstance(row, dict) for row in specs):
        raise InstallationBlocked("Malformed Skill 38 native action capture")
    if len(specs) != len(required) or {row.get("type") for row in specs} != required:
        raise InstallationBlocked("Native action capture differs from the goal, stop and handoff contract")
    if bridge.validate_agent_actions(plan, readiness, specs) is not True:
        raise InstallationBlocked("Native action calendar, handoff and field bindings were not independently validated")
    endpoint = f"/conversation-ai/agents/{agent_id}/actions"

    def inventory():
        raw = api.request("GET", endpoint)
        if raw.get("success") is not True or not isinstance(raw.get("data"), list):
            raise InstallationBlocked("Native agent action inventory is unavailable")
        return raw["data"]

    names = set()
    for spec in specs:
        name = spec.get("name")
        if (set(spec) != {"name", "type", "details"} or not isinstance(name, str)
                or not name.startswith("ZHC ATS ") or not 3 <= len(name) <= 50 or name in names
                or not isinstance(spec["details"], dict)):
            raise InstallationBlocked("Native action requires a unique scoped name and captured provider payload")
        names.add(name)

        def observe(expected_id, _key):
            rows = [row for row in inventory() if row.get("name") == name]
            if len(rows) > 1:
                raise InstallationBlocked("Native action inventory contains matching duplicates")
            if not rows:
                return None
            action_id = native_id(rows[0].get("id"))
            raw = api.request("GET", f"{endpoint}/{action_id}")
            action = raw.get("data", {})
            if (raw.get("success") is not True or not isinstance(action, dict)
                    or action.get("agentId", agent_id) != agent_id
                    or action.get("locationId", api.location) != api.location
                    or action.get("id") != action_id or not _matches(action, spec)):
                raise InstallationBlocked("Native action configuration differs from the approved capture")
            return {"id": action_id}

        def write(_key):
            raw = api.request("POST", endpoint, body=spec, version="v3")
            if raw.get("success") is not True:
                raise InstallationBlocked("Native action could not be confirmed")
            return native_id(raw.get("data", {}).get("id"))

        state.apply("agent-action:" + name, {"agentId": agent_id, **spec}, write, observe, ())
    after = inventory()
    if len(after) != len(names) or {row.get("name") for row in after} != names:
        raise InstallationBlocked("Native agent contains unexpected actions")
    def write_hours(_key):
        raw = api.request("POST", hours_endpoint, body=hours)
        if raw.get("success") is not True:
            raise InstallationBlocked("Native working-hours create was not confirmed")
        return agent_id

    state.apply("agent-working-hours", {"agentId": agent_id, "settings": hours}, write_hours,
                observe_hours, (), agent_id)
    settings = bridge.agent_settings(plan, agent_id)
    if (not isinstance(settings, dict) or settings.get("runtime") != "native_ghl"
            or settings.get("workingHoursVerified") is not True or settings.get("nonPrimary") is not True):
        raise InstallationBlocked("Agent settings lack native runtime and working hours evidence")
    return {"id": agent_id, "runtime": "native_ghl", "mode": settings.get("mode"), "nonPrimary": True,
            "translationReceipt": capture["translationReceipt"]}


def compile_workflow(plan, bindings, capture, catalog):
    if _is_external(plan, bindings):
        raise InstallationBlocked("External conversations require the managed Skill 44 workflow driver")
    if plan.get("reentry") == "pilot-every-message" and (plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    """Use a reviewed provider capture for every semantic node and branch."""
    if (capture.get("schema") != "ats.ghl.workflow-capture.v1" or capture.get("version") != "v3"
            or capture.get("locationId") != plan["locationId"]
            or capture.get("openingMode") != "assignment-owned"
            or capture.get("authorizationBoundary") != "trusted-atomic-claim"
            or capture.get("guardCredentialSource") != "managed-connection"
            or capture.get("graphEvidence") is None):
        raise InstallationBlocked("The location lacks a captured guarded Conversation AI workflow route")
    expected_roles = ("guard", "eligible", "attribute", "assignment", "declinedEnd", "claimedEnd")
    nodes = capture.get("nodes", {})
    if set(nodes) != set(expected_roles):
        raise InstallationBlocked("Capture must supply guard, eligibility branch, silent attribution, assignment and both explicit exits")
    trigger = capture.get("trigger", {})
    semantics = capture.get("semantics", {})
    from .routes import required_guard_bindings, workflow_values
    dynamic = workflow_values(plan, bindings, capture["guardBinding"])
    used = {}

    def substitute(value, role):
        if isinstance(value, str) and value.startswith("$ATS."):
            key = value[5:]
            if key not in dynamic:
                raise InstallationBlocked("Unknown frozen workflow template value")
            used.setdefault(role, set()).add(key)
            return dynamic[key]
        if isinstance(value, list):
            return [substitute(item, role) for item in value]
        if isinstance(value, dict):
            return {key: substitute(item, role) for key, item in value.items()}
        return value

    doc_trigger = catalog.get(("trigger", trigger.get("type")), {})
    if (doc_trigger.get("name") != "Customer Replied" or doc_trigger.get("availability", {}).get("canAdd") is False
            or not trigger.get("conditions") or semantics.get("triggerChannel") != "SMS"
            or semantics.get("triggerDirection") != "inbound" or semantics.get("prefixFilter") != "contains"):
        raise InstallationBlocked("The captured Customer Replied trigger does not enforce SMS and prefix")
    record = {"type": trigger["type"], "name": "Customer Replied",
              "conditions": substitute(trigger["conditions"], "trigger")}
    if "PREFIX" not in used.get("trigger", set()):
        raise InstallationBlocked("The Customer Replied filter is missing the exact reserved prefix")
    ids = {role: str(uuid.uuid5(uuid.NAMESPACE_URL, digest([plan["campaignId"], plan["revision"], role])))
           for role in expected_roles}
    actions = []
    required_schema_keys = {*expected_roles, "trigger"}
    if set(capture.get("catalogDigests", {})) != required_schema_keys:
        raise InstallationBlocked("Workflow capture is missing catalog fingerprints")
    if capture["catalogDigests"]["trigger"] != digest(doc_trigger):
        raise InstallationBlocked("The Customer Replied provider schema has changed")
    for role in expected_roles:
        node = nodes[role]
        observed = catalog.get(("action", node.get("type")), {})
        if (not observed or observed.get("availability", {}).get("canAdd") is False
                or capture["catalogDigests"][role] != digest(observed)
                or not isinstance(node.get("attributes"), dict)):
            raise InstallationBlocked(f"Missing or stale provider step schema for {role}")
        if role == "assignment" and observed.get("name") != "Update Conversation AI Bot and Status":
            raise InstallationBlocked("The final native step is missing exact bot assignment")
        action = {key: node[key] for key in ("type", "workflowsActionType", "isMarketplaceAction") if key in node}
        actions.append({**action, "id": ids[role], "attributes": substitute(node["attributes"], role)})
    if (not required_guard_bindings(capture["guardBinding"]) <= used.get("guard", set())
            or "AGENT_ID" not in used.get("assignment", set()) or semantics.get("allowedDecision") != "claimed"
            or semantics.get("assignmentStatus") != "Active" or semantics.get("otherDecisions") != "stop"):
        raise InstallationBlocked("Workflow cannot prove the eligibility claim precedes native activation")
    branch = capture.get("claimedBranch")
    if not isinstance(branch, str) or not branch or branch == "no":
        raise InstallationBlocked("The captured claimed branch is missing")
    if nodes["declinedEnd"].get("type") != nodes["claimedEnd"].get("type"):
        raise InstallationBlocked("Expected the same captured terminal action on both branches")
    edges = [
        {"from": ids["guard"], "to": ids["eligible"]},
        {"from": ids["eligible"], "to": ids["attribute"], "branch": branch},
        {"from": ids["eligible"], "to": ids["declinedEnd"], "branch": "no"},
        {"from": ids["attribute"], "to": ids["assignment"]},
        {"from": ids["assignment"], "to": ids["claimedEnd"]},
    ]
    graph = {"name": plan["name"], "folderName": plan["folder"], "createFolderIfMissing": True,
            "triggers": [record], "actions": actions, "edges": edges,
            "settings": {"allowReEntry": plan["reentry"] in ("repeat", "pilot-every-message"), "allowMultipleOpportunities": False,
                         "isConversationsMarkAsRead": False, "stopOnResponse": False}}

    from .routes import verify_saved_graph
    verify_saved_graph(plan, bindings, capture, capture["guardBinding"], graph, managed=False)
    return graph


def approved_form(definition, client):
    """A CRM readback with the one approved screen credential read as unbound."""
    if client is None or not isinstance(definition.get("actions"), list):
        return definition
    return dict(definition, actions=without_pinned_credential(
        definition["actions"], lambda: client._section("guard")))


def workflow_digest(definition, client=None):
    """Digest of the approved graph. Pass the client when the definition is a CRM readback."""
    definition = approved_form(definition, client)
    return digest({key: value for key, value in definition.items() if key != "version"})


def ensure_workflow(api, state, plan, bindings, readiness, bridge):
    if readiness.get("workflowApi") != "v3":
        return bridge.ensure_guarded_workflow(plan, bindings, state)
    if _is_external(plan, bindings):
        raise InstallationBlocked("External conversations require the managed Skill 44 workflow driver")
    catalog = api.workflow_catalog()
    capture = bridge.workflow_capture(plan, bindings)
    graph = compile_workflow(plan, bindings, capture, catalog)

    def definition_for(key):
        return {**graph, "source": {"system": "ad-to-text", "workflowId": key}}

    def observe(expected_id, operation_key):
        # Exact search is separately scoped by the provider to the location.
        inventory = api.workflow("POST", "/workflows/search", {
            "filters": [{"field": "name", "operator": "eq", "value": plan["name"]}], "limit": 2,
        })
        rows = inventory.get("workflows")
        if (not isinstance(rows, list) or inventory.get("total") != len(rows) or len(rows) > 1
                or inventory.get("count") != len(rows) or inventory.get("searchAfter")):
            raise InstallationBlocked("Workflow name inventory is ambiguous or incomplete")
        if not rows:
            return None
        if expected_id is None and "workflow" not in state.state["operations"]:
            raise InstallationBlocked("A workflow with this name exists without a matching installation intent")
        workflow_id = native_id(rows[0].get("id") or rows[0].get("workflowId"))
        definition = api.workflow_definition(workflow_id)
        if (definition["status"] != "draft" and "workflow-published" not in state.state["operations"]):
            raise InstallationBlocked("Unexpected active workflow before authorization")
        if (rows[0].get("name") != plan["name"]
                or rows[0].get("locationId", api.location) != api.location
                or definition.get("locationId", api.location) != api.location
                or definition.get("warnings")):
            raise InstallationBlocked("Workflow readback has an unexpected name or provider warnings")
        expected = definition_for(operation_key)
        expected.pop("createFolderIfMissing")
        if not _matches(approved_form(definition["definition"], bridge), expected):
            raise InstallationBlocked("Workflow graph readback differs from the approved captured branch")
        folder_id = native_id(rows[0].get("folderId"))
        if bridge.workflow_folder(plan, folder_id) is not True:
            raise InstallationBlocked("Workflow folder was not independently reopened")
        return {"id": workflow_id, "workflowFolderId": folder_id,
                "workflowDigest": workflow_digest(definition["definition"], bridge)}

    def write(operation_key):
        definition = definition_for(operation_key)
        result = api.workflow("POST", "/workflows/definition/validate", definition)
        if result.get("valid") is not True or result.get("errors") or result.get("warnings"):
            raise InstallationBlocked("Convert and Flow Go High Level did not accept the complete guarded workflow definition")
        saved = api.workflow("POST", "/workflows", definition)
        if saved.get("status") != "draft":
            raise InstallationBlocked("Workflow creation did not return a confirmed draft")
        return native_id(saved.get("workflowId"))

    return state.apply("workflow", graph, write, observe, ("workflowFolderId", "workflowDigest"))
