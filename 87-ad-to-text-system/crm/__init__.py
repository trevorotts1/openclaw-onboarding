"""Installation and lifecycle entry points for the Ad to Text worker."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import time

from .domain import publication_permitted
from .fence import fenced, require_fence
from .guard import claim_inbound
from .highlevel import HighLevel, native_id
from .journal import InstallationBlocked, open_journal, digest
from .media import campaign_media_folder, upload_media
from .native import attach_domain, draft_page, verify_domain
from .plan import IDENTITY, identity, install_plan
from .provider import ensure_agent, ensure_workflow, managed_client, workflow_digest, captured_working_hours

__all__ = ["InstallationBlocked", "claim_inbound", "command", "install", "upload_media"]

_EXTERNAL_BINDING_ORDER = (
    "funnelId", "funnelFolderId", "pageId", "stepId", "conversationResponder",
    "responderDigest", "workflowId", "url", "pageContentDigest", "workflowDigest",
    "skill44Receipt", "workflowApi", "workflowDriver",
)
_FORBIDDEN_EXTERNAL_KEYS = ("agentId", "agentName", "translationReceipt")


def _is_external(plan=None, bindings=None):
    """Classify an external plan or deployment by its verified responder binding."""
    try:
        from . import plan as plan_module
        checker = getattr(plan_module, "is_external", None)
    except ImportError:
        checker = None
    if callable(checker):
        try:
            return bool(checker(plan=plan, bindings=bindings))
        except TypeError:
            return bool(checker(plan, bindings))
    for source in (plan, bindings):
        if isinstance(source, dict) and "conversationResponder" in source:
            return True
    return False


def _external_responders():
    try:
        from . import plan as plan_module
        return tuple(getattr(plan_module, "EXTERNAL_RESPONDERS",
                             ("openclaw", "crm_sender_pro")))
    except ImportError:
        return ("openclaw", "crm_sender_pro")


def _require_external_responder_binding(plan, bindings=None, record=None):
    """Require a plan and optional bindings to match a verified responder record."""
    responders = _external_responders()
    if not isinstance(plan, dict):
        raise InstallationBlocked("External installation plan must be a JSON object")
    responder = plan.get("conversationResponder")
    responder_digest = plan.get("responderDigest")
    if (not isinstance(responder, str) or responder not in responders
            or not isinstance(responder_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", responder_digest)):
        raise InstallationBlocked("External plan is missing its verified responder binding")
    planned = plan.get("responderBinding")
    if planned is not None:
        if (not isinstance(planned, dict)
                or planned.get("schema") != "ats.responder-binding.v1"
                or planned.get("conversationResponder") != responder
                or digest(planned) != responder_digest):
            raise InstallationBlocked("External plan responder binding does not match its digest")
        scope = planned.get("scope")
        if not isinstance(scope, dict):
            raise InstallationBlocked("External plan responder binding scope is missing")
        for key in ("companyId", "workspaceId", "locationId", "installationId"):
            if key in plan and scope.get(key) != plan.get(key):
                raise InstallationBlocked("External plan responder scope differs from the installation")
    if record is not None:
        if (not isinstance(record, dict)
                or record.get("schema") != "ats.responder-binding.v1"
                or record.get("conversationResponder") != responder
                or digest(record) != responder_digest):
            raise InstallationBlocked("Verified responder binding differs from the frozen plan")
    if bindings is not None:
        if (not isinstance(bindings, dict)
                or bindings.get("conversationResponder") != responder
                or bindings.get("responderDigest") != responder_digest):
            raise InstallationBlocked("External bindings do not match the frozen plan responder")
    return responder_digest


def _validate_external_bindings(plan, bindings, *, complete=True):
    try:
        from . import plan as plan_module
        validator = getattr(plan_module, "validate_external_bindings", None)
    except ImportError:
        validator = None
    if callable(validator):
        result = validator(bindings, plan, complete=complete)
        if result is False:
            raise InstallationBlocked("External deployment bindings do not match the frozen plan")
        return bindings
    if not isinstance(bindings, dict):
        raise InstallationBlocked("External deployment bindings must be a JSON object")
    for key in _FORBIDDEN_EXTERNAL_KEYS:
        if key in bindings:
            raise InstallationBlocked(
                "External deployment bindings must omit native agent and translation fields")
    responder = bindings.get("conversationResponder")
    responder_digest = bindings.get("responderDigest")
    if (not isinstance(responder, str) or responder not in _external_responders()
            or not isinstance(responder_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", responder_digest)):
        raise InstallationBlocked("External deployment bindings require a verified responder binding")
    if plan is not None:
        if (not isinstance(plan, dict)
                or plan.get("conversationResponder") != responder
                or plan.get("responderDigest") != responder_digest):
            raise InstallationBlocked("External installation plan responder does not match the bindings")
    if complete:
        for key in _EXTERNAL_BINDING_ORDER:
            value = bindings.get(key)
            if not isinstance(value, str) or not value.strip():
                raise InstallationBlocked(f"External deployment bindings require {key}")
        if (bindings.get("workflowApi") != "managed"
                or bindings.get("workflowDriver") != "skill44-draft"):
            raise InstallationBlocked("External deployment bindings require the managed Skill 44 route")
        if "bindingDigest" in bindings and bindings["bindingDigest"] != _external_binding_digest(bindings):
            raise InstallationBlocked("External binding digest does not match the frozen bindings")
    return bindings


def _external_binding_digest(bindings):
    try:
        from . import plan as plan_module
        helper = getattr(plan_module, "external_binding_digest", None)
    except ImportError:
        helper = None
    if callable(helper):
        return helper(bindings)
    if not isinstance(bindings, dict):
        raise InstallationBlocked("External deployment bindings must be a JSON object")
    ordered = []
    for key in _EXTERNAL_BINDING_ORDER:
        if key not in bindings:
            raise InstallationBlocked(f"External deployment bindings are missing {key}")
        ordered.append(bindings[key])
    return digest(ordered)


def _refresh_external_binding_digest(bindings):
    if "bindingDigest" in bindings:
        bindings["bindingDigest"] = _external_binding_digest(bindings)


# shortcut: empty until the sealed stop check passes. A stop turns on the contact's CRM SMS Do Not Disturb
# (crm/dnd.py); add "openclaw" then, behind the live proof below. CRM Sender Pro stays off until proven live.
ARMABLE_RESPONDERS = ()


def _require_armable(responder, plan):
    """The one refusal for every arming route: install, resume and import adoption."""
    if responder not in ARMABLE_RESPONDERS:
        raise InstallationBlocked(f'{responder} cannot be armed: nothing here stops every text after an opt-out')
    from . import dnd
    if not dnd.valid_proof(plan.get("locationId"), plan.get("number"), time.time()):
        raise InstallationBlocked(
            f'{responder} cannot be armed: this account has no current proof that a stop blocks every text '
            '(run python3 -m crm.dnd prove CONTACT_ID)')


def _require_external_install_responder(job, plan):
    """Re-read the operator responder files and require the frozen external plan."""
    responders = _external_responders()
    if not isinstance(plan, dict) or plan.get("conversationResponder") not in responders:
        raise InstallationBlocked("External installation requires a verified external conversation responder")
    try:
        from . import plan as plan_module
        verifier = getattr(plan_module, "verify_external_responder", None)
    except ImportError:
        verifier = None
    if not callable(verifier):
        raise InstallationBlocked("Verified external responder validation is unavailable")
    record = verifier(job, plan)
    if (not isinstance(record, dict)
            or record.get("schema") != "ats.responder-binding.v1"
            or record.get("conversationResponder") != plan.get("conversationResponder")
            or not isinstance(record.get("scope"), dict)):
        raise InstallationBlocked("Verified external responder binding is incomplete")
    _require_external_responder_binding(plan, record=record)
    _require_armable(record["conversationResponder"], plan)
    planned = plan.get("responderBinding")
    if planned is not None and (not isinstance(planned, dict) or digest(planned) != digest(record)):
        raise InstallationBlocked("Frozen responder binding does not match the verified operator binding")
    for source in (job, plan):
        if isinstance(source, dict) and "approvals" in source:
            approvals = source.get("approvals")
            if (not isinstance(approvals, dict)
                    or approvals.get("plan") is not True
                    or approvals.get("crmWrites") is not True
                    or approvals.get("publish") is not True
                    or approvals.get("nativeTranslation") is not False):
                raise InstallationBlocked(
                    "External installation approvals must include plan, crmWrites and publish "
                    "and withhold native translation")
    return record


def _verify_readiness(plan, readiness):
    if (not isinstance(readiness, dict) or any(readiness.get(k) != plan[k] for k in IDENTITY)
            or readiness.get("verifiedLine") != plan["number"] or readiness.get("verifiedUrl") != plan["url"]
            or readiness.get("nativeOnly") is not True or readiness.get("guardAuthenticated") is not True
            or readiness.get("ownershipEnforced") is not True or readiness.get("owner") != plan["owner"]
            or readiness.get("backupOwner") != plan["backupOwner"]):
        raise InstallationBlocked("CRM capability assessment could not establish the client location, line and native ownership")
    if readiness.get("goalReady") is not True:
        raise InstallationBlocked(f"Verified CRM prerequisites are missing for {plan['goal']}")
    if plan["goal"] == "book":
        calendar = readiness.get("calendar")
        if (not isinstance(calendar, dict)
                or calendar.get("locationId") != plan["locationId"] or calendar.get("active") is not True
                or calendar.get("timeZone") != plan["goalFields"]["timeZone"]
                or ("calendarId" in plan["goalFields"] and calendar.get("id") != plan["goalFields"]["calendarId"])
                or ("bookingLink" in plan["goalFields"] and calendar.get("url") != plan["goalFields"]["bookingLink"])):
            raise InstallationBlocked("The CRM did not independently reconcile the approved active calendar")
    if _is_external(plan):
        driver = readiness.get("workflowDriver")
        if driver is None:
            for key in ("routeFields", "routes"):
                fields = readiness.get(key)
                if isinstance(fields, dict) and fields.get("workflowDriver") is not None:
                    driver = fields.get("workflowDriver")
                    break
        if readiness.get("workflowApi") != "managed" or driver != "skill44-draft":
            raise InstallationBlocked("External installation requires the managed Skill 44 workflow transport")
        observed = readiness.get("responderBinding")
        if observed is not None:
            planned = plan.get("responderBinding")
            planned_digest = plan.get("responderDigest")
            planned_responder = plan.get("conversationResponder")
            if isinstance(observed, str):
                if not re.fullmatch(r"[0-9a-f]{64}", observed):
                    raise InstallationBlocked("External responder binding evidence is malformed")
                expected_digest = digest(planned) if isinstance(planned, dict) else planned_digest
                if observed != expected_digest:
                    raise InstallationBlocked(
                        "External responder binding evidence does not match the frozen plan")
            elif isinstance(observed, dict):
                if observed.get("conversationResponder") != planned_responder:
                    raise InstallationBlocked(
                        "External responder binding evidence names another responder")
                if "schema" in observed or "scope" in observed:
                    if isinstance(planned, dict):
                        if observed != planned:
                            raise InstallationBlocked(
                                "External responder binding evidence does not match the frozen plan")
                    elif (observed.get("schema") != "ats.responder-binding.v1"
                            or digest(observed) != planned_digest):
                        raise InstallationBlocked(
                            "External responder binding evidence does not match the frozen plan")
                elif ("responderDigest" in observed
                        and observed.get("responderDigest") != planned_digest):
                    raise InstallationBlocked(
                        "External responder digest evidence does not match the frozen plan")
            else:
                raise InstallationBlocked("External responder binding evidence is malformed")


def _operation(state, bridge, name, plan, bindings, required, fields, *, expected_id=None):
    intent = {"scope": {k: plan[k] for k in IDENTITY}, "bindings": bindings, "required": required}

    def observe(expected, key):
        result = bridge.observe(name, plan, bindings, key)
        if result is None:
            return None
        if (not isinstance(result, dict) or result.get("locationId") != plan["locationId"]
                or result.get("campaignId") != plan["campaignId"]
                or result.get("revision") != plan["revision"] or result.get("operationKey") != key):
            raise InstallationBlocked(f"{name}: operation receipt does not bind the target campaign")
        if expected and result.get("id") != expected:
            raise InstallationBlocked(f"{name}: operation readback identified another native resource")
        if any(digest(result.get(k)) != digest(v) for k, v in required.items()):
            return None
        if any(key not in result for key in fields):
            raise InstallationBlocked(f"{name}: readback is missing required evidence")
        return result

    def mutate(key):
        require_fence()
        return bridge.mutate(name, plan, bindings, key)

    return state.apply(name, intent, mutate,
                       observe, fields, expected_id)


def _set_workflow(state, api, bridge, plan, bindings, active, api_route, *, prior=False):
    workflow_id = native_id(bindings.get("workflowId"))
    status = "published" if active else "draft"
    operation = "prior-workflow-draft" if prior else "workflow-" + status
    if (api_route not in ("managed", "v3") or not bindings.get("workflowDigest")
            or bindings.get("workflowDriver") != bridge.routes.get("workflowDriver")
            or not prior and bridge.routes["workflowApi"] != api_route):
        raise InstallationBlocked("Workflow transport is not bound to this authorized deployment")
    if api_route != "v3":
        return _operation(state, bridge, operation, plan, bindings, {"status": status},
                          ("status",), expected_id=workflow_id)

    def observe(_id, _key):
        current = api.workflow_definition(workflow_id)
        if current.get("warnings") or workflow_digest(current["definition"], bridge) != bindings["workflowDigest"]:
            raise InstallationBlocked("Remote workflow graph changed; reconcile the approved deployment")
        if current.get("status") != status:
            return None
        if active and not _is_external(plan, bindings):  # published by hand counts too
            from .routes import require_bound_guard
            require_bound_guard(lambda: current["definition"].get("actions"), lambda: bridge._section("guard"),
                                InstallationBlocked)
        return {"id": workflow_id, "status": status}

    def mutate(_key):
        if active and not _is_external(plan, bindings):
            from .routes import require_bound_guard
            require_bound_guard(lambda: api.workflow_definition(workflow_id)["definition"].get("actions"),
                                lambda: bridge._section("guard"))
        result = api.workflow_status(workflow_id, status)
        if result.get("status") != status or result.get("workflowId") != workflow_id:
            raise InstallationBlocked("Workflow status mutation did not return the scoped target")
        return workflow_id

    return state.apply(operation, {"workflow": workflow_id, "status": status,
                       "graph": bindings["workflowDigest"]}, mutate, observe, ("status",), workflow_id)


def _require_publish(plan):
    if not publication_permitted(plan):
        raise InstallationBlocked("Campaign publication is unavailable under the current approval or draft-only setting")


# shortcut: pilot only while the opt-out screen is missing. Drop this commit once SC is in.
def _require_pilot(source, pilot_only):
    """The CRM's own bot is armed, published, resumed or adopted only for the pilot that was provisioned."""
    from .registered_lines import verify_registration
    # The writer never gets the list itself, so two sources must agree: its signed registration (which also has to
    # match AD_TO_TEXT_PILOT_ONLY, and can outlive a profile change) and the job, down to the contact list's digest.
    try:
        signed = verify_registration(os.environ, "WRITER")[0]
        registered = (signed["pilotOnly"] is True and "pilotContacts" in signed
                      and signed["pilotContacts"] == source.get("pilotContactDigest")
                      and all(signed["scope"][k] == source.get(k)
                              for k in ("companyId", "workspaceId", "locationId", "installationId")))
    except Exception:
        registered = False
    if not registered or pilot_only is not True:
        raise InstallationBlocked("The opt-out screen isn't installed, so the CRM bot can be turned on "
                                  "only for the one-contact pilot it was provisioned for")


def _require_native_install_responder(job, plan):
    """Require the verified installation responder binding to permit native setup."""
    state_dir = os.environ.get("AD_TO_TEXT_CRM_STATE_DIR", "")
    if not isinstance(state_dir, str) or not state_dir.strip():
        raise InstallationBlocked(
            "Verified installation responder binding source is absent: "
            "AD_TO_TEXT_CRM_STATE_DIR is not configured")

    def value(source, key):
        if not isinstance(source, dict):
            return None
        candidate = source.get(key)
        return candidate if isinstance(candidate, str) and candidate.strip() else None

    expected = {}
    for key in ("companyId", "workspaceId", "locationId"):
        selected = value(plan, key)
        if selected is None:
            raise InstallationBlocked(
                f"Verified installation scope is missing {key} for responder binding")
        expected[key] = selected
    installation_id = value(job, "installationId") or value(plan, "installationId")
    if installation_id is None:
        raise InstallationBlocked(
            "Verified installation scope is missing installationId for responder binding")
    expected["installationId"] = installation_id
    origin = (job.get("origin") or job.get("commandOrigin")) if isinstance(job, dict) else None
    if origin is not None:
        expected["origin"] = origin
    if isinstance(job, dict) and job.get("tenantId") is not None:
        expected["tenantId"] = job.get("tenantId")

    from .responder import load_installation_binding, require_native_install
    binding = load_installation_binding(state_dir, expected)
    approvals = job.get("approvals")
    if not isinstance(approvals, dict) or any(
            approvals.get(key) is not True for key in ("plan", "nativeTranslation", "crmWrites")):
        raise InstallationBlocked("Native installation requires plan, translation and CRM write approval")
    return require_native_install(binding, scope=expected)


def _monitor(emit, stage, action):
    emit(stage, "running", {})
    try:
        result = action()
    except InstallationBlocked as exc:
        emit(stage, "blocked", {"issue": str(exc)})
        raise
    except Exception as exc:
        issue = f"CRM {stage} step failed ({type(exc).__name__}); inspect the saved provider intent"
        emit(stage, "blocked", {"issue": issue})
        raise InstallationBlocked(issue) from None
    emit(stage, "review", {})
    return result


def _pin(state, bridge):
    pinned = {key: bridge.routes[key] for key in (
        "installationId", "permissionRevision", "connectionRef", "agentApi", "agentActionsApi", "workflowApi")}
    if "workflowDriver" in bridge.routes:
        pinned["workflowDriver"] = bridge.routes["workflowDriver"]
    state.pin_routes(pinned)


def _recheck(bridge, plan, bindings):
    current = bridge.preflight(plan)
    _verify_readiness(plan, current)
    bridge.verify_agent(plan, bindings, current, armed=True)
    if _is_external(plan, bindings):
        _validate_external_bindings(plan, bindings)
        _require_external_responder_binding(plan, bindings)
    observed = bridge.observe("workflow-handoff", plan, bindings, digest(["readback", bindings["workflowId"]]))
    if (not observed or observed.get("id") != bindings["workflowId"]
            or observed.get("skill44Receipt") != bindings.get("skill44Receipt")
            or observed.get("status") != "published" or observed.get("singleResponder") is not True):
        raise InstallationBlocked("Workflow or responder evidence changed. Keep enrollment closed.")
    # Make the route read the last provider check before releasing enrollment.
    verify_domain(bridge, plan, bindings)


def reconcile_import(bridge, plan, saved, observed):
    """Adopt only independently observed resources. This path cannot write to the provider."""
    external = _is_external(plan, saved)
    if not external:
        _require_pilot(plan, plan.get("pilot"))
    if external:
        _require_external_responder_binding(plan)
        _require_armable(plan["conversationResponder"], plan)  # adoption opens the deployment
        for label, source in (("plan", plan), ("saved", saved)):
            if not isinstance(source, dict):
                raise InstallationBlocked(f"External {label} binding must be a JSON object")
            for key in _FORBIDDEN_EXTERNAL_KEYS:
                if key in source:
                    raise InstallationBlocked(
                        "External import must omit native agent and translation fields")
        if (saved.get("conversationResponder") != plan.get("conversationResponder")
                or saved.get("responderDigest") != plan.get("responderDigest")):
            raise InstallationBlocked("Imported bindings do not match the verified responder plan")
        if "responderBinding" in saved:
            saved_binding = saved.get("responderBinding")
            if isinstance(saved_binding, str):
                if saved_binding != plan.get("responderDigest"):
                    raise InstallationBlocked("Imported responder binding does not match the verified plan")
            elif (not isinstance(saved_binding, dict)
                    or saved_binding.get("schema") != "ats.responder-binding.v1"
                    or saved_binding.get("conversationResponder") != plan.get("conversationResponder")
                    or digest(saved_binding) != plan.get("responderDigest")):
                raise InstallationBlocked("Imported responder binding does not match the verified plan")
        routes = getattr(bridge, "routes", {})
        if (routes.get("workflowApi") != "managed"
                or routes.get("workflowDriver") != "skill44-draft"):
            raise InstallationBlocked("External import requires the managed Skill 44 workflow route")
    fragment = saved.get("fragment")
    if (not isinstance(fragment, str) or digest(fragment) != plan.get("fragmentDigest")
            or observed.get("contentDigest") != plan.get("fragmentDigest")
            or observed.get("published") is not True or observed.get("singleResponder") is not True
            or observed.get("url") != plan["url"] or saved.get("url") != plan["url"]):
        raise InstallationBlocked("The imported page or sole responder does not match the approved plan")
    if external:
        for key in ("funnelFolderId", "mediaFolderId", "workflowFolderId", "funnelId",
                    "pageId", "stepId", "workflowId"):
            if native_id(saved.get(key)) != observed.get(key):
                raise InstallationBlocked("The imported resources do not match native readback")
        if (observed.get("workflowApi") not in (None, "managed")
                or observed.get("workflowDriver") not in (None, "skill44-draft")):
            raise InstallationBlocked("Imported workflow transport differs from the external contract")
        if (not isinstance(observed.get("workflowDigest"), str) or not observed.get("workflowDigest")
                or not isinstance(observed.get("skill44Receipt"), str)
                or not observed.get("skill44Receipt")):
            raise InstallationBlocked("Imported workflow evidence is incomplete")
        imported = dict(saved)
        for key in _FORBIDDEN_EXTERNAL_KEYS:
            imported.pop(key, None)
        imported.pop("workflowDriver", None)
        bindings = {**imported,
                    "conversationResponder": plan.get("conversationResponder"),
                    "responderDigest": plan.get("responderDigest"),
                    "published": True, "workflowApi": bridge.routes["workflowApi"],
                    "pageContentDigest": hashlib.sha256(fragment.encode()).hexdigest(),
                    "workflowDigest": observed.get("workflowDigest"),
                    "skill44Receipt": observed.get("skill44Receipt")}
        if "workflowDriver" in bridge.routes:
            bindings["workflowDriver"] = bridge.routes["workflowDriver"]
        if all(key in bindings for key in _EXTERNAL_BINDING_ORDER):
            bindings["bindingDigest"] = _external_binding_digest(bindings)
        _validate_external_bindings(plan, bindings)
        _recheck(bridge, plan, bindings)
        publication = bridge.observe("page-publish", plan, bindings, digest(["import", bindings["pageId"]]))
        if (not publication or publication.get("id") != bindings["pageId"]
                or publication.get("published") is not True
                or publication.get("pageContentDigest") != bindings["pageContentDigest"]):
            raise InstallationBlocked("The external publication needs native and live URL evidence")
        return bindings
    for key in ("agentId", "workflowId", "pageId", "funnelId", "stepId", "funnelFolderId",
                "mediaFolderId", "workflowFolderId"):
        if native_id(saved.get(key)) != observed.get(key):
            raise InstallationBlocked("The imported resources do not match native readback")
    # A transfer describes resources. Only the commissioned connector chooses
    # their transport, even if the originating installation used Skill 44.
    imported = dict(saved)
    imported.pop("workflowDriver", None)
    if "workflowDriver" in bridge.routes:
        imported["workflowDriver"] = bridge.routes["workflowDriver"]
    bindings = {**imported, "published": True, "workflowApi": bridge.routes["workflowApi"],
                "translationReceipt": bridge.agent_action_capture(plan, saved["agentId"])["translationReceipt"],
                "agentName": plan["name"], "pageContentDigest": hashlib.sha256(fragment.encode()).hexdigest(),
                "workflowDigest": observed.get("workflowDigest"), "skill44Receipt": observed.get("skill44Receipt")}
    _recheck(bridge, plan, bindings)
    publication = bridge.observe("page-publish", plan, bindings, digest(["import", bindings["pageId"]]))
    if (not publication or publication.get("id") != bindings["pageId"] or publication.get("published") is not True
            or publication.get("pageContentDigest") != bindings["pageContentDigest"]):
        raise InstallationBlocked("The external publication needs native and live URL evidence")
    return bindings


@fenced
def install(job: dict, fragment: str, journal: Path, emit) -> dict:
    plan = install_plan(job, fragment)
    scope = identity(job)
    external = _is_external(plan)
    external_record = None
    if external:
        external_record = _require_external_install_responder(job, plan)
    else:
        _require_native_install_responder(job, plan)
    api = HighLevel(plan["locationId"])
    bridge = managed_client(job)
    initial_hours_digest = None
    if not external:
        initial_actions = bridge.agent_action_capture(plan, None)
        initial_hours_digest = digest(captured_working_hours(initial_actions))
    with open_journal(journal, scope) as state:
        readiness = bridge.preflight(plan)
        _verify_readiness(plan, readiness)
        if not external:
            checked_actions = bridge.agent_action_capture(plan, None)
            if digest(captured_working_hours(checked_actions)) != initial_hours_digest:
                raise InstallationBlocked("The approved working hours changed during preflight")
        _pin(state, bridge)
        bindings = _monitor(emit, "page", lambda: draft_page(bridge, plan, readiness, fragment, state))
        bindings["mediaFolderId"] = campaign_media_folder(job, journal, api)
        if not external and (readiness.get("agentApi") != "v3" or readiness.get("agentActionsApi") != "v3"):
            require_fence()
        prior = job.get("bindings", {})
        if external:
            bindings["conversationResponder"] = external_record["conversationResponder"]
            bindings["responderDigest"] = digest(external_record)
            for key in _FORBIDDEN_EXTERNAL_KEYS:
                bindings.pop(key, None)
        else:
            from .provider import native_agent_body
            agent_body = native_agent_body(plan, readiness)
            action_settings = bridge.agent_action_capture(plan, None)
            captured_working_hours(action_settings)
            if digest(action_settings["workingHours"]) != initial_hours_digest:
                raise InstallationBlocked("The approved working hours changed during installation")
            responder_digest = digest([scope["companyId"], scope["workspaceId"], scope["locationId"],
                                       scope["campaignId"], {k: v for k, v in agent_body.items() if k != "name"},
                                       action_settings["actions"], action_settings["workingHours"],
                                       plan["owner"], plan["backupOwner"]])
            reuse = (prior.get("responderDigest") == responder_digest and prior.get("agentId")
                     and prior.get("agentName") and readiness.get("agentApi") == "v3"
                     and readiness.get("agentActionsApi") == "v3")
            if "templateSourceRevision" in prior and not reuse:
                raise InstallationBlocked("Reconcile the existing responder before changing the template")
            if reuse:
                plan["agentName"] = prior["agentName"]
                prior_agent_id = native_id(prior["agentId"])
                current = api.request("GET", "/conversation-ai/agents/" + prior_agent_id, version="v3")
                mode = current.get("mode")
                if (current.get("id") != prior_agent_id or current.get("locationId", api.location) != api.location
                        or mode not in ("off", "auto-pilot")):
                    raise InstallationBlocked("Prior native agent could not be read back as the bound responder")
                previous = {"agentId": prior_agent_id,
                            "translationReceipt": action_settings["translationReceipt"]}
                _monitor(emit, "agent", lambda: bridge.verify_agent(
                    plan, previous, readiness, armed=mode == "auto-pilot"))
                agent = {"id": prior_agent_id, "mode": mode, "runtime": "native_ghl",
                         "nonPrimary": True, "translationReceipt": previous["translationReceipt"]}
            else:
                agent = _monitor(emit, "agent", lambda: ensure_agent(api, state, plan, readiness, bridge))
            bindings.update(responderDigest=responder_digest, agentName=plan.get("agentName", plan["name"]))
            modes = ("off", "auto-pilot") if reuse or "agent-arm" in state.state["operations"] else ("off",)
            receipt = agent.get("translationReceipt") if isinstance(agent, dict) else None
            if (not isinstance(agent, dict) or agent.get("mode") not in modes or agent.get("nonPrimary") is not True
                    or agent.get("runtime") != "native_ghl"
                    or type(receipt) is not str or not receipt.strip()):
                raise InstallationBlocked("Agent installation lacks a scoped native translation and inactive action receipt")
            bindings.update(agentId=native_id(agent.get("id")), translationReceipt=agent["translationReceipt"])
            bridge.verify_agent(plan, bindings, readiness, armed=agent.get("mode") == "auto-pilot")
        if readiness.get("workflowApi") != "v3":
            require_fence()
        if "templateSourceRevision" in prior:
            from .template_change import revise
            workflow = _monitor(emit, "workflow", lambda: revise(api, state, plan, bindings, bridge, prior))
        else:
            workflow = _monitor(emit, "workflow", lambda: ensure_workflow(api, state, plan, bindings, readiness, bridge))
        bindings.update(workflowId=native_id(workflow.get("id")),
                        workflowFolderId=native_id(workflow.get("workflowFolderId")),
                        workflowDigest=workflow["workflowDigest"], workflowApi=readiness.get("workflowApi"))
        if "workflowDriver" in bridge.routes:
            bindings["workflowDriver"] = bridge.routes["workflowDriver"]
        if external and (bindings.get("workflowApi") != "managed"
                         or bindings.get("workflowDriver") != "skill44-draft"):
            raise InstallationBlocked("External installation requires the managed Skill 44 workflow route")
        bindings["url"] = plan["url"]
        safe_route = {"eligibilityBeforeAssignment": True, "singleResponder": True, "parallelRouteCount": 0,
                      "openingMode": "assignment-owned"}
        receipt = _operation(state, bridge, "workflow-handoff", plan, bindings, safe_route,
                             ("skill44Receipt",))
        bindings["skill44Receipt"] = receipt["skill44Receipt"]
        bindings["published"] = False
        if not publication_permitted(plan):
            if external:
                _validate_external_bindings(plan, bindings)
                bindings["bindingDigest"] = _external_binding_digest(bindings)
                _validate_external_bindings(plan, bindings)
            return bindings
        # Attaching a domain can make the page public before the Publish click.
        if external:
            _require_external_install_responder(job, plan)
        else:
            _require_pilot(job, job.get("pilotOnly"))
            _require_native_install_responder(job, plan)
        attach_domain(bridge, plan, bindings, state)
        verify_domain(bridge, plan, bindings)
        _operation(state, bridge, "deployment-prepare", plan, bindings,
                   {"eligibleRouteBound": True, "trafficHeld": True, "registrationReady": True}, ())
        if prior.get("workflowId") and prior["workflowId"] != bindings["workflowId"]:
            if prior.get("workflowApi") != bridge.routes["workflowApi"]:
                raise InstallationBlocked("Reconcile the prior workflow transport before switching revisions")
            _set_workflow(state, api, bridge, plan, prior, False, prior.get("workflowApi"), prior=True)
        if external:
            _require_external_install_responder(job, plan)
        else:
            _require_native_install_responder(job, plan)
            _operation(state, bridge, "agent-arm", plan, bindings, {"mode": "auto-pilot", "nonPrimary": True},
                       (), expected_id=bindings["agentId"])
            bridge.verify_agent(plan, bindings, readiness, armed=True)
        _set_workflow(state, api, bridge, plan, bindings, True, readiness.get("workflowApi"))
        _operation(state, bridge, "page-publish", plan, bindings,
                   {"url": plan["url"], "published": True, "pageContentDigest": bindings["pageContentDigest"]},
                   (), expected_id=bindings["pageId"])
        if external:
            bindings["bindingDigest"] = _external_binding_digest(bindings)
        _recheck(bridge, plan, bindings)
        _operation(state, bridge, "deployment-open", plan, bindings, {"enrollmentOpen": True}, ())
        if external:
            for key in _FORBIDDEN_EXTERNAL_KEYS:
                bindings.pop(key, None)
            _validate_external_bindings(plan, bindings)
            bindings["bindingDigest"] = _external_binding_digest(bindings)
            _validate_external_bindings(plan, bindings)
        return {**bindings, "published": True}


def _bot_off(job, agent_id=None):
    """Switch one CRM bot (by default the one in the bindings) off on the v3 agent route the arm step uses, and read it back.

    Needs no captured record. Never call managed.py's "agent-arm" to do this: it always writes auto-pilot.
    Writing "off" twice is harmless, so it is not journaled.
    """
    bridge = managed_client(job)
    bridge.check_location()
    if bridge.routes.get("agentApi") != "v3":
        raise InstallationBlocked("This CRM connection has no way to switch the bot off")
    agent_id = native_id(agent_id or (job.get("bindings") or {}).get("agentId"))
    path = "/conversation-ai/agents/" + agent_id

    def mode():
        current = bridge.api.request("GET", path, version="v3")
        if current.get("id") != agent_id or current.get("locationId", bridge.location) != bridge.location:
            raise InstallationBlocked("The CRM read back a different bot")
        return current.get("mode")

    if mode() != "off":
        bridge.api.request("PUT", path, version="v3",
                           body={"mode": "off", "isPrimary": False, "autoPilotMaxMessages": 6})
        if mode() != "off":
            raise InstallationBlocked("The bot still does not read off")


PAGE_STILL_UP = ("Bot off. Automation unpublished. The page is still up: unpublish it by hand in the page "
                 "editor.")
NOT_PROVEN = ("Bot off. The automation is not proven stopped and the page was not taken down: unpublish both by "
              "hand.")


@fenced
def command(job: dict, journal: Path, emit) -> dict:
    """Run a lifecycle command. A pause switches the CRM bot off before anything that needs a record.

    What a pause can do over a whole campaign (crm/README.md has the table): Command Center stops replying
    always; the bot is switched off and read back while the box holds current (24 hour) captures; a Skill 44
    automation is unpublished only within 30 minutes of a sign-in approval; the page is always a hand click.
    A pause that cannot finish tells Command Center how far it got by a fixed code: not_stopped,
    bot_off_published (automation not proven stopped), bot_off_page_up, bot_off_unfinished (page read paused).
    An external responder has no CRM bot of its own to switch off. job["bots"] lists every bot still on, old and
    new; each is tried whatever happens to the others, and job["botsOff"] is left holding those read back off.
    """
    from .plan import external_requested
    if job.get("command") != "pause":
        return _lifecycle(job, journal, emit)
    external = external_requested(job)
    unpublished = page_down = False

    def seen(name, status, details=None):
        nonlocal unpublished, page_down
        unpublished = unpublished or (name, status) == ("workflow", "review")
        page_down = page_down or (name, status) == ("page", "review")
        emit(name, status, details)

    def ended(stage, code, words, cause):
        emit(stage, "blocked", {"issue": words})
        error = InstallationBlocked(words)
        error.pause_state = code  # worker.py sends this code, never the words or a provider error
        raise error from cause

    own = [] if external else [(job.get("bindings") or {}).get("agentId")]  # the one holding the contacts
    bots, off = list(dict.fromkeys(own + list(job.get("bots") or []))), []

    def bot_off():
        off.clear()
        failure = None
        for bot in bots:
            try:
                _bot_off(job, bot)
                off.append(bot)
            except Exception as exc:
                failure = exc
        if failure:
            raise failure

    try:
        bot_off()  # first; the fresh read below decides what gets reported
    except Exception:
        pass
    failed = result = None
    try:
        result = _lifecycle(job, journal, seen)  # still close entries and unpublish what can be
    except Exception as exc:
        failed = exc
    try:
        bot_off()  # never report stopped on an old read: the bot may have been turned on since
    except Exception as exc:
        job["botsOff"] = list(off)
        ended("agent", "not_stopped", "NOT stopped. The CRM bot could not be shown off, so it may still answer "
              "texts. Turn the bot off, unpublish the automation and take the page down by hand now.", exc)
    job["botsOff"] = list(off)
    if failed and not unpublished:
        if external:
            raise failed  # no fixed code: Command Center keeps its by-hand notice
        ended("workflow", "bot_off_published", NOT_PROVEN, failed)
    if failed and not page_down:
        # No page-pause click recipe ships, so this is where a shipped pause of a published page ends.
        ended("page", "bot_off_page_up", PAGE_STILL_UP, failed)
    if failed:
        ended("page", "bot_off_unfinished", "Bot off and automation unpublished, but the pause did not finish", failed)
    return result


def _lifecycle(job: dict, journal: Path, emit) -> dict:
    scope = identity(job)
    action = job.get("command")
    if action not in ("pause", "resume", "archive", "restore", "rollback"):
        raise InstallationBlocked("Unsupported CRM lifecycle command")
    bindings = dict(job.get("bindings", {}))
    try:
        from . import plan as plan_module
        requested = getattr(plan_module, "external_requested", None)
        classifier = getattr(plan_module, "is_external", None)
    except ImportError:
        plan_module = None
        requested = classifier = None
    external = bool(requested(job)) if callable(requested) else False
    if not external and callable(classifier):
        try:
            external = bool(classifier(plan=None, bindings=bindings))
        except TypeError:
            external = bool(classifier(bindings=bindings))
    if not external:
        if isinstance(job, dict) and any(
                key in job for key in ("conversationResponder", "responderDigest", "responderBinding")):
            external = True
        job_bindings = job.get("bindings")
        if not external and isinstance(job_bindings, dict):
            if "conversationResponder" in job_bindings or "responderBinding" in job_bindings:
                external = True
            elif "responderDigest" in job_bindings and "agentId" not in job_bindings:
                external = True
        if not external and isinstance(bindings, dict):
            if "conversationResponder" in bindings or "responderBinding" in bindings:
                external = True
    external_record = None
    if external:
        verifier = getattr(plan_module, "verify_external_job", None) if plan_module is not None else None
        if not callable(verifier):
            raise InstallationBlocked("Verified external responder validation is unavailable")
        external_record = verifier(job, bindings=job.get("bindings"))
        if not isinstance(external_record, dict):
            raise InstallationBlocked("External lifecycle command requires a verified responder binding")
        if (bindings.get("conversationResponder") != external_record.get("conversationResponder")
                or bindings.get("responderDigest") != digest(external_record)
                or not isinstance(bindings.get("conversationResponder"), str)
                or not isinstance(bindings.get("responderDigest"), str)):
            raise InstallationBlocked("External lifecycle bindings do not match the verified responder binding")
        for key in _FORBIDDEN_EXTERNAL_KEYS:
            if key in bindings:
                raise InstallationBlocked(
                    "External deployment bindings must omit native agent and translation fields")
        for key in ("funnelId", "stepId", "pageId", "workflowId"):
            native_id(bindings.get(key))
        _validate_external_bindings(None, bindings)
    else:
        for key in ("funnelId", "stepId", "pageId", "agentId", "workflowId"):
            native_id(bindings.get(key))
    command_revision = job.get("commandRevision")
    if type(command_revision) is not int or command_revision < 1:
        raise InstallationBlocked("A durable lifecycle command revision is required")
    plan = {**scope, "runId": job.get("runId"), "fence": job.get("fence"), "command": action, "commandRevision": command_revision,
            "publish": job.get("approvals", {}).get("publish") is True,
            "url": bindings.get("url"), "number": job.get("number")}
    if action in ("resume", "rollback"):
        frozen = install_plan(job, bindings.get("fragment"))
        if frozen["url"] != bindings.get("url"):
            raise InstallationBlocked("The selected saved page differs from the approved URL")
        if external:
            if not _is_external(frozen):
                raise InstallationBlocked("External lifecycle command requires an external frozen plan")
            if (frozen.get("conversationResponder") != external_record.get("conversationResponder")
                    or frozen.get("responderDigest") != bindings.get("responderDigest")
                    or frozen.get("runtime") != external_record.get("conversationResponder")
                    or (frozen.get("responderBinding") is not None
                        and (not isinstance(frozen["responderBinding"], dict)
                             or digest(frozen["responderBinding"]) != bindings.get("responderDigest")))):
                raise InstallationBlocked("The saved external plan differs from the verified bindings")
            plan = {**frozen, **plan, "sourceRunId": job.get("sourceRunId")}
        else:
            plan = {**frozen, **plan, "sourceRunId": job.get("sourceRunId"),
                    "agentName": bindings.get("agentName", frozen["name"])}
    else:
        plan.update(installationId=job.get("installationId"), permissionRevision=job.get("permissionRevision"),
                    owner=job["answers"]["owner"], backupOwner=job["answers"]["backupOwner"])
    if external:
        plan.update(conversationResponder=external_record["conversationResponder"],
                    responderDigest=digest(external_record),
                    responderBinding=external_record,
                    runtime=external_record["conversationResponder"])
        _validate_external_bindings(plan, bindings)
    elif action == "resume":
        _require_pilot(job, job.get("pilotOnly"))
        _require_native_install_responder(job, plan)
    if action == "resume":
        _require_publish(plan)
    api = HighLevel(plan["locationId"])
    bridge = managed_client(job)
    state_scope = {**scope, "command": action, "commandRevision": command_revision}
    with open_journal(journal, state_scope) as state:
        _pin(state, bridge)
        bridge.check_location()
        if action == "resume":
            if (bindings.get("workflowApi") != bridge.routes["workflowApi"]
                    or bindings.get("workflowDriver") != bridge.routes.get("workflowDriver")):
                raise InstallationBlocked("The saved workflow transport changed. Keep enrollment closed.")
            readiness = bridge.preflight(plan)
            _verify_readiness(plan, readiness)
            receipt = bridge.observe("workflow-handoff", plan, bindings, digest(["resume", bindings["workflowId"]]))
            if not receipt or receipt.get("skill44Receipt") != bindings["skill44Receipt"]:
                raise InstallationBlocked("The saved route requires independent verification before resuming")
            from .publication import ready
            ready(bridge, "page-resume", plan, bindings)
            verify_domain(bridge, plan, bindings)
            _operation(state, bridge, "deployment-resume-ready", plan, bindings,
                       {"sameRevision": True, "permissionCurrent": True, "enrollmentOpen": False}, ())
            if external:
                _require_external_install_responder(job, plan)
            else:
                _require_native_install_responder(job, plan)
                _operation(state, bridge, "agent-arm", plan, bindings, {"mode": "auto-pilot", "nonPrimary": True},
                           (), expected_id=bindings["agentId"])
                bridge.verify_agent(plan, bindings, readiness, armed=True)
            _set_workflow(state, api, bridge, plan, bindings, True, bindings.get("workflowApi"))
            _operation(state, bridge, "page-resume", plan, bindings, {"pausedNotice": False}, (),
                       expected_id=bindings["pageId"])
            if external:
                _refresh_external_binding_digest(bindings)
            _recheck(bridge, plan, bindings)
            _operation(state, bridge, "deployment-open", plan, bindings, {"enrollmentOpen": True}, ())
        else:
            _operation(state, bridge, "deployment-hold", plan, bindings, {"enrollmentOpen": False}, ())
            if action == "rollback":
                bridge.validate_restore(plan, bindings)
            if action == "rollback" and "rollbackHeldDigest" in bindings:
                # The old graph is verified by _set_workflow AFTER snapshot restoration.
                from .template_change import verify_held
                verify_held(api, bridge, plan, bindings)
            else:
                _set_workflow(state, api, bridge, plan, bindings, False, bindings.get("workflowApi"))
            if action == "pause":
                emit("workflow", "review", {"command": action})  # the automation now reads unpublished
            try:
                _operation(state, bridge, "page-pause", plan, bindings, {"pausedNotice": True}, (),
                           expected_id=bindings["pageId"])
                if action == "pause":
                    emit("page", "review", {"command": action})  # the page now reads paused
            finally:
                # A stale page approval must not strand a conversation with automation.
                if not external:
                    _operation(state, bridge, "handoff-active", plan, bindings,
                               {"automationPaused": True, "humanHandoff": True}, (), expected_id=bindings["agentId"])
            if action in ("archive", "restore"):
                _operation(state, bridge, "deployment-" + action, plan, bindings,
                           {"archived": action == "archive", "enrollmentOpen": False}, ())
            if action == "rollback":
                restored = _operation(state, bridge, "deployment-rollback", plan, bindings,
                                      {"snapshotRestored": True, "enrollmentOpen": False}, ("bindings",))
                observed = restored["bindings"]
                if external:
                    if not isinstance(observed, dict):
                        raise InstallationBlocked("Rollback readback is missing the authorized bindings")
                    for key in ("funnelId", "stepId", "pageId", "workflowId"):
                        native_id(observed.get(key))
                    if (not isinstance(observed.get("conversationResponder"), str)
                            or not isinstance(observed.get("responderDigest"), str)
                            or observed.get("conversationResponder") != bindings.get("conversationResponder")
                            or observed.get("responderDigest") != bindings.get("responderDigest")
                            or any(key in observed for key in _FORBIDDEN_EXTERNAL_KEYS)):
                        raise InstallationBlocked("Rollback changed the external responder binding")
                    if observed != bridge.validate_restore(plan, bindings):
                        raise InstallationBlocked("Rollback changed the authorized resource set")
                    bindings.update(observed)
                    _refresh_external_binding_digest(bindings)
                    _validate_external_bindings(plan, bindings)
                else:
                    for key in ("funnelId", "stepId", "pageId", "agentId", "workflowId"):
                        native_id(observed.get(key))
                    if observed != bridge.validate_restore(plan, bindings):
                        raise InstallationBlocked("Rollback changed the authorized resource set")
                    bindings.update(observed)
                _set_workflow(state, api, bridge, plan, bindings, False, bindings.get("workflowApi"))
                _operation(state, bridge, "page-pause", plan, bindings, {"pausedNotice": True}, (),
                           expected_id=bindings["pageId"])
        if external:
            _validate_external_bindings(plan, bindings)
            _refresh_external_binding_digest(bindings)
            _validate_external_bindings(plan, bindings)
        for stage in ("page", "agent", "workflow"):
            emit(stage, "review", {"command": action})
        return {**bindings, "published": action == "resume", "lifecycle": action}
