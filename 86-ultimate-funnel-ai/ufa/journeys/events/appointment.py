"""Appointment booking, reschedule, cancellation and attendance (F29-A1, F29-A2).

A booked appointment is confirmed, never attended. Rescheduling cancels the old reminders, anchors
new ones to the new start, keeps the same assigned owner and links the two records where the
provider names both ids. The new start is the appointment's own: the event record, which other
appointments and registrations share, never moves. Cancelling cancels the reminders and is never
counted as a no-show.

Attendance needs a source separate from booking: an attendance mark or reading whose source is the
booking's own source (or its own record id) is refused, and a status update from the booking source
that claims attended or missed is not accepted. Only a separate source moves an appointment to
attended or missed; with no separate source read after the event start, the answer is unknown.
"""
from __future__ import annotations

from datetime import timedelta

from . import ledger, reminders, zones

STATES = ("confirmed", "rescheduled", "cancelled", "attended", "missed", "unknown")
UPDATE_STATUSES = ("confirmed", "cancelled", "rescheduled", "attended", "missed", "unknown")
MARK_STATUSES = ("attended", "absent")
BOOKING_WORDS = ("booking", "appointment", "calendar", "event")
ATTENDANCE_REASON = "attendance requires a source separate from booking"
CANCELLED_REASON = "a cancelled appointment is not counted absent"
RECORDED_REASON = "attendance is already recorded"
MOVED_REASON = "this appointment moved to another record; only that record is followed and counted"
RE_ENTRY = ("once", "multiple")


def _name(value, what):
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\n" in value or "\r" in value:
        raise ledger.JourneyRefused(f"{what} must be a non-empty name")
    return value


def _separate(attendance_source, source_record_id, body):
    """(True, None) only when this attendance evidence is separate from the booking itself."""
    if not isinstance(attendance_source, str) or not attendance_source.strip():
        return False, ATTENDANCE_REASON
    if attendance_source == body["booking_source"] or attendance_source in BOOKING_WORDS:
        return False, ATTENDANCE_REASON
    if source_record_id in (body["booking_record_id"], body["appointment_id"]):
        return False, ATTENDANCE_REASON
    return True, None


def _moved(body):
    """Whether a reschedule moved this appointment to another record, which alone is still live."""
    return body["state"] == "rescheduled" and bool(body.get("rescheduled_to"))


def _plan(store, client_id, scope, subject_id, body, event, at, confirm):
    return reminders.plan(
        store, client_id, scope, subject_kind="appointment", subject_id=subject_id, event=event,
        contact_id=body["contact_id"], owner_id=body["owner_id"], recipient_zone=body["recipient_zone"],
        quiet_hours=body["quiet_hours"], consent=body["consent"], stopped=body["stopped"],
        environment=body["environment"], at=at, confirm=confirm)


def book(store, booking, *, now):
    """Book one appointment for an event whose start was set first."""
    if not isinstance(booking, dict):
        raise ledger.JourneyRefused("a booking is an object")
    client_id = ledger.named(booking.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "event_id", "contact_id"):
        ledger.check_id(booking.get(field), field)
    calendar_id = ledger.check_id(booking.get("calendar_id"), "calendar_id")
    booking_source = _name(booking.get("booking_source"), "booking_source")
    booking_record_id = ledger.check_id(booking.get("booking_record_id"), "booking_record_id")
    re_entry = booking.get("re_entry", "once")
    if re_entry not in RE_ENTRY:
        raise ledger.JourneyRefused(f"{re_entry!r} is not a re-entry policy")
    consent = booking.get("consent", "unknown")
    if consent not in ledger.CONSENT_STATES:
        raise ledger.JourneyRefused(f"{consent!r} is not a consent state")
    stopped = booking.get("stopped", False)
    if not isinstance(stopped, bool):
        raise ledger.JourneyRefused("stopped must be true or false")
    occurred_at = booking.get("occurred_at")
    if occurred_at is not None:
        zones.parse_time(occurred_at)
    quiet = zones.check_quiet(booking.get("quiet_hours"))
    recipient_zone = booking.get("recipient_zone")
    if recipient_zone is not None:
        zones.zone(recipient_zone)
    scope = {field: booking[field] for field in ledger.SCOPE}
    at = zones.time_text(now())
    with store.transaction(client_id):
        event = ledger.event_of(store, client_id, booking["event_id"])
        if event is None:
            raise ledger.JourneyRefused("there is no such event; set the appointment start first")
        if any(event[field] != scope[field] for field in ledger.SCOPE):
            raise ledger.JourneyRefused("the event belongs to another campaign")
        ev = event["body"]
        if at >= ev["starts_at"]:
            raise ledger.JourneyRefused("the appointment is in the past; a past date cannot be booked")
        if occurred_at is not None and occurred_at >= ev["starts_at"]:
            raise ledger.JourneyRefused("the booking arrived after the appointment started")
        zone_name = recipient_zone or ev["zone"]
        mine = store.find(client_id, ledger.APPOINTMENT, run_id=booking["run_id"])
        for rec in mine:
            body = rec["body"]
            if body["booking_source"] == booking_source and body["booking_record_id"] == booking_record_id:
                return {"state": "duplicate", "appointment_id": rec["record_id"], "owner_id": body["owner_id"],
                        "owner_reused": True, "re_entry": False, "reminders": [],
                        "reason": "this booking record is already booked"}
        existing = next((rec for rec in mine
                         if rec["body"]["event_id"] == booking["event_id"]
                         and rec["body"]["contact_id"] == booking["contact_id"]), None)
        if existing is not None and existing["body"]["state"] != "cancelled":
            return {"state": "duplicate", "appointment_id": existing["record_id"],
                    "owner_id": existing["body"]["owner_id"], "owner_reused": True, "re_entry": False,
                    "reminders": [], "reason": "this contact already has an appointment for that start"}
        if existing is not None and existing["body"]["state"] == "cancelled":
            if re_entry == "once":
                return {"state": "re_entry_refused", "appointment_id": existing["record_id"],
                        "owner_id": existing["body"]["owner_id"], "owner_reused": True, "re_entry": False,
                        "reminders": [], "reason": "re-entry after cancelling is not allowed by the once policy"}
            body = dict(existing["body"])
            body.update(calendar_id=calendar_id, booking_source=booking_source, booking_record_id=booking_record_id,
                        state="confirmed", starts_at=ev["starts_at"], zone=ev["zone"], cancelled_at=None,
                        reentered_at=at, re_entry_count=body.get("re_entry_count", 0) + 1)
            if "consent" in booking:
                body["consent"] = consent
            if "stopped" in booking:
                body["stopped"] = stopped
            if "quiet_hours" in booking:
                body["quiet_hours"] = quiet
            if "recipient_zone" in booking:
                body["recipient_zone"] = zone_name
            ledger.put_next(store, client_id, ledger.APPOINTMENT, existing["record_id"], scope, body)
            planned = _plan(store, client_id, scope, existing["record_id"], body, event, at, False)
            ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=existing["record_id"],
                                 contact_id=body["contact_id"], previous="cancelled", status="re_entry",
                                 source=booking_source, source_record_id=booking_record_id,
                                 occurred_at=occurred_at, reason="re-entry with the multiple policy", at=at)
            return {"state": "re_entry", "appointment_id": existing["record_id"], "owner_id": body["owner_id"],
                    "owner_reused": True, "re_entry": True, "reminders": planned, "reason": None}
        owner_id, reused = ledger.owner_for(store, client_id, scope, booking["contact_id"], ev["owner_id"], at)
        appointment_id = booking.get("appointment_id") or (
            "appt-" + ledger.key(client_id, booking["location_id"], booking["run_id"], calendar_id,
                                 booking_source, booking_record_id))
        ledger.check_id(appointment_id, "appointment_id")
        body = {
            "appointment_id": appointment_id, "event_id": booking["event_id"], "contact_id": booking["contact_id"],
            "owner_id": owner_id, "calendar_id": calendar_id, "booking_source": booking_source,
            "booking_record_id": booking_record_id, "state": "confirmed", "starts_at": ev["starts_at"],
            "zone": ev["zone"], "previous_starts_at": None, "rescheduled_from": None, "rescheduled_to": None,
            "reschedule_count": 0, "attendance_source": None, "attendance_record_id": None,
            "environment": ev["environment"], "recipient_zone": zone_name, "quiet_hours": quiet,
            "consent": consent, "stopped": stopped, "booked_at": occurred_at or at, "cancelled_at": None,
            "attended_at": None, "reentered_at": None, "re_entry_count": 0, "unknown_reason": None,
        }
        ledger.put_new(store, client_id, ledger.APPOINTMENT, appointment_id, scope, body)
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=appointment_id,
                             contact_id=booking["contact_id"], previous=None, status="confirmed",
                             source=booking_source, source_record_id=booking_record_id,
                             occurred_at=occurred_at, reason=None, at=at)
        planned = _plan(store, client_id, scope, appointment_id, body, event, at, True)
        return {"state": "confirmed", "appointment_id": appointment_id, "owner_id": owner_id,
                "owner_reused": reused, "re_entry": False, "reminders": planned, "reason": None}


def reschedule(store, client_id, appointment_id, *, new_starts_at, source, now, new_zone=None,
               source_record_id=None, occurred_at=None, prior_appointment_id=None, new_appointment_id=None):
    """Move one appointment to a future start; old reminders are cancelled and new ones anchored to it."""
    ledger.named(client_id)
    ledger.check_id(appointment_id, "appointment_id")
    _name(source, "source")
    if source_record_id is not None:
        ledger.check_id(source_record_id, "source_record_id")
    if occurred_at is not None:
        zones.parse_time(occurred_at)
    starts = zones.parse_time(new_starts_at)
    if new_zone is not None:
        zones.zone(new_zone)
    if prior_appointment_id is not None:
        ledger.check_id(prior_appointment_id, "prior_appointment_id")
    if new_appointment_id is not None:
        ledger.check_id(new_appointment_id, "new_appointment_id")
    at = zones.time_text(now())
    if starts <= zones.parse_time(at):
        raise ledger.JourneyRefused("the new start is a past date; choose a future start")
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.APPOINTMENT, appointment_id)
        if rec is None:
            raise ledger.JourneyRefused("there is no such appointment")
        body = rec["body"]
        if body["state"] in ("cancelled", "attended", "missed"):
            raise ledger.JourneyRefused(f"a {body['state']} appointment cannot be rescheduled")
        if _moved(body):
            raise ledger.JourneyRefused(MOVED_REASON)
        scope = ledger.scope_of(rec)
        event = ledger.event_of(store, client_id, body["event_id"])
        if event is None:
            raise ledger.JourneyRefused("the appointment's event is missing")
        old_start = body["starts_at"]
        zone_name = new_zone or body["zone"]
        # Only a value to plan from: the stored event is shared and stays where it is.
        moved_event = {**event, "body": {**event["body"], "starts_at": new_starts_at, "zone": zone_name}}
        cancelled = reminders.cancel_subject(store, client_id, "appointment", appointment_id,
                                             reason="rescheduled", at=at)
        prior_link = body.get("rescheduled_from")
        if prior_appointment_id is not None and prior_appointment_id != appointment_id:
            prior = store.get(client_id, ledger.APPOINTMENT, prior_appointment_id)
            if prior is None:
                raise ledger.JourneyRefused("there is no such prior appointment to link")
            if prior["body"]["state"] in ("attended", "missed"):
                raise ledger.JourneyRefused("a prior appointment already attended or missed cannot be relinked")
            ledger.put_next(store, client_id, ledger.APPOINTMENT, prior_appointment_id, ledger.scope_of(prior),
                            {**prior["body"], "state": "rescheduled", "rescheduled_to": appointment_id})
            cancelled += reminders.cancel_subject(store, client_id, "appointment", prior_appointment_id,
                                                  reason="rescheduled", at=at)
            ledger.record_status(store, client_id, ledger.scope_of(prior), subject_kind="appointment",
                                 subject_id=prior_appointment_id, contact_id=prior["body"]["contact_id"],
                                 previous=prior["body"]["state"], status="rescheduled", source=source,
                                 source_record_id=source_record_id, occurred_at=occurred_at, reason=None, at=at)
            prior_link = prior_appointment_id
        if new_appointment_id is None or new_appointment_id == appointment_id:
            updated = {**body, "state": "rescheduled", "starts_at": new_starts_at, "zone": zone_name,
                       "previous_starts_at": old_start, "reschedule_count": body["reschedule_count"] + 1,
                       "rescheduled_from": prior_link, "rescheduled_to": None, "cancelled_at": None}
            ledger.put_next(store, client_id, ledger.APPOINTMENT, appointment_id, scope, updated)
            ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=appointment_id,
                                 contact_id=body["contact_id"], previous=body["state"], status="rescheduled",
                                 source=source, source_record_id=source_record_id,
                                 occurred_at=occurred_at, reason=None, at=at)
            planned = _plan(store, client_id, scope, appointment_id, updated, moved_event, at, False)
            return {"state": "rescheduled", "appointment_id": appointment_id, "new_appointment_id": appointment_id,
                    "starts_at": new_starts_at, "zone": zone_name, "previous_starts_at": old_start,
                    "owner_id": body["owner_id"], "reminders_cancelled": cancelled, "reminders": planned}
        if store.get(client_id, ledger.APPOINTMENT, new_appointment_id) is not None:
            raise ledger.JourneyRefused("the new appointment id already exists")
        new_body = {**body, "appointment_id": new_appointment_id, "state": "rescheduled",
                    "booking_record_id": new_appointment_id, "starts_at": new_starts_at, "zone": zone_name,
                    "previous_starts_at": old_start, "rescheduled_from": appointment_id, "rescheduled_to": None,
                    "reschedule_count": body["reschedule_count"] + 1, "attendance_source": None,
                    "attendance_record_id": None, "attended_at": None, "unknown_reason": None,
                    "cancelled_at": None}
        ledger.put_next(store, client_id, ledger.APPOINTMENT, appointment_id, scope,
                        {**body, "state": "rescheduled", "rescheduled_to": new_appointment_id,
                         "previous_starts_at": old_start, "reschedule_count": body["reschedule_count"] + 1})
        ledger.put_new(store, client_id, ledger.APPOINTMENT, new_appointment_id, scope, new_body)
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=appointment_id,
                             contact_id=body["contact_id"], previous=body["state"], status="rescheduled",
                             source=source, source_record_id=source_record_id, occurred_at=occurred_at,
                             reason=f"rescheduled to {new_appointment_id}", at=at)
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=new_appointment_id,
                             contact_id=body["contact_id"], previous=None, status="rescheduled", source=source,
                             source_record_id=source_record_id, occurred_at=occurred_at,
                             reason=f"rescheduled from {appointment_id}", at=at)
        planned = _plan(store, client_id, scope, new_appointment_id, new_body, moved_event, at, False)
        return {"state": "rescheduled", "appointment_id": appointment_id, "new_appointment_id": new_appointment_id,
                "starts_at": new_starts_at, "zone": zone_name, "previous_starts_at": old_start,
                "owner_id": body["owner_id"], "reminders_cancelled": cancelled, "reminders": planned}


def cancel(store, client_id, appointment_id, *, reason, now, source="engine", source_record_id=None):
    """Cancel an appointment and every scheduled reminder it still has."""
    ledger.named(client_id)
    ledger.check_id(appointment_id, "appointment_id")
    at = zones.time_text(now())
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.APPOINTMENT, appointment_id)
        if rec is None:
            raise ledger.JourneyRefused("there is no such appointment")
        body = rec["body"]
        if body["state"] in ("attended", "missed"):
            raise ledger.JourneyRefused(f"attendance is already recorded from a separate source; a {body['state']} appointment cannot be cancelled")
        if body["state"] == "cancelled":
            return {"state": "cancelled", "appointment_id": appointment_id, "reminders_cancelled": [], "already": True}
        if _moved(body):
            raise ledger.JourneyRefused(MOVED_REASON)
        scope = ledger.scope_of(rec)
        ledger.put_next(store, client_id, ledger.APPOINTMENT, appointment_id, scope,
                        {**body, "state": "cancelled", "cancelled_at": at})
        cancelled = reminders.cancel_subject(store, client_id, "appointment", appointment_id,
                                             reason=reason or "cancelled", at=at)
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=appointment_id,
                             contact_id=body["contact_id"], previous=body["state"], status="cancelled",
                             source=source, source_record_id=source_record_id, occurred_at=at,
                             reason=reason, at=at)
        return {"state": "cancelled", "appointment_id": appointment_id,
                "reminders_cancelled": cancelled, "already": False}


def record_attendance(store, mark, *, now):
    """Record attendance from a source separate from booking: attended or absent (no-show)."""
    if not isinstance(mark, dict):
        raise ledger.JourneyRefused("an attendance mark is an object")
    client_id = ledger.named(mark.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "appointment_id"):
        ledger.check_id(mark.get(field), field)
    attendance_source = _name(mark.get("attendance_source"), "attendance_source")
    source_record_id = ledger.check_id(mark.get("source_record_id"), "source_record_id")
    status = mark.get("status")
    if status not in MARK_STATUSES:
        raise ledger.JourneyRefused(f"{status!r} is not an attendance status")
    occurred_at = mark.get("occurred_at")
    if occurred_at is not None:
        zones.parse_time(occurred_at)
    at = zones.time_text(now())
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.APPOINTMENT, mark["appointment_id"])
        if rec is None:
            raise ledger.JourneyRefused("there is no such appointment")
        if any(rec[f] != mark[f] for f in ("workspace_id", "location_id", "run_id")):
            raise ledger.JourneyRefused("the appointment belongs to another campaign")
        body = rec["body"]
        ok, why = _separate(attendance_source, source_record_id, body)
        if not ok:
            raise ledger.JourneyRefused(why)
        if body["state"] == "cancelled":
            raise ledger.JourneyRefused(CANCELLED_REASON)
        if _moved(body):
            raise ledger.JourneyRefused(MOVED_REASON)
        starts_text = body["starts_at"]
        if at < starts_text:
            raise ledger.JourneyRefused("attendance cannot be recorded before the event starts")
        if occurred_at is not None and occurred_at < starts_text:
            raise ledger.JourneyRefused("attendance cannot be recorded before the event starts")
        scope = ledger.scope_of(rec)
        mark_id = "att-" + ledger.key(client_id, rec["location_id"], rec["run_id"], attendance_source, source_record_id)
        existing_mark = store.get(client_id, ledger.ATTENDANCE, mark_id)
        if existing_mark is not None:
            same = (existing_mark["body"]["appointment_id"] == mark["appointment_id"]
                    and existing_mark["body"]["status"] == status)
            if not same:
                raise ledger.JourneyRefused("this attendance record already says something else")
            return {"state": body["state"], "appointment_id": mark["appointment_id"],
                    "attendance_record_id": mark_id, "attendance_source": attendance_source,
                    "counted": status == "attended", "duplicate": True}
        if body["state"] == "attended" and status == "absent":
            raise ledger.JourneyRefused("attendance is already recorded from a separate source; an absent mark does not replace it")
        if body["state"] == status_to_state(status) and body.get("attendance_record_id"):
            return {"state": body["state"], "appointment_id": mark["appointment_id"],
                    "attendance_record_id": body["attendance_record_id"], "attendance_source": body["attendance_source"],
                    "counted": body["state"] == "attended", "duplicate": True}
        new_state = status_to_state(status)
        environment = body["environment"]
        ledger.put_new(store, client_id, ledger.ATTENDANCE, mark_id, scope, {
            "attendance_id": mark_id, "appointment_id": mark["appointment_id"], "event_id": body["event_id"],
            "contact_id": body["contact_id"], "attendance_source": attendance_source,
            "source_record_id": source_record_id, "status": status, "occurred_at": occurred_at or at,
            "recorded_at": at, "environment": environment,
        })
        ledger.put_next(store, client_id, ledger.APPOINTMENT, mark["appointment_id"], scope, {
            **body, "state": new_state, "attendance_source": attendance_source, "attendance_record_id": mark_id,
            "attended_at": (occurred_at or at) if new_state == "attended" else None, "unknown_reason": None,
        })
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=mark["appointment_id"],
                             contact_id=body["contact_id"], previous=body["state"], status=new_state,
                             source=attendance_source, source_record_id=source_record_id,
                             occurred_at=occurred_at, reason=None, at=at)
        return {"state": new_state, "appointment_id": mark["appointment_id"], "attendance_record_id": mark_id,
                "attendance_source": attendance_source, "counted": new_state == "attended", "duplicate": False}


def status_to_state(status):
    return "attended" if status == "attended" else "missed"


def settle_attendance(store, client_id, appointment_id, *, attendance_reading, now):
    """Settle an appointment after its start from a reading of an attendance source separate from booking.

    `attendance_reading` is None when no source could be read, or
    {"source", "read_at", "source_record_id", "attended": true|false} from a separate source.
    No reading, or a reading from the booking source, leaves the appointment `unknown` - never attended,
    never missed. A cancelled appointment stays cancelled.
    """
    ledger.named(client_id)
    ledger.check_id(appointment_id, "appointment_id")
    at = zones.time_text(now())
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.APPOINTMENT, appointment_id)
        if rec is None:
            raise ledger.JourneyRefused("there is no such appointment")
        body = rec["body"]
        scope = ledger.scope_of(rec)
        if at < body["starts_at"]:
            return {"state": body["state"], "appointment_id": appointment_id, "settled": False,
                    "reason": "the event has not started"}
        if body["state"] == "cancelled":
            return {"state": "cancelled", "appointment_id": appointment_id, "settled": False,
                    "reason": CANCELLED_REASON}
        if _moved(body):
            return {"state": "rescheduled", "appointment_id": appointment_id, "settled": False,
                    "reason": MOVED_REASON}
        if body["state"] in ("attended", "missed"):
            return {"state": body["state"], "appointment_id": appointment_id, "settled": False,
                    "reason": RECORDED_REASON}

        def unknown(reason, source, source_record_id):
            ledger.put_next(store, client_id, ledger.APPOINTMENT, appointment_id, scope,
                            {**body, "state": "unknown", "unknown_reason": reason})
            ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=appointment_id,
                                 contact_id=body["contact_id"], previous=body["state"], status="unknown",
                                 source=source, source_record_id=source_record_id, occurred_at=at,
                                 reason=reason, at=at)
            return {"state": "unknown", "appointment_id": appointment_id, "settled": True, "reason": reason}

        if attendance_reading is None:
            return unknown("no attendance source was read", "engine", None)
        if not isinstance(attendance_reading, dict):
            raise ledger.JourneyRefused("an attendance reading is an object or null")
        source = _name(attendance_reading.get("source"), "attendance source")
        read_at = attendance_reading.get("read_at")
        zones.parse_time(read_at)
        source_record_id = ledger.check_id(attendance_reading.get("source_record_id"), "source_record_id")
        attended = attendance_reading.get("attended")
        if not isinstance(attended, bool):
            raise ledger.JourneyRefused("an attendance reading says attended true or false")
        ok, why = _separate(source, source_record_id, body)
        if not ok:
            return unknown(why, source, source_record_id)
        result = record_attendance(store, {
            "client_id": client_id, "workspace_id": rec["workspace_id"], "location_id": rec["location_id"],
            "run_id": rec["run_id"], "appointment_id": appointment_id, "attendance_source": source,
            "source_record_id": source_record_id, "status": "attended" if attended else "absent",
            "occurred_at": read_at,
        }, now=now)
        result["settled"] = True
        return result


def apply_update(store, update, *, now):
    """Follow one AppointmentUpdate from the chosen calendar; attendance claims need a separate source."""
    if not isinstance(update, dict):
        raise ledger.JourneyRefused("an appointment update is an object")
    client_id = ledger.named(update.get("client_id"))
    for field in ("workspace_id", "location_id", "run_id", "appointment_id"):
        ledger.check_id(update.get(field), field)
    calendar_id = ledger.check_id(update.get("calendar_id"), "calendar_id")
    source = _name(update.get("source"), "source")
    source_record_id = update.get("source_record_id")
    if source_record_id is not None:
        ledger.check_id(source_record_id, "source_record_id")
    status = update.get("status")
    if status not in UPDATE_STATUSES:
        raise ledger.JourneyRefused(f"{status!r} is not an appointment status")
    occurred_at = update.get("occurred_at")
    if occurred_at is not None:
        zones.parse_time(occurred_at)
    at = zones.time_text(now())
    with store.transaction(client_id):
        rec = store.get(client_id, ledger.APPOINTMENT, update["appointment_id"])
        if rec is None:
            raise ledger.JourneyRefused("there is no such appointment")
        if any(rec[f] != update[f] for f in ("workspace_id", "location_id", "run_id")):
            raise ledger.JourneyRefused("the appointment belongs to another campaign")
        body = rec["body"]
        if calendar_id != body["calendar_id"]:
            raise ledger.JourneyRefused("the update is for another calendar; only the chosen calendar is followed")
        scope = ledger.scope_of(rec)
        if _moved(body):
            return {"accepted": False, "state": body["state"], "appointment_id": rec["record_id"],
                    "reason": MOVED_REASON}
        if status in ("confirmed", "unknown") and body["state"] in ("attended", "missed"):
            return {"accepted": False, "state": body["state"], "appointment_id": rec["record_id"],
                    "reason": RECORDED_REASON}
        if status == "unknown" and body["state"] == "cancelled":
            return {"accepted": False, "state": "cancelled", "appointment_id": rec["record_id"],
                    "reason": "a cancelled appointment stays cancelled"}
        if status == "confirmed":
            if body["state"] == "cancelled":
                return {"accepted": False, "state": "cancelled", "appointment_id": rec["record_id"],
                        "reason": "a cancelled appointment is not confirmed again; book it again"}
            if body["state"] == "confirmed":
                return {"accepted": True, "state": "confirmed", "appointment_id": rec["record_id"], "duplicate": True}
            ledger.put_next(store, client_id, ledger.APPOINTMENT, rec["record_id"], scope,
                            {**body, "state": "confirmed", "unknown_reason": None})
            ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=rec["record_id"],
                                 contact_id=body["contact_id"], previous=body["state"], status="confirmed",
                                 source=source, source_record_id=source_record_id, occurred_at=occurred_at,
                                 reason=None, at=at)
            return {"accepted": True, "state": "confirmed", "appointment_id": rec["record_id"], "duplicate": False}
        if status == "cancelled":
            result = cancel(store, client_id, rec["record_id"], reason="provider update", now=now, source=source,
                            source_record_id=source_record_id)
            return {"accepted": True, **result}
        if status == "rescheduled":
            new_starts_at = update.get("new_starts_at")
            if new_starts_at is None:
                raise ledger.JourneyRefused("a reschedule update needs the new start")
            result = reschedule(store, client_id, rec["record_id"], new_starts_at=new_starts_at, source=source,
                                now=now, source_record_id=source_record_id, occurred_at=occurred_at)
            return {"accepted": True, **result}
        if status in ("attended", "missed"):
            if source_record_id is None:
                raise ledger.JourneyRefused("an attendance update needs its source record id")
            ok, why = _separate(source, source_record_id, body)
            if not ok:
                return {"accepted": False, "state": body["state"], "appointment_id": rec["record_id"], "reason": why}
            result = record_attendance(store, {
                "client_id": client_id, "workspace_id": rec["workspace_id"], "location_id": rec["location_id"],
                "run_id": rec["run_id"], "appointment_id": rec["record_id"], "attendance_source": source,
                "source_record_id": source_record_id, "status": "attended" if status == "attended" else "absent",
                "occurred_at": occurred_at,
            }, now=now)
            return {"accepted": True, **result}
        ledger.put_next(store, client_id, ledger.APPOINTMENT, rec["record_id"], scope,
                        {**body, "state": "unknown", "unknown_reason": "the provider reported an unknown status"})
        ledger.record_status(store, client_id, scope, subject_kind="appointment", subject_id=rec["record_id"],
                             contact_id=body["contact_id"], previous=body["state"], status="unknown",
                             source=source, source_record_id=source_record_id, occurred_at=occurred_at,
                             reason="the provider reported an unknown status", at=at)
        return {"accepted": True, "state": "unknown", "appointment_id": rec["record_id"], "duplicate": False}


def count_attendance(store, client_id, run_id):
    """Count bookings and attendance for one live run.

    Attendance is counted only when it was recorded from a source separate from booking: an attended
    or missed appointment without such a record is counted as unknown, never as attended or missed.
    """
    ledger.named(client_id)
    counts = {"booked": 0, "attended": 0, "missed": 0, "cancelled": 0, "unknown": 0}
    for rec in store.find(client_id, ledger.APPOINTMENT, run_id=run_id):
        body = rec["body"]
        if body.get("environment") != "live":
            continue
        state = body["state"]
        if _moved(body):
            continue  # the appointment moved to another record, which is counted there
        if state in ("confirmed", "rescheduled"):
            counts["booked"] += 1
        elif state == "cancelled":
            counts["cancelled"] += 1
        elif state in ("attended", "missed"):
            mark_id = body.get("attendance_record_id")
            mark = store.get(client_id, ledger.ATTENDANCE, mark_id) if mark_id else None
            if mark is None:
                counts["unknown"] += 1
                continue
            mb = mark["body"]
            ok, _ = _separate(mb["attendance_source"], mb["source_record_id"], body)
            if not ok or mb["attendance_source"] != body.get("attendance_source"):
                counts["unknown"] += 1
            elif state == "attended" and mb["status"] == "attended":
                counts["attended"] += 1
            elif state == "missed" and mb["status"] == "absent":
                counts["missed"] += 1
            else:
                counts["unknown"] += 1
        else:
            counts["unknown"] += 1
    return counts
