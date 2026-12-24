"""F53b: the publish bridge. It copies a verified owner-decided `publish` approval into the one
record format Skill 6's publish gate reads (`LAUNCH_APPROVAL_STORE`, `ghl_publish_approval.py`).

It never creates an approval and never decides one: it refuses anything that is not a current
approved `publish` yes of the owner for this client and run, and writes only the copy of that
decision. The folder is chosen by the host (inside the run's folder); the engine names no path.
"""
from __future__ import annotations

import re
from pathlib import Path

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAuthorized, Refusal

PUBLISH_FOLDER = "publish-approvals"
LIVE_TARGET = "approved_live_publication"
# Skill 6's own ref rule (ghl_publish_approval._REF_RE): file-safe, no path separator.
_PUBLISH_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def copy_publish_approval(host, approval, *, client_id, run_id, approval_id, page_ids, now):
    """Copy one verified owner-decided publish approval for the Skill 6 gate. Raises NotAuthorized
    for anything that is not one and Refusal for missing inputs; writes no approval record itself."""
    if not isinstance(approval, dict):
        raise NotAuthorized("there is no owner approval to copy for the publish gate")
    try:
        records.check_shape("approval", approval)
    except records.ContractError:
        raise NotAuthorized("this is not a valid owner approval record") from None
    request = approval["request"]
    decider = approval["decided_by"]
    if (approval["approval_id"] != approval_id or approval["client_id"] != client_id
            or approval["run_id"] != run_id):
        raise NotAuthorized("this is not an owner approval for this client and run")
    if approval["status"] != "approved":
        raise NotAuthorized(f"the approval is {approval['status']}; a publish needs a current owner yes")
    if not isinstance(decider, dict) or decider.get("kind") != "owner" or not decider.get("id"):
        raise NotAuthorized("the owner did not decide this approval")
    if request["kind"] != "publish":
        raise NotAuthorized(f"this is a {request['kind']} approval, not a publish approval")
    if request["expires_at"] <= records.time_text(now):
        raise NotAuthorized("the publish approval has run out")
    if not _PUBLISH_REF.match(str(approval_id)):
        raise NotAuthorized("this approval id cannot be read by Skill 6's publish gate")
    if isinstance(page_ids, (str, bytes)):
        raise Refusal("page_ids must be a list of page ids")
    pages = list(page_ids) if page_ids is not None else []
    if not pages or any(not _is_id(page) for page in pages):
        raise Refusal("the publish gate needs at least one valid page id")
    store_folder = str(Path(host.run_folder(client_id, run_id)) / PUBLISH_FOLDER)
    record = {
        "approval_ref": approval_id,
        "allowed_write_target": LIVE_TARGET,
        "test_only": False,
        "revoked": False,
        "expires_at": request["expires_at"],
        "location_id": approval["location_id"],
        "page_ids": list(dict.fromkeys(pages)),
        "kind": request["kind"],
        "action": request["action"],
        "object_key": request["object"]["id"],
        "approver": decider["id"],
        "verification_class": "authenticated_platform_record",
        "request_id": approval_id,
        "decided_at": approval["decided_at"],
        "decided_in": approval["decided_in"],
        "copied_at": records.time_text(now),
    }
    host.keep_file(client_id, run_id, f"{PUBLISH_FOLDER}/{approval_id}.json",
                   (records.canonical(record) + "\n").encode("utf-8"))
    return records.check_shape("publish_gate", {"approval_ref": approval_id, "store_folder": store_folder})
