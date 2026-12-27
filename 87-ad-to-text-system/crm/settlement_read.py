"""Read one approved order transaction through the location's existing v3 connection.

The frozen plan and operator mapping must come from the trusted caller. Event
input only supplies lookup IDs. This module never writes or credits a payment.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import re
import time

from .highlevel import HighLevel, native_id
from .journal import InstallationBlocked
from .outcome_evidence import MAX_SAFE_INTEGER
from .plan import resolved_text


def _require(condition):
    if not condition:
        raise InstallationBlocked("Unconfirmed order settlement or approval mismatch")


def _minor(value, scale):
    # Convert the JSON number's decimal representation without binary rounding.
    _require(type(value) in (int, float) and 0 <= value <= MAX_SAFE_INTEGER)
    numerator, denominator = Decimal(str(value)).as_integer_ratio()
    minor, remainder = divmod(numerator * scale, denominator)
    _require(not remainder and minor <= MAX_SAFE_INTEGER)
    return minor


def _timestamp(value):
    # Never let a machine's local timezone decide a transaction's order.
    _require(isinstance(value, str) and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,3}0*)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value))
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise InstallationBlocked("Invalid settlement timestamp") from None
    elapsed = instant - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (elapsed.days * 86400 + elapsed.seconds) * 1000 + elapsed.microseconds // 1000


def read_settlement(plan, request, mapping, *, api=None, now_ms=None):
    """Return scoped evidence only. A refundOnly result needs an existing paid row."""
    _require(all(isinstance(x, dict) for x in (plan, request, mapping)))
    location = native_id(plan.get("locationId"))
    transaction = native_id(request.get("transactionId"))
    order = native_id(request.get("orderId"))
    contact = native_id(request.get("contactId"))
    pilot, entry = plan.get("pilot"), plan.get("entryAtMs")
    _require(plan.get("provider") == "ghl" and plan.get("goal") == "close"
             and type(pilot) is bool and type(entry) is int and entry > 0)
    answers = plan.get("answers")
    _require(isinstance(answers, dict))
    for key in ("paymentSource", "successEvent", "sourceType", "sourceId"):
        value = mapping.get(key)
        _require(resolved_text(value) and value == value.strip() and value.isprintable())
    _require(all(answers.get(k) == mapping[k] for k in ("paymentSource", "successEvent")))
    scale = mapping.get("amountScale")
    _require(mapping.get("currency") == "USD" and type(scale) is int and scale in (1, 100))
    _require(now_ms is None or type(now_ms) is int and entry <= now_ms <= MAX_SAFE_INTEGER)

    client = HighLevel(location) if api is None else api
    _require(getattr(client, "location", location) == location)
    try:
        row = client.request("GET", f"/payments/transactions/{transaction}", version="v3",
                             query={"locationId": location, "altId": location, "altType": "location"})
    except Exception:
        # Transport errors can contain private IDs or provider response details.
        raise InstallationBlocked("Unable to verify the payment transaction") from None
    _require(isinstance(row, dict) and not row.get("error") and row.get("success", True) is True)
    expected = {"_id": transaction, "contactId": contact, "altId": location,
                "altType": "location", "entityType": "order", "entityId": order}
    _require(all(row.get(k) == value for k, value in expected.items())
             and row.get("locationId", location) == location)
    source = row.get("entitySource")
    _require(isinstance(source, dict) and source.get("type") == mapping["sourceType"]
             and source.get("id") == mapping["sourceId"])
    test = row.get("markAsTest", False)
    _require(row.get("liveMode") is (not pilot) and type(test) is bool and (pilot or not test))
    _require(row.get("currency") in ("USD", "usd"))
    paid, refunded = (_minor(row.get(k), scale) for k in ("amount", "amountRefunded"))
    _require(paid > 0 and refunded <= paid)
    _require(row.get("status") == "succeeded" or
             (row.get("status") == "refunded" and refunded == paid))
    created, updated = _timestamp(row.get("createdAt")), _timestamp(row.get("updatedAt"))
    now = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    _require(entry <= created <= updated <= now)
    return {"transactionId": transaction, "orderId": order, "currency": "USD",
            "paidMinor": paid, "refundedMinor": refunded, "createdMs": created,
            "updatedMs": updated, "refundOnly": refunded == paid}
