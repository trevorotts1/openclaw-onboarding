"""F30 payment and refund reconciliation by transaction, with webhook replay and loop protection.

Entry points: `accept_webhook(store, event, *, now, ...)` and `reconcile_failed(store, client_id, *, now, ...)`.

Every inbound webhook is stored once by (client, location, source, event id). A replay answers the
first outcome and applies nothing again; changed content under the same id is refused as a conflict.
A successful payment and each refund update live on one `payment_transaction` record per transaction,
one revision per change, so earlier revisions stay. Amount and currency are confirmed; currency is
checked against the transaction and never converted. A duplicate payment (same transaction, or a
second transaction for an order already paid) is held and counted once. A refund never exceeds what
was paid, and a refund whose transaction has not arrived yet is kept as a failed receipt, bounded to
MAX_ATTEMPTS retries. An event the engine delivered itself and that comes back is ignored as a loop
echo. A synthetic or test record is kept for audit only: never counted, never sent to a customer, and
no customer message ever goes to one.
"""
from __future__ import annotations

import copy
from datetime import timedelta

from ufa.core.contracts import interfaces, records

from . import common, delivery as delivery_rules, suppression as suppression_rules

KIND_TRANSACTION = "payment_transaction"
KIND_WEBHOOK = "payment_webhook_receipt"
KIND_FAILED = "payment_failed_receipt"
KIND_DUPLICATE = "payment_duplicate"
KIND_OPT_OUT = "payment_opt_out"
APPLIED_STATES = ("paid", "refunded", "partially_refunded")
EVENT_TYPES = ("payment", "refund", "opt_out")


def _scope(event):
    if not isinstance(event, dict):
        raise common.PaymentRefused("a webhook event is an object")
    client = common.named(event.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "event_id"):
        common.require_id(event.get(field), field)
    return client, event["workspace_id"], event["location_id"], event["run_id"]


def _validate(event):
    _scope(event)
    common.require_id(event.get("source"), "source")
    kind = event.get("event_type")
    if kind not in EVENT_TYPES:
        raise common.PaymentRefused(
            f"{kind!r} is not a payment, refund or opt-out event; a thank-you page view is never a payment")
    common.check_time(event.get("occurred_at"))
    if event.get("environment", "live") not in ("live", "test"):
        raise common.PaymentRefused(f"{event.get('environment')!r} is not live or test")
    if kind == "opt_out":
        common.require_id(event.get("contact_id"), "contact_id")
        return event
    common.require_id(event.get("transaction_id"), "transaction_id")
    if kind == "payment":
        common.require_id(event.get("contact_id"), "contact_id")
    elif event.get("contact_id") is not None:
        common.require_id(event.get("contact_id"), "contact_id")
    for field in ("order_id", "provider_payment_id", "provider_refund_id"):
        if event.get(field) is not None:
            common.require_id(event[field], field)
    if event.get("status") != "succeeded":
        raise common.PaymentRefused("only a successful payment or refund is reconciled")
    common.money(event.get("amount"), "amount")
    return event


def _stored_for_event(event, kind, record_id, revision, body):
    return common.stored_record(client_id=event["client_id"], workspace_id=event["workspace_id"],
                                location_id=event["location_id"], run_id=event["run_id"], kind=kind,
                                record_id=record_id, revision=revision, body=body)


def _mismatch(currency, amount_minor, expected_amount, expected_currency):
    if expected_currency is not None:
        if not isinstance(expected_currency, str) or not common.CURRENCY.match(expected_currency):
            raise common.PaymentRefused("expected_currency must be a three-letter currency code")
        if currency != expected_currency:
            return "currency_mismatch"
    if expected_amount is not None:
        want_minor, want_currency = common.money(expected_amount, "expected_amount")
        if want_currency != currency or want_minor != amount_minor:
            return "amount_mismatch"
    return None


def _opt_out(store, event):
    client, location = event["client_id"], event["location_id"]
    contact_id = event["contact_id"]
    record_id = common.opt_out_record_id(client, location, contact_id)
    if store.get(client, KIND_OPT_OUT, record_id) is None:
        body = {"contact_ref": contact_id, "source": event["source"],
                "reason": event.get("reason") or "opt-out received", "received_at": event["occurred_at"],
                "webhook_event_id": event["event_id"]}
        store.put(KIND_OPT_OUT, _stored_for_event(event, KIND_OPT_OUT, record_id, 1, body))
    return {"state": "opted_out", "contact_ref": contact_id, "customer_message": False, "delivered": False}


def _duplicate(store, event, existing, at_text, reason):
    client, location = event["client_id"], event["location_id"]
    first = existing["body"]
    new_body = dict(first)
    new_body["held_duplicate_count"] = first.get("held_duplicate_count", 0) + 1
    new_body["updated_at"] = at_text
    store.put(KIND_TRANSACTION, common.next_stored(existing, new_body))
    duplicate_id = common.duplicate_record_id(client, location, event["event_id"])
    if store.get(client, KIND_DUPLICATE, duplicate_id) is None:
        store.put(KIND_DUPLICATE, _stored_for_event(event, KIND_DUPLICATE, duplicate_id, 1, {
            "transaction_ref": first["transaction_id"],
            "held_transaction_ref": event["transaction_id"],
            "order_ref": event.get("order_id") or first.get("order_id"),
            "provider_payment_id": event.get("provider_payment_id"),
            "amount": event["amount"], "event_id": event["event_id"], "source": event["source"],
            "held_at": at_text, "reason": reason, "synthetic": bool(first.get("synthetic")),
            "contact_ref": event.get("contact_id"),
        }))
    return {"state": "duplicate_held", "reason": reason, "transaction_ref": first["transaction_id"],
            "counted": False, "amount_minor": event["amount"]["amount_minor"],
            "currency": event["amount"]["currency"], "paid_minor": first["paid_minor"],
            "refunded_minor": first["refunded_minor"], "net_minor": first["net_minor"],
            "synthetic": bool(first.get("synthetic")), "customer_message": False, "delivered": False,
            "duplicate_of_event": (first.get("verified_by") or {}).get("event_id")}


def _payment(store, event, amount_minor, currency, at_text):
    client, location, run_id = event["client_id"], event["location_id"], event["run_id"]
    synthetic = common.is_synthetic(event["contact_id"], environment=event.get("environment", "live"),
                                    synthetic=event.get("synthetic"))
    record_id = common.transaction_record_id(client, location, event["transaction_id"])
    existing = store.get(client, KIND_TRANSACTION, record_id)
    if existing is not None:
        return _duplicate(store, event, existing, at_text,
                          "this transaction is already paid; the duplicate payment is held and counted once")
    order_id = event.get("order_id")
    if order_id:
        for other in store.find(client, KIND_TRANSACTION):
            other_body = other["body"]
            if (other["location_id"] == location and other_body.get("order_id") == order_id
                    and other_body.get("transaction_id") != event["transaction_id"]):
                return _duplicate(store, event, other, at_text,
                                  "this order already has a payment; the duplicate payment is held and counted once")
    provider_payment_id = event.get("provider_payment_id")
    if provider_payment_id:
        for other in store.find(client, KIND_TRANSACTION):
            if other["location_id"] == location and other["body"].get("provider_payment_id") == provider_payment_id:
                return _duplicate(store, event, other, at_text,
                                  "this provider payment is already recorded; the duplicate payment is held and counted once")
    body = {
        "transaction_id": event["transaction_id"], "order_id": order_id,
        "provider_payment_id": event.get("provider_payment_id"), "contact_ref": event["contact_id"],
        "currency": currency, "paid_minor": amount_minor, "refunded_minor": 0, "net_minor": amount_minor,
        "status": "paid", "first_paid_at": event["occurred_at"], "last_refund_at": None, "updated_at": at_text,
        "refund_refs": [], "refund_event_ids": [], "held_duplicate_count": 0, "synthetic": synthetic,
        "environment": event.get("environment", "live"),
        "verified_by": {"source": event["source"], "event_id": event["event_id"]},
    }
    store.put(KIND_TRANSACTION, _stored_for_event(event, KIND_TRANSACTION, record_id, 1, body))
    outcome = {"state": "paid", "synthetic": False, "transaction_ref": event["transaction_id"],
               "transaction_revision": 1, "amount_minor": amount_minor, "currency": currency,
               "paid_minor": amount_minor, "refunded_minor": 0, "net_minor": amount_minor,
               "occurred_at": event["occurred_at"], "contact_ref": event["contact_id"], "order_ref": order_id,
               "change": {"type": "sale", "amount_minor": amount_minor, "currency": currency,
                          "paid_minor": amount_minor, "refunded_minor": 0, "net_minor": amount_minor,
                          "status": "paid", "source_event_id": event["event_id"],
                          "occurred_at": event["occurred_at"]},
               "customer_message": False, "delivered": False}
    if synthetic:
        outcome.update(state="synthetic", synthetic=True, reason=common.SYNTHETIC_REASON)
    return outcome


def _refund(store, event, amount_minor, currency, at_text):
    client, location = event["client_id"], event["location_id"]
    record_id = common.transaction_record_id(client, location, event["transaction_id"])
    existing = store.get(client, KIND_TRANSACTION, record_id)
    if existing is None:
        return {"state": "unmatched", "reason": "unmatched refund: there is no transaction for this refund yet",
                "hold_reason": "unmatched_refund", "transaction_ref": event["transaction_id"],
                "customer_message": False, "delivered": False}
    body = existing["body"]
    if currency != body["currency"]:
        return {"state": "held", "reason": "currency_mismatch: the refund currency differs from the transaction currency",
                "hold_reason": "currency_mismatch", "transaction_ref": event["transaction_id"],
                "customer_message": False, "delivered": False}
    refund_ref = event.get("provider_refund_id")
    if refund_ref and refund_ref in body.get("refund_refs", []):
        return {"state": "duplicate_refund_held", "reason": "this refund was already applied",
                "transaction_ref": event["transaction_id"], "counted": False,
                "customer_message": False, "delivered": False}
    remaining = body["paid_minor"] - body["refunded_minor"]
    if amount_minor > remaining:
        return {"state": "held", "reason": "refund_exceeds_paid: the refund is larger than what is left of the payment",
                "hold_reason": "refund_exceeds_paid", "transaction_ref": event["transaction_id"],
                "customer_message": False, "delivered": False}
    refunded = body["refunded_minor"] + amount_minor
    net = body["paid_minor"] - refunded
    status = "refunded" if net == 0 else "partially_refunded"
    new_body = dict(body)
    new_body.update(refunded_minor=refunded, net_minor=net, status=status, last_refund_at=event["occurred_at"],
                    updated_at=at_text,
                    refund_refs=[*body.get("refund_refs", []), *([refund_ref] if refund_ref else [])],
                    refund_event_ids=[*body.get("refund_event_ids", []), event["event_id"]])
    store.put(KIND_TRANSACTION, common.next_stored(existing, new_body))
    contact_ref = event.get("contact_id") or body.get("contact_ref")
    synthetic = bool(body.get("synthetic")) or common.is_synthetic(
        event.get("contact_id"), environment=event.get("environment", "live"), synthetic=event.get("synthetic"))
    outcome = {"state": status, "synthetic": synthetic, "transaction_ref": event["transaction_id"],
               "transaction_revision": existing["revision"] + 1, "amount_minor": amount_minor,
               "currency": currency, "paid_minor": body["paid_minor"], "refunded_minor": refunded,
               "net_minor": net, "occurred_at": event["occurred_at"],
               "contact_ref": contact_ref,
               "change": {"type": "refund", "amount_minor": amount_minor, "currency": currency,
                          "paid_minor": body["paid_minor"], "refunded_minor": refunded, "net_minor": net,
                          "status": status, "source_event_id": event["event_id"],
                          "occurred_at": event["occurred_at"]},
               "customer_message": False, "delivered": False}
    if synthetic:
        outcome.update(state="synthetic", reason=common.SYNTHETIC_REASON)
    return outcome


def _apply(store, event, *, now, expected_amount=None, expected_currency=None):
    event = _validate(event)
    at_text = common.at(now)
    if event["event_type"] == "opt_out":
        return _opt_out(store, event)
    amount_minor, currency = common.money(event["amount"], "amount")
    reason = _mismatch(currency, amount_minor, expected_amount, expected_currency)
    if reason is not None:
        return {"state": "held", "reason": reason, "hold_reason": reason,
                "transaction_ref": event["transaction_id"], "customer_message": False, "delivered": False}
    if event["event_type"] == "payment":
        return _payment(store, event, amount_minor, currency, at_text)
    return _refund(store, event, amount_minor, currency, at_text)


def _open_failed(store, event, outcome, now, expected_amount, expected_currency):
    client, workspace, location, run_id = (event[field] for field in common.SCOPE_FIELDS)
    record_id = common.failed_receipt_id(client, location, event["source"], event["event_id"])
    existing = store.get(client, KIND_FAILED, record_id)
    at_text = common.at(now)
    body = {
        "source": event["source"], "event_id": event["event_id"], "state": "open",
        "reason": outcome.get("hold_reason"), "attempts": 1, "max_attempts": common.MAX_ATTEMPTS,
        "first_seen_at": at_text, "last_attempt_at": at_text,
        "next_attempt_at": records.time_text(now() + timedelta(seconds=common.RETRY_DELAY_SECONDS)),
        "event": copy.deepcopy(event), "expected_amount": expected_amount,
        "expected_currency": expected_currency, "outcome": copy.deepcopy(outcome),
    }
    revision = 1 if existing is None else existing["revision"] + 1
    store.put(KIND_FAILED, common.stored_record(client_id=client, workspace_id=workspace, location_id=location,
                                                run_id=run_id, kind=KIND_FAILED, record_id=record_id,
                                                revision=revision, body=body))


def _loop_receipt(store, event, client, location, now):
    source = event.get("source") if isinstance(event.get("source"), str) and event.get("source") else common.ENGINE_ORIGIN
    digest = common.event_digest(event)
    receipt_id = common.webhook_receipt_id(client, location, source, event["event_id"])
    existing = store.get(client, KIND_WEBHOOK, receipt_id)
    if existing is not None:
        if existing["body"]["digest"] != digest:
            raise interfaces.Conflict("this webhook event id was already received with different content")
        return copy.deepcopy(existing["body"]["outcome"])
    outcome = {"state": "ignored_loop",
               "reason": "this event is the engine's own delivery echoing back; ignored to prevent a loop",
               "delivered": False, "customer_message": False}
    body = {"source": source, "event_id": event["event_id"], "digest": digest, "state": "ignored_loop",
            "outcome": copy.deepcopy(outcome), "received_at": common.at(now), "loop": True}
    store.put(KIND_WEBHOOK, common.stored_record(
        client_id=client, workspace_id=event["workspace_id"], location_id=location, run_id=event["run_id"],
        kind=KIND_WEBHOOK, record_id=receipt_id, revision=1, body=body))
    return outcome


def _finish(store, event, outcome, *, now, suppression, skill44, authority, approval_refs, sender, transport):
    """Apply suppression and the outbound return path after a verified change, once."""
    client, workspace, location, run_id = (event[field] for field in common.SCOPE_FIELDS)
    if outcome.get("synthetic") or common.is_synthetic(outcome.get("contact_ref")):
        outcome["follow_up"] = {
            "suppressed": None, "priority": "synthetic", "excluded": None, "stop_sending": True,
            "customer_contact_allowed": False, "reason": common.SYNTHETIC_REASON, "applied": False,
            "application": "synthetic_no_customer_message", "tag": None}
        outcome["delivery"] = {"state": "not_delivered", "delivered": False, "customer_message": False,
                               "reason": common.SYNTHETIC_REASON, "attempts": 0}
        return outcome
    contact_ref = outcome["contact_ref"]
    decision = suppression_rules.decide_follow_up(store, suppression, client_id=client, location_id=location,
                                                  contact_id=contact_ref, complete=True)
    if outcome["change"]["type"] == "sale":
        outcome["follow_up"] = suppression_rules.apply_follow_up(
            store, decision, client_id=client, workspace_id=workspace, location_id=location, run_id=run_id,
            contact_id=contact_ref, transaction_ref=outcome["transaction_ref"], authority=authority,
            skill44=skill44, approval_refs=approval_refs, now=now)
    else:
        stored = suppression_rules.follow_up_state(store, client, location, run_id, contact_ref)
        outcome["follow_up"] = suppression_rules.as_outcome(decision, stored)
    transaction = store.get(client, KIND_TRANSACTION,
                            common.transaction_record_id(client, location, outcome["transaction_ref"]))
    outcome["delivery"] = delivery_rules.deliver_change(
        store, transaction=transaction, change=outcome["change"], decision=decision, now=now,
        source=event["source"], sender=sender, transport=transport, authority=authority,
        approval_refs=approval_refs)
    outcome["delivered"] = bool(outcome["delivery"].get("delivered"))
    outcome["customer_message"] = False
    return outcome


def accept_webhook(store, event, *, now, expected_amount=None, expected_currency=None, suppression=None,
                   skill44=None, authority=None, approval_refs=(), sender=None, transport=None):
    """Take one payment, refund or opt-out webhook. Returns the outcome; writes once per event id.

    A replay returns the first outcome. Changed content under the same event id raises Conflict. Bad
    input raises PaymentRefused and writes nothing. A blank client raises NoClient.
    """
    client, workspace, location, run_id = _scope(event)
    if common.is_loop_echo(event):
        return _loop_receipt(store, event, client, location, now)
    source = event.get("source")
    common.require_id(source, "source")
    digest = common.event_digest(event)
    receipt_id = common.webhook_receipt_id(client, location, source, event["event_id"])
    existing = store.get(client, KIND_WEBHOOK, receipt_id)
    if existing is not None:
        if existing["body"]["digest"] != digest:
            raise interfaces.Conflict("this webhook event id was already received with different content")
        return copy.deepcopy(existing["body"]["outcome"])
    event = _validate(event)
    with store.transaction(client):
        outcome = _apply(store, event, now=now, expected_amount=expected_amount, expected_currency=expected_currency)
        receipt_body = {"source": source, "event_id": event["event_id"], "digest": digest,
                        "state": outcome["state"], "outcome": copy.deepcopy(outcome),
                        "received_at": common.at(now)}
        store.put(KIND_WEBHOOK, common.stored_record(
            client_id=client, workspace_id=workspace, location_id=location, run_id=run_id,
            kind=KIND_WEBHOOK, record_id=receipt_id, revision=1, body=receipt_body))
        if outcome.get("hold_reason"):
            _open_failed(store, event, outcome, now, expected_amount, expected_currency)
    if outcome["state"] in APPLIED_STATES or outcome.get("synthetic"):
        outcome = _finish(store, event, outcome, now=now, suppression=suppression, skill44=skill44,
                          authority=authority, approval_refs=approval_refs, sender=sender, transport=transport)
        with store.transaction(client):
            current = store.get(client, KIND_WEBHOOK, receipt_id)
            body = copy.deepcopy(current["body"])
            body.update(state=outcome["state"], outcome=copy.deepcopy(outcome))
            store.put(KIND_WEBHOOK, common.next_stored(current, body))
    return outcome


def reconcile_failed(store, client_id, *, now, suppression=None, skill44=None, authority=None, approval_refs=(),
                     sender=None, transport=None):
    """Retry open failed receipts within their bound. Applied ones resolve; the rest end unresolved."""
    common.named(client_id)
    results, at_text = [], common.at(now)
    for failed in store.find(client_id, KIND_FAILED):
        body = copy.deepcopy(failed["body"])
        if body["state"] != "open":
            continue
        if body.get("next_attempt_at") and at_text < body["next_attempt_at"]:
            results.append({"failed_id": failed["record_id"], "state": "open", "attempts": body["attempts"],
                            "resolved": False, "reason": "not due yet"})
            continue
        if body["attempts"] >= common.MAX_ATTEMPTS:
            body.update(state="unresolved", updated_at=at_text, next_attempt_at=None)
            store.put(KIND_FAILED, common.next_stored(failed, body))
            results.append({"failed_id": failed["record_id"], "state": "unresolved",
                            "attempts": body["attempts"], "resolved": False,
                            "reason": "the bounded attempt limit is reached"})
            continue
        event = body["event"]
        attempts = body["attempts"] + 1
        applied = False
        with store.transaction(client_id):
            outcome = _apply(store, event, now=now, expected_amount=body.get("expected_amount"),
                             expected_currency=body.get("expected_currency"))
            if outcome["state"] in APPLIED_STATES or outcome.get("synthetic"):
                applied = True
                body.update(state="resolved", attempts=attempts, last_attempt_at=at_text, resolved_at=at_text,
                            next_attempt_at=None, outcome=copy.deepcopy(outcome))
                store.put(KIND_FAILED, common.next_stored(failed, body))
            else:
                state = "unresolved" if attempts >= common.MAX_ATTEMPTS else "open"
                next_at = None if state == "unresolved" else records.time_text(
                    now() + timedelta(seconds=common.RETRY_DELAY_SECONDS * attempts))
                body.update(state=state, attempts=attempts, last_attempt_at=at_text, next_attempt_at=next_at,
                            reason=outcome.get("hold_reason") or outcome["state"],
                            outcome=copy.deepcopy(outcome), updated_at=at_text)
                store.put(KIND_FAILED, common.next_stored(failed, body))
        if applied:
            outcome = _finish(store, event, outcome, now=now, suppression=suppression, skill44=skill44,
                              authority=authority, approval_refs=approval_refs, sender=sender, transport=transport)
            with store.transaction(client_id):
                receipt_id = common.webhook_receipt_id(event["client_id"], event["location_id"], event["source"],
                                                       event["event_id"])
                current = store.get(client_id, KIND_WEBHOOK, receipt_id)
                if current is not None:
                    rb = copy.deepcopy(current["body"])
                    rb.update(state=outcome["state"], outcome=copy.deepcopy(outcome))
                    store.put(KIND_WEBHOOK, common.next_stored(current, rb))
            results.append({"failed_id": failed["record_id"], "state": "resolved", "attempts": attempts,
                            "resolved": True, "outcome": outcome})
        else:
            results.append({"failed_id": failed["record_id"], "state": body["state"], "attempts": attempts,
                            "resolved": False, "reason": body.get("reason")})
    return results


def record_opt_out(store, *, client_id, workspace_id, location_id, run_id, contact_id, now,
                   source="convert_and_flow", reason="opt-out received"):
    """Record an opt-out for one contact outside the payment webhook (a STOP reply, a DND change)."""
    common.named(client_id)
    for field, value in (("workspace_id", workspace_id), ("location_id", location_id), ("run_id", run_id),
                         ("contact_id", contact_id), ("source", source)):
        common.require_id(value, field)
    record_id = common.opt_out_record_id(client_id, location_id, contact_id)
    existing = store.get(client_id, KIND_OPT_OUT, record_id)
    if existing is not None:
        return existing
    body = {"contact_ref": contact_id, "source": source, "reason": reason, "received_at": common.at(now),
            "webhook_event_id": None}
    return store.put(KIND_OPT_OUT, common.stored_record(
        client_id=client_id, workspace_id=workspace_id, location_id=location_id, run_id=run_id,
        kind=KIND_OPT_OUT, record_id=record_id, revision=1, body=body))


def totals(store, client_id, run_id, *, location_id=None):
    """Paid, refunded and net amounts by currency from the latest revision of each live transaction.

    Duplicates are counted once; synthetic and test transactions are left out.
    """
    common.named(client_id)
    out = {}
    for record in store.find(client_id, KIND_TRANSACTION, run_id=run_id):
        body = record["body"]
        if body.get("synthetic"):
            continue
        if location_id is not None and record["location_id"] != location_id:
            continue
        bucket = out.setdefault(body["currency"], {"transactions": 0, "paid_minor": 0,
                                                   "refunded_minor": 0, "net_minor": 0})
        bucket["transactions"] += 1
        bucket["paid_minor"] += body["paid_minor"]
        bucket["refunded_minor"] += body["refunded_minor"]
        bucket["net_minor"] += body["net_minor"]
    return out


def payment_reading(store, client_id, run_id, period, *, now):
    """The payments source reading for F37's daily reconciliation: a `source_reading`, or None."""
    common.named(client_id)
    ids = []
    for record in store.find(client_id, KIND_TRANSACTION, run_id=run_id):
        body = record["body"]
        if body.get("synthetic"):
            continue
        when = body["first_paid_at"]
        if period is not None and not (period["start"] <= when < period["end"]):
            continue
        ids.append(body["transaction_id"])
    if not ids:
        return None
    return records.check_shape("source_reading", {
        "read_at": records.time_text(now()), "total": len(ids), "spend": None,
        "ids": sorted(ids), "given_by_owner": False})


def register_source(reconciliation, store, *, now):
    """Register the payments source (F30) with F37's daily reconciliation."""
    def read(client_id, run_id, period):
        return payment_reading(store, client_id, run_id, period, now=now)
    reconciliation.register_source("payments", read)
    return "payments"
