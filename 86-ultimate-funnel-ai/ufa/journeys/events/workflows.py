"""The W04 registration and W05 booking-attendance workflow definitions (F29).

Both set the event start before any relative wait: every wait is anchored to `event_start`, never
to the booking time, and never runs at or after the event start. W05 reads attendance from a source
separate from booking and never takes it from the booking itself. Only the Tag Added trigger builds
through `caf workflows build --from-plan`; these two triggers are a named managed-browser step, so
a plan names its route and the exact trigger rather than pretending a plain build makes it.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

FOLDERS = {"W04": "W04-registration", "W05": "W05-booking-attendance"}
NAMES = {"W04": "Registration", "W05": "Booking and attendance"}
CHANNELS = {
    "W04": ["web_form", "survey", "quiz", "meta_lead", "tiktok_lead"],
    "W05": ["calendar_booking", "appointment_update"],
}
TRIGGERS = {
    "W04": (("form_submitted", "Form Submitted", "selected_form"),
            ("survey_submitted", "Survey Submitted", "selected_survey"),
            ("facebook_lead_form", "Facebook Lead Form Submitted", "page_and_form"),
            ("tiktok_form", "TikTok Form Submitted", "selected_form")),
    "W05": (("customer_booked_appointment", "Customer Booked Appointment", "selected_calendar"),
            ("appointment_update", "AppointmentUpdate", "selected_calendar")),
}
STEP_TYPES = ("set_event_start", "webhook", "reuse_assigned_owner", "send_now", "wait_until",
              "read_attendance_source")
WEBHOOK_PLACEHOLDER = "{events_webhook}"
EVENT_START_REQUIRED = ["event_id", "starts_at", "zone"]
ATTENDANCE_STATUSES = ["attended", "missed", "unknown"]


class WorkflowError(ValueError):
    """The workflow definition does not say what F29 requires."""


def root():
    """The skill's workflows folder, beside ufa/ (never an absolute path on this machine)."""
    return Path(__file__).resolve().parents[3] / "workflows"


def path(workflow_id):
    if workflow_id not in FOLDERS:
        raise ValueError(f"there is no events workflow {workflow_id!r}")
    return root() / FOLDERS[workflow_id] / "workflow.json"


def _trigger_problems(definition, workflow_id, problems):
    triggers = definition.get("triggers")
    if not isinstance(triggers, list) or not triggers:
        problems.append("no triggers")
        return
    found = []
    for trigger in triggers:
        if not isinstance(trigger, dict) or set(trigger) != {"type", "title", "restrict_to"}:
            problems.append("every trigger needs type, title and restrict_to")
            continue
        found.append((trigger["type"], trigger["title"], trigger["restrict_to"]))
    if sorted(found) != sorted(TRIGGERS[workflow_id]) or len(found) != len(set(found)):
        problems.append(f"the triggers are not {[list(t) for t in TRIGGERS[workflow_id]]}")


def _wait_problems(step, problems):
    attributes = step["attributes"]
    if attributes.get("anchor") != "event_start":
        problems.append(f"step {step['id']}: a relative wait is anchored to event_start")
    offset = attributes.get("offset_minutes")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset <= 0:
        problems.append(f"step {step['id']}: offset_minutes is a positive whole number of minutes")
    for flag in ("never_after_event", "respect_consent", "respect_stop", "respect_quiet_hours", "never_for_test"):
        if attributes.get(flag) is not True:
            problems.append(f"step {step['id']}: {flag} must be true")
    if attributes.get("zone") != "recipient":
        problems.append(f"step {step['id']}: quiet hours are judged in the recipient zone")
    cancel_on = attributes.get("cancel_on")
    if not isinstance(cancel_on, list) or not cancel_on or not all(isinstance(x, str) and x for x in cancel_on):
        problems.append(f"step {step['id']}: cancel_on names the states that cancel the wait")


def _step_problems(definition, workflow_id, problems):
    steps = definition.get("steps")
    if not isinstance(steps, list) or not steps:
        problems.append("no steps")
        return
    seen, start_index, wait_indexes, reads = set(), None, [], 0
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or set(step) != {"id", "type", "name", "attributes"}:
            problems.append("every step needs id, type, name and attributes")
            continue
        step_id, step_type, attributes = step["id"], step["type"], step["attributes"]
        if not isinstance(step_id, str) or not step_id or step_id in seen:
            problems.append("every step needs a unique id")
            continue
        seen.add(step_id)
        if not isinstance(step["name"], str) or not step["name"].strip():
            problems.append(f"step {step_id}: no name")
        if step_type not in STEP_TYPES or not isinstance(attributes, dict):
            problems.append(f"step {step_id}: unknown step type or attributes")
            continue
        if step_type == "set_event_start":
            if start_index is not None:
                problems.append("only one set_event_start step is allowed")
            start_index = index
            if attributes.get("required") != EVENT_START_REQUIRED:
                problems.append(f"step {step_id}: the event start needs {EVENT_START_REQUIRED}")
        elif step_type == "webhook":
            if attributes.get("method") != "POST" or attributes.get("url") != WEBHOOK_PLACEHOLDER:
                problems.append(f"step {step_id}: a webhook posts to the events webhook placeholder")
            if not isinstance(attributes.get("event"), str) or not attributes["event"]:
                problems.append(f"step {step_id}: the webhook names its event")
            fields = attributes.get("fields")
            if not isinstance(fields, list) or not fields or not all(isinstance(x, str) and x for x in fields):
                problems.append(f"step {step_id}: the webhook names the fields it carries")
        elif step_type == "reuse_assigned_owner":
            if attributes.get("fallback") != "event_owner":
                problems.append(f"step {step_id}: the owner falls back to the event owner")
        elif step_type == "send_now":
            for flag in ("respect_consent", "respect_stop", "respect_quiet_hours", "never_for_test"):
                if attributes.get(flag) is not True:
                    problems.append(f"step {step_id}: {flag} must be true")
            if attributes.get("zone") != "recipient":
                problems.append(f"step {step_id}: quiet hours are judged in the recipient zone")
            wait_indexes.append(("send_now", index))
        elif step_type == "wait_until":
            _wait_problems(step, problems)
            wait_indexes.append(("wait_until", index))
        elif step_type == "read_attendance_source":
            reads += 1
            if attributes.get("separate_from_booking") is not True:
                problems.append(f"step {step_id}: attendance needs a source separate from booking")
            if attributes.get("unknown_when_missing") is not True:
                problems.append(f"step {step_id}: a missing source stays unknown")
            if attributes.get("after") != "event_start":
                problems.append(f"step {step_id}: attendance is read after the event starts")
            if attributes.get("statuses") != ATTENDANCE_STATUSES:
                problems.append(f"step {step_id}: attendance reads attended, missed and unknown")
    if start_index is None:
        problems.append("the event start is set first")
    else:
        for kind, index in wait_indexes:
            if index <= start_index:
                problems.append(f"a {kind} step comes before set_event_start; set the event start before relative waits")
    if workflow_id == "W05" and reads != 1:
        problems.append("W05 needs one read_attendance_source step, separate from booking")
    if workflow_id == "W04" and reads != 0:
        problems.append("W04 has no attendance step")


def check(definition):
    """Every problem with one definition; empty when it is what F29 requires."""
    if not isinstance(definition, dict):
        return ["a workflow definition is an object"]
    problems = []
    workflow_id = definition.get("id")
    if workflow_id not in FOLDERS:
        return [f"{workflow_id!r} is not W04 or W05"]
    if definition.get("schema_version") != "1.0":
        problems.append("schema_version must be 1.0")
    if definition.get("name") != NAMES[workflow_id]:
        problems.append(f"the name must be {NAMES[workflow_id]!r}")
    if definition.get("channels") != CHANNELS[workflow_id]:
        problems.append(f"channels must be {CHANNELS[workflow_id]}")
    _trigger_problems(definition, workflow_id, problems)
    restrictions = definition.get("restrictions")
    if (not isinstance(restrictions, dict) or set(restrictions) != {"by_source", "by_channel"}
            or not isinstance(restrictions.get("by_source"), str) or not restrictions["by_source"].strip()
            or restrictions.get("by_channel") != CHANNELS[workflow_id]):
        problems.append("restrictions must say by_source and by_channel")
    _step_problems(definition, workflow_id, problems)
    stops = definition.get("stops")
    if not isinstance(stops, list) or not stops or not all(isinstance(x, str) and x.strip() for x in stops):
        problems.append("no stops listed")
    return problems


def load(workflow_id):
    definition = json.loads(path(workflow_id).read_text(encoding="utf-8"))
    problems = check(definition)
    if problems:
        raise WorkflowError(f"{workflow_id}: " + "; ".join(problems))
    return definition


def load_all():
    return {workflow_id: load(workflow_id) for workflow_id in FOLDERS}


def _substitute(value, webhook_url):
    if isinstance(value, str):
        return webhook_url if value == WEBHOOK_PLACEHOLDER else value
    if isinstance(value, list):
        return [_substitute(item, webhook_url) for item in value]
    if isinstance(value, dict):
        return {key: _substitute(item, webhook_url) for key, item in value.items()}
    return value


def plan_entry(definition, *, webhook_url, calendar_id=None):
    """One checked workflow as a build plan for F26's Skill 44 handoff.

    These triggers are not Tag Added, so the plan says `managed_browser`: Skill 6's managed browser
    builder creates the trigger, and `by_hand` names the exact trigger and its restriction. The
    webhook address is bound here and never stored in the definition.
    """
    problems = check(definition)
    if problems:
        raise WorkflowError("; ".join(problems))
    if not isinstance(webhook_url, str) or not webhook_url.startswith("https://") or len(webhook_url) > 400 \
            or any(c.isspace() for c in webhook_url):
        raise ValueError("an https events webhook address is required")
    if definition["id"] == "W05":
        if not isinstance(calendar_id, str) or not calendar_id.strip() or len(calendar_id) > 128:
            raise ValueError("W05 is restricted to one chosen calendar; calendar_id is required")
        calendars = [calendar_id]
    else:
        if calendar_id is not None:
            raise ValueError("W04 is not tied to a calendar")
        calendars = []
    templates = [{"id": f"{definition['id'].lower()}-{step['id']}", "type": step["type"], "name": step["name"],
                  "attributes": _substitute(copy.deepcopy(step["attributes"]), webhook_url)}
                 for step in definition["steps"]]
    by_hand = [f"Trigger {trigger['title']}, restricted to {trigger['restrict_to']}"
               + (f" (calendar {calendar_id})" if trigger["restrict_to"] == "selected_calendar" else "")
               + "." for trigger in definition["triggers"]]
    return {"name": f"{definition['id']} {definition['name']}", "workflow_id": definition["id"],
            "trigger": copy.deepcopy(definition["triggers"]), "build_route": "managed_browser",
            "templates": templates, "dependencies": {"tags": [], "calendars": calendars}, "by_hand": by_hand}
