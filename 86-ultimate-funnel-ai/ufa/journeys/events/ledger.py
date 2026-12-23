"""The journey records this feature keeps in F04's one store (F29).

Every record is a `stored_record` of one of the kinds below, carries the client's scope and is
read and written with the client's id. Moving state goes forward one revision at a time; a status
change is kept once and is never rewritten, so a repeated or late update cannot rewrite history.
"""
from __future__ import annotations

import hashlib

from ufa.core.contracts import interfaces, records, validate

EVENT = "journey_event"
REGISTRATION = "journey_registration"
APPOINTMENT = "journey_appointment"
REMINDER = "journey_reminder"
ATTENDANCE = "journey_attendance"
STATUS = "journey_status"
OWNER = "journey_owner"
CONSENT = "journey_consent"
SCOPE = ("client_id", "workspace_id", "location_id", "run_id")
CONSENT_STATES = ("granted", "denied", "unknown")


class JourneyRefused(ValueError):
    """The request is refused and nothing is written. `code` is a Result failure_code."""
    code = "invalid_input"


def key(*parts):
    return hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).hexdigest()[:32]


def named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    return client_id


def check_id(value, what):
    if not isinstance(value, str) or validate.problems(value, {"$ref": "#/$defs/id"}, "common.json"):
        raise JourneyRefused(f"{what} is not an id")
    return value


def check_line(value, what):
    if not isinstance(value, str) or not value.strip() or len(value) > 300 or "\n" in value or "\r" in value:
        raise JourneyRefused(f"{what} must be one plain line")
    return value


def scope_of(record):
    return {field: record[field] for field in SCOPE}


def stored(kind, record_id, scope, body, revision=1):
    return records.new("stored_record", **{field: scope[field] for field in SCOPE},
                       kind=kind, record_id=record_id, revision=revision, body=body)


def put_new(store, client_id, kind, record_id, scope, body):
    """Write a record once. The same body again returns it; another body under the same id is refused."""
    existing = store.get(client_id, kind, record_id)
    if existing is not None:
        if existing["body"] != body or any(existing[field] != scope[field] for field in SCOPE):
            raise JourneyRefused(f"{kind} {record_id} already exists with other content")
        return existing
    return store.put(kind, stored(kind, record_id, scope, body, 1))


def put_next(store, client_id, kind, record_id, scope, body):
    """Write the next revision of a record; the same body again changes nothing."""
    existing = store.get(client_id, kind, record_id)
    if existing is None:
        return store.put(kind, stored(kind, record_id, scope, body, 1))
    if existing["body"] == body and all(existing[field] == scope[field] for field in SCOPE):
        return existing
    return store.put(kind, stored(kind, record_id, scope, body, existing["revision"] + 1))


def event_of(store, client_id, event_id):
    return store.get(client_id, EVENT, event_id)


def record_status(store, client_id, scope, *, subject_kind, subject_id, contact_id, previous, status,
                  source, source_record_id, occurred_at, reason, at):
    """Keep one status change. The first record of a change stands; a repeat returns it."""
    rid = "st-" + key(client_id, subject_kind, subject_id, status, source, source_record_id or occurred_at or "")
    existing = store.get(client_id, STATUS, rid)
    if existing is not None:
        return existing
    body = {"subject_kind": subject_kind, "subject_id": subject_id, "contact_id": contact_id,
            "previous": previous, "status": status, "source": source, "source_record_id": source_record_id,
            "occurred_at": occurred_at or at, "recorded_at": at, "reason": reason}
    return store.put(STATUS, stored(STATUS, rid, scope, body, 1))


def owner_for(store, client_id, scope, contact_id, default_owner, at):
    """The owner already assigned to this contact for the run, else the event's owner, saved once.

    Reuse is the rule: a contact who booked or registered before keeps that person on every later
    booking, registration and reschedule.
    """
    rid = "own-" + key(client_id, scope["location_id"], scope["run_id"], contact_id)
    existing = store.get(client_id, OWNER, rid)
    if existing is not None:
        return existing["body"]["owner_id"], True
    put_new(store, client_id, OWNER, rid, scope,
            {"contact_id": contact_id, "owner_id": default_owner, "assigned_at": at, "source": "event_owner"})
    return default_owner, False


def set_consent(store, request, *, now):
    """Record a consent decision or a STOP for one contact of the run."""
    client_id = named(request.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "contact_id"):
        check_id(request.get(field), field)
    consent = request.get("consent", "unknown")
    if consent not in CONSENT_STATES:
        raise JourneyRefused(f"{consent!r} is not a consent state")
    stopped = request.get("stopped", False)
    if not isinstance(stopped, bool):
        raise JourneyRefused("stopped must be true or false")
    scope = {field: request[field] for field in SCOPE}
    rid = "con-" + key(client_id, scope["location_id"], scope["run_id"], request["contact_id"])
    with store.transaction(client_id):
        existing = store.get(client_id, CONSENT, rid)
        if existing is not None and (existing["body"]["consent"], existing["body"]["stopped"]) == (consent, stopped):
            return existing
        body = {"contact_id": request["contact_id"], "consent": consent, "stopped": stopped,
                "recorded_at": records.time_text(now())}
        return put_next(store, client_id, CONSENT, rid, scope, body)


def consent_state(store, client_id, run_id, contact_id, *, consent, stopped):
    """The contact's standing consent and STOP for the run, or the subject's own values when none was recorded."""
    found = [rec for rec in store.find(client_id, CONSENT, run_id=run_id) if rec["body"]["contact_id"] == contact_id]
    if not found:
        return consent, stopped
    return found[0]["body"]["consent"], found[0]["body"]["stopped"]
