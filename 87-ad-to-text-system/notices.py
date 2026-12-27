"""Client-only Command Center handoff and existing Skill 6 board integration."""

import re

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
