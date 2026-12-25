"""Managed Skill 44 draft writer and independent native workflow + trigger reader.

Only a newly allocated draft in the current fenced journal can receive steps.
The example is a schema reference, never an installation or a bot selection.
"""
from __future__ import annotations

import os
import json
from pathlib import Path
import sys
import time
from urllib.parse import quote, urlencode
from uuid import NAMESPACE_URL, uuid5

from .fence import require_fence
from .highlevel import native_id
from .journal import InstallationBlocked, digest
from .routes import verify_saved_graph, workflow_values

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


def compile_draft(client, plan, bindings):
    if plan.get("reentry") == "pilot-every-message" and (plan.get("pilot") is not True or plan.get("pilotEveryMessage") is not True):
        raise InstallationBlocked("Every-message restart is restricted to a private pilot")
    capture = client.workflow_capture(plan, bindings)
    values = workflow_values(plan, bindings, capture["guardBinding"])
    values["ACTIVE"] = "active"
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
        if role == "eligible":
            step["branches"] = {capture["claimedBranch"]: ids["attribute"], "no": ids["declinedEnd"]}
        elif not role.endswith("End"):
            step["next"] = ids[ROLES[order + 1]]
        templates.append(step)
    trigger = render(TRIGGER, values)
    graph = definition(templates, trigger, plan["reentry"] in ("repeat", "pilot-every-message"))
    root = verify_saved_graph(plan, bindings, capture, capture["guardBinding"], graph, managed=True)
    require(root == ids["guard"], "the trigger must target the guard")
    client.check_workflow_graph(plan, bindings, graph, draft=True)
    return {"name": plan["name"], "folderId": client._section("skill44")["workflowFolderId"],
            "templates": templates, "trigger": trigger, "allowMultiple": plan["reentry"] in ("repeat", "pilot-every-message")}


def approval_intent(client, plan, bindings):
    """Return exactly what the local Command Center automation_write record must cover."""
    return {"scope": client.scope, "installationId": plan["installationId"],
            "permissionRevision": plan["permissionRevision"], "draft": compile_draft(client, plan, bindings),
            "translationReceipt": bindings["translationReceipt"], "line": plan["number"]}


def operator_input(client, plan, bindings):
    """Assemble the exact approval and Skill 44 inputs from the leased, frozen plan."""
    native_id(bindings.get("agentId"))
    require(bindings.get("translationReceipt") and
            bindings["translationReceipt"] == client.agent_action_capture(plan, bindings["agentId"])["translationReceipt"],
            "unbound agent translation")
    intent = approval_intent(client, plan, bindings)
    action = "workflow-create"
    obj = intent["draft"]["name"]
    expected = digest(intent)
    scope = {"location_id": client.location, "action": action, "object_key": obj}
    return {"schema": "ats.skill44.operator.v1", "enabled": False,
            "intent": intent, "approval": {"kind": "automation_write", "plan_hash": "sha256:" + expected,
                                           "scope": json.dumps(scope, separators=(",", ":"))},
            "operatorSettings": {"CAF_WRITE_ACTION": action, "CAF_OBJECT_KEY": obj,
                                 "CAF_PLAN_SHA256": expected, "CAF_DRAFT_ONLY": "true"}}


class Workflow:
    def __init__(self, client):
        self.client = client
        self.location = client.location
        self.company = client._section("target")["providerCompanyId"]
        self.reference = client._section("skill44")["reference"]["workflowId"]
        adapter, self.paths, self.contract, self.locks, self.snapshots, self.gate, self.degrade = load_engine()
        self.op = adapter.InternalAdapter(self.location)
        from .principal_binding import bind_transport
        self.principal_binding = self.client._section("skill44").get("principalBinding")
        bind_transport(self.op.transport, self.principal_binding, scope=self.client.scope,
                       permission=self.client.profile["permissionRevision"], company=self.company,
                       tenant=os.environ.get("AD_TO_TEXT_TENANT_ID"),
                       installation=self.client.routes["installationId"])

    def read(self, identifier):
        identifier = native_id(identifier)
        require(identifier != self.reference, "reference workflow is read-only")
        result = self.op.get_workflow(identifier)
        require(result.ok, "cannot reopen the campaign workflow")
        row = result.data
        require(row.get("locationId") == self.location and row.get("companyId") == self.company
                and row.get("id") == identifier and row.get("type") == "workflow"
                and row.get("deleted") is False and row.get("status") in ("draft", "published"),
                "workflow identity or status mismatch")
        # Separate read emitted by the managed advanced canvas. The workflow GET
        # alone does not include the actual saved trigger filters.
        path = self.paths.trigger_create(self.location) + "?" + urlencode({"workflowId": identifier})
        triggers = self.op.transport.request("GET", path)
        require(isinstance(triggers, list), "trigger inventory unavailable")
        return row, triggers

    def observed(self, identifier):
        row, triggers = self.read(identifier)
        require(len(triggers) == 1, "expected one native trigger")
        tr = triggers[0]
        require(tr.get("workflow_id") == identifier and tr.get("location_id") == self.location
                and tr.get("deleted") is False and tr.get("masterType") == "highlevel"
                and tr.get("active") is (row["status"] == "published")
                and tr.get("actions") == [{"workflow_id": identifier, "type": "add_to_workflow"}]
                and tr.get("name") == TRIGGER["name"] and tr.get("schedule_config") == {},
                "incorrect native trigger routing or status")
        templates = row["workflowData"]["templates"]
        require(len(templates) == 6 and tr.get("targetActionId") == templates[0]["id"]
                and row.get("stopOnResponse") is False and row.get("autoMarkAsRead") is False
                and type(row.get("allowMultiple")) is bool, "unknown execution order or workflow settings")
        by_id = {item["id"]: item for item in templates}
        for ix, item in enumerate(templates):
            require(item.get("order") == ix and not item.get("goto")
                    and set(item) <= {"id", "name", "type", "attributes", "workflowsActionType", "order",
                                     "parentKey", "next", "branches", "advanceCanvasMeta", "cat"},
                    "unexpected action metadata")
            links = list(item.get("branches", {}).values()) + ([item["next"]] if item.get("next") else [])
            require(all(target in by_id and by_id[target].get("parentKey") == item["id"] for target in links),
                    "changed native branch ownership")
        require(not templates[0].get("parentKey"), "invalid root")
        graph = definition(templates, {k: tr[k] for k in TRIGGER}, row["allowMultiple"])
        graph.update(name=row["name"], folderId=native_id(row["parentId"]), targetActionId=tr["targetActionId"])
        return {"id": identifier, "status": row["status"], "workflowFolderId": graph["folderId"], "definition": graph}

    def create(self, plan, bindings, journal):
        from .provider import workflow_digest
        packet = operator_input(self.client, plan, bindings)
        intent = packet["intent"]
        draft = intent["draft"]
        expected = digest(intent)
        root = draft["templates"][0]["id"]
        wanted = dict(definition(draft["templates"], draft["trigger"], draft["allowMultiple"]),
                      name=draft["name"], folderId=draft["folderId"], targetActionId=root)

        def observe(identifier, key):
            self.client.check_location()
            from .workflow_inventory import bounded_inventory
            rows = bounded_inventory(self.location, self.company, self.reference, self.principal_binding)
            matches = [row for row in rows if row.get("name") == draft["name"]]
            if not matches:
                return None
            require(len(matches) == 1 and identifier and matches[0].get("id") == identifier,
                    "unbound or duplicate workflow, reconcile before continuing")
            current = self.observed(identifier)
            require(current["status"] == "draft" or "workflow-published" in journal.state["operations"],
                    "unexpected active campaign")
            require(digest(current["definition"]) == digest(wanted), "saved draft differs from the approved graph")
            return {"id": identifier, "workflowFolderId": draft["folderId"], "workflowDigest": workflow_digest(wanted)}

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
            reference = read_reference(self.client, self.reference, operator=self.op)
            require(reference["version"] == self.client._section("skill44")["reference"]["version"],
                    "reference changed after approval")

        def snapshot(identifier, row, label):
            # Avoid persisting provider-signed storage URLs or user profile data.
            snap = {k: row[k] for k in ("name", "version", "workflowData", "allowMultiple", "status") if k in row}
            self.snapshots.capture_payload(self.location, identifier, snap, label)

        def save_steps(identifier, row):
            snapshot(identifier, row, "before-steps")
            body = self.contract.save_steps_body(draft["name"], draft["templates"], row["version"])
            body["allowMultiple"] = draft["allowMultiple"]
            require_fence()
            require(self.op.put_workflow(identifier, body).ok, "could not confirm guarded draft save")
            saved, triggers = self.read(identifier)
            require(saved["status"] == "draft" and saved["name"] == draft["name"] and not triggers
                    and saved.get("allowMultiple") is draft["allowMultiple"]
                    and saved.get("parentId") == draft["folderId"]
                    and digest(definition(saved["workflowData"]["templates"], draft["trigger"], saved["allowMultiple"]))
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
            current = self.observed(identifier)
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
            return journal.apply("workflow", intent, write, observe, ("workflowFolderId", "workflowDigest"))

        entry = journal.state["operations"].get("workflow")
        resume_id = None
        if "workflow" in journal.state["operations"] and not entry:
            # journal.apply treats a falsy entry as absent (`if entry:`): an empty
            # placeholder is the "not started" state. Take its observe-before-write
            # path; a real recorded intent is handled by the block below.
            with self.locks.WriteLock(self.location):
                return apply()
        if entry is not None:
            require(isinstance(entry, dict) and entry.get("fingerprint") == expected,
                    "workflow: saved intent conflicts with this revision")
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

        from .approval import live_reader, request_draft
        from .journal import write_json
        write_json(journal.path.parent / ("skill44-" + expected + ".json"), packet)
        require_fence()
        approval_id = request_draft(plan, packet)
        with self.locks.WriteLock(self.location), live_reader(plan, packet, approval_id):
            authorize()
            if resume_id is not None:
                resume(resume_id)
            return apply()
