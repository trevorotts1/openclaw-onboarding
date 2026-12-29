"""Client-only Command Center handoff and existing Skill 6 board integration."""

import os
import re
import sys
import time

from connection import post


_RESOLVED_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_HEX64 = re.compile(r"[a-f0-9]{64}")


def _resolved_id(value):
    return (isinstance(value, str) and _RESOLVED_ID.fullmatch(value) is not None
            and value.casefold() not in {"undefined", "null", "pending", "unresolved", "tbd", "todo"})


def _hex64(value):
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


def drain():
    """Project pending team notices into the client's durable Command Center board."""
    response = post("notices", {}, signed=True)
    if not isinstance(response, dict) or not isinstance(response.get("notices"), list):
        raise RuntimeError("Command Center did not acknowledge its internal notice poll")
    for item in response["notices"]:
        if (not isinstance(item, dict) or item.get("role") not in ("owner", "backup")
                or not isinstance(item.get("taskId"), str)
                or item.get("receipt") != "kanban:" + item["taskId"] + ":" + item["role"]):
            raise RuntimeError("Command Center returned an invalid internal notice receipt")
    return len(response["notices"])


AUTOMATION_CHECK_SECONDS = 300
_next_check = 0.0


def _named_status(job, bindings):
    """The automation status the CRM itself names, else None; no status at all proves nothing."""
    from crm.highlevel import native_id
    from crm.provider import managed_client
    bridge = managed_client(job)
    bridge.check_location()
    identifier = native_id(bindings.get("workflowId"))
    if bridge.routes.get("workflowDriver") == "skill44-draft":
        from crm.skill44 import Workflow
        row = Workflow(bridge).read(identifier)[0]
        return None if row.get("statusUnset") else row["status"]
    return bridge.api.workflow_definition(identifier).get("status")


def check_automations():
    """Every five minutes, report each live campaign's automation: unpublished by hand, or read as published.

    Never raises, and a failed read says nothing about that campaign. shortcut: the Skill 44 read works for 30
    minutes after a sign-in approval, the other driver for 24 hours; after that Command Center shows Not checked.
    """
    global _next_check
    if time.monotonic() < _next_check:
        return
    _next_check = time.monotonic() + AUTOMATION_CHECK_SECONDS
    try:
        live = post("notices", {"automations": True}, signed=True).get("automations", [])
    except Exception as error:
        print("Automation status check pending. " + type(error).__name__, file=sys.stderr)
        return
    checked = []
    for item in live:
        try:
            job = item["job"]
            if job.get("locationId") != os.environ.get("AD_TO_TEXT_LOCATION_ID"):
                continue
            status = _named_status(job, item["bindings"])
            if status == "draft":
                post("notices", {"unpublished": job["runId"]}, signed=True)
            elif status == "published":
                checked.append(job["runId"])
        except Exception as error:  # one unreadable campaign must not hide the others
            print("Automation status check pending. " + type(error).__name__, file=sys.stderr)
    if checked:
        try:
            post("notices", {"automations": True, "checked": checked}, signed=True)
        except Exception as error:
            print("Automation status check pending. " + type(error).__name__, file=sys.stderr)


def bind_page_task(job, bindings):
    """Resolve an already-created Skill 6 task. Call after progress saves native IDs."""
    keys = ("pageId", "funnelId", "stepId", "pageContentDigest")
    if (job.get("command") != "install"
            or not all(isinstance(job.get(key), str) and job[key] for key in
                       ("companyId", "workspaceId", "locationId", "campaignId", "runId"))
            or type(job.get("revision")) is not int or job["revision"] < 1
            or not isinstance(job.get("fence"), str) or not job["fence"]
            or not _hex64(job.get("planDigest"))
            or any(not _resolved_id(bindings.get(key)) for key in ("pageId", "funnelId", "stepId"))
            or not _hex64(bindings.get("pageContentDigest"))):
        return None
    scope = {key: job[key] for key in ("companyId", "workspaceId", "locationId",
                                       "campaignId", "revision", "runId", "planDigest", "fence")}
    response = post("page-task", {
        **scope,
        **{key: bindings[key] for key in keys},
        "operationId": "ad-to-text-page:" + job["runId"],
    }, signed=True)
    if not isinstance(response, dict):
        raise RuntimeError("Command Center returned an invalid page task receipt")
    linked = response.get("pageTaskId")
    if linked is not None and (not isinstance(linked, str) or not linked):
        raise RuntimeError("Command Center returned an invalid existing page task ID")
    return linked
