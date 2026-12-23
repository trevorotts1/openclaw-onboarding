"""Local calendar windows for the weekly and monthly report (F48).

A weekly note covers the last full Monday to Sunday, and the first-Monday run adds the last
calendar month's review. Every window is cut at local midnight in the client's own time zone and
saved as UTC boundaries: start included, end excluded.
"""
from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import Refusal


def parse_time(text):
    """The UTC datetime a record time stands for; anything else is refused."""
    if not isinstance(text, str):
        raise Refusal("a time must be text in the engine's UTC form")
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise Refusal(f"{text!r} is not a UTC time like 2026-12-22T14:30:00Z") from None


def as_utc(moment):
    """A datetime in UTC; a string is read as the engine's UTC time form."""
    if isinstance(moment, str):
        return parse_time(moment)
    if not isinstance(moment, datetime):
        raise Refusal("a moment must be a datetime or a UTC time text")
    if moment.tzinfo is None:
        raise Refusal("a moment must name its time zone")
    return moment.astimezone(timezone.utc)


def local_zone(name):
    """The ZoneInfo for a timezone name the contract allows."""
    schema, file = validate.resolve("common.json#/$defs/timezone", "common.json")
    found = validate.problems(name, schema, file, "timezone")
    if found:
        raise Refusal("; ".join(str(problem) for problem in found))
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise Refusal(f"no time zone named {name!r} is known") from None


def checked_period(period):
    """The period record checked, with its two UTC times parsed and ordered."""
    schema, file = validate.resolve("common.json#/$defs/period", "common.json")
    found = validate.problems(period, schema, file, "period")
    if found:
        raise Refusal("; ".join(str(problem) for problem in found))
    start, end = parse_time(period["start"]), parse_time(period["end"])
    if end <= start:
        raise Refusal("the period must end after it starts")
    return start, end


def first_of_month(day):
    return date(day.year, day.month, 1)


def next_month(day):
    day = first_of_month(day)
    return date(day.year + (day.month == 12), 1 if day.month == 12 else day.month + 1, 1)


def previous_month(day):
    day = first_of_month(day)
    return date(day.year - (day.month == 1), 12 if day.month == 1 else day.month - 1, 1)


def _local_midnight(day, zone):
    return datetime(day.year, day.month, day.day, 0, 0, tzinfo=zone).astimezone(timezone.utc)


def _period(start, end):
    return {"start": records.time_text(start), "end": records.time_text(end)}


def week_period(monday, zone):
    """Seven local days from Monday 00:00 to the next Monday 00:00, start included, end excluded."""
    return _period(_local_midnight(monday, zone), _local_midnight(monday + timedelta(days=7), zone))


def month_period(month_start, zone):
    """One local calendar month from its first day 00:00 to the next month's first day 00:00."""
    first = first_of_month(month_start)
    return _period(_local_midnight(first, zone), _local_midnight(next_month(first), zone))


def _overlap(first, second):
    start, end = max(first["start"], second["start"]), min(first["end"], second["end"])
    return {"start": start, "end": end} if start < end else None


def scheduled_windows(as_of, timezone_name):
    """What the Monday 9 am run covers in the client's own calendar, and whether it is due."""
    zone = local_zone(timezone_name)
    at = as_utc(as_of)
    local = at.astimezone(zone)
    monday = local.date() - timedelta(days=local.date().weekday())
    due_at = datetime(monday.year, monday.month, monday.day, 9, 0, tzinfo=zone).astimezone(timezone.utc)
    first_monday = monday.day <= 7
    weekly = week_period(monday - timedelta(days=7), zone)
    weekly_comparison = week_period(monday - timedelta(days=14), zone)
    monthly = monthly_comparison = overlap = None
    if first_monday:
        prior = previous_month(monday)
        monthly = month_period(prior, zone)
        monthly_comparison = month_period(previous_month(prior), zone)
        overlap = _overlap(weekly, monthly)
    if at < due_at:
        next_scheduled = due_at
    else:
        next_monday = monday + timedelta(days=7)
        next_scheduled = datetime(next_monday.year, next_monday.month, next_monday.day, 9, 0, tzinfo=zone).astimezone(timezone.utc)
    return {
        "timezone": timezone_name,
        "local_date": local.date().isoformat(),
        "monday": monday.isoformat(),
        "scheduled_for": records.time_text(due_at),
        "due": at >= due_at,
        "first_monday": first_monday,
        "kind": "monthly" if first_monday else "weekly",
        "weekly": weekly,
        "weekly_comparison": weekly_comparison,
        "monthly": monthly,
        "monthly_comparison": monthly_comparison,
        "overlap": overlap,
        "next_scheduled_for": records.time_text(next_scheduled),
    }


def previous_week(as_of, timezone_name):
    """The last full local Monday to Sunday before the week of `as_of`."""
    return scheduled_windows(as_of, timezone_name)["weekly"]


def month_pair(as_of, timezone_name):
    """Last calendar month and the month before it, both in the client's time zone."""
    zone = local_zone(timezone_name)
    current = first_of_month(as_utc(as_of).astimezone(zone).date())
    prior = previous_month(current)
    return month_period(prior, zone), month_period(previous_month(prior), zone)


def previous_comparison(period, timezone_name):
    """The window a period of its own kind is compared with: week before, month before, or equal length."""
    zone = local_zone(timezone_name)
    start, end = checked_period(period)
    local_start, local_end = start.astimezone(zone), end.astimezone(zone)
    at_midnight = (local_start.hour, local_start.minute, local_start.second) == (0, 0, 0) and \
                  (local_end.hour, local_end.minute, local_end.second) == (0, 0, 0)
    if at_midnight and records.time_text(local_start) == period["start"] and records.time_text(local_end) == period["end"]:
        start_day, end_day = local_start.date(), local_end.date()
        if start_day.day == 1 and end_day.day == 1 and next_month(start_day) == end_day:
            return month_period(previous_month(start_day), zone)
        if start_day.weekday() == 0 and end_day.weekday() == 0 and start_day + timedelta(days=7) == end_day:
            return week_period(start_day - timedelta(days=7), zone)
    length = end - start
    return _period(start - length, start)


def next_monday_run(as_of, timezone_name):
    """The next Monday 9 am local run after a moment, saved in UTC."""
    zone = local_zone(timezone_name)
    at = as_utc(as_of)
    local = at.astimezone(zone)
    monday = local.date() - timedelta(days=local.date().weekday())
    due = datetime(monday.year, monday.month, monday.day, 9, 0, tzinfo=zone).astimezone(timezone.utc)
    if due > at:
        return records.time_text(due)
    next_monday = monday + timedelta(days=7)
    return records.time_text(datetime(next_monday.year, next_monday.month, next_monday.day, 9, 0, tzinfo=zone).astimezone(timezone.utc))


def local_range(period, timezone_name):
    """The first and last local calendar dates a period covers (end excluded)."""
    zone = local_zone(timezone_name)
    start, end = checked_period(period)
    return start.astimezone(zone).date(), end.astimezone(zone).date() - timedelta(days=1)


def message_key(client_id, token):
    """One owner message per client and scheduled period; long names are hashed to an allowed id."""
    key = f"report:{client_id}:{token}"
    if len(key) > 128:
        key = "report:" + hashlib.sha256(f"{client_id}:{token}".encode("utf-8")).hexdigest()[:32]
    return key
