"""Shared fixtures for the F29 tests. Fictional names only; no network, no browser, no credential."""
from ufa.core.contracts import stand_ins
from ufa.journeys.events import appointment, ledger, registration, reminders, zones

SCOPE = {"client_id": "client-a", "workspace_id": "workspace-a", "location_id": "location-a", "run_id": "run-a"}
EVENT_START = "2026-12-24T23:00:00Z"
NY = "America/New_York"
QUIET = {"start": "21:00", "end": "08:00"}


def clock_at(text):
    clock = stand_ins.Clock()
    clock.time = zones.parse_time(text)
    return clock


def event_request(**changes):
    return {**SCOPE, "event_id": "class-1", "title": "Evening class", "starts_at": EVENT_START, "zone": NY,
            "owner_id": "owner-1", "reminder_offsets": [1440, 60], "environment": "live", **changes}


def make_event(store, now, **changes):
    return registration.create_event(store, event_request(**changes), now=now)


def reg_request(**changes):
    return {**SCOPE, "event_id": "class-1", "contact_id": "contact-1", "channel": "web_form",
            "source_record_id": "submission-1", "re_entry": "once", "recipient_zone": NY,
            "quiet_hours": QUIET, "consent": "granted", "stopped": False, **changes}


def booking_request(**changes):
    return {**SCOPE, "event_id": "slot-1", "contact_id": "contact-1", "calendar_id": "calendar-1",
            "booking_source": "ghl_calendar", "booking_record_id": "booking-1", "recipient_zone": NY,
            "quiet_hours": None, "consent": "granted", "stopped": False, "re_entry": "once", **changes}


def appointment_reminders(store, subject_id, client_id="client-a"):
    return [rec["body"] for rec in store.find(client_id, reminders.REMINDER)
            if rec["body"]["subject_id"] == subject_id]


def by_reminder(items):
    return {(item["kind"], item["offset_minutes"]): item for item in items}


def statuses(store, subject_id, client_id="client-a"):
    return [rec["body"]["status"] for rec in store.find(client_id, ledger.STATUS)
            if rec["body"]["subject_id"] == subject_id]


def book_fixture(store, now, *, event_id="slot-1", starts_at=EVENT_START, contact_id="contact-1",
                 booking_record_id="booking-1", **changes):
    make_event(store, now, event_id=event_id, title="Booked call", starts_at=starts_at, **changes)
    return appointment.book(store, booking_request(event_id=event_id, contact_id=contact_id,
                                                   booking_record_id=booking_record_id, **changes), now=now)
