"""F71 — engine dashboard numbers and tile requests (the app's two numbers commands).

The catalogue is fixed (docs/CONTRACT.md section 2, "Numbers"): measures visitors, sign_ups, sign_up_rate,
bookings, attendance, sales and cost_per_result; groupings funnel, audience, page_version, source,
ad_network, ad and day; filters campaign_id, source and ad_network; a period of the last 1, 7 or 30 full
UTC days, or two dates.

`tile.data` reads phase one's outcome ledger (F36), reconciliation (F37) and business metrics (F38) and
returns a checked `tile-data` payload; it calls no model and writes nothing except its read card.
`tile.request` checks a request against the catalogue and returns a checked `tile-request` payload or
refuses it with what is available; nothing is stored for a refused request.

Numbers are never computed a second way: each measure is the F38 figure of the same meaning (visitors
from F38's registrations denominator; F36's `counts` None is only the no-assignment gate). A grouped
number is F38's `compute` over the lines of that one group; a result whose visitor was assigned, or whose
later status was recorded, in another group (another day, another source) counts as it does by funnel. A value
phase one marks unknown comes back as the literal "not counted", never zero. `source` names the phase one
records read, `last_reconciled_at` is the latest reconciliation read time, and a period the ledger does
not cover (its first record, last record or reconciliation read lies outside the period) is partial.

With no campaign filter a tile reads every campaign of the client. Grouping rules, read from phase one's
records (every grouping but funnel puts a group's lines of all those campaigns in one row):
  funnel             the campaign (run_id)
  audience           the ledger line's audience_tag
  page_version       the visitor's assigned arm (A or B), joined from the assignment
  source             first_source (else latest_source), one line such as "meta:ad-1"
  ad_network         the part of the source before ":" ("meta" in "meta:ad-1")
  ad                 the part of the source after ":" ("ad-1" in "meta:ad-1")
  day                the UTC date of the line's event (assigned_at for an assignment)
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal
from ufa.measurement.metrics import BusinessMetrics
from ufa.measurement.metrics.business import _latest

MEASURES = ("visitors", "sign_ups", "sign_up_rate", "bookings", "attendance", "sales", "cost_per_result")
GROUPINGS = ("funnel", "audience", "page_version", "source", "ad_network", "ad", "day")
FILTERS = ("campaign_id", "source", "ad_network")
PERIOD_WORDS = "1, 7 or 30 full days before today (UTC), or two dates YYYY-MM-DD"
NOT_COUNTED = "not counted"

CATALOGUE = {
    "measures": {
        "visitors": {
            "name": "visitors",
            "reads": "F36 outcome ledger: assignment lines (visitors assigned in the period), counted through F38 business metrics",
            "source": "Outcome ledger (F36) assignment lines; business metrics (F38)",
        },
        "sign_ups": {
            "name": "sign_ups",
            "reads": "F36 outcome ledger: confirmed registration outcomes, read as F38 registrations",
            "source": "Outcome ledger (F36) registration outcomes; business metrics (F38)",
        },
        "sign_up_rate": {
            "name": "sign_up_rate",
            "reads": "F36 outcome ledger: confirmed registrations over assigned visitors, read from F38 registrations count and denominator",
            "source": "Outcome ledger (F36) registrations and assignments; business metrics (F38)",
        },
        "bookings": {
            "name": "bookings",
            "reads": "F36 outcome ledger: confirmed booking outcomes, read as F38 qualified_bookings",
            "source": "Outcome ledger (F36) booking outcomes; business metrics (F38)",
        },
        "attendance": {
            "name": "attendance",
            "reads": "F36 outcome ledger: attendance and booking outcomes, read as F38 show_rate",
            "source": "Outcome ledger (F36) attendance and booking outcomes; business metrics (F38)",
        },
        "sales": {
            "name": "sales",
            "reads": "F36 outcome ledger: settled sale and refund outcomes, read as F38 net_sales",
            "source": "Outcome ledger (F36) sale and refund outcomes; business metrics (F38)",
        },
        "cost_per_result": {
            "name": "cost_per_result",
            "reads": "F36 outcome ledger verified outcomes and F37 reconciliation spend, read as F38 cost_per_verified_outcome",
            "source": "Outcome ledger (F36); reconciliation (F37) spend; business metrics (F38)",
        },
    },
    "groupings": {
        "funnel": "one row for each campaign (F36 run_id)",
        "audience": "the ledger line's audience_tag",
        "page_version": "the visitor's assigned arm (A or B) from the assignment",
        "source": "first_source (else latest_source), one line such as meta:ad-1",
        "ad_network": "the part of the source before the colon",
        "ad": "the part of the source after the colon",
        "day": "the UTC date the record happened (assigned_at for an assignment)",
    },
    "filters": {
        "campaign_id": "a campaign run_id, or null for every campaign",
        "source": "one source line to keep, or null",
        "ad_network": "one ad network to keep, or null",
    },
    "periods": PERIOD_WORDS,
}

ID_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$"
TIME_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z$"
LINE_PATTERN = r"^[^\r\n]{1,300}$"
DATE_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$"

_ID = {"type": "string", "pattern": ID_PATTERN}
_TIME = {"type": "string", "pattern": TIME_PATTERN}
_LINE = {"type": "string", "pattern": LINE_PATTERN}
_DATE = {"type": "string", "pattern": DATE_PATTERN}
_NULL = {"type": "null"}
_PERIOD = {"anyOf": [
    {"type": "object", "additionalProperties": False, "required": ["kind", "days"],
     "properties": {"kind": {"enum": ["days"]}, "days": {"enum": [1, 7, 30]}}},
    {"type": "object", "additionalProperties": False, "required": ["kind", "start", "end"],
     "properties": {"kind": {"enum": ["range"]}, "start": _DATE, "end": _DATE}},
]}
_FILTER_RULES = {"campaign_id": {"anyOf": [_ID, _NULL]}, "source": {"anyOf": [_LINE, _NULL]},
                 "ad_network": {"anyOf": [_LINE, _NULL]}}
_FILTERS = {"type": "object", "additionalProperties": False, "required": list(FILTERS), "properties": _FILTER_RULES}
_TILE_QUERY = {"type": "object", "additionalProperties": False, "required": ["measure", "grouping", "period", "filters"],
               "properties": {"measure": {"enum": list(MEASURES)}, "grouping": {"enum": list(GROUPINGS)},
                              "period": _PERIOD, "filters": _FILTERS}}
_TILE_REQUEST = {"type": "object", "additionalProperties": False,
                 "required": ["title", "measure", "grouping", "period", "filters"],
                 "properties": {"title": _LINE, "measure": {"enum": list(MEASURES)},
                                "grouping": {"enum": list(GROUPINGS)}, "period": _PERIOD, "filters": _FILTERS}}
_TILE_VALUE = {"anyOf": [{"type": "number"}, {"enum": [NOT_COUNTED]}]}
_TILE_ROW = {"type": "object", "additionalProperties": False, "required": ["row_key", "row_label", "value", "comparison"],
             "properties": {"row_key": _ID, "row_label": _LINE, "value": _TILE_VALUE,
                            "comparison": {"anyOf": [_TILE_VALUE, _NULL]}}}
_TILE_DATA = {"type": "object", "additionalProperties": False,
              "required": ["request", "comparison_period", "rows", "source", "last_reconciled_at", "partial", "no_data_reason"],
              "properties": {"request": _TILE_QUERY, "comparison_period": {"anyOf": [_PERIOD, _NULL]},
                             "rows": {"type": "array", "items": _TILE_ROW}, "source": _LINE,
                             "last_reconciled_at": {"anyOf": [_TIME, _NULL]}, "partial": {"type": "boolean"},
                             "no_data_reason": {"anyOf": [_LINE, _NULL]}}}
_ORIGIN = {"type": "object", "additionalProperties": False, "required": ["door"],
           "properties": {"door": {"enum": ["chat", "app", "claude-nine", "schedule"]},
                          "ref": {"type": "string", "pattern": r"^[^\s]{1,200}$"}}}
_APP_CARD = {
    "type": "object", "additionalProperties": False,
    "required": ["schema_version", "client_id", "workspace_id", "location_id", "run_id", "event_id",
                 "occurred_at", "event_type", "card_kind", "record", "title", "state", "pictures", "content",
                 "next_actions"],
    "properties": {
        "schema_version": {"enum": [records.SCHEMA_VERSION]}, "client_id": _ID, "workspace_id": _ID,
        "location_id": _ID, "run_id": _ID, "event_id": _ID, "occurred_at": _TIME, "event_type": {"enum": ["card"]},
        "card_kind": {"enum": ["tile_data", "tile_request"]},
        "record": {"type": "object", "additionalProperties": False, "required": ["kind", "id"],
                   "properties": {"kind": {"enum": ["campaign"]}, "id": _ID}},
        "title": _LINE, "state": {"enum": ["done"]}, "pictures": {"type": "array", "items": {"type": "object"}},
        "content": {"type": "object"}, "next_actions": {"type": "array", "items": {"type": "object"}},
        "origin": _ORIGIN,
    },
}

# The dispatcher checks inputs against these before handle runs. tile.request's schema keeps measure,
# grouping, period and filters loose enough that handle can refuse an out-of-catalogue name with the list
# of what is available (F71-A3) instead of raising a bare contract error.
INPUT_SCHEMAS = {
    "tile.data": _TILE_QUERY,
    "tile.request": {"type": "object", "additionalProperties": False,
                     "required": ["title", "measure", "grouping", "period", "filters"],
                     "properties": {"title": _LINE, "measure": {"type": "string"}, "grouping": {"type": "string"},
                                    "period": {"type": "object"}, "filters": {"type": "object"}}},
}
AVAILABLE_TEXT = {
    "measures": "Available measures: " + ", ".join(MEASURES),
    "groupings": "Available groupings: " + ", ".join(GROUPINGS),
    "filters": "Available filters: campaign_id (an id or null), source (a line or null), ad_network (a line or null)",
    "periods": "Available periods: " + PERIOD_WORDS,
}


def _line(text, limit=300):
    text = str(text).replace("\r", " ").replace("\n", " ")
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def _moment(text):
    if not isinstance(text, str) or not re.fullmatch(TIME_PATTERN, text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _date(text, where="period"):
    if not isinstance(text, str) or not re.fullmatch(DATE_PATTERN, text):
        raise records.ContractError(where, [validate.Problem(where, "bad_form", "a date is YYYY-MM-DD")])
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise records.ContractError(where, [validate.Problem(where, "bad_form", f"{text!r} is not a real date")]) from None


def _resolve_period(period, now):
    """(the UTC {start, end} the period covers (start included, end excluded))."""
    if period["kind"] == "days":
        # The last N full UTC days, as the daily import and weekly report count: today is not included.
        end = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start = end - timedelta(days=period["days"])
        return {"start": records.time_text(start), "end": records.time_text(end)}
    start_day, end_day = _date(period["start"]), _date(period["end"])
    if start_day > end_day:
        raise records.ContractError("period", [validate.Problem("period", "not_allowed", "a date range starts on or before it ends")])
    start = datetime(start_day.year, start_day.month, start_day.day, tzinfo=timezone.utc)
    end = datetime(end_day.year, end_day.month, end_day.day, tzinfo=timezone.utc) + timedelta(days=1)
    return {"start": records.time_text(start), "end": records.time_text(end)}


def _comparison_period(period, utc):
    """(the period before in the request's own shape, the UTC window it covers)."""
    if period["kind"] == "days":
        days = period["days"]
        start = _moment(utc["start"]) - timedelta(days=days)
        return {"kind": "days", "days": days}, {"start": records.time_text(start), "end": utc["start"]}
    start, end = _moment(utc["start"]), _moment(utc["end"])
    length = end - start
    return ({"kind": "range", "start": (start - length).date().isoformat(),
             "end": (end - length - timedelta(days=1)).date().isoformat()},
            {"start": records.time_text(start - length), "end": utc["start"]})


def _same_window(first, second):
    return isinstance(first, dict) and first.get("start") == second.get("start") and first.get("end") == second.get("end")


def _in_period(line, period):
    moment = (line["assigned_at"] or line["event_at"]) if line["record_type"] == "assignment" else line["event_at"]
    return period["start"] <= moment < period["end"]


def _source_of(line):
    return line.get("first_source") or line.get("latest_source")


def _network_of(line):
    source = _source_of(line)
    if not source:
        return None
    return source.split(":", 1)[0] if ":" in source else source


def _ad_of(line):
    source = _source_of(line)
    if not source or ":" not in source:
        return None
    return source.split(":", 1)[1] or None


def _day_of(line):
    moment = (line["assigned_at"] or line["event_at"]) if line["record_type"] == "assignment" else line["event_at"]
    return moment[:10]


def _row_key(prefix, raw):
    text = str(raw)
    safe = re.sub(r"[^A-Za-z0-9_.:-]", "_", text)[:100]
    if safe != text or not safe:
        safe = (safe or "unknown") + "-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{safe}"


def _digest(*parts):
    return hashlib.sha256(records.canonical(list(parts)).encode("utf-8")).hexdigest()[:32]


def _in_run(line, run_id):
    """A copy of the line that counts under one run_id; its delivery, visitor and result stay those of their own campaign."""
    own = {key: line[key] and _digest(line["run_id"], line[key])
           for key in ("provider_key", "unit_id", "outcome_key")}
    return {**line, **own, "run_id": run_id}


def _first_assignment_arms(lines):
    """{(experiment_id, unit_id): arm} of each visitor's first assignment, as F38 orders them."""
    ordered = sorted((x for x in lines if x["record_type"] == "assignment"),
                     key=lambda x: (x["assigned_at"] or x["event_at"], x["arrived_at"], x["record_id"]))
    arms = {}
    for line in ordered:
        arms.setdefault((line.get("experiment_id"), line.get("unit_id")), line.get("arm"))
    return arms


def _group_of(line, grouping, arm_map):
    """(key, label, row_key prefix) of one ledger line under a grouping."""
    if grouping == "audience":
        raw = line.get("audience_tag")
        return (raw or "unknown"), (raw or "Unknown audience"), "audience"
    if grouping == "page_version":
        arm = line.get("arm")
        if line["record_type"] != "assignment":
            joined = arm_map.get((line.get("experiment_id"), line.get("unit_id")))
            if joined:
                arm = joined
        label = f"Version {arm}" if arm in ("A", "B") else "Unknown version"
        return (arm or "unknown"), label, "page_version"
    if grouping == "source":
        raw = _source_of(line)
        return (raw or "unknown"), (raw or "Unknown source"), "source"
    if grouping == "ad_network":
        raw = _network_of(line)
        return (raw or "unknown"), (raw or "Unknown network"), "ad_network"
    if grouping == "ad":
        raw = _ad_of(line)
        return (raw or "unknown"), (raw or "Unknown ad"), "ad"
    if grouping == "day":
        raw = _day_of(line)
        return raw, raw, "day"
    raise Refusal(f"there is no grouping {grouping!r}")


def _assignment_recorded(client_id, location_id, run_id, lines, period):
    """F36's counts is None (not counted) when no assignment line was recorded in the period."""
    return any(line["record_type"] == "assignment" and _in_period(line, period) for line in lines)


def _number_or_not_counted(value):
    return NOT_COUNTED if value is None else value


def _stale_reason(reconciliation):
    """Why the ledger is stale, or None when it is fresh or has no reconciliation."""
    if not reconciliation:
        return None
    rows = [row for row in reconciliation.get("sources", []) if row["state"] != "missing"]
    if not rows or any(row["state"] == "fresh" for row in rows):
        return None
    names = ", ".join(f"{row['name']} read at {row['read_at']}" for row in rows)
    return f"the ledger is stale ({names})"


def _latest_read_at(reconciliations, more=()):
    times = [row["read_at"] for recon in reconciliations if recon for row in recon.get("sources", []) if row["read_at"]]
    times.extend(more)
    return max(times) if times else None


def _check_tile_request(payload):
    found = validate.problems(payload, _TILE_REQUEST, "F64")
    if found:
        raise records.ContractError("tile-request", found)
    return payload


def _check_tile_data(payload):
    found = validate.problems(payload, _TILE_DATA, "F64")
    keys = [row["row_key"] for row in payload.get("rows", []) if isinstance(row, dict)]
    if len(set(keys)) != len(keys):
        found.append(validate.Problem("rows", "repeated", "row keys are unique"))
    if not payload.get("rows") and not payload.get("no_data_reason"):
        found.append(validate.Problem("no_data_reason", "missing", "an empty tile says why it has no data"))
    if found:
        raise records.ContractError("tile-data", found)
    return payload


class DashboardTiles:
    """F71: the app's `tile.data` and `tile.request` commands over phase one's F36, F37 and F38."""

    module = "tiles"
    ACTIONS = ("tile.data", "tile.request")
    INPUTS = INPUT_SCHEMAS

    def __init__(self, outcomes, reconciliation=None, *, store=None, location_id=None, now=None):
        self.outcomes, self.reconciliation, self.store = outcomes, reconciliation, store
        self.location_id, self.now = location_id, now
        self.metrics = BusinessMetrics(outcomes, reconciliation, store=store, location_id=location_id, now=now)

    def register(self, dispatcher):
        """Declare the two commands to F66's registry; neither needs a model."""
        for action in self.ACTIONS:
            dispatcher.register(action, self.INPUTS[action], self.handle, no_model=True)

    # ---- the one door for commands ------------------------------------------------------------------------
    def handle(self, command):
        records.check("command", command)
        action = command["action"]
        if action not in self.ACTIONS:
            return records.result_for(command, "refused", "This is not something this part can do.", self._at(),
                                      failure_code="unsupported", recovery_action="Ask for it in another way.")
        try:
            if action == "tile.request":
                return self._run_request(command)
            broken = validate.problems(command["inputs"], self.INPUTS[action], "F64", "inputs")
            if broken:
                raise records.ContractError("command", broken)
            return self._run_data(command)
        except (NoClient, NotAvailable, Refusal) as exc:
            code = getattr(exc, "code", "invalid_input")
            if code not in ("invalid_input", "stale_revision", "conflict", "not_authorized", "unavailable"):
                code = "invalid_input"
            return self._refused(command, code, str(exc))

    def _refused(self, command, code, message, *, recovery="Check the request against the catalogue and ask again.",
                 details=None):
        return records.result_for(command, "refused", _line(message), self._at(), failure_code=code, retry="never",
                                  recovery_action=_line(recovery), details=details or {})

    # ---- tile.request -------------------------------------------------------------------------------------
    def _run_request(self, command):
        inputs = command["inputs"]
        broken = validate.problems(inputs, self.INPUTS["tile.request"], "F64", "inputs")
        if broken:
            raise records.ContractError("command", broken)
        problems = []
        if inputs["measure"] not in MEASURES:
            problems.append((f"measure {inputs['measure']!r} is not in the catalogue", "measures"))
        if inputs["grouping"] not in GROUPINGS:
            problems.append((f"grouping {inputs['grouping']!r} is not in the catalogue", "groupings"))
        filters = inputs["filters"]
        unknown = sorted(key for key in filters if key not in FILTERS)
        missing = [key for key in FILTERS if key not in filters]
        if unknown or missing:
            parts = []
            if unknown:
                parts.append("filter " + ", ".join(repr(key) for key in unknown) + " is not in the catalogue")
            if missing:
                parts.append("filters are missing " + ", ".join(missing))
            problems.append(("; ".join(parts), "filters"))
        else:
            for key in FILTERS:
                if validate.problems(filters[key], _FILTER_RULES[key], "F64", f"filters.{key}"):
                    problems.append((f"filter {key} is not in the form the catalogue offers", "filters"))
                    break
        period = inputs["period"]
        period_broken = validate.problems(period, _PERIOD, "F64", "period")
        if not period_broken and period.get("kind") == "range":
            try:
                if _date(period["start"]) > _date(period["end"]):
                    period_broken = [validate.Problem("period", "not_allowed", "start is after end")]
            except records.ContractError as exc:
                period_broken = list(exc.problems)
        if period_broken:
            problems.append(("period is not one the catalogue offers", "periods"))
        if problems:
            texts = [text for text, _kind in problems]
            kinds = list(dict.fromkeys(kind for _text, kind in problems))
            parts = ["Not a tile request in the catalogue: " + "; ".join(texts) + "."]
            for kind in kinds:
                candidate = " ".join(parts + [AVAILABLE_TEXT[kind]])
                if len(candidate) <= 300:
                    parts.append(AVAILABLE_TEXT[kind])
                else:
                    parts.append("See details.available for the full list of what is available.")
                    break
            available = {"measures": list(MEASURES), "groupings": list(GROUPINGS), "filters": list(FILTERS),
                         "periods": PERIOD_WORDS}
            return self._refused(command, "invalid_input", " ".join(parts),
                                 recovery=f"Ask for one of the available {', '.join(kinds)}.",
                                 details={"problems": texts, "available": available})
        payload = {"title": inputs["title"], "measure": inputs["measure"], "grouping": inputs["grouping"],
                   "period": copy.deepcopy(inputs["period"]), "filters": copy.deepcopy(inputs["filters"])}
        _check_tile_request(payload)
        self._emit_app_card(command, "tile_request", payload, f"Tile request: {payload['title']}")
        return records.result_for(command, "done", _line(f"Tile request checked: {payload['title']}"), self._at(),
                                  details=copy.deepcopy(payload),
                                  object_refs=[{"kind": "campaign", "id": command["run_id"]}])

    # ---- tile.data ----------------------------------------------------------------------------------------
    def _run_data(self, command):
        client_id, run_id = command["client_id"], command["run_id"]
        inputs = command["inputs"]
        measure, grouping, filters = inputs["measure"], inputs["grouping"], inputs["filters"]
        utc_period = _resolve_period(inputs["period"], self._now())
        comparison_shape, utc_comparison = _comparison_period(inputs["period"], utc_period)
        request = {"measure": measure, "grouping": grouping, "period": copy.deepcopy(inputs["period"]),
                   "filters": copy.deepcopy(filters)}
        source = CATALOGUE["measures"][measure]["source"]
        runs = self._runs(client_id, run_id, filters["campaign_id"])
        stored_reads = {run: self._stored_reads(client_id, run) for run in runs}
        cons = {run: self._reconcile(client_id, run, utc_period) for run in runs}
        last_reconciled_at = _latest_read_at(cons.values(), [t for times in stored_reads.values() for t in times])

        def done(rows, reason, partial):
            payload = {"request": request, "comparison_period": comparison_shape, "rows": rows, "source": source,
                       "last_reconciled_at": last_reconciled_at, "partial": bool(partial), "no_data_reason": reason}
            _check_tile_data(payload)
            self._emit_app_card(command, "tile_data", payload, f"Tile data: {measure} by {grouping}")
            message = reason if not rows else f"Tile data: {measure} by {grouping}, {len(rows)} rows."
            return records.result_for(command, "done", _line(message), self._at(), details=copy.deepcopy(payload),
                                      object_refs=[{"kind": "campaign", "id": run_id}])

        locations, live = {}, {}
        for run in runs:
            location = self._location(client_id, run)
            locations[run] = location
            if location is None:
                continue
            lines = self.outcomes.lines(client_id, location, run) or []
            live[run] = [line for line in lines if line["environment"] == "live"]
        if any(locations[run] is None for run in runs) and not live:
            return done([], "no data: the location is not known for this campaign", True)
        available = [run for run in runs if live.get(run)]
        if not available:
            return done([], "no data: the outcome ledger is empty for this campaign", True)

        stale = {}
        for run in available:
            reason = _stale_reason(cons.get(run))
            if reason:
                stale[run] = reason
        if len(stale) == len(available):
            return done([], _line("no data: " + next(iter(stale.values()))), True)
        fresh = [run for run in available if run not in stale]

        def kept(line):
            if filters["source"] is not None and _source_of(line) != filters["source"]:
                return False
            if filters["ad_network"] is not None and _network_of(line) != filters["ad_network"]:
                return False
            return True

        filtered = {run: [line for line in live[run] if kept(line)] for run in fresh}
        if not any(filtered.values()):
            reason = ("no data: no live ledger records match the filters" if filters["source"] is not None
                      or filters["ad_network"] is not None else "no data: the outcome ledger is empty for this campaign")
            return done([], reason, True)

        starts, ends = [], []
        for run in fresh:
            for line in live[run]:
                starts.append(line["event_at"])
                ends.extend((line["event_at"], line["arrived_at"]))
            for row in (cons.get(run) or {}).get("sources", []):
                if row["read_at"]:
                    ends.append(row["read_at"])
            ends.extend(stored_reads.get(run, []))
        mismatch = any(cons.get(run) and not _same_window(cons[run]["period"], utc_period) for run in fresh)
        partial = bool(stale) or utc_period["start"] < min(starts) or utc_period["end"] > max(ends) or mismatch

        cost_allowed = grouping == "funnel" and filters["source"] is None and filters["ad_network"] is None
        comparison_recons = {run: None for run in runs}
        if measure == "cost_per_result" and cost_allowed:
            comparison_recons = {run: self._reconcile(client_id, run, utc_comparison) for run in runs}

        current = self._rows(client_id, fresh, filtered, utc_period, cons, grouping, measure, locations, cost_allowed)
        comparison_rows = self._rows(client_id, fresh, filtered, utc_comparison, comparison_recons, grouping, measure,
                                     locations, cost_allowed)
        comparison_map = {row["_raw"]: row["value"] for row in comparison_rows}
        length_days = (_moment(utc_period["end"]) - _moment(utc_period["start"])).days
        rows = []
        for row in current:
            raw = row["_raw"]
            if grouping == "day":
                raw = (date.fromisoformat(raw) - timedelta(days=length_days)).isoformat()
            rows.append({"row_key": row["row_key"], "row_label": row["row_label"], "value": row["value"],
                         "comparison": comparison_map.get(raw)})
        if not rows:
            return done([], "no data: the ledger has no live records in this period", partial)
        return done(rows, None, partial)

    def _rows(self, client_id, runs, lines_by_run, period, reconciliations, grouping, measure, locations, cost_allowed):
        rows = []
        if grouping == "funnel":
            for run in runs:
                lines, location = lines_by_run.get(run, []), locations.get(run)
                if not any(_in_period(line, period) for line in lines):
                    continue
                figures = self._figures(client_id, run, period, lines, reconciliations.get(run), location)
                value = self._value(measure, figures, grouping, lines, client_id, run, location, period, cost_allowed)
                rows.append({"row_key": _row_key("funnel", run), "row_label": self._funnel_label(client_id, run),
                             "_raw": run, "value": value})
            return rows
        # One row a group over all the campaigns read; spend belongs to a campaign, so it is never read here.
        run, location = runs[0], locations.get(runs[0])
        lines = [_in_run(line, run) for each in runs for line in lines_by_run.get(each, [])]
        arm_map, latest = _first_assignment_arms(lines), _latest(lines)
        groups, order = {}, []
        for line in lines:
            raw, label, prefix = _group_of(line, grouping, arm_map)
            if raw not in groups:
                groups[raw] = []
                order.append((raw, label, prefix))
            groups[raw].append(line)
        for raw, label, prefix in order:
            group_lines = groups[raw]
            if not any(_in_period(line, period) for line in group_lines):
                continue
            # F38 sees one group only: leave out what a later status replaced in any group, and take the experiment
            # off a result whose visitor was assigned in another group, or F38 would call it unattributed.
            here = _first_assignment_arms(group_lines)
            elsewhere = arm_map.keys() - here.keys()
            group_lines = [{**line, "experiment_id": None} if (line["experiment_id"], line["unit_id"]) in elsewhere else line
                           for line in group_lines if line["outcome_key"] is None or latest[line["outcome_key"]] is line]
            figures = self._figures(client_id, run, period, group_lines, None, location)
            value = self._value(measure, figures, grouping, group_lines, client_id, run, location, period, cost_allowed)
            rows.append({"row_key": _row_key(prefix, raw), "row_label": _line(label), "_raw": raw, "value": value})
        if grouping == "day":
            rows.sort(key=lambda row: row["_raw"])
        return rows

    def _figures(self, client_id, run_id, period, lines, reconciliation, location):
        found = self.metrics.compute(client_id, run_id, period, lines, reconciliation, location_id=location)
        return {figure["name"]: figure for figure in found}

    def _value(self, measure, figures, grouping, lines, client_id, run_id, location, period, cost_allowed):
        if measure == "visitors":
            if not _assignment_recorded(client_id, location, run_id, lines, period):
                return NOT_COUNTED
            return _number_or_not_counted(figures.get("registrations", {}).get("denominator"))
        if measure == "cost_per_result" and not cost_allowed:
            return NOT_COUNTED
        if measure == "sign_ups":
            return _number_or_not_counted(figures.get("registrations", {}).get("value"))
        if measure == "sign_up_rate":
            registrations = figures.get("registrations")
            if not registrations or registrations.get("value") is None or not registrations.get("denominator"):
                return NOT_COUNTED
            return registrations["value"] / registrations["denominator"]
        if measure == "bookings":
            return _number_or_not_counted(figures.get("qualified_bookings", {}).get("value"))
        if measure == "attendance":
            return _number_or_not_counted(figures.get("show_rate", {}).get("value"))
        if measure == "sales":
            return _number_or_not_counted(figures.get("net_sales", {}).get("value"))
        if measure == "cost_per_result":
            return _number_or_not_counted(figures.get("cost_per_verified_outcome", {}).get("value"))
        return NOT_COUNTED

    # ---- reading phase one's records ----------------------------------------------------------------------
    def _runs(self, client_id, run_id, campaign_id):
        if campaign_id is not None:
            return [campaign_id]
        if self.store is not None:
            try:
                campaigns = self.store.find(client_id, "campaign") or []
            except NotAvailable:
                campaigns = []
            found = list(dict.fromkeys(item["run_id"] for item in campaigns
                                       if isinstance(item, dict) and item.get("run_id")))
            if found:
                return found
        return [run_id]

    def _location(self, client_id, run_id):
        if self.store is not None:
            campaign = self.store.get(client_id, "campaign", run_id)
            if campaign and campaign.get("location_id"):
                return campaign["location_id"]
        return self.location_id

    def _funnel_label(self, client_id, run_id):
        if self.store is not None:
            campaign = self.store.get(client_id, "campaign", run_id)
            name = campaign.get("offer_name") if campaign else None
            if isinstance(name, str) and name.strip():
                return _line(name)
        return _line(run_id)

    def _reconcile(self, client_id, run_id, period):
        if self.reconciliation is None:
            return None
        found = self.reconciliation.reconcile(client_id, run_id, dict(period))
        return None if found is None else records.check_shape("reconciliation", found)

    def _stored_reads(self, client_id, run_id):
        """The read_at of every source in this run's stored daily reconciliations (the scheduler's import)."""
        if self.store is None:
            return []
        try:
            stored = self.store.find(client_id, "daily_reconciliation", run_id=run_id) or []
        except NotAvailable:
            return []
        times = []
        for record in stored:
            body = record.get("body") if isinstance(record, dict) else None
            for row in (body or {}).get("sources", []) if isinstance(body, dict) else []:
                if isinstance(row, dict) and row.get("read_at"):
                    times.append(row["read_at"])
        return times

    # ---- the app's read cards (docs/CONTRACT.md section 4) -------------------------------------------------
    def _emit_app_card(self, command, card_kind, payload, title):
        event = {
            "schema_version": records.SCHEMA_VERSION, **{key: command[key] for key in records.SCOPE},
            "occurred_at": self._at(), "event_type": "card", "card_kind": card_kind,
            "record": {"kind": "campaign", "id": command["run_id"]}, "title": _line(title), "state": "done",
            "pictures": [], "content": copy.deepcopy(payload), "next_actions": [],
        }
        if "origin" in command:
            event["origin"] = copy.deepcopy(command["origin"])
        event["event_id"] = f"card:{_digest(event)}"  # of the whole card, so the same content a moment later is a new card
        problems = validate.problems(event, _APP_CARD, "F64")
        if problems:
            raise ValueError(f"{card_kind}: " + "; ".join(map(str, problems)))
        if self.store is None:
            return None
        return self.store.emit(event)

    # ---- the clock ------------------------------------------------------------------------------------------
    def _now(self):
        moment = self.now() if callable(self.now) else self.now
        if moment is None:
            return datetime.now(timezone.utc)
        if isinstance(moment, str):
            parsed = _moment(moment)
            if parsed is None:
                raise Refusal("the clock did not give a UTC time")
            return parsed
        if getattr(moment, "tzinfo", None) is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc)

    def _at(self):
        return records.time_text(self._now())
