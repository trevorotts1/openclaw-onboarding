"""Resolve the authenticated deployment route and compile its private guard request."""
from __future__ import annotations

import copy
import json
import re
from urllib.parse import urlsplit

from .guard_credential import unbound_guard, without_pinned_credential
from .journal import InstallationBlocked, WriteRefused, digest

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


# An end step removes the contact from its own workflow, whose id exists only after create. The approved
# graph holds this marker; the managed save writes the real id and every read-back turns it back.
THIS_WORKFLOW = "$ATS.THIS_WORKFLOW"


def workflow_values(plan, bindings, guard):
    if _is_external(plan, bindings):
        values = {"PREFIX": plan["prefix"], "LINE": plan["number"], "GUARD_URL": plan["guard"],
                  "REVISION": plan["revision"], "LOCATION_ID": plan["locationId"],
                  "CAMPAIGN_ID": plan["campaignId"],
                  "GUARD_BODY": guard_contract(plan, guard), "CONNECTION_REF": guard["connectionRef"],
                  "RESPONSE_CAMPAIGN_FIELD": guard["responseCampaignField"],
                  "RESPONSE_REVISION_FIELD": guard["responseRevisionField"],
                  "DECISION_FIELD": guard["decisionField"], "CLAIMED": "claimed", "ACTIVE": "Active"}
        if isinstance(bindings, dict) and "agentId" in bindings:
            values["AGENT_ID"] = bindings["agentId"]
        return values
    return {"PREFIX": plan["prefix"], "LINE": plan["number"], "GUARD_URL": plan["guard"],
            "REVISION": plan["revision"], "LOCATION_ID": plan["locationId"],
            "CAMPAIGN_ID": plan["campaignId"], "AGENT_ID": bindings["agentId"],
            "GUARD_BODY": guard_contract(plan, guard), "CONNECTION_REF": guard["connectionRef"],
            "RESPONSE_CAMPAIGN_FIELD": guard["responseCampaignField"],
            "RESPONSE_REVISION_FIELD": guard["responseRevisionField"],
            "DECISION_FIELD": guard["decisionField"], "CLAIMED": "claimed", "ACTIVE": "Active"}


def _is_external(plan=None, bindings=None):
    """Lazy plan helper with a key-presence fallback before plan.py lands."""
    try:
        from .plan import is_external
    except (ImportError, AttributeError):
        is_external = None
    if callable(is_external):
        return bool(is_external(plan=plan, bindings=bindings))
    return ((isinstance(plan, dict) and "conversationResponder" in plan)
            or (isinstance(bindings, dict) and "conversationResponder" in bindings))


_FORBIDDEN_KEY_PARTS = (
    "authtoken", "accesstoken", "refreshtoken", "bearertoken", "idtoken",
    "apikey", "secret", "password", "credential", "privatekey",
)
_BEARER = re.compile(r"(?i)\bbearer\s+\S+")


def _empty_value(value):
    return value in (None, "", {}, [])


def _normalized_name(name):
    return re.sub(r"[^a-z0-9]", "", name.lower()) if isinstance(name, str) else ""


def _secret_key(name):
    normalized = _normalized_name(name)
    return normalized == "token" or any(part in normalized for part in _FORBIDDEN_KEY_PARTS)


def _authorization_is_none(value):
    return (isinstance(value, dict) and set(value) == {"type", "data"}
            and isinstance(value.get("type"), str)
            and value["type"].strip().upper() == "NONE"
            and value.get("data") is None)


def _reject_header_secret(container):
    entries = []
    if isinstance(container, list):
        entries = container
    elif isinstance(container, dict):
        for name, value in container.items():
            if _normalized_name(name) == "authorization" or _secret_key(name):
                raise InstallationBlocked("External graph contains a credential header or parameter")
        entries = [{"key": name, "value": value} for name, value in container.items()]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("key", entry.get("name", entry.get("header")))
        if not isinstance(name, str):
            continue
        if (_normalized_name(name) == "authorization" or _secret_key(name)) \
                and not _empty_value(entry.get("value")):
            raise InstallationBlocked("External graph contains a credential header or parameter")


def reject_external_credentials(value):
    """Fail closed on any credential-shaped field or literal in an external graph."""
    if isinstance(value, str):
        if _BEARER.search(value):
            raise InstallationBlocked("External graph contains a literal bearer credential")
        return
    if isinstance(value, list):
        for item in value:
            reject_external_credentials(item)
        return
    if not isinstance(value, dict):
        return
    for key, item in value.items():
        normalized = _normalized_name(key)
        if normalized == "authorization":
            if not _authorization_is_none(item):
                raise InstallationBlocked("External graph contains a non-NONE credential authorization")
            continue
        if _secret_key(key):
            raise InstallationBlocked("External graph contains a credential field")
        if normalized in ("headers", "parameters"):
            _reject_header_secret(item)
        reject_external_credentials(item)


def _render_external(value, values):
    if isinstance(value, str) and value.startswith("$ATS."):
        key = value[5:]
        if key not in values:
            raise InstallationBlocked("Unknown value in the frozen external workflow graph")
        return values[key]
    if isinstance(value, dict):
        return {key: _render_external(item, values) for key, item in value.items()}
    if isinstance(value, list):
        return [_render_external(item, values) for item in value]
    return value


def _guard_body_matches(body, expected):
    if isinstance(body, str):
        try:
            return json.loads(body) == expected
        except (TypeError, ValueError):
            return False
    if not isinstance(body, dict):
        return False
    if body == expected:
        return True
    if not set(body) <= {"contentType", "rawData", "keyValueData"} or "rawData" not in body:
        return False
    if "contentType" in body and body.get("contentType") != "application/json":
        return False
    if "keyValueData" in body and body.get("keyValueData") not in ([], {}, None):
        return False
    raw = body.get("rawData")
    if isinstance(raw, dict):
        return raw == expected
    if isinstance(raw, str):
        try:
            return json.loads(raw) == expected
        except (TypeError, ValueError):
            return False
    return False


def _contains_leaf(value, needle):
    if isinstance(value, str):
        return value == needle
    if isinstance(value, dict):
        return any(_contains_leaf(item, needle) for item in value.values())
    if isinstance(value, list):
        return any(_contains_leaf(item, needle) for item in value)
    return False


def _no_duplicate_keys(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def sample_revision_as_text(attributes):
    """The guard's sample reply carries the revision as text, like the live reply and the yes/no step."""
    reply = attributes.get("webhookResponse")
    data = reply.get("data") if isinstance(reply, dict) else None
    if isinstance(data, dict) and type(data.get("revision")) is int:
        data["revision"] = str(data["revision"])


def by_meaning(role, attributes, revision_field):
    """The values the CRM screen keeps as text. Nothing else, and never authorization."""
    item = copy.deepcopy(attributes)
    if role == "guard":
        sample_revision_as_text(item)
        body = item.get("body")
        if isinstance(body, dict) and isinstance(body.get("rawData"), str):
            try:
                body["rawData"] = json.loads(body["rawData"], object_pairs_hook=_no_duplicate_keys)
            except ValueError:
                pass  # not one JSON value: stays text and fails the strict compare
    elif role == "eligible":
        for branch in item.get("branches") or []:
            for segment in branch.get("segments") or []:
                for condition in segment.get("conditions") or []:
                    if condition.get("conditionSubType") == revision_field and type(condition.get("conditionValue")) is int:
                        condition["conditionValue"] = str(condition["conditionValue"])
    return item


def _contains_leaf_excluding(value, needle, skipped=()):
    if isinstance(value, str):
        return value == needle
    if isinstance(value, dict):
        return any(key not in skipped and _contains_leaf_excluding(item, needle, skipped)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_leaf_excluding(item, needle, skipped) for item in value)
    return False


def validate_external_guard_attributes(plan, guard, attributes):
    """Validate one rendered external guard action against the frozen contract."""
    if not isinstance(attributes, dict):
        raise InstallationBlocked("The external guard attributes are malformed")
    expected_body = guard_contract(plan, guard)
    url = plan.get("guard")
    try:
        parsed = urlsplit(url)
    except (TypeError, ValueError, AttributeError):
        raise InstallationBlocked("The external guard receiver URL is malformed") from None
    if (not isinstance(url, str) or parsed.scheme != "https" or not parsed.hostname
            or parsed.path != "/v1/guard" or parsed.query or parsed.fragment
            or parsed.username or parsed.password):
        raise InstallationBlocked("The external guard must use the approved /v1/guard receiver")
    if "method" in attributes and attributes.get("method") != "POST":
        raise InstallationBlocked("The external guard must use POST")
    url_present = False
    for key in ("url", "GUARD_URL"):
        if key in attributes:
            if attributes[key] != url:
                raise InstallationBlocked("The external guard receiver URL differs from the approved route")
            url_present = True
    if not url_present:
        raise InstallationBlocked("The external guard is missing the approved receiver URL")
    body_present = False
    if "GUARD_BODY" in attributes:
        if attributes["GUARD_BODY"] != expected_body:
            raise InstallationBlocked("The external guard claim body differs from the approved contract")
        body_present = True
    if "body" in attributes:
        if not _guard_body_matches(attributes["body"], expected_body):
            raise InstallationBlocked("The external guard claim body differs from the approved contract")
        body_present = True
    if not body_present:
        raise InstallationBlocked("The external guard is missing the exact guard contract body")
    connection_ref = guard.get("connectionRef")
    if "CONNECTION_REF" in attributes and attributes["CONNECTION_REF"] != connection_ref:
        raise InstallationBlocked("The external guard connection reference changed")
    if not isinstance(connection_ref, str) or not connection_ref.strip():
        raise InstallationBlocked("The external guard lacks its managed connection reference")
    if not _contains_leaf_excluding(attributes, connection_ref,
                                    ("body", "GUARD_BODY", "rawData")):
        raise InstallationBlocked("The external guard lacks its managed connection reference")
    reject_external_credentials(attributes)
    return attributes


def verify_external_saved_graph(plan, bindings, capture, guard, definition, *, managed=True):
    """Validate the one external managed webhook guard and its direct end terminal."""
    from .plan import identity
    from .skill44 import DRIVER, TRIGGER

    if managed is not True:
        raise InstallationBlocked("External Skill 44 requires the managed workflow graph")
    if plan.get("reentry") == "pilot-every-message" and (
            plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    if not all(isinstance(item, dict) for item in (plan, bindings, capture, guard, definition)):
        raise InstallationBlocked("The external saved graph evidence is malformed")
    if (bindings.get("workflowApi", "managed") != "managed"
            or bindings.get("workflowDriver", DRIVER) != DRIVER):
        raise InstallationBlocked("External Skill 44 requires workflowApi=managed and workflowDriver=skill44-draft")
    scope = identity(plan)
    if capture.get("scope") != scope or guard.get("scope") != scope:
        raise InstallationBlocked("The external capture and guard must bind the approved scope")
    if capture.get("version") != "managed":
        raise InstallationBlocked("The external capture must come from the managed workflow capture")
    if capture.get("locationId") != scope["locationId"] or capture.get("locationId") != plan.get("locationId"):
        raise InstallationBlocked("The external capture belongs to another location")
    if "schema" in capture and capture.get("schema") != "ats.ghl.workflow-capture.v1":
        raise InstallationBlocked("The external capture schema is unsupported")
    if "offer" in capture and capture.get("offer") != plan.get("offer"):
        raise InstallationBlocked("The external capture does not bind the approved offer")
    if "driver" in capture and capture.get("driver") != DRIVER:
        raise InstallationBlocked("The external capture uses an unsupported workflow driver")
    if "terminalType" in capture and capture.get("terminalType") != "end":
        raise InstallationBlocked("The external capture terminal type is unsupported")
    nodes = capture.get("nodes")
    if (not isinstance(nodes, dict) or set(nodes) - {"guard", "end"}
            or not isinstance(nodes.get("guard"), dict)
            or ("end" in nodes and not isinstance(nodes.get("end"), dict))
            or nodes["guard"].get("type") != "custom_webhook"
            or ("end" in nodes and nodes["end"].get("type") != "end")):
        raise InstallationBlocked("External workflow requires exactly one custom_webhook guard and one end")
    guard_node_attrs = nodes["guard"].get("attributes")
    if not isinstance(guard_node_attrs, dict):
        raise InstallationBlocked("The external guard attributes are malformed")
    end_node = nodes.get("end", {"type": "end", "attributes": {}})
    end_node_attrs = end_node.get("attributes", {})
    if end_node_attrs is None:
        end_node_attrs = {}
    if not isinstance(end_node_attrs, dict):
        raise InstallationBlocked("The external end attributes are malformed")
    values = workflow_values(plan, bindings, guard)
    rendered_guard = _render_external(guard_node_attrs, values)
    validate_external_guard_attributes(plan, guard, rendered_guard)
    rendered_end = _render_external(end_node_attrs, values)
    reject_external_credentials(rendered_end)
    reject_external_credentials(definition)

    actions = definition.get("actions")
    edges = definition.get("edges")
    if not isinstance(actions, list) or len(actions) != 2 or not isinstance(edges, list):
        raise InstallationBlocked("Expected exactly one external guard and one end action")
    if any(not isinstance(action, dict) for action in actions):
        raise InstallationBlocked("Malformed external workflow action")
    ids = [action.get("id") for action in actions]
    if (any(not isinstance(item, str) or not item.strip() for item in ids)
            or any(item != item.strip() for item in ids) or len(set(ids)) != 2):
        raise InstallationBlocked("External workflow actions need unique nonempty IDs")
    guards = [action for action in actions if action.get("type") == "custom_webhook"]
    ends = [action for action in actions if action.get("type") == "end"]
    if len(guards) != 1 or len(ends) != 1:
        raise InstallationBlocked("External workflow actions must be one custom_webhook guard and one end")
    guard_action, end_action = guards[0], ends[0]
    guard_id, end_id = guard_action["id"], end_action["id"]
    if _action_metadata(guard_action) != _action_metadata(nodes["guard"]):
        raise InstallationBlocked("The saved external guard changes the authorized action type")
    if _action_metadata(end_action) != _action_metadata(end_node):
        raise InstallationBlocked("The saved external end changes the authorized action type")
    for action in actions:
        if action.get("goto") or action.get("branches"):
            raise InstallationBlocked("External actions cannot branch")
    if "next" in guard_action and guard_action.get("next") != end_id:
        raise InstallationBlocked("The external guard must link directly to the end")
    if "parentKey" in guard_action and guard_action.get("parentKey") is not None:
        raise InstallationBlocked("The external guard cannot have a parent")
    if "next" in end_action and end_action.get("next") not in (None, "", []):
        raise InstallationBlocked("The external end cannot have a successor")
    if "parentKey" in end_action and end_action.get("parentKey") != guard_id:
        raise InstallationBlocked("The external end must belong to the guard")
    if not isinstance(edges, list) or len(edges) != 1:
        raise InstallationBlocked("Expected exactly one saved external edge")
    edge = edges[0]
    if (not isinstance(edge, dict) or not set(edge) <= {"from", "to", "branch"}
            or edge.get("goto") or edge.get("branch")
            or edge.get("from") != guard_id or edge.get("to") != end_id):
        raise InstallationBlocked("The saved external guard-to-end edge is invalid")
    incoming = {edge["to"]}
    roots = [item for item in ids if item not in incoming]
    if roots != [guard_id]:
        raise InstallationBlocked("The external workflow must have the guard as its only root")
    root = guard_id
    if "targetActionId" in definition and definition.get("targetActionId") != root:
        raise InstallationBlocked("The saved trigger bypasses the external guard")
    guard_saved = guard_action.get("attributes")
    if not isinstance(guard_saved, dict) or digest(by_meaning("guard", guard_saved, None)) != digest(by_meaning("guard", rendered_guard, None)):
        raise InstallationBlocked("The saved external guard differs from the authorized capture")
    end_saved = end_action.get("attributes", {})
    if end_saved is None:
        end_saved = {}
    if not isinstance(end_saved, dict) or digest(end_saved) != digest(rendered_end):
        raise InstallationBlocked("The saved external end differs from the authorized capture")

    rendered_trigger = _render_external(TRIGGER, values)
    triggers = definition.get("triggers")
    if not isinstance(triggers, list) or len(triggers) != 1 or not isinstance(triggers[0], dict):
        raise InstallationBlocked("Expected exactly one external Customer Replied trigger")
    trigger = triggers[0]
    if (trigger.get("name") != rendered_trigger["name"]
            or trigger.get("type") != rendered_trigger["type"]
            or digest(trigger.get("conditions")) != digest(rendered_trigger["conditions"])):
        raise InstallationBlocked("The saved external trigger or exact prefix changed")
    if "targetActionId" in trigger and trigger.get("targetActionId") != root:
        raise InstallationBlocked("The saved trigger does not target the external guard")
    settings = definition.get("settings")
    if (not isinstance(settings, dict)
            or settings.get("allowReEntry") is not (plan.get("reentry") in ("repeat", "pilot-every-message"))):
        raise InstallationBlocked("The saved external re-entry rule changed")
    if "name" in definition and definition.get("name") != plan.get("name"):
        raise InstallationBlocked("The saved external workflow name changed")
    if "folderId" in definition:
        expected_folders = [source.get("workflowFolderId") for source in (capture, bindings, plan)
                            if isinstance(source, dict) and source.get("workflowFolderId") is not None]
        if expected_folders and any(definition.get("folderId") != folder for folder in expected_folders):
            raise InstallationBlocked("The saved external workflow folder changed")
    return root


def _action_metadata(node):
    """Bind the compiler's optional execution fields with their original JSON types."""
    return digest({key: node[key] for key in ("workflowsActionType", "isMarketplaceAction") if key in node})


def required_guard_bindings(guard):
    """A credential pin proves the binding, so only then may the capture omit the connection value."""
    pin = guard.get("credentialSha256")
    if pin is None:
        return {"GUARD_BODY", "GUARD_URL", "CONNECTION_REF"}
    if not (type(pin) is str and re.fullmatch(r"[0-9a-f]{64}", pin)):
        raise InstallationBlocked("The approved guard credential fingerprint must be 64 lowercase hex characters")
    return {"GUARD_BODY", "GUARD_URL"}


def require_bound_guard(load_steps, load_guard, refusal=WriteRefused, load_row=None):
    """Publish gate: the saved guard step must hold the approved credential. Anything else refuses.

    Readbacks of an already published workflow pass refusal=InstallationBlocked: no write is pending there.

    An unbound guard publishes a campaign that never replies, because the receiver rejects its calls.
    """
    try:
        steps = load_steps()
        bound = without_pinned_credential(steps, load_guard) is not steps
        row = load_row() if load_row else None
    except Exception:  # an unreadable step is not a bound one
        bound = False
    if not bound:
        raise refusal("Nothing was published by this step: the reply safety check could not be confirmed to hold "
                      "the approved saved credential, so the assistant cannot answer. In the workflow's guard step "
                      "choose Authorization, Bearer Token and the saved key, save, then run again.")
    from .skill44 import require_step_number
    require_step_number(row, refusal)


def verify_saved_graph(plan, bindings, capture, guard, definition, *, managed):
    if plan.get("reentry") == "pilot-every-message" and (plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    if _is_external(plan, bindings):
        if not managed:
            raise InstallationBlocked("External Skill 44 requires the managed workflow graph")
        return verify_external_saved_graph(plan, bindings, capture, guard, definition, managed=managed)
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
        values["THIS_WORKFLOW"] = THIS_WORKFLOW  # only this route's read-back turns a real id into it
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
        if _action_metadata(row) != _action_metadata(expected):
            raise InstallationBlocked(f"The saved {role} step changes the authorized action metadata")
        rendered = render(expected.get("attributes"), role)
        if role == "assignment" and isinstance(rendered, dict):
            if "assignedEmployeeId" in rendered and rendered["assignedEmployeeId"] != values["AGENT_ID"]:
                raise InstallationBlocked("The saved assignment action does not name the approved agent ID")
        if role == "guard" and isinstance(rendered, dict):
            guard_body = guard_contract(plan, guard)
            if (("GUARD_URL" in rendered and rendered["GUARD_URL"] != plan["guard"])
                    or ("url" in rendered and rendered["url"] != plan["guard"])
                    or ("GUARD_BODY" in rendered and rendered["GUARD_BODY"] != guard_body)
                    or ("body" in rendered and not _guard_body_matches(rendered["body"], guard_body))
                    or ("CONNECTION_REF" in rendered
                        and rendered["CONNECTION_REF"] != values["CONNECTION_REF"])
                    or ("connectionRef" in rendered
                        and rendered["connectionRef"] != values["CONNECTION_REF"])):
                raise InstallationBlocked(
                    "The saved guard action does not bind the approved guard, location and connection")
        attributes = by_meaning(role, attributes, values["RESPONSE_REVISION_FIELD"])
        rendered = by_meaning(role, rendered, values["RESPONSE_REVISION_FIELD"])
        if role == "guard":
            # The secure credential control is Builder-only: the one approved binding reads as unbound.
            attributes = unbound_guard(attributes, lambda: guard)
        allowed = digest(attributes) == digest(rendered)
        if not allowed or (role.endswith("End") and row["type"] != capture.get("terminalType")):
            raise InstallationBlocked(f"The saved {role} step differs from the authorized native control")
    triggers = definition.get("triggers")
    if (not isinstance(triggers, list) or len(triggers) != 1
            or triggers[0].get("name") != "Customer Replied"
            or triggers[0].get("type") != capture["trigger"]["type"]
            or digest(triggers[0].get("conditions")) != digest(render(capture["trigger"]["conditions"], "trigger"))
            or definition.get("settings", {}).get("allowReEntry") is not (plan["reentry"] in ("repeat", "pilot-every-message"))):
        raise InstallationBlocked("The saved customer trigger or re-entry rule changed")
    for role, required in {"trigger": {"PREFIX"}, "guard": required_guard_bindings(guard),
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
