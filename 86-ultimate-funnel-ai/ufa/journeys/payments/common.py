"""Shared parts of the payments journey: scoped ids, money checks, the synthetic-record guard and loop marks.

Nothing here reaches a provider. Every id is scoped to the client and the location; a blank client is
refused before anything is read or written. A synthetic or test report is recognised here and no
customer message ever goes to one.
"""
from __future__ import annotations

import hashlib
import re

from ufa.core.contracts import interfaces, records, validate

ENGINE_ORIGIN = "ufa-payments"
EVENT_PREFIX = "ufa-pay-"
LOOP_PREFIX = "ufa-loop-"
SUPPRESSION_TAG = "ufa-payment-complete"
FOLLOWUP_STOP_TAG = "ufa-followup-stop"
PURPOSE = "follow_up"
SCOPE_FIELDS = ("client_id", "workspace_id", "location_id", "run_id")
CURRENCY = re.compile(r"^[A-Z]{3}$")
# A record whose contact looks like a fixture, or whose environment is test, is synthetic: nothing
# customer-facing (no tag write, no outbound event, no message) is ever done for one.
SYNTHETIC_PREFIXES = ("synthetic-", "synthetic_", "synthetic:", "test-")
SYNTHETIC_REASON = "synthetic or test record: no customer message is sent to one"
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 300


class PaymentRefused(ValueError):
    """The payment journey refuses the input and writes nothing. `code` is a Result failure_code."""

    code = "invalid_input"

    def __init__(self, message, *, code="invalid_input"):
        self.code = code
        super().__init__(message)


def key(*parts):
    """A short stable key for a scoped record id."""
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:32]


def named(client_id):
    """Every read and write names its client. A blank one raises NoClient."""
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    return client_id


def require_id(value, field):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/id"}, "common.json"):
        raise PaymentRefused(f"{field} must be an opaque id")
    return value


def money(value, field="amount", *, positive=True):
    """(amount_minor, currency) of a checked money object; whole minor units, never a fraction."""
    if not isinstance(value, dict):
        raise PaymentRefused(f"{field} must be a money object with amount_minor and currency")
    found = validate.problems(value, {"$ref": "#/$defs/money"}, "common.json")
    if found:
        raise PaymentRefused(f"{field}: " + "; ".join(str(problem) for problem in found))
    if positive and value["amount_minor"] < 1:
        raise PaymentRefused(f"{field} must be more than zero")
    return value["amount_minor"], value["currency"]


def check_time(value, field="occurred_at"):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/time"}, "common.json"):
        raise PaymentRefused(f"{field} must be a UTC time like 2026-12-22T14:30:00Z")
    return value


def at(now):
    return records.time_text(now())


def is_synthetic(contact_id=None, *, environment=None, synthetic=None):
    """True for a test or synthetic record, which is never sent a customer message."""
    if synthetic is True or environment == "test":
        return True
    return isinstance(contact_id, str) and contact_id.strip().lower().startswith(SYNTHETIC_PREFIXES)


def guard_customer_message(contact_id=None, *, environment=None, synthetic=None):
    """Raise before any customer-facing step for a synthetic record. Nothing is written or sent."""
    if is_synthetic(contact_id, environment=environment, synthetic=synthetic):
        raise PaymentRefused(SYNTHETIC_REASON, code="synthetic_record")
    return True


def is_loop_echo(event):
    """True when an inbound event is the engine's own outbound event coming back: never processed again."""
    if not isinstance(event, dict):
        return False
    parts = [event] + ([event["payload"]] if isinstance(event.get("payload"), dict) else [])
    for part in parts:
        if part.get("origin") == ENGINE_ORIGIN or part.get("source") == ENGINE_ORIGIN:
            return True
        if part.get("source_engine") == ENGINE_ORIGIN:
            return True
        for field in ("loop_key", "delivery_id", "event_id"):
            value = part.get(field)
            if isinstance(value, str) and value.startswith((LOOP_PREFIX, EVENT_PREFIX)):
                return True
    return False


def event_digest(event):
    return hashlib.sha256(records.canonical(event).encode("utf-8")).hexdigest()


def webhook_receipt_id(client_id, location_id, source, event_id):
    return "wh-" + key(client_id, location_id, source, event_id)


def transaction_record_id(client_id, location_id, transaction_id):
    return "txn-" + key(client_id, location_id, transaction_id)


def failed_receipt_id(client_id, location_id, source, event_id):
    return "fail-" + key(client_id, location_id, source, event_id)


def duplicate_record_id(client_id, location_id, event_id):
    return "dup-" + key(client_id, location_id, event_id)


def opt_out_record_id(client_id, location_id, contact_id):
    return "opt-" + key(client_id, location_id, contact_id)


def follow_up_record_id(client_id, location_id, run_id, contact_id):
    return "fol-" + key(client_id, location_id, run_id, contact_id)


def delivery_receipt_id(client_id, location_id, transaction_record, event_id):
    return "del-" + key(client_id, location_id, transaction_record, event_id)


def stored_record(*, client_id, workspace_id, location_id, run_id, kind, record_id, revision, body):
    return records.new("stored_record", client_id=client_id, workspace_id=workspace_id, location_id=location_id,
                       run_id=run_id, kind=kind, record_id=record_id, revision=revision, body=body)


def next_stored(existing, body):
    """The next revision of a stored record, keeping its scope and kind."""
    return records.new("stored_record", **{field: existing[field] for field in SCOPE_FIELDS}, kind=existing["kind"],
                       record_id=existing["record_id"], revision=existing["revision"] + 1, body=body)


def records_write_command(*, client_id, workspace_id, location_id, run_id, contact_id, approval_refs, binding_id="binding-a"):
    """The one Command this journey hands on: add the completion tag through Skill 44's records.write.

    The owner's `automation_write` yes for the campaign's payment automation covers it; the same command
    and object are what authority.check is given again at the moment of the write and of the delivery.
    """
    stamp = key(client_id, location_id, run_id, contact_id, "payment-automation")
    command = {
        "schema_version": records.SCHEMA_VERSION,
        "client_id": client_id,
        "workspace_id": workspace_id,
        "location_id": location_id,
        "run_id": run_id,
        "command_id": "paycmd-" + stamp,
        "request_key": "payreq-" + stamp,
        "source_channel": "command_center",
        "principal": {"kind": "engine", "id": ENGINE_ORIGIN},
        "binding_id": binding_id,
        "action": "records.write",
        "target": {"kind": "campaign", "id": run_id},
        "expected_revision": 0,
        "inputs": {"what": "contact_tag", "values": {"contact_id": contact_id, "tags": [SUPPRESSION_TAG]}},
        "approval_refs": list(approval_refs or ()),
    }
    return records.check("command", command)
