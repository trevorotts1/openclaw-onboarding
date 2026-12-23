"""Registration for an event, and its reminders (F29-A1).

The event's start is set first, as its own record; only then can a registration be made and its
relative waits planned. A registration is one per contact and event: a repeated submission is the
same registration, an abandoned or earlier booking is never doubled, and the assigned owner is
reused. Re-entry after cancelling follows the request's policy: `once` refuses a second entry,
`multiple` re-activates the same seat with the same owner, and only future reminders are planned.
Cancelling a registration cancels every scheduled reminder.
"""
from __future__ import annotations

from . import ledger, reminders, zones

CHANNELS = ("web_form", "survey", "quiz", "meta_lead", "tiktok_lead", "manual")
RE_ENTRY = ("once", "multiple")
ENVIRONMENTS = ("live", "test")


def _check_offsets(event):
    offsets = event.get("reminder_offsets", list(reminders.DEFAULT_OFFSETS))
    return list(reminders.check_offsets(offsets))


def create_event(store, event, *, now):
    """Set one event's start before anything relative to it is planned.

    A start at or before now (a past date) is refused and nothing is written.
    """
    if not isinstance(event, dict):
        raise ledger.JourneyRefused("an event is an object")
    client_id = ledger.named(event.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "event_id", "owner_id"):
        ledger.check_id(event.get(field), field)
    ledger.check_line(event.get("title"), "title")
    at = zones.time_text(now())
    starts_text = event.get("starts_at")
    starts = zones.parse_time(starts_text)
    if at >= starts_text:
        raise ledger.JourneyRefused("the event start is a past date; set a future start first")
    zones.zone(event.get("zone"))
    ends_at = event.get("ends_at")
    if ends_at is not None:
        if zones.parse_time(ends_at) <= starts:
            raise ledger.JourneyRefused("the event cannot end before it starts")
    environment = event.get("environment", "live")
    if environment not in ENVIRONMENTS:
        raise ledger.JourneyRefused(f"{environment!r} is not an environment")
    scope = {field: event[field] for field in ledger.SCOPE}
    body = {"event_id": event["event_id"], "title": event["title"], "starts_at": starts_text,
            "zone": event["zone"], "ends_at": ends_at, "owner_id": event["owner_id"],
            "reminder_offsets": _check_offsets(event), "environment": environment}
    with store.transaction(client_id):
        existing = ledger.event_of(store, client_id, event["event_id"])
        if existing is not None:
            if existing["body"] != body or any(existing[f] != scope[f] for f in ledger.SCOPE):
                raise ledger.JourneyRefused("this event id already exists with another start")
            return existing
        return ledger.put_new(store, client_id, ledger.EVENT, event["event_id"], scope, body)


def _ref(source, field):
    value = source.get(field)
    ledger.check_id(value, field)
    return value


def register(store, request, *, now):
    """Record one completed registration for an event; return the outcome and the reminders planned."""
    if not isinstance(request, dict):
        raise ledger.JourneyRefused("a registration is an object")
    client_id = ledger.named(request.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "event_id", "contact_id"):
        ledger.check_id(request.get(field), field)
    channel = request.get("channel")
    if channel not in CHANNELS:
        raise ledger.JourneyRefused(f"{channel!r} is not a registration channel")
    source_record_id = _ref(request, "source_record_id")
    re_entry = request.get("re_entry", "once")
    if re_entry not in RE_ENTRY:
        raise ledger.JourneyRefused(f"{re_entry!r} is not a re-entry policy")
    consent = request.get("consent", "unknown")
    if consent not in ledger.CONSENT_STATES:
        raise ledger.JourneyRefused(f"{consent!r} is not a consent state")
    stopped = request.get("stopped", False)
    if not isinstance(stopped, bool):
        raise ledger.JourneyRefused("stopped must be true or false")
    occurred_at = request.get("occurred_at")
    if occurred_at is not None:
        zones.parse_time(occurred_at)
    quiet = zones.check_quiet(request.get("quiet_hours"))
    recipient_zone = request.get("recipient_zone")
    if recipient_zone is not None:
        zones.zone(recipient_zone)
    scope = {field: request[field] for field in ledger.SCOPE}
    at = zones.time_text(now())
    with store.transaction(client_id):
        event = ledger.event_of(store, client_id, request["event_id"])
        if event is None:
            raise ledger.JourneyRefused("there is no such event; set the event start first")
        if any(event[field] != scope[field] for field in ledger.SCOPE):
            raise ledger.JourneyRefused("the event belongs to another campaign")
        ev = event["body"]
        if at >= ev["starts_at"]:
            raise ledger.JourneyRefused("the event has already started; a past date cannot be registered")
        if occurred_at is not None and occurred_at >= ev["starts_at"]:
            raise ledger.JourneyRefused("the registration arrived after the event started")
        zone_name = recipient_zone or ev["zone"]
        mine = store.find(client_id, ledger.REGISTRATION, run_id=request["run_id"])
        for rec in mine:
            body = rec["body"]
            if body["channel"] == channel and body["source_record_id"] == source_record_id:
                return {"state": "duplicate", "registration_id": rec["record_id"], "owner_id": body["owner_id"],
                        "owner_reused": True, "re_entry": False, "reminders": [],
                        "reason": "this source already registered"}
        seat_id = "reg-" + ledger.key(client_id, request["location_id"], request["run_id"],
                                      request["event_id"], request["contact_id"])
        existing = store.get(client_id, ledger.REGISTRATION, seat_id)
        if existing is not None and existing["body"]["state"] == "registered":
            return {"state": "duplicate", "registration_id": seat_id, "owner_id": existing["body"]["owner_id"],
                    "owner_reused": True, "re_entry": False, "reminders": [],
                    "reason": "this contact is already registered for the event"}
        if existing is not None and existing["body"]["state"] == "cancelled":
            if re_entry == "once":
                return {"state": "re_entry_refused", "registration_id": seat_id,
                        "owner_id": existing["body"]["owner_id"], "owner_reused": True, "re_entry": False,
                        "reminders": [], "reason": "re-entry after cancelling is not allowed by the once policy"}
            body = dict(existing["body"])
            body.update(channel=channel, source_record_id=source_record_id, state="registered", cancelled_at=None,
                        reentered_at=at, re_entry_count=body.get("re_entry_count", 0) + 1)
            if "consent" in request:
                body["consent"] = consent
            if "stopped" in request:
                body["stopped"] = stopped
            if "quiet_hours" in request:
                body["quiet_hours"] = quiet
            if "recipient_zone" in request:
                body["recipient_zone"] = zone_name
            ledger.put_next(store, client_id, ledger.REGISTRATION, seat_id, scope, body)
            planned = reminders.plan(
                store, client_id, scope, subject_kind="registration", subject_id=seat_id, event=event,
                contact_id=body["contact_id"], owner_id=body["owner_id"], recipient_zone=body["recipient_zone"],
                quiet_hours=body["quiet_hours"], consent=body["consent"], stopped=body["stopped"],
                environment=body["environment"], at=at, confirm=False)
            ledger.record_status(store, client_id, scope, subject_kind="registration", subject_id=seat_id,
                                 contact_id=body["contact_id"], previous="cancelled", status="re_entry",
                                 source=channel, source_record_id=source_record_id,
                                 occurred_at=occurred_at, reason="re-entry with the multiple policy", at=at)
            return {"state": "re_entry", "registration_id": seat_id, "owner_id": body["owner_id"],
                    "owner_reused": True, "re_entry": True, "reminders": planned, "reason": None}
        owner_id, reused = ledger.owner_for(store, client_id, scope, request["contact_id"], ev["owner_id"], at)
        body = {
            "registration_id": seat_id, "event_id": request["event_id"], "contact_id": request["contact_id"],
            "channel": channel, "source_record_id": source_record_id, "owner_id": owner_id,
            "re_entry_policy": re_entry, "recipient_zone": zone_name, "quiet_hours": quiet,
            "consent": consent, "stopped": stopped, "environment": ev["environment"], "state": "registered",
            "registered_at": occurred_at or at, "cancelled_at": None, "reentered_at": None, "re_entry_count": 0,
        }
        ledger.put_new(store, client_id, ledger.REGISTRATION, seat_id, scope, body)
        ledger.record_status(store, client_id, scope, subject_kind="registration", subject_id=seat_id,
                             contact_id=request["contact_id"], previous=None, status="registered", source=channel,
                             source_record_id=source_record_id, occurred_at=occurred_at, reason=None, at=at)
        planned = reminders.plan(
            store, client_id, scope, subject_kind="registration", subject_id=seat_id, event=event,
            contact_id=request["contact_id"], owner_id=owner_id, recipient_zone=zone_name, quiet_hours=quiet,
            consent=consent, stopped=stopped, environment=ev["environment"], at=at, confirm=True)
        return {"state": "registered", "registration_id": seat_id, "owner_id": owner_id, "owner_reused": reused,
                "re_entry": False, "reminders": planned, "reason": None}


def cancel_registration(store, client_id, registration_id, *, reason, now, source="engine", source_record_id=None):
    """Cancel a registration and every scheduled reminder it still has."""
    ledger.named(client_id)
    ledger.check_id(registration_id, "registration_id")
    at = zones.time_text(now())
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.REGISTRATION, registration_id)
        if rec is None:
            raise ledger.JourneyRefused("there is no such registration")
        body = rec["body"]
        if body["state"] == "cancelled":
            return {"state": "cancelled", "registration_id": registration_id, "reminders_cancelled": [], "already": True}
        if body["state"] != "registered":
            raise ledger.JourneyRefused(f"a {body['state']} registration cannot be cancelled")
        scope = ledger.scope_of(rec)
        ledger.put_next(store, client_id, ledger.REGISTRATION, registration_id, scope,
                        {**body, "state": "cancelled", "cancelled_at": at})
        cancelled = reminders.cancel_subject(store, client_id, "registration", registration_id,
                                             reason=reason or "cancelled", at=at)
        ledger.record_status(store, client_id, scope, subject_kind="registration", subject_id=registration_id,
                             contact_id=body["contact_id"], previous="registered", status="cancelled",
                             source=source, source_record_id=source_record_id, occurred_at=at,
                             reason=reason, at=at)
        return {"state": "cancelled", "registration_id": registration_id,
                "reminders_cancelled": cancelled, "already": False}
