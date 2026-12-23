"""Daily reconciliation (F37).

Sources plug in with `register_source`. Each source answers with a `source_reading` shape for the
client, run and period asked, or None when the period was not read; unknown stays null and is never
replaced by zero. An authoritative source is the system of record for outcomes; every other source
present beside it is checked against its ids, and its count is never added to the authoritative
count. `claims=True` asks for that id check even when no authoritative source is registered, so an
ad platform's claims alone are never treated as verified conversions.

A run for one period never borrows a reading from another period. Reading the same period again on a
later day compares with the earlier reading of that same period and shows any restatement as a
correction. A new process remembers no earlier reading; given the `store`, it reads the day the
scheduler (F50) stored for that same client, run and period.

Anything unresolved (a missing, uncounted or stale source, a failed read, an unmatched claim id, or
two currencies across sources) leaves `trusted` false, which freezes downstream decisions until the
measurements are verified. A source with no live reader yet raises `NotConnected`; the report says
"<name>: not connected" and gives it no total, verdict or match, and nought is never read in its place.
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import Conflict, NoClient, Records, Refusal

ID_SCHEMA, ID_FILE = validate.resolve("#/$defs/id", "common.json")
PERIOD_SCHEMA, PERIOD_FILE = validate.resolve("#/$defs/period", "common.json")
DEFAULT_STALE_AFTER = timedelta(hours=24)
_MISSING = object()
NOT_CONNECTED = "not connected"

class NotConnected(Refusal):
    """A source no live reader is connected to yet: it has no count, and its absence is not zero."""
    code = "not_connected"


def _plain(text):
    """One plain line for a gap or a correction, within the contract's 300 characters."""
    text = " ".join(str(text).split())
    return text if len(text) <= 300 else text[:297] + "..."


def _number(value):
    return "not counted" if value is None else str(value)


def _money(value):
    if value is None:
        return "not given"
    return f"{value['currency']} {value['amount_minor']} minor"


def _listed(prefix, items):
    """The prefix and as many ids as fit one plain line, with the count of the rest."""
    room = max(40, 280 - len(prefix))
    parts, used = [], 0
    for index, item in enumerate(items):
        extra = len(item) + (2 if parts else 0)
        if parts and used + extra > room:
            return prefix + ", ".join(parts) + f" and {len(items) - index} more"
        parts.append(item)
        used += extra
    return prefix + ", ".join(parts)


class Reconciler:
    """The real module behind the frozen `Reconciliation` interface."""

    def __init__(self, *, now: Optional[Callable[[], datetime]] = None,
                 stale_after: timedelta = DEFAULT_STALE_AFTER, store: Optional[Records] = None):
        if not isinstance(stale_after, timedelta) or stale_after <= timedelta(0):
            raise Refusal("stale_after must be a positive time span")
        self.now = now
        self.stale_after = stale_after
        self.store = store
        self._sources: Dict[str, Dict[str, object]] = {}
        self._last: Dict[tuple, object] = {}

    def register_source(self, name: str, read: Callable, *, authoritative: bool = False,
                        claims: bool = False) -> None:
        """Add one source. `authoritative`: the system of record for outcomes. `claims`: its ids
        claim outcomes even when no authoritative source is registered; beside an authoritative
        source every other source is checked this way anyway. No source is registered twice."""
        broken = validate.problems(name, ID_SCHEMA, ID_FILE)
        if broken:
            raise Refusal("a source name must be an opaque id: " + "; ".join(str(p) for p in broken))
        if not callable(read):
            raise Refusal("a source is registered with a read function")
        if authoritative and claims:
            raise Refusal("a source is authoritative or claims outcomes, not both")
        if name in self._sources:
            raise Conflict(f"the source {name!r} is already registered")
        self._sources[name] = {"read": read, "authoritative": bool(authoritative), "claims": bool(claims)}

    def reconcile(self, client_id: str, run_id: str, period: Dict) -> Dict:
        """One checked `reconciliation` shape for this client, run and period."""
        if not isinstance(client_id, str) or not client_id.strip():
            raise NoClient("no client is named")
        if validate.problems(client_id, ID_SCHEMA, ID_FILE):
            raise Refusal("client_id must be an opaque id")
        if validate.problems(run_id, ID_SCHEMA, ID_FILE):
            raise Refusal("run_id must be an opaque id")
        asked = self._checked_period(period)

        rows, readings, gaps, corrections, unmatched = [], {}, [], [], set()
        for name, source in self._sources.items():
            reading, error = self._read(source["read"], client_id, run_id, asked)
            readings[name] = reading
            if reading is None:
                why = (NOT_CONNECTED if error == NOT_CONNECTED else
                       f"could not be read ({error})" if error else "not reported for this period")
                gaps.append(f"{name}: {why}")
            else:
                if self._is_stale(reading["read_at"]):
                    gaps.append(f"{name}: stale import, read at {reading['read_at']}")
                if reading["total"] is None:
                    gaps.append(f"{name}: not counted")
                for repeated in sorted(self._duplicates(reading["ids"])):
                    corrections.append(f"{name}: listed {repeated} more than once; it counts once")
            rows.append({
                "name": name,
                "state": self._state(reading),
                "read_at": reading["read_at"] if reading else None,
                "total": reading["total"] if reading else None,
                "spend": copy.deepcopy(reading["spend"]) if reading else None,
                "given_by_owner": bool(reading and reading["given_by_owner"]),
            })

        authority_names = [name for name, source in self._sources.items() if source["authoritative"]]
        authority_ids = set()
        has_authority = False
        for name in authority_names:
            if readings[name] is not None:
                has_authority = True
                authority_ids.update(readings[name]["ids"])
        for name, source in self._sources.items():
            if source["authoritative"] or readings[name] is None:
                continue
            if not (source["claims"] or authority_names):
                continue
            claimed = set(readings[name]["ids"])
            if has_authority:
                unmatched.update(claimed - authority_ids)
            elif claimed:
                gaps.append(f"{name}: ids cannot be checked, no authoritative reading for this period")
                unmatched.update(claimed)

        spends = [reading["spend"] for reading in readings.values() if reading and reading["spend"]]
        currencies = sorted({spend["currency"] for spend in spends})
        if len(currencies) > 1:
            gaps.append("currencies differ across sources: " + ", ".join(currencies))

        key = (client_id, run_id, asked["start"], asked["end"])
        stored = self._stored(client_id, run_id, asked)
        for name in self._sources:
            previous = self._last.get((*key, name), stored.get(name, _MISSING))
            current = readings[name]
            lines, currency_gap = self._compare(name, previous, current)
            corrections.extend(lines)
            if currency_gap:
                gaps.append(currency_gap)
            self._last[(*key, name)] = copy.deepcopy(current)

        unmatched_ids = sorted(unmatched)
        return records.check_shape("reconciliation", {
            "period": asked,
            "sources": rows,
            "gaps": [_plain(line) for line in gaps],
            "unmatched": unmatched_ids,
            "corrections": [_plain(line) for line in corrections],
            "trusted": bool(rows) and not gaps and not unmatched_ids,
        })

    def _checked_period(self, period):
        broken = validate.problems(period, PERIOD_SCHEMA, PERIOD_FILE, "period")
        if broken:
            raise Refusal("; ".join(str(problem) for problem in broken))
        if period["start"] >= period["end"]:
            raise Refusal("the period must end after it starts")
        return {"start": period["start"], "end": period["end"]}

    def _read(self, read, client_id, run_id, period):
        try:
            reading = read(client_id, run_id, dict(period))
        except NotConnected:  # no live reader yet: said in plain words, never a count
            return None, NOT_CONNECTED
        except Exception as exc:  # a source that is down is missing; its count is never zero
            return None, type(exc).__name__
        if reading is None:
            return None, None
        return copy.deepcopy(records.check_shape("source_reading", reading)), None

    def _is_stale(self, read_at):
        if self.now is None:
            return False
        moment = datetime.fromisoformat(read_at.replace("Z", "+00:00"))
        present = self.now()
        if present.tzinfo is None:
            present = present.replace(tzinfo=timezone.utc)
        return present - moment > self.stale_after

    def _state(self, reading):
        if reading is None:
            return "missing"
        return "stale" if self._is_stale(reading["read_at"]) else "fresh"

    @staticmethod
    def _duplicates(ids):
        seen, repeated = set(), set()
        for item in ids:
            (repeated if item in seen else seen).add(item)
        return repeated

    def _stored(self, client_id, run_id, period):
        """Each source's row in the `daily_reconciliation` record of this same period; None for a source
        that was missing then."""
        kept = [] if self.store is None else self.store.find(client_id, "daily_reconciliation", run_id=run_id)
        same = [record["body"] for record in kept if record["body"].get("period") == period]
        if not same:
            return {}
        rows = records.check_shape("reconciliation", same[-1])["sources"]
        return {row["name"]: None if row["state"] == "missing" else row for row in rows}

    def _compare(self, name, previous, current):
        """Corrections when the same period is read again, and a gap for a changed currency."""
        if previous is _MISSING or (previous is None and current is None):
            return [], None
        if previous is None:
            return [f"{name}: was missing at the last check and is now reported"], None
        if current is None:
            return [f"{name}: was reported at the last check and is now missing"], None

        lines, currency_gap = [], None
        if previous["total"] != current["total"]:
            lines.append(f"{name}: total corrected from {_number(previous['total'])} to {_number(current['total'])}")
        if previous["spend"] != current["spend"]:
            lines.append(f"{name}: spend corrected from {_money(previous['spend'])} to {_money(current['spend'])}")
            before = (previous["spend"] or {}).get("currency")
            after = (current["spend"] or {}).get("currency")
            if before and after and before != after:
                currency_gap = f"{name}: spend currency changed from {before} to {after} for the same period"
        if previous["given_by_owner"] != current["given_by_owner"]:
            owner = "given by the owner" if current["given_by_owner"] else "no longer given by the owner"
            lines.append(f"{name}: spend is now {owner}")
        if "ids" not in previous:  # a stored day keeps no ids, so they are unknown and not "none"
            return lines, currency_gap
        before_ids, after_ids = set(previous["ids"]), set(current["ids"])
        added, gone = sorted(after_ids - before_ids), sorted(before_ids - after_ids)
        if added:
            lines.append(_listed(f"{name}: ids not listed before: ", added))
        if gone:
            lines.append(_listed(f"{name}: ids no longer listed: ", gone))
        return lines, currency_gap
