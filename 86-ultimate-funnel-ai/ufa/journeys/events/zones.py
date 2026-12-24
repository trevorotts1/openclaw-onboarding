"""Zones, local times and quiet hours for registration and appointment events (F29-A1).

An event has its own zone, the zone its start is spoken and shown in. A recipient has their own,
the zone their quiet hours and reminder times are judged in. The two are never mixed, and every
conversion goes through zoneinfo, so a daylight change between booking and the event resolves to
the offset that is really in force on that date.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import ledger

UTC = timezone.utc
TIME = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$")
DAY = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$")
CLOCK = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")


class ZoneError(ledger.JourneyRefused):
    """A zone, a clock time or a moment is not in the form the engine reads."""
    code = "invalid_input"


def zone(name):
    """The IANA zone `name`. A name the tz database does not know is refused."""
    if not isinstance(name, str) or not name or name != name.strip() or any(c.isspace() for c in name):
        raise ZoneError(f"{name!r} is not an IANA zone name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ZoneError(f"{name!r} is not an IANA zone name") from None


def parse_time(text):
    """An aware UTC datetime from the one time form used in every record."""
    if not isinstance(text, str) or not TIME.fullmatch(text):
        raise ZoneError(f"{text!r} is not a UTC time like 2026-12-22T14:30:00Z")
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ZoneError(f"{text!r} is not a real date and time") from None


def time_text(moment):
    """The one UTC text form, to the second."""
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise ZoneError("a moment must carry its zone")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clock_minutes(clock):
    match = CLOCK.fullmatch(clock) if isinstance(clock, str) else None
    if not match:
        raise ZoneError(f"{clock!r} is not a 24 hour clock time like 21:00")
    return int(match.group(1)) * 60 + int(match.group(2))


def check_quiet(quiet_hours):
    """A quiet-hours window as {"start": "HH:MM", "end": "HH:MM"}, or None for no quiet hours."""
    if quiet_hours is None:
        return None
    if not isinstance(quiet_hours, dict) or set(quiet_hours) != {"start", "end"}:
        raise ZoneError("quiet hours are a window with start and end, or null")
    start, end = quiet_hours["start"], quiet_hours["end"]
    if clock_minutes(start) == clock_minutes(end):
        raise ZoneError("quiet hours cannot start and end at the same minute")
    return {"start": start, "end": end}


def local_moment(text, zone_name):
    """The moment as a local datetime in `zone_name`."""
    return parse_time(text).astimezone(zone(zone_name))


def local_text(text, zone_name):
    """The moment as a local ISO time carrying the offset in force on that date."""
    return local_moment(text, zone_name).isoformat()


def local_to_utc(day, clock, zone_name):
    """The UTC text of a local wall-clock time on a local day.

    A wall time skipped by a spring-forward change resolves to the real moment it names (for example
    02:30 becomes 03:30 after the jump); a repeated fall-back hour uses its first occurrence.
    """
    if not isinstance(day, str) or not DAY.fullmatch(day):
        raise ZoneError(f"{day!r} is not a date like 2027-03-14")
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        raise ZoneError(f"{day!r} is not a real date") from None
    minutes = clock_minutes(clock)
    tz = zone(zone_name)
    naive = datetime(parsed.year, parsed.month, parsed.day, minutes // 60, minutes % 60)
    return time_text(naive.replace(tzinfo=tz, fold=0).astimezone(UTC))


def is_quiet(text, zone_name, quiet_hours):
    """Whether the moment falls inside the recipient's quiet window, judged in `zone_name`."""
    window = check_quiet(quiet_hours)
    if window is None:
        return False
    local = local_moment(text, zone_name)
    now_minutes = local.hour * 60 + local.minute
    start, end = clock_minutes(window["start"]), clock_minutes(window["end"])
    if start < end:
        return start <= now_minutes < end
    return now_minutes >= start or now_minutes < end


def _real_local(naive, tz):
    """The first real local moment at or after the wall time `naive` (skips a spring-forward gap)."""
    aware = naive.replace(tzinfo=tz, fold=0)
    for _ in range(4):
        back = aware.astimezone(UTC).astimezone(tz).replace(tzinfo=None)
        if back == naive:
            return aware
        naive = naive + timedelta(hours=1)
        aware = naive.replace(tzinfo=tz, fold=0)
    return aware


def end_of_quiet(text, zone_name, quiet_hours):
    """The next UTC moment after `text` at which quiet hours have ended in `zone_name`."""
    window = check_quiet(quiet_hours)
    if window is None:
        raise ZoneError("there are no quiet hours")
    if not is_quiet(text, zone_name, quiet_hours):
        return time_text(parse_time(text))
    tz = zone(zone_name)
    moment = parse_time(text)
    local = moment.astimezone(tz)
    end_minutes = clock_minutes(window["end"])
    day = local.date()
    if end_minutes <= local.hour * 60 + local.minute:
        day = day + timedelta(days=1)
    naive = datetime(day.year, day.month, day.day, end_minutes // 60, end_minutes % 60)
    end = _real_local(naive, tz)
    if end.astimezone(UTC) <= moment:  # compared in UTC: two local times of one zone ignore the fold
        end = end.replace(fold=1)      # the first pass of a repeated fall-back hour is already behind
    return time_text(end)
