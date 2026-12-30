"""Execute reviewed native browser captures with separate provider readback."""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from .fence import require_fence
from .highlevel import native_id, owner_tab_mode
from .journal import InstallationBlocked, WriteRefused, digest
from .native import _load_skill6
from .plan import https

_BROWSER_MUTATIONS = {"click", "fill", "check", "select", "press", "drag"}
OWNER_TAB_PUBLISH = ("Owner-tab mode has no browser: press Publish on the automation in your own tab, "
                     "then press Retry in Command Center.")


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


def _resolve(value, values, *, url=False):
    if isinstance(value, str):
        def substitute(match):
            name = match[1]
            if name not in values or not isinstance(values[name], (str, int)):
                raise InstallationBlocked("Captured provider control uses an unbound resource")
            value = str(values[name])
            return quote(value, safe="") if url else value
        return re.sub(r"\$\{([A-Za-z][A-Za-z0-9_]*)\}", substitute, value)
    if isinstance(value, dict):
        return {key: _resolve(item, values, url=url) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(item, values, url=url) for item in value]
    return value


def _locator(frame, descriptor):
    kind = descriptor.get("by")
    value = descriptor.get("value")
    if not isinstance(value, str) or not value:
        raise InstallationBlocked("Captured readback is missing its native locator")
    if kind == "role":
        return frame.get_by_role(descriptor["role"], name=value, exact=True)
    if kind == "text":
        return frame.get_by_text(value, exact=True)
    if kind == "label":
        return frame.get_by_label(value, exact=True)
    if kind == "placeholder":
        return frame.get_by_placeholder(value, exact=True)
    if kind == "css":
        return frame.locator(value)
    raise InstallationBlocked("Unsupported captured readback selector")


def run_capture(client, name, plan, bindings, *, mutate=False):
    if mutate and owner_tab_mode() and name == "workflow-published":
        raise WriteRefused(OWNER_TAB_PUBLISH)
    capture = client._section("nativeOperations").get(name)
    if (not isinstance(capture, dict) or capture.get("scope") != client.scope
            or not isinstance(capture.get("evidenceRef"), str) or not capture["evidenceRef"]
            or "targetDigest" not in capture or not capture.get("readback") or not capture.get("extract")):
        raise InstallationBlocked(f"Missing independently readable scoped capture for {name}")
    # Targets and approved choices are hashed into the profile before write
    # authorization. Dynamic IDs come from earlier independently read steps.
    role = capture.get("bindingRole")
    required_role = {"agent-actions": "agentId", "agent-arm": "agentId", "handoff-active": "agentId",
                     "deployment-rollback": "workflowId", "workflow-definition": "workflowId",
                     "workflow-draft": "workflowId", "workflow-published": "workflowId",
                     "prior-workflow-draft": "workflowId", "workflow-revise": "workflowId"}.get(name)
    if _is_external(plan, bindings) and required_role == "agentId":
        raise InstallationBlocked(f"{name}: external installations have no native agent capture")
    if role != required_role:
        raise InstallationBlocked(f"{name}: capture does not match its authorized resource role")
    expected = native_id(bindings.get(role)) if role else None
    approved = {key: plan.get(key) for key in (
        "name", "url", "number", "goal", "prefix", "runtime", "knowledgeVersion", "goalFields", "reentry", "guard", "pilot", "permissionRevision", "installationId", "owner", "backupOwner",
    )}
    capture_target = {"scope": client.scope, "operation": name, "approved": approved,
                      "bindingRole": role, "commandRevision": plan.get("commandRevision")}
    if name == "workflow-revise":
        capture_target["transition"] = capture.get("transition")
        checks = capture.get("before")
        if (not isinstance(checks, list) or not checks or any(
                not step.get("action", "").startswith("expect_") for step in checks)):
            raise InstallationBlocked("Workflow edit requires a positive paused-draft precondition")
    if digest(capture_target) != capture["targetDigest"]:
        raise InstallationBlocked(f"{name}: captured controls do not match the approved revision")
    data = {**{key: value for key, value in plan.items() if key not in ("fence", "runId")},
            **{k: v for k, v in bindings.items() if k.endswith(("Id", "Digest"))}}
    for key in ("conversationResponder", "responderDigest"):
        if key in bindings:
            data[key] = bindings[key]
        elif key in plan:
            data[key] = plan[key]
    if name in ("workflow-create", "workflow-definition", "workflow-revise"):
        from .routes import workflow_values
        values = workflow_values(plan, bindings, client._section("guard"))
        data.update({key: (json.dumps(value, separators=(",", ":")) if isinstance(value, dict) else value)
                     for key, value in values.items()})
    phase = capture["mutation" if mutate else "readback"]
    if not isinstance(phase, dict) or not isinstance(phase.get("steps"), list) or not phase["steps"]:
        raise InstallationBlocked(f"{name}: missing captured {'write' if mutate else 'read'} controls")
    steps = _resolve(phase["steps"], data)
    if name == "workflow-revise" and mutate:
        steps = _resolve(capture["before"], data) + steps
    can_write = any(step.get("action") in _BROWSER_MUTATIONS for step in steps)
    terminal = capture.get("terminal")
    if terminal and name != "workflow-published":
        raise InstallationBlocked("Only a workflow publication can use a dedicated terminal control")
    if can_write != mutate and not (mutate and terminal):
        raise InstallationBlocked(f"{name}: capture read and write rails are not separated")
    url = https(_resolve(phase["url"], data, url=True))
    prefix = f"/v2/location/{client.location}/"
    if (f"{url.scheme}://{url.netloc}" != client.origin or not url.path.startswith(prefix)
            or url.query or url.fragment or not re.fullmatch(r"/[A-Za-z0-9/_-]+", url.path)):
        raise InstallationBlocked("Captured native control points outside the approved CRM location")
    # A write to an existing object must anchor to its exact inventoried route.
    if expected and expected not in url.path.split("/"):
        raise InstallationBlocked(f"{name}: capture route omits the bound native object ID")
    _, ui = _load_skill6()
    scope = {"start_url": url.geturl(), "location_id": client.location, "location_name": client.location_name}
    step = {"id": "ats-captured-control", "action": "options", "capture_source": capture["evidenceRef"],
            "steps": steps}
    if phase.get("frame"):
        step["frame"] = phase["frame"]
    job = ui.validate_job({**scope, "steps": [step], "publish": False}, client.state_root)
    with client.browser(plan) as page:
        page.goto(url.geturl(), wait_until="domcontentloaded", timeout=45000)
        ui.assert_tenant(page, scope)
        if page.url.rstrip("/") != url.geturl().rstrip("/"):
            raise InstallationBlocked("Captured native operation navigated to another object")
        if mutate:
            require_fence()
            ui.options(page, {**job["steps"][0], "_context": scope})
            if terminal:
                from .publication import terminal as publish
                if not plan.get("publish") or not capture.get("approvalRef"):
                    raise InstallationBlocked("Workflow publication requires explicit scoped approval")
                from ghl_publish_approval import PublishApprovalError, require_live_write
                try:
                    require_live_write(capture["approvalRef"], location_id=client.location)
                except PublishApprovalError:
                    raise InstallationBlocked(
                        "Workflow publication approval is missing, revoked, expired or for another location") from None
                publish(ui, page, scope, terminal)
            return
        try:
            ui.options(page, {**job["steps"][0], "_context": scope})
        except ui.Stop:
            before = _resolve(capture.get("before"), data)
            if not before or not isinstance(before, list) or any(not a.get("action", "").startswith("expect_") for a in before):
                raise InstallationBlocked("Missing positive native precondition evidence before mutation") from None
            before_job = ui.validate_job({**scope, "steps": [{**step, "steps": before}], "publish": False},
                                         client.state_root)
            ui.options(page, {**before_job["steps"][0], "_context": scope})
            return None
        frame = page.frame_locator('iframe[name="' + phase["frame"] + '"]') if phase.get("frame") else page
        observed = {}
        for key, descriptor in _resolve(capture["extract"], data).items():
            locator = _locator(frame, descriptor)
            if locator.count() != 1 or not locator.is_visible():
                raise InstallationBlocked(f"{name}: captured readback field {key} is missing or ambiguous")
            read = descriptor.get("read")
            if read == "value":
                result = locator.input_value()
            elif read == "text":
                result = locator.inner_text().strip()
            elif read == "attribute":
                result = locator.get_attribute(descriptor["attribute"])
            elif read == "json":
                raw = locator.inner_text()
                if len(raw) > 512 * 1024:
                    raise InstallationBlocked("Captured native JSON readback exceeds its expected bound")
                result = json.loads(raw)
            else:
                raise InstallationBlocked("Unknown captured provider readback mode")
            if "pattern" in descriptor:
                match = re.fullmatch(descriptor["pattern"], result or "")
                if match is None or "value" not in match.groupdict():
                    raise InstallationBlocked("Captured CRM value does not identify the expected record")
                result = match["value"]
            observed[key] = result
        if expected and observed.get("id") != expected:
            raise InstallationBlocked(f"{name}: native readback identifies another bound resource")
        required = _resolve(capture.get("expected", {}), data)
        if any(digest(observed.get(key)) != digest(value) for key, value in required.items()):
            raise InstallationBlocked("Observed native object differs from the approved readback")
        return observed


def capture_operation(client, state, name, plan, bindings, fields, *, known_id=None):
    capture = client._section("nativeOperations").get(name)
    if not isinstance(capture, dict):
        raise InstallationBlocked(f"Missing scoped native operation capture for {name}")
    intent = {
        "name": name, "scope": client.scope, "bindings": bindings,
        "mutation": digest({key: capture.get(key) for key in ("scope", "targetDigest", "bindingRole", "mutation")}),
    }

    def observe(_identifier, _key):
        value = run_capture(client, name, plan, bindings)
        if value is not None:
            native_id(value.get("id"))
            if name == "workflow-create" and isinstance(value.get("definition"), dict):
                from .provider import workflow_digest  # refuses a credential that is not approved
                value = dict(value, workflowDigest=workflow_digest(value["definition"], client))
            if name in ("agent-create", "workflow-create") and name not in state.state["operations"] and not known_id:
                raise InstallationBlocked(f"{name}: an existing object has no matching installation intent")
            if any(key not in value for key in fields):
                raise InstallationBlocked(f"{name}: capture is missing required readback")
        return value

    def write(key):
        run_capture(client, name, plan, bindings, mutate=True)
        observed = observe(known_id, key)
        if observed is None:
            raise InstallationBlocked(f"{name}: native write requires independent receipt recovery")
        return observed["id"]

    return state.apply(name, intent, write, observe, fields, known_id)
