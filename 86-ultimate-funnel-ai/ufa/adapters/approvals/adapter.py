"""F53b: the approval bridge. The engine asks for an owner's yes, and reads the answer, only here.

Every request goes through the host's own child runner (`host.run_child`) with Command Center's
address (`MISSION_CONTROL_URL`) and bearer (`MC_API_TOKEN`) named as settings; `cc_child.py` in
this folder is the one file that names Command Center's approval routes. Asking registers one
pending request; only a verified owner identity in Command Center can decide it, and the engine
has no call that decides. The answer comes back in the frozen `approval` shape; a request that
Command Center calls approved is trusted only when the launch approval record it minted matches
every bound field and names the owner who decided it.

The engine's one approval id is Command Center's request id: it is the id `approval.ask` hands
back, the id a blocked stage card stores and the Answer button opens, and the id F03's check is
asked again with at the moment of action. The minted launch approval id lives inside that one
record and is checked on every read and on every publish-gate copy. Skill 44's write gate looks a yes
up by that minted id, so `read_for_write_gate` says it, from the same verified read; the engine's own
records keep the request id.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ufa.core.contracts import records, tables, validate
from ufa.core.contracts.interfaces import NoClient, NotAuthorized, NotAvailable, Refusal

from . import publish_bridge

MODULE = "approvals"
ACTION = "approval.ask"
STORE_KIND = "approval_request"
CHILD = Path(__file__).with_name("cc_child.py")
# The child names these settings of the box, never this code: the address and the bearer.
APPROVAL_SETTINGS = ("MISSION_CONTROL_URL", "MC_API_TOKEN")
OPTIONAL_SETTINGS = ("CC_BOARD_TIMEOUT",)
# Kinds that may carry money. A routing or delivery yes never carries a spend.
SPEND_KINDS = ("paid_asset_budget", "paid_launch")
# Command Center's own name for whoever holds the machine's bearer: an agent or an operator, never the owner.
MACHINE_SUBJECT = "operator:api"
# Seconds between the tries of one read of the owner's answer. An ask is never tried again by itself.
READ_PAUSES = (1, 3)
_HELPER_STATES = ("ok", "refused", "not_found", "unreachable", "unavailable")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _is_id(value):
    return isinstance(value, str) and not validate.problems(value, {"$ref": "#/$defs/id"}, "common.json")


def _utcnow():
    return datetime.now(timezone.utc)


def _clip(text, limit=300):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _owner_id(approver):
    """The frozen contract keeps an opaque id, never a person's e-mail address or name."""
    text = str(approver or "").strip()
    if _is_id(text):
        return text
    return "owner-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def _cc_time(value):
    """A Command Center time in the frozen UTC form (no fractional seconds), or None."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return records.time_text(datetime.fromtimestamp(value, timezone.utc))
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return records.time_text(moment)


def plan_sha256(client_id, location_id, run_id, request):
    """The hash Command Center binds the request to: every field of the yes, in its frozen words."""
    bound = {"client_id": client_id, "location_id": location_id, "run_id": run_id, "request": request}
    return hashlib.sha256(records.canonical(bound).encode("utf-8")).hexdigest()


def _summary(request):
    obj = request["object"]
    lines = [
        f"Plan: {request['plan']}",
        f"Audience: {request['audience']}",
        f"Action: {request['action']}",
        f"Object: {obj['kind']} {obj['id']}" + (f" revision {obj['revision']}" if "revision" in obj else ""),
    ]
    if request.get("plan_answers") is not None:
        reentry = "once only" if request["plan_answers"]["reentry"] == "ONCE" else "more than once"
        lines.append(f"Follow-up: only drafted, not switched on; one person can go through it {reentry}.")
    if request.get("amount") is not None:
        amount = request["amount"]
        lines.append(f"Amount: {amount['amount_minor']} {amount['currency']} (minor units)")
    lines.append(f"Undo: {request['undo']}")
    return "\n".join(lines)[:4000]


class Approvals:
    """The real F53b module behind F01's Approvals interface. It asks and reads; it never decides."""

    module = MODULE

    def __init__(self, host, store, *, now=None):
        self.host, self.store = host, store
        self.now = now or _utcnow

    # ---- one door for the one action ----------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action, at = command["action"], records.time_text(self.now())
        spec = tables.actions().get(action)
        if not spec or spec["module"] != self.module:
            return records.result_for(command, "refused", "This is not something this part can do.", at,
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if action != ACTION:
                return records.result_for(command, "refused", "This is not something this part can do.", at,
                                          failure_code="unsupported", recovery_action="Ask for it in another way.")
            return self._ask(command, at)
        except Refusal as why:
            return records.result_for(command, "refused", _clip(why), at,
                                      failure_code=getattr(why, "code", "invalid_input"),
                                      recovery_action="Correct the approval request and send it again.")

    def _ask(self, command, at):
        request = records.check_shape("approval_request", command["inputs"]["request"])
        kind, amount = request["kind"], request.get("amount")
        if amount is not None and kind not in SPEND_KINDS:
            raise Refusal(f"a {kind} yes never carries an amount; only a paid_asset_budget or a paid_launch may")
        if kind == "paid_asset_budget" and (amount is None or amount["amount_minor"] <= 0):
            raise Refusal("a paid_asset_budget needs a positive amount (cap_minor and currency)")
        if request.get("plan_answers") is not None and kind != "plan_build":
            raise Refusal(f"plan_answers belongs only to a plan_build approval; this is a {kind} approval")
        if request["expires_at"] <= at:
            raise Refusal("this approval has already run out; ask for a new one")
        plan_sha = plan_sha256(command["client_id"], command["location_id"], command["run_id"], request)
        summary = _summary(request)
        body = {
            "kind": kind, "location_id": command["location_id"], "action": request["action"],
            "object_key": request["object"]["id"], "plan_sha256": plan_sha,
            "title": request["plan"][:200], "summary": summary,
            "preview": {"text": summary}, "requested_by": "agent",
            "expires_at": request["expires_at"],
        }
        if request.get("plan_answers") is not None:
            body["plan_answers"] = dict(request["plan_answers"])
        if kind == "paid_asset_budget":
            body["cap_minor"], body["currency"] = amount["amount_minor"], amount["currency"]
        answer = self._call("ask", {"body": body})
        if answer["state"] == "unavailable":
            return records.result_for(command, "failed",
                                      "Command Center is not set up on this machine, so the owner could not be asked.",
                                      at, failure_code="unavailable", retry="never",
                                      recovery_action="Set Command Center's address and bearer on this machine and ask again.")
        if answer["state"] == "refused":
            reason = _clip(answer.get("reason") or "no reason given", 160)
            return records.result_for(command, "refused", f"Command Center refused the approval request: {reason}", at,
                                      failure_code="provider_refused", retry="never",
                                      recovery_action="Correct what Command Center refused and ask again.")
        if answer["state"] != "ok":
            return records.result_for(command, "unknown",
                                      "Command Center did not answer the approval request; nothing is assumed.", at)
        reply = answer["value"].get("body") if isinstance(answer["value"], dict) else None
        reply = reply if isinstance(reply, dict) else {}
        request_id = reply.get("request_id")
        if not _is_id(request_id):
            return records.result_for(command, "unknown",
                                      "Command Center gave no usable request id; nothing is assumed.", at)
        raw_status = str(reply.get("status") or "").strip().lower()
        if raw_status == "approved" and not _is_id(reply.get("approval_id")):
            return records.result_for(command, "unknown",
                                      "Command Center called the request approved without a usable approval id.", at)
        status = "approved" if raw_status == "approved" else "pending"
        stored_body = {"request": request, "plan_sha256": plan_sha}
        existing = self.store.get(command["client_id"], STORE_KIND, request_id)
        if existing is None:
            self.store.put(STORE_KIND, records.new(
                "stored_record", client_id=command["client_id"], workspace_id=command["workspace_id"],
                location_id=command["location_id"], run_id=command["run_id"], kind=STORE_KIND,
                record_id=request_id, revision=1, body=stored_body))
        elif existing["body"].get("request") != request or existing["run_id"] != command["run_id"]:
            return records.result_for(command, "refused", "This approval request id is already used for another request.",
                                      at, failure_code="conflict", retry="never",
                                      recovery_action="Ask again with a fresh request; nothing is assumed.")
        line = (f"The owner has already said yes to {request['action']} for {request['object']['id']}." if status == "approved"
                else f"Asked the owner for a yes to {request['action']} for {request['object']['id']}.")
        return records.result_for(command, "done", _clip(line), at,
                                  details={"approval_id": request_id, "status": status},
                                  object_refs=[{"kind": "approval", "id": request_id}])

    # ---- reading the decision -------------------------------------------------------------------------
    def read(self, client_id, approval_id):
        return self._read(client_id, approval_id)[0]

    def _read(self, client_id, approval_id):
        """The approval as it stands, and the launch record Command Center minted for an owner's yes.
        (None, None) only when Command Center answered and holds no such yes; NotAvailable when it could not be read."""
        client_id = _named(client_id)
        if not _is_id(approval_id):
            return None, None
        stored = self.store.get(client_id, STORE_KIND, approval_id)
        if stored is None:
            return None, None
        request_id = stored["record_id"]
        if approval_id != request_id:
            return None, None
        reply = self._fetch("request", {"request_id": request_id})
        if reply is None:
            return None, None
        status = str(reply.get("status") or "").strip().lower()
        asked = stored["body"]["request"]
        stored_expires = asked["expires_at"]
        expires = _cc_time(reply.get("expires_at")) or stored_expires
        base = {"approval_id": request_id, "client_id": client_id, "location_id": stored["location_id"],
                "run_id": stored["run_id"], "request": {**asked, "expires_at": expires}}
        undecided = {**base, "status": "pending", "decided_by": None, "decided_at": None, "decided_in": None}
        if status == "pending":
            return records.check_shape("approval", undecided), None
        if status in ("changes_requested", "expired", "revoked", "superseded"):
            decided_at = _cc_time(reply.get("decided_at"))
            return records.check_shape("approval", {**base, "status": status, "decided_by": None,
                                                    "decided_at": decided_at, "decided_in": None}), None
        if status != "approved":
            return None, None
        minted = reply.get("approval_id")
        if not _is_id(minted):
            return None, None
        record = self._fetch("approval", {"approval_id": minted})
        if record is None:
            return None, None
        bound = {"kind": asked["kind"], "location_id": stored["location_id"], "action": asked["action"],
                 "object_key": asked["object"]["id"], "plan_sha256": stored["body"]["plan_sha256"]}
        if any(record.get(key) != value for key, value in bound.items()):
            return None, None
        approver = record.get("approver")
        if not isinstance(approver, str) or not approver.strip():
            return None, None
        if approver.strip().lower() == MACHINE_SUBJECT:
            return records.check_shape("approval", undecided), None  # the owner has still said nothing
        if record.get("verification_class") != "authenticated_platform_record":
            return None, None
        if record.get("request_id") not in (None, request_id):
            return None, None
        decided_at = (_cc_time(reply.get("decided_at")) or _cc_time(record.get("created_at"))
                      or records.time_text(self.now()))
        decided_in = "chat" if ":chat:" in str(record.get("source_message_ref") or "") else "command_center"
        launch_expires = _cc_time(record.get("expires_at")) or expires
        request = {**asked, "expires_at": launch_expires}
        if record.get("revoked") is True:
            final = "revoked"
        elif record.get("active") is False or launch_expires <= records.time_text(self.now()):
            final = "expired"
        else:
            final = "approved"
        return records.check_shape("approval", {
            **base, "request": request, "status": final, "decided_by": {"kind": "owner", "id": _owner_id(approver)},
            "decided_at": decided_at, "decided_in": decided_in}), {**record, "approval_id": minted}

    # ---- the yes as Skill 44's write gate compares it --------------------------------------------------
    def read_for_write_gate(self, client_id, run_id, approval_id):
        """What to hand Skill 44 for one current yes of the owner: the minted id its gate looks the yes up
        by, and the action, object, plan hash and scope kept under that id. NotAuthorized for any other."""
        approval, minted = self._read(client_id, approval_id)
        if approval is None or approval["run_id"] != run_id:
            raise NotAuthorized("there is no such approval for this client and campaign")
        if approval["status"] != "approved":
            raise NotAuthorized(f"the approval is {approval['status']}; a write needs the owner's current yes")
        return {key: minted.get(key) for key in ("approval_id", "action", "object_key", "plan_sha256", "scope")}

    # ---- the publish gate copy -------------------------------------------------------------------------
    def copy_for_publish_gate(self, client_id, run_id, approval_id, page_ids):
        client_id = _named(client_id)
        approval = self.read(client_id, approval_id)
        return publish_bridge.copy_publish_approval(
            self.host, approval, client_id=client_id, run_id=run_id, approval_id=approval_id,
            page_ids=page_ids, now=self.now())

    def _fetch(self, op, args):
        """What Command Center holds under this id, or None when it says it holds nothing. A read that fails is
        tried again; NotAvailable when no try was answered, so it is never taken for a missing or another yes."""
        for pause in (*READ_PAUSES, None):
            answer = self._call(op, args)
            body = answer["value"].get("body") if isinstance(answer.get("value"), dict) else None
            if answer["state"] == "ok" and isinstance(body, dict):
                return body
            if answer["state"] == "not_found":
                return None
            if answer["state"] == "unavailable":
                raise NotAvailable("The owner's answer could not be read: Command Center is not set up on this machine.")
            if pause is not None:
                time.sleep(pause)
        raise NotAvailable(f"The owner's answer could not be read: Command Center did not give it in {len(READ_PAUSES) + 1} tries. "
                           "Do not ask the owner again; send this request again in a few minutes.")

    # ---- the host's child runner ------------------------------------------------------------------------
    def _call(self, op, args):
        if self.host is None:
            return {"state": "unavailable", "line": "no host is attached"}
        try:
            child = self.host.run_child(
                [sys.executable, str(CHILD), op], settings=APPROVAL_SETTINGS,
                optional_settings=OPTIONAL_SETTINGS, input_text=records.canonical({"op": op, "args": args}),
                timeout_seconds=30)
        except NotAvailable as exc:
            return {"state": "unavailable", "line": _clip(exc)}
        except Refusal as exc:
            return {"state": "refused", "reason": _clip(exc)}
        if not isinstance(child, dict) or child.get("timed_out") or child.get("exit_code") != 0:
            return {"state": "unreachable", "line": "the approval helper gave no answer"}
        lines = [line for line in str(child.get("output") or "").splitlines() if line.strip()]
        try:
            answer = json.loads(lines[-1]) if lines else None
        except ValueError:
            answer = None
        if not isinstance(answer, dict) or answer.get("state") not in _HELPER_STATES:
            return {"state": "unreachable", "line": "the approval helper's answer could not be read"}
        return answer
