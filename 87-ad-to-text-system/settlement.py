"""Derive sale and cumulative refund observations from scoped read-only provider data."""
import os

import provider_feed as feed
from crm.journal import InstallationBlocked
from crm.settlement_read import read_settlement
from outcome_bridge import _approved_route, _validate_plan, validate_request

_FIELDS = {"campaignId", "revision", "contactId", "conversationId"}
_MAP = {"campaignId", "revision", "sourceId", "sourceType", "paymentSource",
        "successEvent", "amountScale", "currency"}


def _check(ok):
    if not ok:
        raise InstallationBlocked("No matching approved settlement observation")


def _mapping(query):
    # An event can identify a transaction, never select its own source or amount units.
    record = feed.private_file(os.environ["AD_TO_TEXT_SETTLEMENT_MAP"])
    _check(isinstance(record, dict) and record.get("serviceScope") == feed.installation())
    rows = record.get("mappings")
    _check(isinstance(rows, list) and all(isinstance(row, dict) and set(row) == _MAP
           and type(row["revision"]) is int for row in rows))
    matches = [row for row in rows if row["campaignId"] == query["campaignId"]
               and row["revision"] == query["revision"]]
    _check(len(matches) == 1)
    return matches[0]


def handle_settlement(request, *, api=None, now_ms=None):
    """Accept six identifiers only. Read authoritative mapping and transaction afresh on replay."""
    _check(isinstance(request, dict) and set(request) == _FIELDS | {"transactionId", "orderId"})
    ids = validate_request({key: request[key] for key in _FIELDS})
    _check(feed.allowed_contact(ids))
    transaction = feed.reference(request["transactionId"])
    feed.reference(request["orderId"])
    scope = {"locationId": feed.installation()["locationId"], "campaignId": ids["campaignId"],
             "provider": "ghl", "pilot": bool(feed.pilot_contacts())}
    _check(scope in feed.scopes())
    query = {**scope, **ids, "schema": "ats.outcome-mapping.v1",
             "settlementTransactionId": transaction}
    plan = feed.post("events/outcomes", query, True)["plan"]
    revision, goal, answers = _validate_plan(plan)
    _check(goal == "close" and revision == ids["revision"] and plan.get("pilot") is scope["pilot"]
           and all(plan.get(k) == v for k, v in scope.items()))
    existing = plan.get("settled") is True
    route = None if existing else _approved_route(plan, scope)
    mapping = _mapping(ids)
    _check(all(mapping[k] == answers.get(k) for k in ("paymentSource", "successEvent")))
    data = read_settlement(plan, request, mapping, api=api, now_ms=now_ms)
    _check(data["transactionId"] == transaction and data["orderId"] == request["orderId"])
    _check(existing or not data["refundOnly"])
    _check(mapping == _mapping(ids) and scope in feed.scopes() and feed.allowed_contact(ids))
    if not existing:
        _check(route == _approved_route(plan, scope))
    evidence = {k: data[k] for k in ("transactionId", "orderId", "paidMinor", "refundedMinor",
                                      "createdMs", "updatedMs")}
    evidence.update(schema="ats.settlement.v1", paymentSource=answers["paymentSource"],
                    successEvent=answers["successEvent"])
    base = {**scope, **ids, "stream": "outcome", "confirmed": True,
            "currency": data["currency"], "settlement": evidence}

    def submit(event):
        message = {**base, **event, "eventVersion": event["atMs"]}
        feed.check_event(scope, message, "outcome", live_outcome=True)
        result = feed.post("events/outcomes", message, True)
        flags = {k: result.get(k) is True for k in ("accepted", "duplicate", "review")}
        _check(sum(flags.values()) == 1)
        return flags

    result = {"accepted": False, "duplicate": True, "review": False}
    if not existing:
        result = submit({"kind": "paid", "eventId": "paid:" + transaction,
                         "objectId": transaction, "amount": data["paidMinor"], "atMs": data["createdMs"]})
        if result["review"]:
            return result
    if data["refundedMinor"]:
        # One cumulative object per transaction. Multiple webhooks cannot add up the same refund twice.
        refund = submit({"kind": "refunded", "relatedObjectId": transaction,
                         "eventId": "refunded:" + transaction + ":" + str(data["updatedMs"]),
                         "objectId": "refund:" + transaction, "amount": data["refundedMinor"],
                         "atMs": data["updatedMs"]})
        if not refund["duplicate"]:
            return refund
    return result
