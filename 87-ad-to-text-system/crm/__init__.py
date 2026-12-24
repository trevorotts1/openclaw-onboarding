"""Installation and lifecycle entry points for the Ad to Text worker."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .fence import fenced, require_fence
from .guard import claim_inbound
from .highlevel import HighLevel, native_id
from .journal import InstallationBlocked, open_journal, digest
from .media import campaign_media_folder, upload_media
from .native import draft_page, verify_domain
from .plan import IDENTITY, identity, install_plan
from .provider import ensure_agent, ensure_workflow, managed_client, workflow_digest, captured_working_hours

__all__ = ["InstallationBlocked", "claim_inbound", "command", "install", "upload_media"]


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
        calendar = readiness.get("calendar", {})
        if (calendar.get("locationId") != plan["locationId"] or calendar.get("active") is not True
                or calendar.get("timeZone") != plan["goalFields"]["timeZone"]
                or ("calendarId" in plan["goalFields"] and calendar.get("id") != plan["goalFields"]["calendarId"])
                or ("bookingLink" in plan["goalFields"] and calendar.get("url") != plan["goalFields"]["bookingLink"])):
            raise InstallationBlocked("The CRM did not independently reconcile the approved active calendar")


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
        if current.get("warnings") or workflow_digest(current["definition"]) != bindings["workflowDigest"]:
            raise InstallationBlocked("Remote workflow graph changed; reconcile the approved deployment")
        return {"id": workflow_id, "status": status} if current.get("status") == status else None

    def mutate(_key):
        result = api.workflow_status(workflow_id, status)
        if result.get("status") != status or result.get("workflowId") != workflow_id:
            raise InstallationBlocked("Workflow status mutation did not return the scoped target")
        return workflow_id

    return state.apply(operation, {"workflow": workflow_id, "status": status,
                       "graph": bindings["workflowDigest"]}, mutate, observe, ("status",), workflow_id)


def _require_publish(plan):
    draft_only = os.environ.get("GOHIGHLEVEL_DRAFT_ONLY", "").lower() in ("1", "true", "yes", "on")
    if not plan.get("publish") or draft_only:
        raise InstallationBlocked("Campaign publication is unavailable under the current approval or draft-only setting")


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
    observed = bridge.observe("workflow-handoff", plan, bindings, digest(["readback", bindings["workflowId"]]))
    if (not observed or observed.get("id") != bindings["workflowId"]
            or observed.get("skill44Receipt") != bindings.get("skill44Receipt")
            or observed.get("status") != "published" or observed.get("singleResponder") is not True):
        raise InstallationBlocked("Workflow or responder evidence changed. Keep enrollment closed.")
    # Make the route read the last provider check before releasing enrollment.
    verify_domain(bridge, plan, bindings)


def reconcile_import(bridge, plan, saved, observed):
    """Adopt only independently observed resources. This path cannot write to the provider."""
    fragment = saved.get("fragment")
    if (not isinstance(fragment, str) or digest(fragment) != plan.get("fragmentDigest")
            or observed.get("contentDigest") != plan.get("fragmentDigest")
            or observed.get("published") is not True or observed.get("singleResponder") is not True
            or observed.get("url") != plan["url"] or saved.get("url") != plan["url"]):
        raise InstallationBlocked("The imported page or sole responder does not match the approved plan")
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
    api = HighLevel(plan["locationId"])
    bridge = managed_client(job)
    initial_actions = bridge.agent_action_capture(plan, None)
    initial_hours_digest = digest(captured_working_hours(initial_actions))
    with open_journal(journal, scope) as state:
        readiness = bridge.preflight(plan)
        _verify_readiness(plan, readiness)
        checked_actions = bridge.agent_action_capture(plan, None)
        if digest(captured_working_hours(checked_actions)) != initial_hours_digest:
            raise InstallationBlocked("The approved working hours changed during preflight")
        _pin(state, bridge)
        bindings = _monitor(emit, "page", lambda: draft_page(bridge, plan, readiness, fragment, state))
        bindings["mediaFolderId"] = campaign_media_folder(job, journal, api)
        if readiness.get("agentApi") != "v3" or readiness.get("agentActionsApi") != "v3":
            require_fence()
        prior = job.get("bindings", {})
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
        if reuse:
            plan["agentName"] = prior["agentName"]
            previous = {"agentId": native_id(prior["agentId"]),
                        "translationReceipt": action_settings["translationReceipt"]}
            _monitor(emit, "agent", lambda: bridge.verify_agent(plan, previous, readiness, armed=True))
            agent = {"id": previous["agentId"], "mode": "auto-pilot", "runtime": "native_ghl",
                     "nonPrimary": True, "translationReceipt": previous["translationReceipt"]}
        else:
            agent = _monitor(emit, "agent", lambda: ensure_agent(api, state, plan, readiness, bridge))
        bindings.update(responderDigest=responder_digest, agentName=plan.get("agentName", plan["name"]))
        modes = ("off", "auto-pilot") if reuse or "agent-arm" in state.state["operations"] else ("off",)
        if (not isinstance(agent, dict) or agent.get("mode") not in modes or agent.get("nonPrimary") is not True
                or agent.get("runtime") != "native_ghl" or not agent.get("translationReceipt")):
            raise InstallationBlocked("Agent installation lacks a scoped native translation and inactive action receipt")
        bindings.update(agentId=native_id(agent.get("id")), translationReceipt=agent["translationReceipt"])
        bridge.verify_agent(plan, bindings, readiness, armed=agent.get("mode") == "auto-pilot")
        if readiness.get("workflowApi") != "v3":
            require_fence()
        workflow = _monitor(emit, "workflow", lambda: ensure_workflow(api, state, plan, bindings, readiness, bridge))
        bindings.update(workflowId=native_id(workflow.get("id")),
                        workflowFolderId=native_id(workflow.get("workflowFolderId")),
                        workflowDigest=workflow["workflowDigest"], workflowApi=readiness.get("workflowApi"))
        if "workflowDriver" in bridge.routes:
            bindings["workflowDriver"] = bridge.routes["workflowDriver"]
        bindings["url"] = plan["url"]
        safe_route = {"eligibilityBeforeAssignment": True, "singleResponder": True, "parallelRouteCount": 0,
                      "openingMode": "assignment-owned"}
        receipt = _operation(state, bridge, "workflow-handoff", plan, bindings, safe_route,
                             ("skill44Receipt",))
        bindings["skill44Receipt"] = receipt["skill44Receipt"]
        bindings["published"] = False
        if not plan["publish"] or os.environ.get("GOHIGHLEVEL_DRAFT_ONLY", "").lower() in ("1", "true", "yes", "on"):
            return bindings
        from .publication import ready
        ready(bridge, "page-publish", plan, bindings)
        verify_domain(bridge, plan, bindings)
        _operation(state, bridge, "deployment-prepare", plan, bindings,
                   {"eligibleRouteBound": True, "trafficHeld": True, "registrationReady": True}, ())
        if prior.get("workflowId") and prior["workflowId"] != bindings["workflowId"]:
            if prior.get("workflowApi") != bridge.routes["workflowApi"]:
                raise InstallationBlocked("Reconcile the prior workflow transport before switching revisions")
            _set_workflow(state, api, bridge, plan, prior, False, prior.get("workflowApi"), prior=True)
        _operation(state, bridge, "agent-arm", plan, bindings, {"mode": "auto-pilot", "nonPrimary": True},
                   (), expected_id=bindings["agentId"])
        bridge.verify_agent(plan, bindings, readiness, armed=True)
        _set_workflow(state, api, bridge, plan, bindings, True, readiness.get("workflowApi"))
        _operation(state, bridge, "page-publish", plan, bindings,
                   {"url": plan["url"], "published": True, "pageContentDigest": bindings["pageContentDigest"]},
                   (), expected_id=bindings["pageId"])
        _recheck(bridge, plan, bindings)
        _operation(state, bridge, "deployment-open", plan, bindings, {"enrollmentOpen": True}, ())
        return {**bindings, "published": True}


@fenced
def command(job: dict, journal: Path, emit) -> dict:
    scope = identity(job)
    action = job.get("command")
    if action not in ("pause", "resume", "archive", "restore", "rollback"):
        raise InstallationBlocked("Unsupported CRM lifecycle command")
    bindings = dict(job.get("bindings", {}))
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
        plan = {**frozen, **plan, "sourceRunId": job.get("sourceRunId"),
                "agentName": bindings.get("agentName", frozen["name"])}
    else:
        plan.update(installationId=job.get("installationId"), permissionRevision=job.get("permissionRevision"),
                    owner=job["answers"]["owner"], backupOwner=job["answers"]["backupOwner"])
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
            _operation(state, bridge, "agent-arm", plan, bindings, {"mode": "auto-pilot", "nonPrimary": True},
                       (), expected_id=bindings["agentId"])
            bridge.verify_agent(plan, bindings, readiness, armed=True)
            _set_workflow(state, api, bridge, plan, bindings, True, bindings.get("workflowApi"))
            _operation(state, bridge, "page-resume", plan, bindings, {"pausedNotice": False}, (),
                       expected_id=bindings["pageId"])
            _recheck(bridge, plan, bindings)
            _operation(state, bridge, "deployment-open", plan, bindings, {"enrollmentOpen": True}, ())
        else:
            _operation(state, bridge, "deployment-hold", plan, bindings, {"enrollmentOpen": False}, ())
            if action == "rollback":
                bridge.validate_restore(plan, bindings)
            _set_workflow(state, api, bridge, plan, bindings, False, bindings.get("workflowApi"))
            try:
                _operation(state, bridge, "page-pause", plan, bindings, {"pausedNotice": True}, (),
                           expected_id=bindings["pageId"])
            finally:
                # A stale page approval must not strand a conversation with automation.
                _operation(state, bridge, "handoff-active", plan, bindings,
                           {"automationPaused": True, "humanHandoff": True}, (), expected_id=bindings["agentId"])
            if action in ("archive", "restore"):
                _operation(state, bridge, "deployment-" + action, plan, bindings,
                           {"archived": action == "archive", "enrollmentOpen": False}, ())
            if action == "rollback":
                restored = _operation(state, bridge, "deployment-rollback", plan, bindings,
                                      {"snapshotRestored": True, "enrollmentOpen": False}, ("bindings",))
                observed = restored["bindings"]
                for key in ("funnelId", "stepId", "pageId", "agentId", "workflowId"):
                    native_id(observed.get(key))
                if observed != bridge.validate_restore(plan, bindings):
                    raise InstallationBlocked("Rollback changed the authorized resource set")
                bindings.update(observed)
                _set_workflow(state, api, bridge, plan, bindings, False, bindings.get("workflowApi"))
                _operation(state, bridge, "page-pause", plan, bindings, {"pausedNotice": True}, (),
                           expected_id=bindings["pageId"])
        for stage in ("page", "agent", "workflow"):
            emit(stage, "review", {"command": action})
        return {**bindings, "published": action == "resume", "lifecycle": action}
