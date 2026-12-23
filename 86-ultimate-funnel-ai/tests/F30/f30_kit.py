"""Test helpers for F30: a clock, a store, an owner's approval and stand-ins. Nothing reaches a provider."""
from __future__ import annotations

import copy

from ufa.core.contracts import records, stand_ins
from ufa.journeys.payments import ledger

N8N = {"channel": "n8n", "address": "https://hooks.example.com/ufa-results"}
INTEGRATION = {"channel": "authorized_integration", "address": "https://hooks.example.com/ufa-integration"}
ALLOWED = {"excluded": False, "reason": "Said yes to this message."}
SCOPE = {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a"}


def payment(**changes):
    event = {**SCOPE, "source": "convert_and_flow", "event_id": "evt-1", "event_type": "payment",
             "transaction_id": "txn-1", "order_id": "order-1", "provider_payment_id": "pay-1",
             "contact_id": "contact-1", "amount": {"amount_minor": 5000, "currency": "USD"},
             "status": "succeeded", "occurred_at": "2026-12-22T14:00:00Z", "environment": "live"}
    event.update(changes)
    return event


def refund(**changes):
    event = payment(event_id="evt-r1", event_type="refund", provider_refund_id="ref-1",
                    amount={"amount_minor": 2000, "currency": "USD"}, occurred_at="2026-12-23T10:00:00Z")
    event.pop("provider_payment_id", None)
    event.update(changes)
    return event


def opt_out(**changes):
    event = {**SCOPE, "source": "convert_and_flow", "event_id": "evt-o1", "event_type": "opt_out",
             "contact_id": "contact-1", "occurred_at": "2026-12-22T15:00:00Z", "environment": "live",
             "reason": "The contact replied STOP."}
    event.update(changes)
    return event


class Sender:
    """A scripted n8n / authorized integration. Records every event it is given."""

    def __init__(self, answers=None):
        self.answers = list(answers or [])
        self.calls = []

    def __call__(self, event):
        self.calls.append(copy.deepcopy(event))
        answer = self.answers.pop(0) if self.answers else {"state": "sent", "receipt": f"sent-{len(self.calls)}"}
        if isinstance(answer, Exception):
            raise answer
        return answer


class SuppressionStub:
    """F20's suppression module, answerable per test. None or a bad shape means unknown consent."""

    module = "suppression"

    def __init__(self, answer=ALLOWED):
        self.answer, self.calls = answer, []

    def check(self, client_id, contact_id, purpose):
        self.calls.append((client_id, contact_id, purpose))
        if isinstance(self.answer, Exception):
            raise self.answer
        if callable(self.answer):
            return self.answer(client_id, contact_id, purpose)
        return copy.deepcopy(self.answer)


class World:
    def __init__(self, *, suppression_answer=ALLOWED, approved=True, expires_at="2027-01-01T00:00:00Z",
                 sender_answers=None, transport="default"):
        self.now = stand_ins.Clock()
        self.store = stand_ins.StoreStandIn(now=self.now)
        self.approvals = stand_ins.ApprovalsStandIn(now=self.now)
        self.authority = stand_ins.AuthorityStandIn(self.approvals, now=self.now)
        self.suppression = SuppressionStub(suppression_answer)
        self.skill44 = stand_ins.ModuleStandIn("skill44", now=self.now)
        self.sender = Sender(sender_answers)
        self.transport = dict(N8N) if transport == "default" else (None if transport is None else dict(transport))
        self.approval_refs = []
        if approved:
            self.plant_approval(expires_at=expires_at)
            self.approval_refs = ["approval-1"]

    def plant_approval(self, *, approval_id="approval-1", client_id="client-a", location_id="location-a",
                       run_id="run-a", expires_at="2027-01-01T00:00:00Z", status="approved", owner=True,
                       kind="automation_write", action="records.write"):
        approval = records.check_shape("approval", {
            "approval_id": approval_id, "client_id": client_id, "location_id": location_id, "run_id": run_id,
            "request": {"kind": kind, "action": action, "object": {"kind": "campaign", "id": run_id},
                        "plan": "Label a completed payment and stop its follow-up.",
                        "audience": "Paid contacts of this campaign", "amount": None,
                        "expires_at": expires_at, "undo": "Remove the completion tag."},
            "status": status,
            "decided_by": {"kind": "owner", "id": "owner-1"} if owner else None,
            "decided_at": "2026-12-22T14:30:00Z" if owner else None,
            "decided_in": "chat" if owner else None})
        self.approvals.plant(approval)
        return approval

    def accept(self, event, **more):
        args = dict(now=self.now, suppression=self.suppression, skill44=self.skill44, authority=self.authority,
                    approval_refs=list(self.approval_refs), sender=self.sender,
                    transport=dict(self.transport) if self.transport is not None else None)
        args.update(more)
        return ledger.accept_webhook(self.store, event, **args)

    def records(self, kind, *, run_id="run-a"):
        return self.store.find("client-a", kind, run_id=run_id)
