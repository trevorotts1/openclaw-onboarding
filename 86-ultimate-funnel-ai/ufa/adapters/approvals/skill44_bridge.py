"""F26FU1: the Skill 44 gate bridge. It maps the engine's one approval id (Command Center's
request id) to the minted launch approval id Skill 44's own write gate fetches, taken from the
same verified owner decision at the moment of action.

It never creates or decides an approval. It re-reads the decision through the Approvals adapter
and hands Skill 44 exactly the fields its gate compares (kind, location, action, object key and
plan hash) copied from that verified decision. Anything undecided, revoked, superseded, expired,
decided by the agent, or for another client, run, location, kind, action or object raises
NotAuthorized in plain words, so the caller refuses before any Skill 44 child starts. When the
caller names scope answers the gate compares (the draft build's publish and re-entry answers),
the minted record's scope must actually carry them; today a record minted from a request carries
only location, action and object in its scope, so such a resolve refuses and names the missing
answers instead of inventing them.
"""
from __future__ import annotations

import json
import re

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import NotAuthorized

AGENT_SUBJECT = "operator:api"
_ACCEPTED_CLASSES = ("authenticated_platform_record", "recorded_consent_not_cryptographically_sealed")
_MINTED_ID = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_STATUS_WORDS = {
    "pending": "is still waiting for the owner to decide",
    "changes_requested": "was not approved; the owner asked for changes",
    "expired": "has run out",
    "revoked": "was revoked by the owner",
    "superseded": "was replaced by a newer request",
}


def _bare_plan(value):
    text = str(value or "").strip()
    return text[len("sha256:"):].lower() if text.lower().startswith("sha256:") else text.lower()


def _scope_text(record):
    scope = record.get("scope")
    if isinstance(scope, dict):
        return " ".join(str(v) for v in scope.values())
    text = str(scope or "")
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    if isinstance(parsed, dict):
        return text + " " + " ".join(str(v) for v in parsed.values())
    return text


class Skill44Gate:
    """Resolve one F03 grant to the minted record Skill 44's gate reads. Re-reads, never writes."""

    def __init__(self, approvals):
        self.approvals = approvals

    def resolve(self, command, grant, *, kind, scope=()):
        if not isinstance(grant, dict) or not grant.get("approval_id"):
            raise NotAuthorized("there is no owner approval for this Skill 44 write; nothing was started")
        decision = getattr(self.approvals, "_decision", None)
        if decision is None:
            raise NotAuthorized("the owner's yes for this Skill 44 write could not be verified; "
                                "nothing was started")
        approval, record = decision(command["client_id"], grant["approval_id"])
        if approval is None:
            raise NotAuthorized("there is no verified owner yes for this Skill 44 write; "
                                "nothing was started")
        status = approval.get("status")
        if status != "approved":
            raise NotAuthorized(
                f"the owner's yes for this Skill 44 write {_STATUS_WORDS.get(status, status)}; "
                "nothing was started")
        if not isinstance(record, dict):
            raise NotAuthorized("the owner's yes for this Skill 44 write could not be verified; "
                                "nothing was started")
        request = approval["request"]
        if (approval["run_id"], approval["location_id"]) != (command.get("run_id"), command.get("location_id")):
            raise NotAuthorized("the owner's yes is for another run or location, not this Skill 44 write; "
                                "nothing was started")
        decider = approval.get("decided_by") or {}
        approver = str(record.get("approver") or "").strip()
        if (decider.get("kind") != "owner" or not decider.get("id")
                or decider.get("id") == AGENT_SUBJECT or approver == AGENT_SUBJECT):
            raise NotAuthorized("this was decided by the agent, not by the owner; nothing was started")
        if request["kind"] != kind:
            raise NotAuthorized(
                f"the owner's yes is a {request['kind']} yes, not the {kind} yes Skill 44's write gate "
                "compares; nothing was started")
        if request["action"] not in tables.approved_as(command["action"]):
            raise NotAuthorized(
                f"the owner's yes covers action {request['action']}, not action {command['action']}; "
                "nothing was started")
        target = command["target"]
        if (request["object"].get("kind"), request["object"].get("id")) != (target["kind"], target["id"]):
            raise NotAuthorized(
                f"the owner's yes covers object {request['object'].get('id')}, not object {target['id']}; "
                "nothing was started")
        if request["expires_at"] <= records.time_text(self.approvals.now()):
            raise NotAuthorized("the owner's yes has run out; nothing was started")
        if record.get("revoked") is True:
            raise NotAuthorized("the owner's yes was revoked by the owner; nothing was started")
        if record.get("verification_class") not in _ACCEPTED_CLASSES:
            raise NotAuthorized("the owner's yes is not a verified platform record; nothing was started")
        minted = record.get("approval_id")
        if not isinstance(minted, str) or not _MINTED_ID.match(minted):
            raise NotAuthorized("the owner's yes carries no usable approval id for Skill 44's gate; "
                                "nothing was started")
        plan = _bare_plan(record.get("plan_sha256") or record.get("plan_hash"))
        try:
            plan_ok = len(plan) == 64 and len(bytes.fromhex(plan)) == 32
        except ValueError:
            plan_ok = False
        if not plan_ok:
            raise NotAuthorized("the owner's yes carries no usable plan hash; nothing was started")
        needed = [str(token) for token in (scope or ()) if str(token).strip()]
        if needed:
            haystack = _scope_text(record)
            missing = [token for token in needed if token not in haystack]
            if missing:
                raise NotAuthorized(
                    "the owner's yes does not cover " + ", ".join(missing)
                    + ", the answers Skill 44's build gate compares; nothing was started")
        return {"approval_id": minted, "kind": kind, "location_id": approval["location_id"],
                "action": request["action"], "object_key": request["object"]["id"],
                "plan_sha256": plan, "expires_at": request["expires_at"],
                "scope": record.get("scope")}
