"""Managed Skill 44 draft writer and independent native workflow + trigger reader.

Only a newly allocated draft in the current fenced journal can receive steps.
The example is a schema reference, never an installation or a bot selection.
"""
from __future__ import annotations

import copy
import os
import json
import re
from pathlib import Path
import sys
import time
from importlib.util import module_from_spec, spec_from_file_location
from urllib.parse import quote, urlencode
from uuid import NAMESPACE_URL, uuid5

from .fence import require_fence
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .guard_credential import redacted, without_pinned_credential
from .routes import (reject_external_credentials, validate_external_guard_attributes,
                     verify_saved_graph, workflow_values, THIS_WORKFLOW)

DRIVER = "skill44-draft"
ROLES = ("guard", "eligible", "attribute", "assignment", "claimedEnd", "declinedEnd")
TRIGGER = {"name": "Customer Replied", "type": "customer_reply", "conditions": [
    {"operator": "==", "field": "message.type", "value": 2, "title": "Reply channel", "type": "select"},
    {"operator": "string-contains-any-of", "field": "message.body", "value": ["$ATS.PREFIX"],
     "title": "Message body", "type": "string", "id": "message-body"},
]}
ASSIGNMENT = {"type": "update_conversation_ai_status", "workflowsActionType": "INTERNAL",
              "attributes": {"assignedEmployeeId": "$ATS.AGENT_ID", "status": "$ATS.ACTIVE",
                             "type": "update_conversation_ai_status", "__customInputs__": {}}}


def require(condition, reason):
    if not condition:
        raise InstallationBlocked("Skill 44: " + reason)


EXTERNAL_RESPONDER_FALLBACK = ("openclaw", "crm_sender_pro")
_EXTERNAL_DIGEST = re.compile(r"[0-9a-f]{64}")
_EXTERNAL_NODE_KEYS = {"type", "attributes", "name", "workflowsActionType"}
_EXTERNAL_TEMPLATE_KEYS = {"id", "name", "type", "attributes", "workflowsActionType", "order",
                           "parentKey", "next", "branches", "advanceCanvasMeta", "cat"}


def _is_external(plan=None, bindings=None):
    try:
        from .plan import is_external
    except (ImportError, AttributeError):
        is_external = None
    if callable(is_external):
        return bool(is_external(plan=plan, bindings=bindings))
    return ((isinstance(plan, dict) and "conversationResponder" in plan)
            or (isinstance(bindings, dict) and "conversationResponder" in bindings))


def _external_responders():
    try:
        from .plan import EXTERNAL_RESPONDERS
    except (ImportError, AttributeError):
        return EXTERNAL_RESPONDER_FALLBACK
    return tuple(EXTERNAL_RESPONDERS)


def _validate_external_bindings(bindings, plan=None):
    """Minimal external binding validation; never requires agentId/translationReceipt."""
    try:
        from .plan import validate_external_bindings
    except (ImportError, AttributeError):
        validate_external_bindings = None
    if callable(validate_external_bindings):
        if (isinstance(plan, dict) and "conversationResponder" in plan
                and "responderDigest" in plan):
            validate_external_bindings(bindings, plan=plan, complete=False)
        else:
            validate_external_bindings(bindings, complete=False)
    require(isinstance(bindings, dict), "external responder bindings are missing")
    responder = bindings.get("conversationResponder")
    require(isinstance(responder, str) and responder in _external_responders(),
            "unsupported external conversation responder")
    responder_digest = bindings.get("responderDigest")
    require(isinstance(responder_digest, str)
            and _EXTERNAL_DIGEST.fullmatch(responder_digest) is not None,
            "invalid external responder digest")
    if isinstance(plan, dict):
        if "conversationResponder" in plan:
            require(plan["conversationResponder"] == responder,
                    "external responder conflicts with the frozen plan")
        if "responderDigest" in plan:
            require(plan["responderDigest"] == responder_digest,
                    "external responder digest conflicts with the frozen plan")
        if plan.get("responderBinding") is not None:
            binding = plan["responderBinding"]
            require(isinstance(binding, dict)
                    and binding.get("schema") == "ats.responder-binding.v1"
                    and binding.get("conversationResponder") == responder
                    and digest(binding) == responder_digest,
                    "stale or mismatched external responder binding")
    return {"conversationResponder": responder, "responderDigest": responder_digest}


def _external_values(plan, guard, bindings=None):
    bindings = dict(bindings) if isinstance(bindings, dict) else {}
    if "conversationResponder" not in bindings and "conversationResponder" not in plan:
        bindings["conversationResponder"] = "openclaw"
    return workflow_values(plan, bindings, guard)


def _check_external_trigger(trigger, plan):
    if trigger is None:
        return TRIGGER
    rendered = render(TRIGGER, {"PREFIX": plan["prefix"]})
    require(trigger == TRIGGER or trigger == rendered,
            "external trigger conflicts with the frozen SMS prefix")
    return TRIGGER


def validate_external_saved_templates(templates):
    """Validate the strict two-template external guard -> end saved shape."""
    require(isinstance(templates, list) and len(templates) == 2,
            "expected one external guard and one end template")
    guard, end = templates
    require(isinstance(guard, dict) and isinstance(end, dict),
            "malformed external workflow templates")
    for index, item in enumerate((guard, end)):
        require(set(item) <= _EXTERNAL_TEMPLATE_KEYS and item.get("order") == index
                and not item.get("goto"), "unexpected external action metadata")
    guard_id, end_id = guard.get("id"), end.get("id")
    require(isinstance(guard_id, str) and guard_id.strip() and isinstance(end_id, str)
            and end_id.strip() and guard_id != end_id, "external actions need unique IDs")
    require(guard.get("type") == "custom_webhook" and guard.get("parentKey") is None
            and guard.get("next") == end_id and not guard.get("branches")
            and isinstance(guard.get("attributes"), dict),
            "changed external guard ownership or order")
    require(end.get("type") == "end" and end.get("parentKey") == guard_id
            and not end.get("next") and not end.get("branches")
            and isinstance(end.get("attributes", {}), dict),
            "changed external end ownership or order")
    reject_external_credentials(guard.get("attributes"))
    reject_external_credentials(end.get("attributes", {}))
    return guard, end


def _sample_as_text(templates):
    """A copy whose guard sample revision reads as text, as compile writes it. The screen may keep a number."""
    from .routes import sample_revision_as_text
    templates = copy.deepcopy(templates)
    for step in templates if isinstance(templates, list) else []:
        if (isinstance(step, dict) and step.get("type") == "custom_webhook"
                and isinstance(step.get("attributes"), dict)):
            sample_revision_as_text(step["attributes"])
    return templates


def normalize_external_templates(templates):
    """Validate the strict external shape and normalize a missing empty end attribute."""
    guard, end = validate_external_saved_templates(_sample_as_text(templates))
    if "attributes" not in end:
        end = {**end, "attributes": {}}
    return [guard, end]


_STEP_KEYS = {"id", "name", "type", "attributes", "workflowsActionType", "order",
              "parentKey", "next", "branches", "advanceCanvasMeta", "cat"}
# Advanced Builder bookkeeping. Allowed on the raw save only, never on the six-step form.
_CANVAS_KEYS = {"nodeType", "comments", "parent", "sibling", "stepIndex"}


def entry_source(trigger, root):
    """Who set the entry step: "reported", "default_root", or None when a trigger names another step."""
    named = [trigger[key] for key in ("targetActionId", "target_action_id") if key in trigger]
    if any(value != root for value in named):
        return None
    return "reported" if named else "default_root"


def _check_dropped_carriers(templates):
    """The collapse drops the carrier steps, so they must hold exactly what the builder writes."""
    by_id = {item["id"]: item for item in templates}
    for condition in templates:
        if condition.get("nodeType") != "condition-node":
            continue
        arms = {by_id[arm]["nodeType"]: by_id[arm] for arm in condition["next"]}
        yes, no = arms["branch-yes"], arms["branch-no"]
        own = condition.get("attributes")
        chosen = own.get("branches") if isinstance(own, dict) else None
        require(isinstance(chosen, list) and len(chosen) == 1 and isinstance(chosen[0], dict)
                and chosen[0].get("id") == yes["id"], "the condition does not lead to its yes branch")
        # The builder repeats these condition settings on the yes carrier.
        repeated = {key: own[key] for key in ("conditionName", "operator") if key in own}
        require(digest(yes.get("attributes")) == digest({"branches": [], "if": False, **repeated})
                and digest(no.get("attributes")) == digest({"else": True})
                and yes.get("name") == chosen[0].get("name") and no.get("name") == own.get("noneBranchName")
                and not {"branches", "workflowsActionType"} & (set(yes) | set(no)),
                "changed native branch carrier")


def own_workflow(templates, old, new):
    """Swap the workflow id in every end step; anything but the one-item list ``[old]`` is refused."""
    swapped = []
    for step in templates:
        if isinstance(step, dict) and step.get("type") == "remove_from_workflow":
            attributes = step.get("attributes")
            require(isinstance(attributes, dict) and attributes.get("workflow_id") == [old],
                    "an end step must remove the contact from this workflow only")
            step = dict(step, attributes=dict(attributes, workflow_id=[new]))
        swapped.append(step)
    return swapped


def saved_steps(client, row):
    """Every managed readback: six-step form, end steps naming this workflow read back to the marker,
    the sample revision read as text, and the approved screen credential read as unbound."""
    templates = _sample_as_text(_six_steps(client, row))
    if isinstance(templates, list):
        templates = own_workflow(templates, row.get("id"), THIS_WORKFLOW)
    return without_pinned_credential(templates, lambda: client._section("guard"))


def _six_steps(client, row):
    """Return saved steps in the six-step form; a stock save comes back unchanged."""
    templates = row.get("workflowData", {}).get("templates")
    if not (isinstance(templates, list)
            and any(isinstance(item, dict) and "nodeType" in item for item in templates)):
        return templates
    configured = os.environ.get("AD_TO_TEXT_SKILL44_ROOT")
    root = Path(configured) if configured else Path(__file__).resolve().parents[2] / "44-convert-and-flow-operator"
    tool = root / "tools" / "validate_graph.py"
    require(tool.is_file(), "the installed Skill 44 graph validator is unavailable")
    spec = spec_from_file_location("ats_skill44_canvas", tool)
    mod = module_from_spec(spec)
    spec.loader.exec_module(mod)
    require(all(callable(getattr(mod, name, None))
                for name in ("is_advanced_canvas", "normalize_advanced_canvas")),
            "install the matching Skill 44 version, this one cannot read an Advanced Builder save")
    if not mod.is_advanced_canvas(templates):
        return templates
    require(all(isinstance(item, dict) and set(item) <= _STEP_KEYS | _CANVAS_KEYS
                and item.get("nodeType") in (None, "condition-node", "branch-yes", "branch-no")
                for item in templates), "unexpected action metadata")
    try:
        steps = mod.normalize_advanced_canvas(row, terminals=False)
        # Order and carrier content are only visible before the carriers are dropped.
        _check_dropped_carriers(templates)
        order = {item["id"]: item["order"] for item in templates}
        require(all(type(value) is int for value in order.values())
                and sorted(order.values()) == list(range(len(templates)))
                and all(order[item["parentKey"]] < order[item["id"]]
                        for item in templates if item.get("parentKey")),
                "changed native execution order")
    except (KeyError, TypeError, ValueError):
        raise InstallationBlocked("Skill 44: malformed Advanced Builder branch") from None
    claimed = client._section("workflowCapture").get("claimedBranch")
    require(isinstance(claimed, str) and claimed and claimed != "no", "the captured claim branch is ambiguous")
    collapsed = []
    for ix, item in enumerate(steps):
        item = {key: value for key, value in item.items() if key not in _CANVAS_KEYS}
        item["order"] = ix
        if item.get("branches"):
            require(set(item["branches"]) == {"yes", "no"}, "changed native branch labels")
            item["branches"] = {claimed: item["branches"]["yes"], "no": item["branches"]["no"]}
            item.pop("next", None)
        collapsed.append(item)
    return collapsed


def require_step_number(row, refusal=InstallationBlocked):
    """Each yes/no row names the guard's reply by the guard's step number. The readbacks drop
    ``stepIndex`` as layout, so only the raw saved row shows rows that would match nothing."""
    templates = (row or {}).get("workflowData", {}).get("templates") or []
    names = [str(condition.get("conditionSubType"))
             for step in templates if step.get("type") == "if_else"
             for branch in (step.get("attributes") or {}).get("branches") or []
             for segment in branch.get("segments") or []
             for condition in segment.get("conditions") or []]
    for step in templates:
        attributes = step.get("attributes") or {}
        # An API-built draft has no number yet; the screen save that picks the key adds it.
        if step.get("type") != "custom_webhook" or not (attributes.get("authorization") or {}).get("data"):
            continue
        number = step.get("stepIndex")
        for name in names:
            if "response" in name.split(".") and (type(number) is not int
                                                  or not name.startswith(f"{number}.response.")):
                shown = "nothing" if number is None else repr(number)
                raise refusal(f"The safety step is numbered {shown} but the yes/no step reads "
                              f"{name.split('.')[0]}. Stop and report.")


def _publish_mark(value):
    """Any sign anywhere in a CRM reply that something is or was published."""
    if isinstance(value, dict):
        return any(("publish" in str(key).lower() and item) or item == "published" or _publish_mark(item)
                   for key, item in value.items())
    return isinstance(value, list) and any(map(_publish_mark, value))


# Every stored step carries a name, as HighLevel's own saves do. A template's own name wins. The two
# branch steps take theirs from the condition, which the reader holds them to.
_STEP_NAMES = {"custom_webhook": "Guard webhook", "if_else": "Condition", "add_contact_tag": "Add Tag",
               "update_conversation_ai_status": "Update conversation AI bot and status",
               "remove_from_workflow": "Remove from Workflow", "end": "End"}


def stored_steps(templates):
    """The form HighLevel stores and demands on a save: a step lists every step that names it as
    ``parentKey`` in ``next``, so a yes/no step gets two branch steps. The inverse of ``_six_steps``;
    the compiled form stays the one that is approved and compared."""
    by_id = {item["id"]: item for item in templates}
    saved, depths = [], []

    def add(step, parent, arm, depth):
        if parent:
            step["parentKey"] = parent
        if arm:
            step["parent"] = arm    # every step inside a branch names its branch step
        saved.append(step)
        depths.append(depth)

    def walk(identifier, parent, arm, depth):
        source = by_id[identifier]
        step = {key: value for key, value in source.items() if key not in ("order", "parentKey", "branches")}
        if not step.get("name"):
            step["name"] = _STEP_NAMES.get(step["type"]) or step["type"].replace("_", " ").capitalize()
        add(step, parent, arm, depth)
        targets = source.get("branches")
        if not targets:
            if source.get("next"):
                walk(source["next"], identifier, arm, depth + 1)
            return
        own = source["attributes"]
        chosen = own.get("branches")
        require(isinstance(chosen, list) and len(chosen) == 1 and chosen[0].get("id")
                and chosen[0]["id"] not in by_id and len(targets) == 2 and "no" in targets,
                "the condition cannot be saved as a yes and a no branch")
        yes, no = chosen[0]["id"], str(uuid5(NAMESPACE_URL, digest([identifier, "no"])))
        claimed = next(label for label in targets if label != "no")
        step.update(nodeType="condition-node", cat="conditions", comments=[], next=[yes, no])
        repeated = {key: own[key] for key in ("conditionName", "operator") if key in own}
        for own_id, kind, other, label, name, attributes in (
                (yes, "branch-yes", no, claimed, chosen[0].get("name"), {"branches": [], "if": False, **repeated}),
                (no, "branch-no", yes, "no", own.get("noneBranchName"), {"else": True})):
            carrier = {"id": own_id, "type": "if_else", "nodeType": kind, "cat": "conditions", "comments": [],
                       "sibling": [other], "next": targets[label], "attributes": attributes}
            if name is not None:
                carrier["name"] = name
            add(carrier, identifier, identifier, depth + 1)
            walk(targets[label], own_id, own_id, depth + 2)

    walk(templates[0]["id"], None, None, 0)
    # HighLevel lists branch by branch and numbers level by level.
    for order, index in enumerate(sorted(range(len(saved)), key=depths.__getitem__)):
        saved[index]["order"] = order
    return saved


def load_engine():
    root = Path(os.environ.get("AD_TO_TEXT_SKILL44_ROOT") or
                Path(__file__).resolve().parents[2] / "44-convert-and-flow-operator")
    engine = (root / "tools" / "engine").resolve()
    require(root.is_absolute() and engine.is_dir(), "install the managed workflow engine")
    sys.path.insert(0, str(engine))
    try:
        from cli_anything.gohighlevel.internal import adapter, endpoints, transport, contract, degrade
        from cli_anything.gohighlevel.utils import write_lock, snapshot_manager, safety_gate
        for module in (adapter, endpoints, transport, contract, degrade, write_lock, snapshot_manager, safety_gate):
            require(Path(module.__file__).resolve().is_relative_to(engine), "conflicting workflow engine")
    finally:
        sys.path.remove(str(engine))
    require(hasattr(safety_gate, "_require_approval"), "the workflow engine lacks bound approvals")
    # Some packaged installations omit the web key. The worker is per-client.
    web_key = os.environ.get("GOHIGHLEVEL_FIREBASE_API_KEY")
    if web_key:
        transport.FIREBASE_TOKEN_URL = "https://securetoken.googleapis.com/v1/token?key=" + quote(web_key, safe="")
    transport.CHROME_UA = "openclaw-onboarding/87-ad-to-text-system token-read"
    require(callable(getattr(transport, "_resolve_refresh_token", None)) and transport._resolve_refresh_token(), "missing managed workflow connection")
    return adapter, endpoints, contract, write_lock, snapshot_manager, safety_gate, degrade


def read_reference(client, identifier, *, operator=None):
    """Refresh observed controls only. Never copy an example code, bot ID or access URL."""
    client.check_location()
    identifier = native_id(identifier)
    adapter, paths, *_ = load_engine()
    op = operator if operator is not None else adapter.InternalAdapter(client.location)
    # Reference collection is also a managed provider operation; use the same
    # reviewed principal requirement as the workflow writer, including reads.
    from .principal_binding import bind_transport
    bind_transport(op.transport, client._section("skill44").get("principalBinding"),
                   scope=client.scope, permission=client.profile["permissionRevision"],
                   company=client._section("target")["providerCompanyId"],
                   tenant=os.environ.get("AD_TO_TEXT_TENANT_ID"),
                   installation=client.routes["installationId"])
    answer = op.get_workflow(identifier)
    require(answer.ok, "reference workflow not readable")
    row = answer.data
    require(row.get("id") == identifier and row.get("locationId") == client.location
            and row.get("companyId") == client._section("target")["providerCompanyId"]
            and row.get("status") == "draft" and row.get("deleted") is False,
            "reference is outside the selected location or no longer a draft")
    path = paths.trigger_create(client.location) + "?" + urlencode({"workflowId": identifier})
    triggers = op.transport.request("GET", path)
    require(isinstance(triggers, list) and len(triggers) == 1, "ambiguous reference trigger")
    tr = triggers[0]
    require(tr.get("workflow_id") == identifier and tr.get("location_id") == client.location
            and tr.get("masterType") == "highlevel" and tr.get("type") == TRIGGER["type"]
            and tr.get("active") is False and tr.get("deleted") is False
            and tr.get("actions") == [{"workflow_id": identifier, "type": "add_to_workflow"}],
            "reference trigger mismatch")
    conditions = tr["conditions"]
    require(isinstance(conditions, list) and len(conditions) == 2
            and isinstance(conditions[1].get("value"), list) and len(conditions[1]["value"]) == 1
            and isinstance(conditions[1]["value"][0], str) and conditions[1]["value"][0].strip()
            and [conditions[0], dict(conditions[1], value=["$ATS.PREFIX"])] == TRIGGER["conditions"],
            "reference no longer uses the SMS contains filter")
    steps = row["workflowData"]["templates"]
    require(len(steps) == 1, "ambiguous reference actions")
    node = steps[0]
    attrs = node["attributes"]
    native_id(attrs.get("assignedEmployeeId"))
    require(node.get("workflowsActionType") == ASSIGNMENT["workflowsActionType"]
            and node.get("type") == ASSIGNMENT["type"] and attrs.get("status") == "active"
            and dict(attrs, assignedEmployeeId="$ATS.AGENT_ID", status="$ATS.ACTIVE") == ASSIGNMENT["attributes"],
            "reference assignment changed")
    return {"schema": "ats.skill44.reference.v1", "locationId": client.location, "workflowId": identifier,
            "providerCompanyId": row["companyId"], "version": row["version"], "status": row["status"],
            "observedAt": int(time.time()), "triggerRead": "skill44-managed", "trigger": TRIGGER,
            "assignment": ASSIGNMENT, "activeValue": "active", "writeVerified": False}


def bind_reference(client, plan, capture):
    proof = client._section("skill44")
    ref = proof.get("reference", {})
    stamp = ref.get("observedAt")
    require(ref.get("schema") == "ats.skill44.reference.v1" and ref.get("triggerRead") == "skill44-managed"
            and ref.get("locationId") == client.location
            and ref.get("providerCompanyId") == client._section("target")["providerCompanyId"]
            and type(stamp) in (int, float) and 0 <= time.time() - stamp <= 86400
            and ref.get("assignment") == ASSIGNMENT and ref.get("activeValue") == "active"
            and ref.get("trigger") == TRIGGER, "refresh the same-location native trigger and assignment capture")
    native_id(ref.get("workflowId"))
    require(capture.get("schema") == "ats.ghl.workflow-capture.v1"
            and capture.get("locationId") == plan["locationId"]
            and capture.get("version") == "managed"
            and proof.get("scope") == client.scope and proof.get("line") == plan["number"]
            and proof.get("prefix") == plan["prefix"] and proof.get("formIds") == []
            and proof.get("guardDominatesAssignment") is True and proof.get("soleRoute") is True
            and proof.get("captureEvidenceRef") and proof.get("folderEvidenceRef")
            and proof.get("workflowFolderName") == plan["folder"], "missing scoped folder or guard evidence")
    native_id(proof.get("workflowFolderId"))
    nodes = dict(capture["nodes"])
    require(nodes.get("assignment", ASSIGNMENT) == ASSIGNMENT and capture.get("trigger", TRIGGER) == TRIGGER,
            "native trigger or assignment conflicts with the observed reference")
    nodes["assignment"] = ASSIGNMENT
    return dict(capture, nodes=nodes, trigger=TRIGGER, driver=DRIVER)


def bind_external_capture(client, plan, capture):
    """Validate and normalize the external managed capture without native references."""
    proof = client._section("skill44")
    guard = client._section("guard")
    require(proof.get("scope") == client.scope and proof.get("line") == plan["number"]
            and proof.get("prefix") == plan["prefix"] and proof.get("formIds") == []
            and proof.get("captureEvidenceRef") and proof.get("folderEvidenceRef")
            and proof.get("workflowFolderName") == plan["folder"],
            "missing scoped folder or guard evidence")
    folder_id = native_id(proof.get("workflowFolderId"))
    require(isinstance(capture, dict)
            and capture.get("schema") == "ats.ghl.workflow-capture.v1"
            and capture.get("locationId") == plan["locationId"]
            and capture.get("version") == "managed"
            and capture.get("offer") == plan["offer"]
            and capture.get("scope") == client.scope,
            "guarded workflow capture does not bind this approved offer")
    raw_nodes = capture.get("nodes")
    require(isinstance(raw_nodes, dict) and "guard" in raw_nodes
            and set(raw_nodes) <= {"guard", "end"}
            and not (set(raw_nodes) & {"eligible", "attribute", "assignment",
                                       "claimedEnd", "declinedEnd"}),
            "external workflow capture requires one guard and optional end only")
    guard_node = raw_nodes["guard"]
    require(isinstance(guard_node, dict) and guard_node.get("type") == "custom_webhook"
            and isinstance(guard_node.get("attributes"), dict),
            "external workflow capture requires a custom_webhook guard")
    if "end" in raw_nodes:
        end_node = raw_nodes["end"]
        require(isinstance(end_node, dict) and end_node.get("type") == "end"
                and isinstance(end_node.get("attributes", {}), dict),
                "external workflow capture end is malformed")
        end_out = dict(end_node)
        end_out.setdefault("attributes", {})
    else:
        end_out = {"type": "end", "attributes": {}}
    if "terminalType" in capture:
        require(capture.get("terminalType") == "end", "external workflow terminal type changed")
    trigger = _check_external_trigger(capture.get("trigger"), plan)
    values = _external_values(plan, guard)
    rendered_guard = render(guard_node["attributes"], values)
    validate_external_guard_attributes(plan, guard, rendered_guard)
    guard_out = dict(guard_node)
    guard_out["type"] = "custom_webhook"
    guard_out["attributes"] = copy.deepcopy(guard_node["attributes"])
    end_out["attributes"] = copy.deepcopy(end_out.get("attributes", {}))
    reject_external_credentials(end_out["attributes"])
    return {**capture, "nodes": {"guard": guard_out, "end": end_out}, "trigger": trigger,
            "driver": DRIVER, "terminalType": "end", "guardBinding": guard,
            "workflowFolderId": folder_id}


def render(item, values):
    if isinstance(item, str) and item.startswith("$ATS."):
        require(item[5:] in values, "unbound template input")
        return values[item[5:]]
    if isinstance(item, dict):
        return {k: render(v, values) for k, v in item.items()}
    if isinstance(item, list):
        return [render(v, values) for v in item]
    return item


def definition(templates, trigger, allow):
    actions, edges = [], []
    for row in templates:
        actions.append({k: row[k] for k in ("id", "type", "attributes", "workflowsActionType") if k in row})
        if row.get("next"):
            edges.append({"from": row["id"], "to": row["next"]})
        for label, target in sorted(row.get("branches", {}).items()):
            edges.append({"from": row["id"], "to": target, "branch": label})
    return {"actions": actions, "edges": edges, "triggers": [trigger], "settings": {"allowReEntry": allow}}


def _as_stored(role, attributes, revision_field):
    """Write values the way the CRM screen saves them, so readback compares stay strict."""
    if role == "guard":
        from .routes import sample_revision_as_text  # here: the import block changes in the last bundle
        sample_revision_as_text(attributes)
    body = attributes.get("body")
    if role == "guard" and isinstance(body, dict) and isinstance(body.get("rawData"), dict):
        body["rawData"] = json.dumps(body["rawData"], separators=(",", ":"), ensure_ascii=False)
    if role == "eligible":
        for branch in attributes.get("branches") or []:
            for segment in branch.get("segments") or []:
                for condition in segment.get("conditions") or []:
                    if condition.get("conditionSubType") == revision_field:
                        condition["conditionValue"] = str(condition["conditionValue"])


def compile_draft(client, plan, bindings):
    if plan.get("reentry") == "pilot-every-message" and (plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    from .plan import identity
    scope = getattr(client, "scope", None)
    require(isinstance(scope, dict) and type(scope.get("revision")) is int
            and scope == identity(plan), "Campaign scope differs from the approved installation")
    if _is_external(plan, bindings):
        return _compile_external_draft(client, plan, bindings)
    capture = client.workflow_capture(plan, bindings)
    values = workflow_values(plan, bindings, capture["guardBinding"])
    values["ACTIVE"] = "active"
    values["THIS_WORKFLOW"] = THIS_WORKFLOW
    nodes = capture["nodes"]
    ids = {role: str(uuid5(NAMESPACE_URL, digest([client.scope, role]))) for role in ROLES}
    parents = (None, "guard", "eligible", "attribute", "assignment", "eligible")
    templates = []
    for order, (role, parent) in enumerate(zip(ROLES, parents)):
        node = nodes[role]
        require(set(node) <= {"type", "attributes", "name", "workflowsActionType"}
                and isinstance(node.get("attributes"), dict), "unsupported native action settings")
        step = dict(node, id=ids[role], order=order, parentKey=ids.get(parent),
                    attributes=render(node["attributes"], values))
        _as_stored(role, step["attributes"], values["RESPONSE_REVISION_FIELD"])
        if role == "eligible":
            step["branches"] = {capture["claimedBranch"]: ids["attribute"], "no": ids["declinedEnd"]}
        elif not role.endswith("End"):
            step["next"] = ids[ROLES[order + 1]]
        templates.append(step)
    # Refuse an end step naming any other workflow now, before approval or any write.
    own_workflow(templates, THIS_WORKFLOW, THIS_WORKFLOW)
    trigger = render(TRIGGER, values)
    graph = definition(templates, trigger, plan["reentry"] in ("repeat", "pilot-every-message"))
    root = verify_saved_graph(plan, bindings, capture, capture["guardBinding"], graph, managed=True)
    require(root == ids["guard"], "the trigger must target the guard")
    client.check_workflow_graph(plan, bindings, graph, draft=True)
    return {"name": plan["name"], "folderId": client._section("skill44")["workflowFolderId"],
            "templates": templates, "trigger": trigger, "allowMultiple": plan["reentry"] in ("repeat", "pilot-every-message")}


def _compile_external_draft(client, plan, bindings):
    _validate_external_bindings(bindings, plan)
    capture = client.workflow_capture(plan, bindings)
    require(isinstance(capture, dict), "external workflow capture is unavailable")
    guard = capture.get("guardBinding") or client._section("guard")
    values = workflow_values(plan, bindings, guard)
    raw_nodes = capture.get("nodes")
    require(isinstance(raw_nodes, dict) and "guard" in raw_nodes
            and set(raw_nodes) <= {"guard", "end"},
            "external workflow capture requires one guard and optional end only")
    guard_node = raw_nodes["guard"]
    require(isinstance(guard_node, dict) and guard_node.get("type") == "custom_webhook",
            "external workflow capture requires a custom_webhook guard")
    if "end" in raw_nodes:
        end_node = raw_nodes["end"]
        require(isinstance(end_node, dict) and end_node.get("type") == "end"
                and isinstance(end_node.get("attributes", {}), dict),
                "external workflow capture end is malformed")
        end_attrs = end_node.get("attributes", {})
    else:
        end_node = {"type": "end", "attributes": {}}
        end_attrs = {}
    for node in (guard_node, end_node):
        require(isinstance(node, dict) and set(node) <= _EXTERNAL_NODE_KEYS
                and isinstance(node.get("attributes", {}), dict),
                "unsupported external action settings")
    guard_attrs = guard_node.get("attributes")
    require(isinstance(guard_attrs, dict), "the external guard attributes are malformed")
    rendered_guard = render(guard_attrs, values)
    _as_stored("guard", rendered_guard, None)
    validate_external_guard_attributes(plan, guard, rendered_guard)
    rendered_end = render(end_attrs, values)
    reject_external_credentials(rendered_end)
    _check_external_trigger(capture.get("trigger"), plan)
    if "driver" in capture:
        require(capture.get("driver") == DRIVER, "external capture uses an unsupported driver")
    if "terminalType" in capture:
        require(capture.get("terminalType") == "end", "external capture terminal type changed")
    guard_id = str(uuid5(NAMESPACE_URL, digest([client.scope, "external", "guard"])))
    end_id = str(uuid5(NAMESPACE_URL, digest([client.scope, "external", "end"])))
    guard_step = {key: guard_node[key] for key in ("type", "name", "workflowsActionType")
                  if key in guard_node}
    guard_step.update(id=guard_id, order=0, parentKey=None,
                      attributes=rendered_guard, next=end_id)
    end_step = {key: end_node[key] for key in ("type", "name", "workflowsActionType")
                if key in end_node}
    end_step.update(id=end_id, order=1, parentKey=guard_id, attributes=rendered_end)
    templates = [guard_step, end_step]
    trigger = render(TRIGGER, values)
    allow = plan["reentry"] in ("repeat", "pilot-every-message")
    graph = definition(templates, trigger, allow)
    normalized_capture = {**capture, "nodes": {"guard": guard_node, "end": end_node},
                          "trigger": TRIGGER, "driver": DRIVER, "terminalType": "end",
                          "guardBinding": guard}
    root = verify_saved_graph(plan, bindings, normalized_capture, guard, graph, managed=True)
    require(root == guard_id, "the trigger must target the guard")
    client.check_workflow_graph(plan, bindings, graph, draft=True)
    return {"name": plan["name"], "folderId": client._section("skill44")["workflowFolderId"],
            "templates": templates, "trigger": trigger, "allowMultiple": allow}


def approval_intent(client, plan, bindings):
    """Return exactly what the local Command Center automation_write record must cover."""
    if _is_external(plan, bindings):
        validated = _validate_external_bindings(bindings, plan)
        return {"scope": client.scope, "installationId": plan["installationId"],
                "permissionRevision": plan["permissionRevision"],
                "draft": compile_draft(client, plan, bindings),
                "conversationResponder": validated["conversationResponder"],
                "responderDigest": validated["responderDigest"],
                "line": plan["number"]}
    receipt = bindings.get("translationReceipt")
    require(type(receipt) is str and bool(receipt.strip()), "unbound agent translation")
    return {"scope": client.scope, "installationId": plan["installationId"],
            "permissionRevision": plan["permissionRevision"], "draft": compile_draft(client, plan, bindings),
            "translationReceipt": receipt, "line": plan["number"]}


def operator_input(client, plan, bindings):
    """Assemble the exact approval and Skill 44 inputs from the leased, frozen plan."""
    from .approval import draft_packet
    if not _is_external(plan, bindings):
        native_id(bindings.get("agentId"))
        receipt = bindings.get("translationReceipt")
        require(type(receipt) is str and bool(receipt.strip()), "unbound agent translation")
        observed = client.agent_action_capture(plan, bindings["agentId"])
        require(isinstance(observed, dict) and observed.get("translationReceipt") == receipt,
                "unbound agent translation")
    return draft_packet(client.location, approval_intent(client, plan, bindings))


class Workflow:
    def __init__(self, client):
        self.client = client
        self.location = client.location
        self.company = client._section("target")["providerCompanyId"]
        proof = client._section("skill44")
        reference = proof.get("reference")
        self.reference = reference["workflowId"] if reference is not None else None
        adapter, self.paths, self.contract, self.locks, self.snapshots, self.gate, self.degrade = load_engine()
        self.op = adapter.InternalAdapter(self.location)
        from .principal_binding import bind_transport
        self.principal_binding = self.client._section("skill44").get("principalBinding")
        bind_transport(self.op.transport, self.principal_binding, scope=self.client.scope,
                       permission=self.client.profile["permissionRevision"], company=self.company,
                       tenant=os.environ.get("AD_TO_TEXT_TENANT_ID"),
                       installation=self.client.routes["installationId"])

    def _created(self, identifier):
        return self.client.state_root / "created-workflows" / (native_id(identifier) + ".json")

    def remember(self, identifier, name):
        """Record an automation this installation created; read() needs it while the CRM sends no status."""
        from isolation import ensure_state_directory
        from .journal import write_json
        path = self._created(identifier)
        ensure_state_directory(path.parent)
        write_json(path, {"locationId": self.location, "id": identifier, "name": name})

    def _own_unpublished(self, row, triggers):
        try:
            recorded = json.loads(self._created(row["id"]).read_text())
        except (OSError, ValueError):
            return False
        return (recorded == {"locationId": self.location, "id": row["id"], "name": row.get("name")}
                and not _publish_mark([row, triggers])
                and all(isinstance(item, dict) and item.get("active") is False for item in triggers))

    def read(self, identifier):
        identifier = native_id(identifier)
        require(identifier != self.reference, "reference workflow is read-only")
        result = self.op.get_workflow(identifier)
        require(result.ok, "cannot reopen the campaign workflow")
        row = result.data
        require(row.get("locationId") == self.location and row.get("companyId") == self.company
                and row.get("id") == identifier and row.get("type") == "workflow"
                and row.get("deleted") is False
                and ("status" not in row or row["status"] in ("draft", "published")),
                "workflow identity or status mismatch")
        # Separate read emitted by the managed advanced canvas. The workflow GET
        # alone does not include the actual saved trigger filters.
        path = self.paths.trigger_create(self.location) + "?" + urlencode({"workflowId": identifier})
        triggers = self.op.transport.request("GET", path)
        require(isinstance(triggers, list), "trigger inventory unavailable")
        # HighLevel sends no status for an API-made automation until the screen or a status call sets one.
        if "status" not in row:
            require(self._own_unpublished(row, triggers), "workflow identity or status mismatch")
            row = {**row, "status": "draft", "statusUnset": True}  # the mark keeps Pause from trusting it
        return row, triggers

    def _external_inventory(self):
        """Bounded, stable workflow inventory when an external proof has no reference workflow."""
        loc, company = self.location, self.company

        def scan():
            seen, total, offset = {}, None, 0
            while offset < 10000:
                query = urlencode(dict(type="workflow", limit=100, offset=offset, sortBy="name",
                                       sortOrder="asc", includeCustomObjects="true",
                                       includeObjectiveBuilder="true"))
                page = self.op.transport.request("GET", self.paths.folder(loc) + "/list?" + query)
                require(isinstance(page, dict) and not page.get("_error")
                        and type(page.get("count")) is int and 0 <= page["count"] <= 10000
                        and isinstance(page.get("rows"), list)
                        and page.get("locationId", loc) == loc
                        and page.get("companyId", company) == company
                        and page.get("offset", offset) == offset
                        and (total is None or total == page["count"])
                        and len(page["rows"]) == min(100, page["count"] - offset),
                        "incomplete external workflow inventory")
                total = page["count"]
                for row in page["rows"]:
                    require(isinstance(row, dict) and row.get("locationId") == loc
                            and row.get("companyId", company) == company
                            and row.get("type") == "workflow" and row.get("deleted") is False
                            and isinstance(row.get("name"), str) and row["name"].strip(),
                            "unverified external workflow inventory")
                    identifier = native_id(row.get("id"))
                    require(identifier not in seen, "duplicate external workflow identity")
                    seen[identifier] = row["name"]
                if len(seen) == total:
                    return seen
                offset += 100
            raise InstallationBlocked("Skill 44: external workflow inventory limit reached")

        first = scan()
        require(first == scan(), "external workflow inventory changed during verification")
        return [{"id": identifier, "name": name} for identifier, name in first.items()]

    def _observed_external(self, identifier, row, triggers, templates):
        require(isinstance(triggers, list) and len(triggers) == 1,
                "expected one external trigger")
        tr = triggers[0]
        require(isinstance(tr, dict), "external trigger is malformed")
        require(isinstance(templates, list), "external workflow templates are missing")
        normalized_templates = normalize_external_templates(templates)
        guard = normalized_templates[0]
        guard_id = guard["id"]
        require(row.get("stopOnResponse") is False and row.get("autoMarkAsRead") is False
                and type(row.get("allowMultiple")) is bool,
                "unknown external execution order or workflow settings")
        require(tr.get("workflow_id") == identifier and tr.get("location_id") == self.location
                and tr.get("deleted") is False and tr.get("masterType") == "highlevel"
                and tr.get("active") is (row["status"] == "published")
                and tr.get("actions") == [{"workflow_id": identifier, "type": "add_to_workflow"}]
                and tr.get("name") == TRIGGER["name"] and tr.get("type") == TRIGGER["type"]
                and tr.get("schedule_config") == {}
                and (entry := entry_source(tr, guard_id)),
                "incorrect external trigger routing or status")
        conditions = tr.get("conditions")
        require(isinstance(conditions, list) and len(conditions) == 2
                and conditions[0] == TRIGGER["conditions"][0]
                and isinstance(conditions[1], dict)
                and isinstance(conditions[1].get("value"), list)
                and len(conditions[1]["value"]) == 1
                and isinstance(conditions[1]["value"][0], str)
                and conditions[1]["value"][0].strip()
                and [conditions[0], dict(conditions[1], value=["$ATS.PREFIX"])]
                == TRIGGER["conditions"],
                "external trigger no longer uses the SMS contains filter")
        graph = definition(normalized_templates, {k: tr[k] for k in TRIGGER},
                           row["allowMultiple"])
        graph.update(name=row["name"], folderId=native_id(row["parentId"]),
                     targetActionId=guard_id)
        return {"id": identifier, "status": row["status"], "workflowFolderId": graph["folderId"],
                "definition": graph, "entryTarget": entry,
                **({"statusUnset": True} if row.get("statusUnset") else {})}

    def observed(self, identifier, external=None):
        row, triggers = self.read(identifier)
        templates = row.get("workflowData", {}).get("templates")
        if external is None:
            external = (isinstance(templates, list) and len(templates) == 2
                        and all(isinstance(item, dict) for item in templates)
                        and templates[0].get("type") == "custom_webhook"
                        and templates[1].get("type") == "end")
        if external:
            return self._observed_external(identifier, row, triggers, templates)
        require(len(triggers) == 1, "expected one native trigger")
        tr = triggers[0]
        require(tr.get("workflow_id") == identifier and tr.get("location_id") == self.location
                and tr.get("deleted") is False and tr.get("masterType") == "highlevel"
                and tr.get("active") is (row["status"] == "published")
                and tr.get("actions") == [{"workflow_id": identifier, "type": "add_to_workflow"}]
                and tr.get("name") == TRIGGER["name"] and tr.get("schedule_config") == {},
                "incorrect native trigger routing or status")
        templates = saved_steps(self.client, row)
        # HighLevel stores an entry target only for a Go-To override; absent means the first step.
        require(len(templates) == 6 and (entry := entry_source(tr, templates[0]["id"]))
                and row.get("stopOnResponse") is False and row.get("autoMarkAsRead") is False
                and type(row.get("allowMultiple")) is bool, "unknown execution order or workflow settings")
        by_id = {item["id"]: item for item in templates}
        for ix, item in enumerate(templates):
            require(item.get("order") == ix and not item.get("goto")
                    and set(item) <= _STEP_KEYS,
                    "unexpected action metadata")
            links = list(item.get("branches", {}).values()) + ([item["next"]] if item.get("next") else [])
            require(all(target in by_id and by_id[target].get("parentKey") == item["id"] for target in links),
                    "changed native branch ownership")
        require(not templates[0].get("parentKey"), "invalid root")
        graph = definition(templates, {k: tr[k] for k in TRIGGER}, row["allowMultiple"])
        graph.update(name=row["name"], folderId=native_id(row["parentId"]),
                     targetActionId=templates[0]["id"])
        # The marker sits beside the definition so digests and approved-graph comparisons are unaffected.
        return {"id": identifier, "status": row["status"], "workflowFolderId": graph["folderId"],
                "definition": graph, "entryTarget": entry,
                **({"statusUnset": True} if row.get("statusUnset") else {})}

    def create(self, plan, bindings, journal):
        from .provider import workflow_digest
        from .principal_binding import check_environment
        # Revalidate the reviewed principal before any approval request or retry.
        check_environment(self.principal_binding)
        packet = operator_input(self.client, plan, bindings)
        intent = packet["intent"]
        draft = intent["draft"]
        expected = digest(intent)
        external_mode = _is_external(plan, bindings)
        root = draft["templates"][0]["id"]
        wanted = dict(definition(draft["templates"], draft["trigger"], draft["allowMultiple"]),
                      name=draft["name"], folderId=draft["folderId"], targetActionId=root)

        def observe(identifier, key):
            self.client.check_location()
            from .workflow_inventory import bounded_inventory
            if self.reference is not None:
                rows = bounded_inventory(self.location, self.company, self.reference,
                                         self.principal_binding)
            else:
                try:
                    rows = bounded_inventory(self.location, self.company, self.reference,
                                             self.principal_binding)
                except InstallationBlocked:
                    rows = self._external_inventory()
            matches = [row for row in rows if row.get("name") == draft["name"]]
            if not matches:
                return None
            require(len(matches) == 1 and identifier and matches[0].get("id") == identifier,
                    "unbound or duplicate workflow, reconcile before continuing")
            current = self.observed(identifier, external=True) if external_mode else self.observed(identifier)
            require(current["status"] == "draft" or "workflow-published" in journal.state["operations"],
                    "unexpected active campaign")
            require(digest(current["definition"]) == digest(wanted), "saved draft differs from the approved graph")
            return {"id": identifier, "workflowFolderId": draft["folderId"], "workflowDigest": workflow_digest(wanted),
                    "entryTarget": current["entryTarget"]}

        def authorize():
            require(not self.degrade.is_write_disabled() and os.environ.get("CAF_DRY_RUN", "").lower() in ("", "0", "false")
                    and os.environ.get("CAF_WRITE_ACTION") == "workflow-create"
                    and os.environ.get("CAF_OBJECT_KEY") == draft["name"]
                    and os.environ.get("CAF_PLAN_SHA256", "").removeprefix("sha256:") == expected,
                    "missing approved draft identity")
            try:
                self.gate.check_write("POST", self.paths.BASE_URL + self.paths.workflow_create(self.location),
                                      location_id=self.location, workflow_name=draft["name"])
            except self.gate.SafetyRefused:
                raise InstallationBlocked("Skill 44 needs the matching automation_write approval and location grant") from None
            if not external_mode:
                reference = read_reference(self.client, self.reference, operator=self.op)
                require(reference["version"] == self.client._section("skill44")["reference"]["version"],
                        "reference changed after approval")

        def snapshot(identifier, row, label):
            # Avoid persisting provider-signed storage URLs or user profile data.
            snap = {k: row[k] for k in ("name", "version", "workflowData", "allowMultiple", "status") if k in row}
            if "workflowData" in snap:
                snap["workflowData"] = redacted(snap["workflowData"])
            self.snapshots.capture_payload(self.location, identifier, snap, label)

        def save_steps(identifier, row):
            snapshot(identifier, row, "before-steps")
            body = self.contract.save_steps_body(draft["name"], stored_steps(own_workflow(draft["templates"], THIS_WORKFLOW, identifier)),
                                                  row["version"])
            body["allowMultiple"] = draft["allowMultiple"]
            require_fence()
            require(self.op.put_workflow(identifier, body).ok, "could not confirm guarded draft save")
            saved, triggers = self.read(identifier)
            if external_mode:
                normalized_saved = normalize_external_templates(saved["workflowData"]["templates"])
                require(saved["status"] == "draft" and saved["name"] == draft["name"] and not triggers
                        and saved.get("allowMultiple") is draft["allowMultiple"]
                        and saved.get("parentId") == draft["folderId"]
                        and digest(definition(normalized_saved, draft["trigger"], saved["allowMultiple"]))
                        == digest(definition(draft["templates"], draft["trigger"], draft["allowMultiple"])),
                        "saved steps changed, trigger withheld")
            else:
                require(saved["status"] == "draft" and saved["name"] == draft["name"] and not triggers
                        and saved.get("allowMultiple") is draft["allowMultiple"]
                        and saved.get("parentId") == draft["folderId"]
                        and digest(definition(saved_steps(self.client, saved), draft["trigger"], saved["allowMultiple"]))
                        == digest(definition(draft["templates"], draft["trigger"], draft["allowMultiple"])),
                        "saved steps changed, trigger withheld")
            snapshot(identifier, saved, "before-trigger")
            return saved

        def link_trigger(identifier):
            tr = {**draft["trigger"], "status": "draft", "active": False, "workflowId": identifier,
                  "location_id": self.location, "masterType": "highlevel", "schedule_config": {},
                  "actions": [{"workflow_id": identifier, "type": "add_to_workflow"}], "triggersChanged": True}
            require_fence()
            result = self.op.create_trigger(self.contract.trigger_link_body(tr, root))
            require(result.ok and result.data.get("id"), "trigger outcome uncertain, reconcile without another write")

        def write(key):
            self.client.check_location()
            require_fence()
            created = self.op.create_workflow(draft["name"], draft["folderId"])
            require(created.ok, "workflow allocation uncertain, reconcile the create intent")
            identifier = native_id(created.data.get("id"))
            require(identifier != self.reference, "unexpected workflow allocation")
            from .journal import write_json
            journal.state["operations"]["workflow"]["id"] = identifier
            write_json(journal.path, journal.state)
            self.remember(identifier, draft["name"])
            row, triggers = self.read(identifier)
            require(row["name"] == draft["name"] and row.get("parentId") == draft["folderId"]
                    and row["status"] == "draft" and type(row.get("version")) is int
                    and not triggers and not row.get("workflowData", {}).get("templates"),
                    "the allocated draft is not empty")
            save_steps(identifier, row)
            link_trigger(identifier)
            return identifier

        def partial_state(identifier):
            """Classify a saved draft from independent GETs only.

            'empty' and 'steps' are the exact unfinished states a prior attempt may leave.
            None means the whole approved graph and its trigger are saved and match.
            """
            row, triggers = self.read(identifier)
            require(row.get("name") == draft["name"] and row.get("parentId") == draft["folderId"]
                    and row["status"] == "draft" and type(row.get("version")) is int,
                    "saved workflow is not the approved draft")
            templates = row.get("workflowData", {}).get("templates") or []
            if not templates:
                require(not triggers, "trigger exists without saved steps")
                return "empty"
            if external_mode:
                normalized = normalize_external_templates(templates)
                require(row.get("stopOnResponse") is False and row.get("autoMarkAsRead") is False
                        and row.get("allowMultiple") is draft["allowMultiple"]
                        and digest(definition(normalized, draft["trigger"], row["allowMultiple"]))
                        == digest(definition(draft["templates"], draft["trigger"], draft["allowMultiple"])),
                        "saved draft steps differ from the approved graph")
            else:
                templates = saved_steps(self.client, row)
                require(row.get("stopOnResponse") is False and row.get("autoMarkAsRead") is False
                        and row.get("allowMultiple") is draft["allowMultiple"]
                        and isinstance(templates, list) and len(templates) == 6
                        and digest(definition(templates, draft["trigger"], row["allowMultiple"]))
                        == digest(definition(draft["templates"], draft["trigger"], draft["allowMultiple"])),
                        "saved draft steps differ from the approved graph")
            if not triggers:
                return "steps"
            require(len(triggers) == 1 and triggers[0].get("active") is False,
                    "unexpected saved trigger for a draft")
            current = self.observed(identifier, external=True) if external_mode else self.observed(identifier)
            require(digest(current["definition"]) == digest(wanted), "saved draft differs from the approved graph")
            return None

        def resume(identifier):
            """Finish the same recorded draft under the same approved intent.

            A timeout after allocation or after the step save must not strand the journal.
            One independent read decides which exact write is still missing; nothing is
            reallocated and no other workflow is touched. A changed draft blocks.
            """
            self.client.check_location()
            state = partial_state(identifier)
            if state is None:
                return identifier
            row, triggers = self.read(identifier)
            if state == "empty":
                save_steps(identifier, row)
                saved, triggers = self.read(identifier)
            elif state == "steps":
                # The first attempt may have died after the step PUT and before its
                # before-trigger snapshot; record the same evidence now before the trigger.
                snapshot(identifier, row, "before-trigger")
            if not triggers:
                link_trigger(identifier)
            return identifier

        data_dir = Path(os.environ.get("CAF_DATA_DIR", ""))
        require(data_dir.is_absolute() and data_dir.is_dir() and not data_dir.is_symlink()
                and data_dir.stat().st_uid == os.getuid() and not data_dir.stat().st_mode & 0o077,
                "private Skill 44 lock and snapshot directory required")

        def apply():
            return journal.apply("workflow", intent, write, observe,
                                 ("workflowFolderId", "workflowDigest", "entryTarget"))

        entry = journal.state["operations"].get("workflow")
        resume_id = None
        if "workflow" in journal.state["operations"] and not entry:
            # journal.apply treats a falsy entry as absent (`if entry:`): an empty
            # placeholder is the "not started" state. Reconcile it with an
            # independent read first, then require the normal live approval and
            # gate before any write; a real recorded intent is handled below.
            with self.locks.WriteLock(self.location):
                if observe(None, None) is not None:
                    raise InstallationBlocked(
                        "unbound or duplicate workflow, reconcile before continuing")
            entry = None
        if entry is not None:
            require(isinstance(entry, dict) and entry.get("fingerprint") == expected,
                    "workflow: saved intent conflicts with this revision")
            if entry.get("id"):  # the matching fingerprint covers the name
                self.remember(entry["id"], draft["name"])
            if entry.get("state") == "observed":
                # The draft was already confirmed; an independent re-read is enough.
                with self.locks.WriteLock(self.location):
                    return apply()
            if not entry.get("id"):
                raise InstallationBlocked(
                    "workflow: allocation outcome was never recorded; run workflow_commission.py "
                    "reconcile and adopt the exact empty draft before retrying")
            resume_id = native_id(entry["id"])
            with self.locks.WriteLock(self.location):
                if partial_state(resume_id) is None:
                    return apply()
            # An exact but unfinished draft is not a fresh allocation: only its recorded
            # intent may finish it, after the same live approval and gate are rechecked.

        from .approval import draft_settings, live_reader, request_draft
        draft_settings(plan, packet)
        require(self.location == plan["locationId"], "Wrong workflow location")
        from .journal import write_json
        write_json(journal.path.parent / ("skill44-" + expected + ".json"), packet)
        require_fence()
        approval_id = request_draft(plan, packet)
        with self.locks.WriteLock(self.location), live_reader(plan, packet, approval_id):
            authorize()
            # Only a reconciled and freshly authorized attempt may resume writes.
            reset = getattr(self.op.transport, "_ats_reset_mutation_guard", None)
            if callable(reset):
                reset()
            if resume_id is not None:
                resume(resume_id)
            return apply()
