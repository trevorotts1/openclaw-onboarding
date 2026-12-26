"""Resolve the authenticated deployment route and compile its private guard request."""
from __future__ import annotations

from .guard_credential import saved_bearer_authorization_delta
from .journal import InstallationBlocked, digest

ROUTES = {
    "agentApi": ("search", "create", "read", "update"),
    "agentActionsApi": ("list", "read", "attach", "hoursRead", "hoursCreate"),
    "workflowApi": ("catalog", "search", "validate", "create", "definition", "status"),
}


def operation_keys():
    """The exact 15 scoped operation record keys, in the connector's order."""
    return tuple(f"{route}.{name}" for route, names in ROUTES.items() for name in names)


def supported_routes(routes, scope, permission):
    if not isinstance(permission, str) or permission.startswith("setup-"):
        raise InstallationBlocked("Private setup cannot authorize CRM operations")
    if (routes.get("scope") != scope or routes.get("permissionRevision") != permission
            or not isinstance(routes.get("installationId"), str) or not routes["installationId"]
            or not isinstance(routes.get("connectionRef"), str) or not routes["connectionRef"].strip()):
        raise InstallationBlocked("The operation inventory requires the authorized client installation and connection")
    if "workflowDriver" in routes and (routes.get("workflowApi") != "managed"
                                       or routes["workflowDriver"] != "skill44-draft"):
        raise InstallationBlocked("Unsupported workflow driver or conflicting API route")
    operations = routes.get("operations")
    # All 15 scoped operation records are required, with no unapproved extras.
    if not isinstance(operations, dict) or set(operations) != set(operation_keys()):
        raise InstallationBlocked("The operation inventory must contain exactly the 15 scoped operation records")
    for route, names in ROUTES.items():
        version = routes.get(route)
        if version not in ("v3", "managed"):
            raise InstallationBlocked(f"Unsupported or unconfirmed method for {route}")
        for operation in names:
            key = f"{route}.{operation}"
            record = operations[key]
            if (not isinstance(record, dict) or record.get("method") != version
                    or not record.get("evidenceRef") or not record.get("schemaRef")
                    or record.get("permitted") is not True):
                raise InstallationBlocked(f"Current provider authorization and schema required for {key}")
    if routes["agentApi"] == "managed" and routes["agentActionsApi"] != "managed":
        raise InstallationBlocked("A managed agent requires a complete managed action and settings readback")
    return routes


def guard_contract(plan, guard):
    """Approved native merge expressions are opaque and come from this account."""
    expressions = guard.get("messageFields")
    if (guard.get("url") != plan["guard"] or guard.get("pilot") is not plan["pilot"]
            or guard.get("method") != "POST" or guard.get("credentialSource") != "managed-connection"
            or not all(isinstance(guard.get(key), str) and guard[key].strip() for key in
                       ("connectionRef", "decisionField", "responseCampaignField", "responseRevisionField"))
            or len({guard["decisionField"], guard["responseCampaignField"], guard["responseRevisionField"]}) != 3
            or guard.get("onFailure") != "stop"
            or not isinstance(expressions, dict)
            or set(expressions) != {"messageId", "contactId", "conversationId"}
            or any(not isinstance(v, str) or not v.strip() for v in expressions.values())
            or len(set(expressions.values())) != 3):
        raise InstallationBlocked("The private receiver needs a scoped managed connection and live message identity")
    return {"campaignId": plan["campaignId"], "locationId": plan["locationId"], "revision": plan["revision"],
            "to": plan["number"], "pilot": plan["pilot"], **expressions}


def workflow_values(plan, bindings, guard):
    return {"PREFIX": plan["prefix"], "LINE": plan["number"], "GUARD_URL": plan["guard"],
            "REVISION": plan["revision"], "LOCATION_ID": plan["locationId"],
            "CAMPAIGN_ID": plan["campaignId"], "AGENT_ID": bindings["agentId"],
            "GUARD_BODY": guard_contract(plan, guard), "CONNECTION_REF": guard["connectionRef"],
            "RESPONSE_CAMPAIGN_FIELD": guard["responseCampaignField"],
            "RESPONSE_REVISION_FIELD": guard["responseRevisionField"],
            "DECISION_FIELD": guard["decisionField"], "CLAIMED": "claimed", "ACTIVE": "Active"}


def verify_saved_graph(plan, bindings, capture, guard, definition, *, managed):
    if plan.get("reentry") == "pilot-every-message" and (plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    """Walk the actual saved graph from its only root. Never infer order from node names."""
    if (capture.get("openingMode") != "assignment-owned"
            or capture.get("authorizationBoundary") != "trusted-atomic-claim"
            or capture.get("guardCredentialSource") != "managed-connection"
            or not capture.get("graphEvidence") or capture.get("scope") != guard.get("scope")
            or capture.get("version") != ("managed" if managed else "v3")):
        raise InstallationBlocked("No authorized native workflow graph for this deployment")
    values = workflow_values(plan, bindings, guard)
    if managed and capture.get("driver") == "skill44-draft":
        values["ACTIVE"] = "active"
    roles = ("guard", "eligible", "attribute", "assignment", "declinedEnd", "claimedEnd")
    used = {}

    def render(value, role):
        if isinstance(value, str) and value.startswith("$ATS."):
            key = value[5:]
            if key not in values:
                raise InstallationBlocked("Unknown value in the frozen workflow graph")
            used.setdefault(role, set()).add(key)
            return values[key]
        if isinstance(value, dict):
            return {k: render(v, role) for k, v in value.items()}
        if isinstance(value, list):
            return [render(v, role) for v in value]
        return value

    actions, edges = definition.get("actions"), definition.get("edges")
    if (not isinstance(actions, list) or len(actions) != 6 or not isinstance(edges, list) or len(edges) != 5
            or set(capture.get("nodes", {})) != set(roles)):
        raise InstallationBlocked("Expected one guard, one condition, attribution, assignment and two exits")
    ids = {row.get("id") for row in actions}
    if len(ids) != 6 or any(not isinstance(i, str) or not i for i in ids):
        raise InstallationBlocked("Workflow actions need unique native IDs")
    branch = capture.get("claimedBranch")
    if not isinstance(branch, str) or not branch or branch == "no":
        raise InstallationBlocked("The captured claim branch is ambiguous")
    targets = {}
    for edge in edges:
        src, dst = edge.get("from"), edge.get("to")
        label = edge.get("branch")
        if (src not in ids or dst not in ids or (src, label) in targets or edge.get("goto")
                or set(edge) - {"from", "to", "branch"}):
            raise InstallationBlocked("Unsupported or duplicate native workflow edge")
        targets[src, label] = dst
    try:
        root, = ids - set(targets.values())
        condition = targets[root, None]
        attribution = targets[condition, branch]
        assigned = targets[attribution, None]
        order = (root, condition, attribution, assigned, targets[condition, "no"], targets[assigned, None])
    except (KeyError, ValueError):
        raise InstallationBlocked("The saved workflow cannot prove guard ordering") from None
    if set(order) != ids:
        raise InstallationBlocked("The saved workflow contains an unreachable or repeated action")
    if definition.get("targetActionId", root) != root:
        raise InstallationBlocked("The saved trigger bypasses the eligibility guard")
    indexed = {row["id"]: row for row in actions}
    for role, identifier in zip(roles, order):
        row = indexed[identifier]
        expected = capture["nodes"][role]
        attributes = row.get("attributes")
        if (not expected.get("type") or row.get("type") != expected["type"]
                or not isinstance(attributes, dict)):
            raise InstallationBlocked(f"The saved {role} step differs from the authorized native control")
        rendered = render(expected.get("attributes"), role)
        allowed = digest(attributes) == digest(rendered)
        if not allowed and role == "guard":
            # The one documented secure-credential control is Builder-only. Accept exactly
            # this guard authorization delta (validated by the existing readback contract),
            # never any other attribute change or another step.
            allowed = saved_bearer_authorization_delta(rendered, attributes)
        if not allowed or (role.endswith("End") and row["type"] != capture.get("terminalType")):
            raise InstallationBlocked(f"The saved {role} step differs from the authorized native control")
    triggers = definition.get("triggers")
    if (not isinstance(triggers, list) or len(triggers) != 1
            or triggers[0].get("name") != "Customer Replied"
            or triggers[0].get("type") != capture["trigger"]["type"]
            or digest(triggers[0].get("conditions")) != digest(render(capture["trigger"]["conditions"], "trigger"))
            or definition.get("settings", {}).get("allowReEntry") is not (plan["reentry"] in ("repeat", "pilot-every-message"))):
        raise InstallationBlocked("The saved customer trigger or re-entry rule changed")
    for role, required in {"trigger": {"PREFIX"}, "guard": {"GUARD_BODY", "GUARD_URL", "CONNECTION_REF"},
                           "eligible": {"DECISION_FIELD", "CLAIMED", "RESPONSE_CAMPAIGN_FIELD",
                                        "RESPONSE_REVISION_FIELD", "CAMPAIGN_ID", "REVISION"}, "assignment": {"AGENT_ID", "ACTIVE"}}.items():
        if not required <= used.get(role, set()):
            raise InstallationBlocked(f"The native {role} step lacks its deployment bindings")
    semantics = capture.get("semantics", {})
    for key, value in {"triggerChannel": "SMS", "triggerDirection": "inbound", "prefixFilter": "contains",
                       "allowedDecision": "claimed", "otherDecisions": "stop", "assignmentStatus": "Active",
                       "onTimeout": "stop", "guardMethod": "POST", "attribution": "silent",
                       "comparison": "equals"}.items():
        if semantics.get(key) != value:
            raise InstallationBlocked("The observed guard must fail closed and permit only an exact claim")
    return root
