"""F30 outbound return path: one minimal verified event for each verified change, delivered once.

An event goes only to the authorized integration or n8n address the caller names, through the `sender`
the caller binds: this feature ships no network client of its own, and with no sender or transport
delivery stays switched off and says so. The owner's `automation_write` approval is checked again at
the moment of the send. One integration per source: a second, different channel or address is
refused. A failed send is kept as a failed receipt and retried at most MAX_ATTEMPTS times; a send
with no answer is `unknown` and is never sent again without reconciliation. A blocked contact (opted
out, excluded or unknown consent) gets no delivery, and a synthetic or test record gets no customer
message at all.
"""
from __future__ import annotations

import copy
import re
from datetime import timedelta

from ufa.core.contracts import records, validate

from . import common, suppression

_BEARER = re.compile(r"(?i)\b(?:bearer|basic)\s+\S+")

KIND_DELIVERY = "payment_delivery_receipt"
TRANSPORT_CHANNELS = ("authorized_integration", "n8n")
SENT_ATTEMPT_STATES = ("delivered", "failed", "unknown", "unreconciled")
NO_RESEND_STATES = ("delivered", "unknown", "unreconciled", "blocked", "blocked_synthetic", "conflict")


def validate_transport(transport):
    """(channel, address) for an authorized integration or n8n https address, else None."""
    if not isinstance(transport, dict):
        return None
    channel, address = transport.get("channel"), transport.get("address")
    if channel not in TRANSPORT_CHANNELS:
        return None
    if not isinstance(address, str) or validate.problems(address, {"$ref": "#/$defs/https_url"}, "common.json"):
        return None
    return channel, address


def minimal_event(*, transaction, change, event_id, loop_key, source):
    """The one minimal verified event: opaque refs, amounts and status only, never a personal detail."""
    body = transaction["body"]
    return {
        "event_id": event_id,
        "event_type": change["type"],
        "verified": True,
        "client_id": transaction["client_id"],
        "workspace_id": transaction["workspace_id"],
        "location_id": transaction["location_id"],
        "run_id": transaction["run_id"],
        "transaction_ref": body["transaction_id"],
        "order_ref": body.get("order_id"),
        "contact_ref": body.get("contact_ref"),
        "status": change["status"],
        "amount_minor": change["amount_minor"],
        "currency": change["currency"],
        "paid_minor": change["paid_minor"],
        "refunded_minor": change["refunded_minor"],
        "net_minor": change["net_minor"],
        "occurred_at": change["occurred_at"],
        "verified_from": {"source": source, "event_id": change["source_event_id"]},
        "evidence_ref": common.webhook_receipt_id(transaction["client_id"], transaction["location_id"], source,
                                                  change["source_event_id"]),
        "origin": common.ENGINE_ORIGIN,
        "loop_key": loop_key,
    }


def _safe_text(value, limit=300):
    """A short plain error line, with anything shaped like a secret hidden."""
    if not isinstance(value, str):
        return None
    text = _BEARER.sub("[hidden]", value)
    cleaned = " ".join("[hidden]" if records.SECRET_VALUE.search(word) else word for word in text.split())
    return cleaned.strip()[:limit] or None


def _safe_receipt(value):
    if not isinstance(value, str) or len(value) > 128 or records.SECRET_VALUE.search(value):
        return None
    return value


def _send(sender, event):
    try:
        answer = sender(copy.deepcopy(event))
    except Exception as exc:  # noqa: BLE001 — no answer is unknown, never a silent resend
        return {"state": "unknown", "error": f"the integration did not answer ({type(exc).__name__})", "receipt": None}
    if not isinstance(answer, dict) or answer.get("state") not in ("sent", "failed", "unknown"):
        return {"state": "unknown", "error": "the integration answered in a form the engine cannot read", "receipt": None}
    return {"state": answer["state"], "error": _safe_text(answer.get("error")),
            "receipt": _safe_receipt(answer.get("receipt"))}


def _receipt_body(*, transaction, change, event_payload, decision, state, outcome, attempts, next_attempt_at,
                  last_error, channel, address, delivered_at, provider_receipt, source):
    return {
        "event_id": event_payload["event_id"],
        "loop_key": event_payload["loop_key"],
        "transaction_ref": transaction["body"]["transaction_id"],
        "transaction_record_id": transaction["record_id"],
        "change": change["type"],
        "source_event_id": change["source_event_id"],
        "source": source,
        "state": state,
        "outcome": outcome,
        "attempts": attempts,
        "max_attempts": common.MAX_ATTEMPTS,
        "next_attempt_at": next_attempt_at,
        "last_error": last_error,
        "channel": channel,
        "address": address,
        "delivered_at": delivered_at,
        "provider_receipt": provider_receipt,
        "event": event_payload,
        "priority": (decision or {}).get("priority"),
        "contact_ref": transaction["body"].get("contact_ref"),
    }


def _record(store, *, transaction, change, event_payload, decision, now, receipt_id, state, outcome, attempts,
            next_attempt_at, last_error, channel, address, delivered_at, provider_receipt, source):
    body = _receipt_body(transaction=transaction, change=change, event_payload=event_payload, decision=decision,
                         state=state, outcome=outcome, attempts=attempts, next_attempt_at=next_attempt_at,
                         last_error=last_error, channel=channel, address=address, delivered_at=delivered_at,
                         provider_receipt=provider_receipt, source=source)
    store.put(KIND_DELIVERY, common.stored_record(
        client_id=transaction["client_id"], workspace_id=transaction["workspace_id"],
        location_id=transaction["location_id"], run_id=transaction["run_id"], kind=KIND_DELIVERY,
        record_id=receipt_id, revision=1, body=body))
    return outcome


def deliver_change(store, *, transaction, change, decision, now, source, sender=None, transport=None,
                   authority=None, approval_refs=()):
    """Deliver the one minimal verified event for one verified change, once.

    Returns the delivery outcome: state (delivered, failed, unknown, switched_off, not_authorized,
    blocked, blocked_synthetic, conflict or unreconciled), whether it was delivered, and why not.
    """
    client, workspace, loc, run = (transaction[field] for field in common.SCOPE_FIELDS)
    source_event_id = change["source_event_id"]
    stamp = common.key(client, loc, transaction["record_id"], change["type"], source_event_id)
    event_id, loop_key = common.EVENT_PREFIX + stamp, common.LOOP_PREFIX + stamp
    receipt_id = common.delivery_receipt_id(client, loc, transaction["record_id"], event_id)
    existing = store.get(client, KIND_DELIVERY, receipt_id)
    if existing is not None:
        found = copy.deepcopy(existing["body"]["outcome"])
        found["resent"] = False
        return found
    event_payload = minimal_event(transaction=transaction, change=change, event_id=event_id, loop_key=loop_key,
                                  source=source)

    def hold(state, reason, *, priority=None, channel=None, address=None):
        outcome = {"receipt_ref": receipt_id, "event_id": event_id, "state": state, "delivered": False,
                   "customer_message": False, "attempts": 0, "channel": channel, "address": address,
                   "provider_receipt": None, "reason": reason}
        if priority is not None:
            outcome["priority"] = priority
        return _record(store, transaction=transaction, change=change, event_payload=event_payload, decision=decision,
                       now=now, receipt_id=receipt_id, state=state, outcome=outcome, attempts=0, next_attempt_at=None,
                       last_error=reason, channel=channel, address=address, delivered_at=None, provider_receipt=None,
                       source=source)

    if transaction["body"].get("synthetic") or common.is_synthetic(transaction["body"].get("contact_ref")):
        return hold("blocked_synthetic", common.SYNTHETIC_REASON)
    if not decision.get("customer_contact_allowed"):
        return hold("blocked", f"no outbound delivery: {decision['reason']}", priority=decision.get("priority"))
    if sender is None or transport is None:
        return hold("switched_off", "no authorized integration or n8n transport is configured; delivery stays switched off")
    parsed = validate_transport(transport)
    if parsed is None:
        return hold("switched_off", "the transport is not an authorized_integration or n8n https address")
    channel, address = parsed
    for other in store.find(client, KIND_DELIVERY):
        body = other["body"]
        if (other["location_id"] == loc and body.get("state") in SENT_ATTEMPT_STATES and body.get("channel")
                and (body["channel"] != channel or body["address"] != address)):
            return hold("conflict", "another integration is already delivering for this source; only one integration per source is allowed")
    command = common.records_write_command(client_id=client, workspace_id=workspace, location_id=loc, run_id=run,
                                           contact_id=transaction["body"].get("contact_ref"),
                                           approval_refs=approval_refs)
    refusal = suppression.grant_for_command(authority, command, run)
    if refusal is not None:
        return hold("not_authorized", refusal, channel=channel, address=address)
    answer = _send(sender, event_payload)
    attempts = 1
    state = {"sent": "delivered", "failed": "failed", "unknown": "unknown"}[answer["state"]]
    at_text = common.at(now)
    next_at, reason = None, answer.get("error")
    if state == "failed":
        if attempts >= common.MAX_ATTEMPTS:
            state = "unreconciled"
        else:
            next_at = records.time_text(now() + timedelta(seconds=common.RETRY_DELAY_SECONDS * attempts))
    if state == "unknown":
        reason = "no answer came back; read the provider before anything is sent again"
    outcome = {"receipt_ref": receipt_id, "event_id": event_id, "state": state, "delivered": state == "delivered",
               "customer_message": False, "attempts": attempts, "channel": channel, "address": address,
               "provider_receipt": answer.get("receipt"), "reason": reason}
    return _record(store, transaction=transaction, change=change, event_payload=event_payload, decision=decision,
                   now=now, receipt_id=receipt_id, state=state, outcome=outcome, attempts=attempts,
                   next_attempt_at=next_at, last_error=reason, channel=channel, address=address,
                   delivered_at=at_text if state == "delivered" else None, provider_receipt=answer.get("receipt"),
                   source=source)


def retry_delivery(store, client_id, delivery_receipt_id, *, now, sender, authority, approval_refs=(),
                   transport=None):
    """Retry one failed or switched-off delivery receipt, within its bounded number of attempts.

    A delivered, unknown, blocked or unreconciled receipt is never sent again here. Authority is asked
    again at the moment of this send.
    """
    common.named(client_id)
    receipt = store.get(client_id, KIND_DELIVERY, delivery_receipt_id)
    if receipt is None:
        raise common.PaymentRefused("there is no such delivery receipt")
    body = copy.deepcopy(receipt["body"])
    state, at_text = body["state"], common.at(now)

    def answer(new_state, resent, reason, *, attempts=None, delivered=None):
        found = {"receipt_ref": receipt["record_id"], "event_id": body.get("event_id"), "state": new_state,
                 "resent": resent, "delivered": bool(delivered if delivered is not None else new_state == "delivered"),
                 "reason": reason}
        if attempts is not None:
            found["attempts"] = attempts
        return found

    if state in NO_RESEND_STATES:
        return answer(state, False, "this receipt is not sent again automatically")
    if state == "failed":
        if body.get("attempts", 0) >= common.MAX_ATTEMPTS:
            body.update(state="unreconciled", next_attempt_at=None)
            store.put(KIND_DELIVERY, common.next_stored(receipt, body))
            return answer("unreconciled", False, "the bounded attempt limit is reached; the failed receipt waits for reconciliation")
        if body.get("next_attempt_at") and at_text < body["next_attempt_at"]:
            return answer("failed", False, "not due yet")
    channel, address = body.get("channel"), body.get("address")
    if transport is not None:
        parsed = validate_transport(transport)
        if parsed is None:
            return answer(state, False, "the transport is not an authorized_integration or n8n https address")
        channel, address = parsed
    if sender is None or not channel or not address:
        return answer("switched_off", False, "no authorized integration or n8n transport is configured")
    for other in store.find(client_id, KIND_DELIVERY):
        other_body = other["body"]
        if other["record_id"] == receipt["record_id"] or other["location_id"] != receipt["location_id"]:
            continue
        if other_body.get("state") in SENT_ATTEMPT_STATES and other_body.get("channel") and (
                other_body["channel"] != channel or other_body["address"] != address):
            body.update(state="conflict", last_error="another integration is already delivering for this source")
            store.put(KIND_DELIVERY, common.next_stored(receipt, body))
            return answer("conflict", False, "another integration is already delivering for this source")
    command = common.records_write_command(
        client_id=client_id, workspace_id=receipt["workspace_id"], location_id=receipt["location_id"],
        run_id=receipt["run_id"], contact_id=body.get("contact_ref"), approval_refs=approval_refs)
    refusal = suppression.grant_for_command(authority, command, receipt["run_id"])
    if refusal is not None:
        body.update(state="not_authorized", last_error=refusal)
        store.put(KIND_DELIVERY, common.next_stored(receipt, body))
        return answer("not_authorized", False, refusal, attempts=body.get("attempts", 0))
    response = _send(sender, body["event"])
    attempts = body.get("attempts", 0) + 1
    state = {"sent": "delivered", "failed": "failed", "unknown": "unknown"}[response["state"]]
    next_at, reason = None, response.get("error")
    if state == "failed":
        if attempts >= common.MAX_ATTEMPTS:
            state = "unreconciled"
            reason = f"{reason or 'the integration refused the event'}; the bounded attempt limit is reached"
        else:
            next_at = records.time_text(now() + timedelta(seconds=common.RETRY_DELAY_SECONDS * attempts))
    if state == "unknown":
        reason = "no answer came back; read the provider before anything is sent again"
    body.update(state=state, attempts=attempts, next_attempt_at=next_at, last_error=response.get("error"),
                channel=channel, address=address, provider_receipt=response.get("receipt") or body.get("provider_receipt"),
                delivered_at=at_text if state == "delivered" else body.get("delivered_at"))
    outcome = answer(state, True, reason, attempts=attempts)
    outcome.update(channel=channel, address=address, provider_receipt=response.get("receipt"))
    body["outcome"] = outcome
    store.put(KIND_DELIVERY, common.next_stored(receipt, body))
    return outcome


def retry_due_deliveries(store, client_id, *, now, sender, authority, approval_refs=()):
    """Retry every failed delivery receipt of this client that is due, within its bound. Never unlimited."""
    common.named(client_id)
    at_text, due = common.at(now), []
    for receipt in store.find(client_id, KIND_DELIVERY):
        body = receipt["body"]
        if body["state"] != "failed" or body.get("attempts", 0) >= common.MAX_ATTEMPTS:
            continue
        if body.get("next_attempt_at") and at_text < body["next_attempt_at"]:
            continue
        due.append(receipt["record_id"])
    return [retry_delivery(store, client_id, receipt_id, now=now, sender=sender, authority=authority,
                           approval_refs=approval_refs) for receipt_id in due]
