"""F03: authority and interruption.

The engine checks grants and never makes one. An owner's approval is read again through the
Approvals adapter (F53) at the moment of action; nothing here creates, stores or edits one.

A grant names the owner whose yes it carries, the client and location, the approval kind, the
action, the exact object (with its revision) and the amount where one applies, its expiry and
its recovery. An approval that is not an owner's decided yes for exactly this thing, a changed
version, an expired or revoked yes, or a retry of one, is refused: the check is asked fresh
every time and nothing is cached. Interrupt stops the run's unsent jobs and lists its open
commands (sent or begun with no final answer) to reconcile, never to send again.
"""
from __future__ import annotations

import hashlib

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, NotAuthorized

# The seven kinds of owner approval: render cost, handoff, publication, activation, routing,
# spending and delivery. They are the frozen approval_kind enum of shapes.json.
APPROVAL_KINDS = tuple(validate.load("shapes.json")["$defs"]["approval_kind"]["enum"])


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _grant_id(approval_id):
    name = f"grant:{approval_id}"
    return name if len(name) <= 128 else "grant:" + hashlib.sha256(approval_id.encode("utf-8")).hexdigest()[:32]


def said(authority, command, kind, object_ref, words):
    """When the owner gave a yes to this very thing whose plan holds exactly these words, or None."""
    for approval_id in command["approval_refs"]:
        try:
            authority.check({**command, "approval_refs": [approval_id]}, kind, object_ref)
        except NotAuthorized:
            continue
        approval = authority.approvals.read(command["client_id"], approval_id)
        if words in " ".join(approval["request"]["plan"].split()):
            return approval["decided_at"]
    return None


class Authority:
    """The grant check of F03, asked again at execution, and the interruption of one run."""

    def __init__(self, approvals, store, now):
        self.approvals, self.store, self.now = approvals, store, now

    def check(self, command, kind, object_ref, *, amount=None):
        """The grant for this command to do this to this object now, or NotAuthorized."""
        if not isinstance(command, dict):
            raise NotAuthorized("no command was given")
        client_id = _named(command.get("client_id"))
        problems = []
        if kind not in APPROVAL_KINDS:
            problems.append(f"{kind!r} is not a kind of owner approval")
        problems += [str(problem) for problem in validate.problems(
            object_ref, {"$ref": "common.json#/$defs/object_ref"}, "common.json", "object")]
        if amount is not None:
            problems += [str(problem) for problem in validate.problems(
                amount, {"$ref": "common.json#/$defs/money"}, "common.json", "amount")]
        if not isinstance(command.get("action"), str) or not command.get("action"):
            problems.append("the command names no action")
        if problems:
            raise NotAuthorized("; ".join(problems))
        refs = command.get("approval_refs")
        if not isinstance(refs, list) or not refs:
            raise NotAuthorized("the command names no owner approval")
        at, reasons = records.time_text(self.now()), []
        for approval_id in refs:
            if not isinstance(approval_id, str) or not approval_id:
                reasons.append("an approval reference is not the id of an approval")
                continue
            approval = self.approvals.read(client_id, approval_id)
            why = self._against(approval, approval_id, command, kind, object_ref, amount, at)
            if not why:
                return self._grant(approval, command, kind, object_ref, amount)
            reasons.append(f"{approval_id}: " + "; ".join(why))
        raise NotAuthorized("; ".join(reasons))

    def interrupt(self, client_id, run_id):
        """An `interruption` shape: the run's unsent jobs stopped, its open commands to reconcile."""
        client_id = _named(client_id)
        return records.check_shape("interruption", {
            "stopped_jobs": list(self.store.stop_jobs(client_id, run_id)),
            "to_reconcile": [command["command_id"] for command in self.store.open_commands(client_id, run_id)]})

    def _against(self, approval, approval_id, command, kind, object_ref, amount, at):
        if approval is None:
            return ["there is no such approval for this client"]
        try:
            records.check_shape("approval", approval)
        except (records.ContractError, TypeError):
            return ["the record is not a valid owner approval"]
        request, reasons = approval["request"], []
        if approval["approval_id"] != approval_id:
            reasons.append("it does not answer to the approval reference it was read by")
        if approval["client_id"] != command["client_id"]:
            reasons.append("it belongs to another client")
        if approval["status"] != "approved":
            reasons.append(f"the approval is {approval['status']}")
        decider = approval["decided_by"]
        if not isinstance(decider, dict) or decider.get("kind") != "owner" or not decider.get("id"):
            reasons.append("the owner did not decide it")
        if (approval["location_id"], approval["run_id"]) != (command.get("location_id"), command.get("run_id")):
            reasons.append("it is for another location or campaign")
        if request["kind"] != kind:
            reasons.append("it is for another kind of approval")
        if request["action"] not in tables.approved_as(command["action"]):
            reasons.append("it is for another action")
        if request["object"] != object_ref:
            reasons.append("it is for another version or another thing")
        if request["expires_at"] <= at:
            reasons.append("it has run out")
        limit = request["amount"]
        if (amount is None) != (limit is None) or (
                amount is not None and (amount["currency"] != limit["currency"]
                                        or amount["amount_minor"] > limit["amount_minor"])):
            reasons.append("it does not cover this amount")
        return reasons

    def _grant(self, approval, command, kind, object_ref, amount):
        request = approval["request"]
        return records.check_shape("grant", {
            "grant_id": _grant_id(approval["approval_id"]), "approval_id": approval["approval_id"],
            "client_id": command["client_id"], "location_id": command["location_id"], "kind": kind,
            "actor": approval["decided_by"]["id"], "action": command["action"], "object": dict(object_ref),
            "amount": dict(amount) if amount is not None else None, "expires_at": request["expires_at"],
            "recovery": request["undo"]})
