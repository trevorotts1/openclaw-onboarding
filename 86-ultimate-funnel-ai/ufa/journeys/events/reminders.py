"""Eligible reminders anchored to the event start (F29-A1).

A reminder is planned from the event's own start in UTC and judged in the recipient's zone: never
in the past, never inside quiet hours, never at or after the event start, never for a test contact,
a stopped contact or a contact without consent, and never twice. Cancelling or rescheduling a
subject cancels its scheduled reminders. Dispatch re-checks every rule at the moment it sends.
"""
from __future__ import annotations

from datetime import timedelta

from . import ledger, zones

REMINDER = ledger.REMINDER
SUBJECTS = {"registration": ledger.REGISTRATION, "appointment": ledger.APPOINTMENT}
BLOCKED = {"registration": ("cancelled",), "appointment": ("cancelled", "attended", "missed")}
DEFAULT_OFFSETS = (1440, 60)
MAX_OFFSET_MINUTES = 7 * 24 * 60


def check_offsets(offsets):
    """A list of minutes before the start; each a whole positive number, once."""
    if not isinstance(offsets, (list, tuple)) or len(offsets) > 20:
        raise ledger.JourneyRefused("reminder offsets are a list of minutes")
    seen = set()
    for offset in offsets:
        if isinstance(offset, bool) or not isinstance(offset, int) or not 1 <= offset <= MAX_OFFSET_MINUTES:
            raise ledger.JourneyRefused(f"reminder offset {offset!r} is not 1 to {MAX_OFFSET_MINUTES} minutes")
        if offset in seen:
            raise ledger.JourneyRefused(f"reminder offset {offset} is named twice")
        seen.add(offset)
    return tuple(offsets)


def reminder_id(client_id, subject_kind, subject_id, offset, starts_at):
    return "rem-" + ledger.key(client_id, subject_kind, subject_id, offset, starts_at)


def _save(store, client_id, scope, rid, body):
    """Write a planned reminder, keeping one already sent sent (a repeat never sends twice)."""
    existing = store.get(client_id, REMINDER, rid)
    if existing is not None and existing["body"]["state"] == "sent":
        return existing
    return ledger.put_next(store, client_id, REMINDER, rid, scope, body)


def plan(store, client_id, scope, *, subject_kind, subject_id, event, contact_id, owner_id,
         recipient_zone, quiet_hours, consent, stopped, environment, at, confirm=True):
    """Plan the confirmation (when `confirm`) and the reminders of one subject.

    Returns one summary per reminder: {"reminder_id", "kind", "offset_minutes", "send_at", "state", "reason"}.
    """
    if subject_kind not in SUBJECTS:
        raise ledger.JourneyRefused(f"{subject_kind!r} is not a reminder subject")
    ev = event["body"]
    starts_text = ev["starts_at"]
    starts = zones.parse_time(starts_text)
    now = zones.parse_time(at)
    window = zones.check_quiet(quiet_hours)
    zone_name = recipient_zone or ev["zone"]
    zones.zone(zone_name)
    offsets = check_offsets(ev["reminder_offsets"])
    entries = ([("confirmation", 0)] if confirm else []) + [("reminder", offset) for offset in offsets]
    summaries = []
    for kind, offset in entries:
        candidate = now if offset == 0 else starts - timedelta(minutes=offset)
        send_at, state, reason = candidate, "scheduled", None
        if environment == "test":
            state, reason = "cancelled", "test_environment"
        elif stopped:
            state, reason = "cancelled", "stopped"
        elif consent != "granted":
            state, reason = "cancelled", "no_consent"
        elif offset > 0 and candidate <= now:
            state, reason = "cancelled", "past_date"
        elif candidate >= starts:
            state, reason = "cancelled", "after_event"
        elif window is not None and zones.is_quiet(zones.time_text(candidate), zone_name, window):
            send_at = zones.parse_time(zones.end_of_quiet(zones.time_text(candidate), zone_name, window))
            if send_at >= starts:
                state, reason = "cancelled", "quiet_hours_after_event"
        rid = reminder_id(client_id, subject_kind, subject_id, offset, starts_text)
        body = {
            "reminder_id": rid, "subject_kind": subject_kind, "subject_id": subject_id,
            "event_id": event["record_id"], "contact_id": contact_id, "owner_id": owner_id,
            "recipient_zone": zone_name, "quiet_hours": window, "kind": kind, "offset_minutes": offset,
            "send_at": zones.time_text(send_at), "scheduled_from": zones.time_text(candidate),
            "state": state, "reason": reason, "sent_at": None,
            "cancelled_at": at if state == "cancelled" else None,
        }
        saved = _save(store, client_id, scope, rid, body)
        saved_body = saved["body"]
        summaries.append({"reminder_id": rid, "kind": kind, "offset_minutes": offset,
                          "send_at": saved_body["send_at"], "state": saved_body["state"],
                          "reason": saved_body["reason"]})
    return summaries


def cancel_subject(store, client_id, subject_kind, subject_id, *, reason, at):
    """Cancel every scheduled reminder of one subject. Returns the ids cancelled."""
    cancelled = []
    for rec in store.find(client_id, REMINDER):
        body = rec["body"]
        if body["subject_kind"] != subject_kind or body["subject_id"] != subject_id or body["state"] != "scheduled":
            continue
        ledger.put_next(store, client_id, REMINDER, rec["record_id"], ledger.scope_of(rec),
                        {**body, "state": "cancelled", "reason": reason, "cancelled_at": at})
        cancelled.append(rec["record_id"])
    return cancelled


def _recheck(store, client_id, rec, at):
    """At the moment of sending: ("send", starts_at), ("cancel", reason) or ("defer", next_utc_text).

    An appointment is judged by its own start: it can move while others stay on the shared event.
    """
    body = rec["body"]
    event = ledger.event_of(store, client_id, body["event_id"])
    subject = store.get(client_id, SUBJECTS[body["subject_kind"]], body["subject_id"])
    if event is None or subject is None:
        return "cancel", "missing_subject"
    ev, sub = event["body"], subject["body"]
    starts_text = sub["starts_at"] if body["subject_kind"] == "appointment" else ev["starts_at"]
    if at >= starts_text:
        return "cancel", "event_started"
    if sub.get("state") in BLOCKED[body["subject_kind"]]:
        return "cancel", sub["state"]
    if (sub.get("environment") or ev.get("environment")) == "test":
        return "cancel", "test_environment"
    consent, stopped = ledger.consent_state(store, client_id, rec["run_id"], body["contact_id"],
                                            consent=sub.get("consent", "unknown"), stopped=bool(sub.get("stopped")))
    if stopped:
        return "cancel", "stopped"
    if consent != "granted":
        return "cancel", "no_consent"
    window = zones.check_quiet(body["quiet_hours"])
    if window is not None and zones.is_quiet(at, body["recipient_zone"], window):
        end = zones.end_of_quiet(at, body["recipient_zone"], window)
        if end < starts_text:
            return "defer", end
        return "cancel", "quiet_hours_after_event"
    return "send", starts_text


def dispatch(store, client_id, *, now, run_id=None, send=None):
    """Send every reminder that is due and eligible now; return {"sent", "cancelled", "deferred"}.

    `send(message)` is called once per message; only an explicit False leaves the reminder scheduled
    for a later call. A reminder is marked sent only after the send took it.
    """
    ledger.named(client_id)
    at = zones.time_text(now())
    sent, cancelled, deferred = [], [], []
    with store.transaction(client_id):
        due = sorted((rec for rec in store.find(client_id, REMINDER, run_id=run_id)
                      if rec["body"]["state"] == "scheduled" and rec["body"]["send_at"] <= at),
                     key=lambda rec: (rec["body"]["send_at"], rec["record_id"]))
        for rec in due:
            body = rec["body"]
            action, value = _recheck(store, client_id, rec, at)
            scope = ledger.scope_of(rec)
            if action == "cancel":
                ledger.put_next(store, client_id, REMINDER, rec["record_id"], scope,
                                {**body, "state": "cancelled", "reason": value, "cancelled_at": at})
                cancelled.append(rec["record_id"])
            elif action == "defer":
                ledger.put_next(store, client_id, REMINDER, rec["record_id"], scope, {**body, "send_at": value})
                deferred.append({"reminder_id": rec["record_id"], "send_at": value})
            else:
                message = {
                    "reminder_id": rec["record_id"], "client_id": client_id,
                    "workspace_id": rec["workspace_id"], "location_id": rec["location_id"], "run_id": rec["run_id"],
                    "subject_kind": body["subject_kind"], "subject_id": body["subject_id"],
                    "event_id": body["event_id"], "contact_id": body["contact_id"], "owner_id": body["owner_id"],
                    "kind": body["kind"], "due_at": body["send_at"], "starts_at": value,
                    "recipient_zone": body["recipient_zone"],
                }
                if send is not None and send(message) is False:
                    continue
                ledger.put_next(store, client_id, REMINDER, rec["record_id"], scope,
                                {**body, "state": "sent", "sent_at": at, "reason": None})
                sent.append(message)
    return {"sent": sent, "cancelled": cancelled, "deferred": deferred}
