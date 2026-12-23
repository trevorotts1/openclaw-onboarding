"""When things are due. A rule is {"every_minutes": n}, or a local time in the client's own zone:
{"tz": zone, "at": "HH:MM"} with an optional "weekday". Every slot is a UTC datetime, worked out from
the zone's own rules, so a change to summer time moves the UTC moment and never the local hour. A local
time the clocks skip, or show twice, gives exactly one slot that day.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY = timedelta(days=1)


def zone(name):
    try:
        return ZoneInfo(name)
    except (LookupError, OSError, ValueError):  # not known, or a folder of zones and not a zone
        raise Refusal(f"{name!r} is not a time zone this machine knows") from None


def parse(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _local(day, at, tz):
    return datetime.combine(day, time.fromisoformat(at), tz).astimezone(timezone.utc)


def next_slot(after, *, every_minutes=None, tz=None, at=None, weekday=None):
    """The first slot later than `after`."""
    if every_minutes:
        step = every_minutes * 60
        return datetime.fromtimestamp((int(after.timestamp()) // step + 1) * step, timezone.utc)
    day = after.astimezone(tz).date() - DAY
    while weekday not in (None, WEEKDAYS[day.weekday()]) or _local(day, at, tz) <= after:
        day += DAY
    return _local(day, at, tz)


def due_slots(first, now, **rule):
    """Every slot from `first`, the stored due time, up to now."""
    slots = []
    while first <= now:
        slots.append(first)
        first = next_slot(first, **rule)
    return slots


def _days(start, end, tz):
    """From the first local midnight to the last, start included and end not, as a contract period."""
    return {"start": records.time_text(_local(start, "00:00", tz)), "end": records.time_text(_local(end, "00:00", tz))}


def day_before(slot, tz):
    """The local day before the slot's, and its period."""
    day = slot.astimezone(tz).date()
    return day - DAY, _days(day - DAY, day, tz)


def report_periods(slot, tz):
    """The last full Monday to Sunday and, in the month's first report, the last calendar month or else None."""
    day = slot.astimezone(tz).date()
    monday = day - timedelta(days=day.weekday())
    month = day.replace(day=1)
    return (_days(monday - timedelta(days=7), monday, tz),
            _days((month - DAY).replace(day=1), month, tz) if day.day <= 7 else None)
