"""Business metrics: the figures of one period, each with its count and what it was divided by.

The module sits behind the frozen `Metrics` interface (`figures(client_id, run_id, period)`) and
reads the outcome ledger of F36 and the reconciliation of F37. Every figure is the frozen `figure`
shape: name, value, count, denominator, currency, source and note.

Meanings used here, so every number can be checked:

* `spend`: integer minor units by currency. A proven read of the ad account (F02, reconciled by
  F37) is used when it is fresh and for the same period. With no proven read, the owner's figure
  is used, stored as "given by the owner" with the date it was given and the period it covers.
  With neither, spend is unknown and cost figures read "spend unknown", never zero.
* `registrations` and `qualified_bookings`: confirmed results in the period over the visitors
  assigned in it. A qualified booking is a confirmed booking.
* `show_rate`: attended divided by qualified bookings (or, when the run has no booking outcomes,
  confirmed registrations: the worked report's 28 attendees of 42 registrations). Missing
  attendance status is shown separately and is never counted as a no-show; when attendance is
  unknown for every booking the rate is null, never zero.
* `cohort_verified_outcomes`: the verified results (registration, booking, sale) of visitors
  assigned in the period, all they did since. It is labelled incomplete while the 7-day outcome
  window is open, and delayed results are counted.
* `cost_per_verified_outcome`: spend in integer minor units over attributed verified outcomes
  (registration, booking or sale, one per business outcome key). With no verified outcome the
  value is null and the note reads "No confirmed results yet."; the division is never by zero.
  Spend shared by versions A and B is used once for both and never split per arm.
* `net_sales`: attributed settled sales less recorded refunds, in minor units. A partial refund
  keeps its own amount; missing payment values keep net sales unknown.
* `return_on_ad_spend`: attributed net sales divided by aligned spend, only in one currency and
  for the same period. Unknown stays unknown.
* `unattributed_outcomes`: confirmed outcomes with no page or no matching assignment, kept
  visible and kept out of cost and return on ad spend.

Duplicate orders, callbacks and deliveries count once. A reconciliation for another date window
is never used as this period's spend.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

OWNER_SPEND_KIND = "owner_spend"
OUTCOME_WINDOW_DAYS = 7

CONFIRMED = ("confirmed", "attended")
REFUND_STATUSES = ("confirmed", "attended", "refunded")
VERIFIED_KINDS = ("registration", "booking", "sale")
TIME = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]Z")
CURRENCY = re.compile(r"[A-Z]{3}")


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _moment(text):
    if not isinstance(text, str) or not TIME.fullmatch(text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _period(period):
    if not isinstance(period, dict) or set(period) != {"start", "end"}:
        raise records.ContractError("period", ["a period is an object with start and end"])
    start, end = _moment(period.get("start")), _moment(period.get("end"))
    if start is None or end is None or start >= end:
        raise records.ContractError("period", ["a period is two UTC times, start before end (start included, end not included)"])
    return {"start": period["start"], "end": period["end"]}


def _same_window(first, second):
    return isinstance(first, dict) and first.get("start") == second.get("start") and first.get("end") == second.get("end")


def _window(period):
    return f"{period['start']} to {period['end']}"


def _line(text):
    return str(text).replace("\r", " ").replace("\n", " ")[:300]


def _note(*parts):
    text = "; ".join(str(part) for part in parts if part)
    return _line(text) if text else None


def _money(value, kind="money", where="spend"):
    if not (isinstance(value, dict) and set(value) == {"amount_minor", "currency"}
            and isinstance(value["amount_minor"], int) and not isinstance(value["amount_minor"], bool)
            and value["amount_minor"] >= 0
            and isinstance(value["currency"], str) and CURRENCY.fullmatch(value["currency"])):
        raise records.ContractError(kind, [f"{where} is an integer amount in minor units with a three-letter currency"])
    return value


def _within(period, moment_text):
    return period["start"] <= moment_text < period["end"]


def _unique(lines):
    """One row per record id and one per provider delivery, so a repeated callback counts once."""
    seen_ids, seen_deliveries, kept = set(), set(), []
    for line in lines:
        record_id = line.get("record_id")
        delivery = (line.get("event_source"), line.get("provider_key")) if line.get("provider_key") else None
        if record_id in seen_ids or (delivery and delivery in seen_deliveries):
            continue
        seen_ids.add(record_id)
        if delivery:
            seen_deliveries.add(delivery)
        kept.append(line)
    return kept


def _latest(lines):
    """The latest line for each business outcome key, by event time, then arrival, then order."""
    latest = {}
    for index, line in enumerate(lines):
        key = line.get("outcome_key")
        if key is None:
            continue
        rank = (line["event_at"], line["arrived_at"], index)
        if key not in latest or rank >= latest[key][0]:
            latest[key] = (rank, line)
    return {key: found[1] for key, found in latest.items()}


def _assignments(lines):
    """The first assignment of each experiment and visitor, and every assigned key."""
    ordered = sorted((x for x in lines if x["record_type"] == "assignment"),
                     key=lambda x: (x["assigned_at"] or x["event_at"], x["arrived_at"], x["record_id"]))
    first, keys = [], set()
    for line in ordered:
        key = (line["experiment_id"], line["unit_id"])
        if key not in keys:
            keys.add(key)
            first.append(line)
    return first, keys


def _joined(line, assignment_keys):
    """Whether an outcome joins to a page or, in a test, to the visitor's assignment."""
    if line.get("page_key") is None:
        return False
    experiment, unit = line.get("experiment_id"), line.get("unit_id")
    if experiment and unit and (experiment, unit) not in assignment_keys:
        return False
    return True


def _sum_values(lines):
    amounts, currencies, missing = {}, set(), 0
    for line in lines:
        value = line.get("value")
        if value is None:
            missing += 1
            continue
        currencies.add(value["currency"])
        amounts[value["currency"]] = amounts.get(value["currency"], 0) + value["amount_minor"]
    return amounts, currencies, missing


def _money_total(rows):
    currencies = sorted({row["spend"]["currency"] for row in rows})
    if len(currencies) > 1:
        return None, None, f"spend is in more than one currency ({', '.join(currencies)}); not added"
    return sum(row["spend"]["amount_minor"] for row in rows), currencies[0], None


def _owner_spend_body(record):
    body = record.get("body") if isinstance(record, dict) else None
    if not isinstance(record, dict) or record.get("kind") != OWNER_SPEND_KIND or not isinstance(body, dict) \
            or set(body) != {"period", "spend", "given_at", "given_by"}:
        raise records.ContractError("owner_spend", ["a stored owner spend has period, spend, given_at and given_by"])
    if body["given_by"] != "owner":
        raise records.ContractError("owner_spend", ["an owner spend is given by the owner"])
    if _moment(body["given_at"]) is None:
        raise records.ContractError("owner_spend", ["given_at is a UTC time"])
    return {"period": _period(body["period"]), "spend": _money(body["spend"], "owner_spend"),
            "given_at": body["given_at"], "given_by": "owner"}


def _figure(name, value, count, denominator, currency, source, note):
    return records.check_shape("figure", {
        "name": name, "value": value, "count": count, "denominator": denominator,
        "currency": currency, "source": source, "note": note})


class BusinessMetrics:
    """The real `metrics` interface: the figures of one period for one client's campaign."""

    def __init__(self, outcomes, reconciliation, *, store=None, location_id=None, now=None):
        self.outcomes = outcomes
        self.reconciliation = reconciliation
        self.store = store
        self.location_id = location_id
        self.now = now

    # ---- the frozen question --------------------------------------------------------------------------
    def figures(self, client_id, run_id, period):
        """The `figure` shapes of one period, or None when nothing is known for this client and run."""
        client_id = _named(client_id)
        period = _period(period)
        if not isinstance(run_id, str) or not run_id.strip():
            return None
        location_id = self._location(client_id, run_id)
        if not location_id:
            return None
        lines = self.outcomes.lines(client_id, location_id, run_id)
        if lines is None:
            return None
        reconciliation = self.reconciliation.reconcile(client_id, run_id, period) if self.reconciliation is not None else None
        return self.compute(client_id, run_id, period, lines, reconciliation, location_id=location_id)

    # ---- owner-given spend ----------------------------------------------------------------------------
    def record_owner_spend(self, client_id, run_id, period, spend, *, given_at=None):
        """Keep the owner's spend for a period as a stored record of kind `owner_spend`."""
        client_id = _named(client_id)
        period = _period(period)
        spend = _money(spend, "owner_spend")
        given = given_at if given_at is not None else self._now_text()
        if _moment(given) is None:
            raise records.ContractError("owner_spend", ["given_at is a UTC time, or give the module a clock"])
        if self.store is None:
            raise NotAvailable("no store is given to keep the owner's spend in")
        campaign = self.store.get(client_id, "campaign", run_id)
        if not campaign:
            raise Refusal(f"there is no campaign {run_id!r} for this client")
        body = {"period": period, "spend": spend, "given_at": given, "given_by": "owner"}
        digest = hashlib.sha256(records.canonical([run_id, period, spend["currency"]]).encode("utf-8")).hexdigest()[:32]
        record_id = f"owner-spend:{digest}"
        existing = [row for row in self.store.find(client_id, OWNER_SPEND_KIND, run_id=run_id)
                    if row["record_id"] == record_id]
        if existing and existing[-1]["body"] == body:
            return existing[-1]
        revision = existing[-1]["revision"] + 1 if existing else 1
        record = records.new("stored_record", client_id=client_id, workspace_id=campaign["workspace_id"],
                             location_id=campaign["location_id"], run_id=run_id, kind=OWNER_SPEND_KIND,
                             record_id=record_id, revision=revision, body=body)
        return self.store.put(OWNER_SPEND_KIND, record)

    # ---- the calculation --------------------------------------------------------------------------------
    def compute(self, client_id, run_id, period, lines, reconciliation=None, *, location_id=None):
        """Every figure of one period from already-read outcome lines and reconciliation."""
        client_id = _named(client_id)
        period = _period(period)
        if not isinstance(lines, (list, tuple)):
            raise records.ContractError("assignment_outcome", ["a list of outcome lines is required"])
        checked = [line for line in (records.check("assignment_outcome", line) for line in lines)
                   if line["client_id"] == client_id and line["run_id"] == run_id]
        if reconciliation is not None:
            reconciliation = records.check_shape("reconciliation", reconciliation)

        live = [line for line in _unique(checked) if line["environment"] == "live"]
        assignments, assignment_keys = _assignments(live)
        assigned = [row for row in assignments if _within(period, row["assigned_at"] or row["event_at"])]
        assigned_count = len(assigned)
        cohort_units = {(row["experiment_id"], row["unit_id"]) for row in assigned}

        latest_all = _latest(live)
        period_latest = {key: line for key, line in latest_all.items() if _within(period, line["event_at"])}
        confirmed_period = [line for line in period_latest.values() if line["status"] in CONFIRMED]

        registrations = [line for line in confirmed_period if line["outcome_kind"] == "registration"]
        bookings = [line for line in confirmed_period if line["outcome_kind"] == "booking"]

        attendance = {}
        for line in period_latest.values():
            if line["outcome_kind"] == "attendance" and line["unit_id"]:
                key = (line["experiment_id"], line["unit_id"])
                old = attendance.get(key)
                if old is None or (line["event_at"], line["arrived_at"], line["outcome_key"]) >= \
                        (old["event_at"], old["arrived_at"], old["outcome_key"]):
                    attendance[key] = line
        # Show rate uses qualified bookings when the run has them; otherwise the confirmed
        # registrations are the bookings to attend (the worked report's 28 attendees of 42).
        booked = bookings if bookings else registrations
        if bookings:
            booked_name = "qualified bookings"
        elif registrations:
            booked_name = "confirmed registrations (no booking outcomes in run)"
        else:
            booked_name = "qualified bookings or confirmed registrations"
        attended = missed = 0
        for line in booked:
            key = (line["experiment_id"], line["unit_id"])
            status = attendance[key]["status"] if key in attendance else ("attended" if line["status"] == "attended" else "unknown")
            if status in CONFIRMED:
                attended += 1
            elif status == "missed":
                missed += 1
        known_attendance = attended + missed
        booked_count = len(booked)
        missing_attendance = booked_count - known_attendance

        sales = [line for line in confirmed_period if line["outcome_kind"] == "sale"]
        attributed_sales = [line for line in sales if _joined(line, assignment_keys)]
        unattributed_sales = [line for line in sales if not _joined(line, assignment_keys)]
        refunds = [line for line in period_latest.values()
                   if line["outcome_kind"] == "refund" and line["status"] in REFUND_STATUSES]
        unattributed = [line for line in confirmed_period if not _joined(line, assignment_keys)]
        verified = [line for line in confirmed_period
                    if line["outcome_kind"] in VERIFIED_KINDS and _joined(line, assignment_keys)]
        verified_count = len(verified)

        cohort_confirmed = [line for line in latest_all.values()
                            if line["status"] in CONFIRMED and (line["experiment_id"], line["unit_id"]) in cohort_units]
        cohort_verified = [line for line in cohort_confirmed if line["outcome_kind"] in VERIFIED_KINDS]
        delayed_keys = {line["outcome_key"] for line in cohort_confirmed
                        if line["event_at"] >= period["end"] or line["arrived_at"] >= period["end"]}
        delayed_keys |= {line["outcome_key"] for line in confirmed_period if line["arrived_at"] >= period["end"]}
        delayed_count = len(delayed_keys)

        arms = {line.get("arm") for line in live if line.get("arm") in ("A", "B")}
        shared_label = "spend shared across versions A and B; not split per arm" if {"A", "B"} <= arms else None

        spend = self._resolve_spend(client_id, run_id, period, reconciliation, location_id)
        spend_known = spend["known"]
        spend_source = spend["label"]
        untrusted = spend.get("untrusted")
        spend_minor = spend["amount_minor"] if spend_known else None
        spend_currency = spend["currency"] if spend_known else None

        now_text = self._now_text()
        closes = _moment(period["end"]) + timedelta(days=OUTCOME_WINDOW_DAYS)
        closes_text = closes.strftime("%Y-%m-%dT%H:%M:%SZ")
        if assigned_count == 0:
            completeness = "no assigned cohort in period"
        elif now_text is None:
            completeness = f"cohort completeness not checked (no clock); {OUTCOME_WINDOW_DAYS}-day outcome window"
        elif _moment(now_text) < closes:
            completeness = f"incomplete cohort: {OUTCOME_WINDOW_DAYS}-day outcome window closes {closes_text}"
        else:
            completeness = f"cohort complete: {OUTCOME_WINDOW_DAYS}-day outcome window closed {closes_text}"
        delayed_label = f"delayed outcomes: {delayed_count} after period end"
        short_delayed = f"delayed outcomes: {delayed_count} after period end" if delayed_count else None
        unattributed_note = f"unattributed outcomes kept visible: {len(unattributed)}" if unattributed else None

        figures = []

        spend_note = (_note("integer minor units by currency", "not a rate (denominator: none)", shared_label, untrusted)
                      if spend_known else _note("spend unknown", "denominator: none", spend["reason"]))
        figures.append(_figure("spend", spend_minor, spend_minor, None, spend_currency, spend_source, spend_note))

        figures.append(_figure(
            "registrations", len(registrations), len(registrations), assigned_count, None, "outcome ledger (F36)",
            _note("confirmed registrations in period", f"denominator: {assigned_count} visitors assigned in period",
                  completeness, short_delayed, unattributed_note)))

        figures.append(_figure(
            "qualified_bookings", len(bookings), len(bookings), assigned_count, None, "outcome ledger (F36)",
            _note("qualified bookings: confirmed bookings in period", f"denominator: {assigned_count} visitors assigned in period",
                  completeness, short_delayed, unattributed_note)))

        if booked_count == 0:
            show_value = None
            show_note = _note(f"not counted: no {booked_name} (divide by zero avoided)",
                              f"denominator: 0 {booked_name}", completeness, short_delayed)
        elif known_attendance == 0:
            show_value = None
            show_note = _note(f"not counted: attendance is unknown for all {booked_count} {booked_name}; not counted as a no-show",
                              f"denominator: {booked_count} {booked_name}",
                              f"missing attendance status: {missing_attendance} {booked_name}", completeness, short_delayed)
        else:
            show_value = attended / booked_count
            show_note = _note(f"attended divided by {booked_name}",
                              f"denominator: {booked_count} {booked_name}",
                              f"observed attendance: {attended} attended, {missed} missed",
                              f"missing attendance status: {missing_attendance} {booked_name}, not counted as a no-show" if missing_attendance else None,
                              completeness, short_delayed)
        figures.append(_figure("show_rate", show_value, attended, booked_count, None, "outcome ledger (F36)", show_note))

        figures.append(_figure(
            "cohort_verified_outcomes", len(cohort_verified), len(cohort_verified), assigned_count, None,
            "outcome ledger (F36) cohort",
            _note(completeness, delayed_label,
                  "verified results of visitors assigned in period (registration, booking, sale)",
                  f"denominator: {assigned_count} visitors assigned in period")))

        if spend_known:
            if verified_count:
                cost_value = spend_minor / verified_count
                cost_count, cost_den, cost_currency = spend_minor, verified_count, spend_currency
                cost_note = _note(f"spend minor units divided by attributed verified outcomes; denominator: {verified_count} verified outcomes",
                                  "verified kinds: registration, booking, sale", unattributed_note, shared_label, untrusted, short_delayed)
            else:
                cost_value, cost_count, cost_den, cost_currency = None, spend_minor, 0, spend_currency
                cost_note = _note("No confirmed results yet." if not unattributed else "No attributed confirmed results yet; unattributed outcomes kept separate",
                                  "denominator: 0 attributed verified outcomes (divide by zero avoided)",
                                  unattributed_note, shared_label, untrusted, short_delayed)
        else:
            cost_value, cost_count, cost_den, cost_currency = None, None, verified_count, None
            cost_note = _note("spend unknown", spend["reason"], f"denominator: {verified_count} verified outcomes",
                              "No confirmed results yet." if verified_count == 0 else None, unattributed_note, short_delayed)
        figures.append(_figure("cost_per_verified_outcome", cost_value, cost_count, cost_den, cost_currency,
                               spend_source, cost_note))

        sale_amounts, sale_currencies, sale_missing = _sum_values(attributed_sales)
        refund_amounts, refund_currencies, refund_missing = _sum_values(refunds)
        currencies = sorted(sale_currencies | refund_currencies)
        net_known, net_reason = True, None
        if sale_missing or refund_missing:
            net_known = False
            net_reason = (f"{sale_missing + refund_missing} sale or refund records have no value; "
                          "missing payment data means net sales unknown")
        elif len(currencies) > 1:
            net_known = False
            net_reason = f"net sales are in more than one currency ({', '.join(currencies)}); not added"
        if net_known:
            net_currency = currencies[0] if currencies else None
            gross = sale_amounts.get(net_currency, 0) if net_currency else 0
            refunded = refund_amounts.get(net_currency, 0) if net_currency else 0
            net_amount = gross - refunded
            net_figure = _figure(
                "net_sales", net_amount, len(attributed_sales), None, net_currency, "outcome ledger (F36)",
                _note(f"settled sales {gross} minor units less recorded refunds {refunded} = {net_amount} minor units",
                      "partial refunds kept as their own amount", "denominator: not a rate (money total, minor units)",
                      f"sales counted: {len(attributed_sales)}, refunds counted: {len(refunds)}",
                      f"unattributed sales kept visible: {len(unattributed_sales)}" if unattributed_sales else None))
        else:
            net_amount, net_currency = None, None
            net_figure = _figure(
                "net_sales", None, None, None, None, "outcome ledger (F36)",
                _note("net sales unknown", "denominator: not a rate (money total, minor units)", net_reason,
                      f"unattributed sales kept visible: {len(unattributed_sales)}" if unattributed_sales else None))
        figures.append(net_figure)

        net_count = net_amount if net_known and net_amount >= 0 else None      # a count is never below nought
        roas_source = _line(f"{spend_source}; outcome ledger (F36)")
        roas_extra = _note(shared_label, untrusted, short_delayed)
        if not spend_known:
            roas = _figure("return_on_ad_spend", None, net_count, None, None, spend_source,
                           _note("spend unknown", spend["reason"], "denominator: spend unknown",
                                 "net sales unknown" if not net_known else None, roas_extra))
        elif not net_known:
            roas = _figure("return_on_ad_spend", None, None, spend_minor, None, spend_source,
                           _note("net sales unknown", net_reason, f"spend minor units: {spend_minor}", roas_extra))
        elif spend_minor == 0:
            roas = _figure("return_on_ad_spend", None, net_count, 0, None, spend_source,
                           _note("spend is zero; return on ad spend cannot be divided (divide by zero avoided)", roas_extra))
        elif net_currency and spend_currency and net_currency != spend_currency:
            roas = _figure("return_on_ad_spend", None, net_count, spend_minor, None, spend_source,
                           _note(f"net sales currency {net_currency} differs from spend currency {spend_currency}; not compared", roas_extra))
        elif not attributed_sales and not refunds:
            roas = _figure("return_on_ad_spend", None, net_count, spend_minor, None, roas_source,
                           _note("No confirmed results yet.",
                                 "attributed net sales minor units divided by aligned spend minor units; denominator: spend minor units",
                                 f"refunds recorded: {len(refunds)}" if refunds else None, roas_extra))
        else:
            roas = _figure("return_on_ad_spend", net_amount / spend_minor, net_count, spend_minor, None, roas_source,
                           _note("attributed net sales minor units divided by aligned spend minor units (revenue per ad dollar)",
                                 "net sales negative after refunds" if net_amount < 0 else None, roas_extra))
        figures.append(roas)

        figures.append(_figure(
            "unattributed_outcomes", len(unattributed), len(unattributed), len(confirmed_period), None,
            "outcome ledger (F36)",
            _note("missing join: confirmed outcomes with no page or no matching assignment; kept visible",
                  f"kinds: {', '.join(sorted({x['outcome_kind'] for x in unattributed}))}" if unattributed else None,
                  "excluded from cost and return on ad spend")))
        return figures

    def _resolve_spend(self, client_id, run_id, period, reconciliation, location_id=None):
        mismatch, rows, untrusted = None, [], None
        if reconciliation is not None:
            if not reconciliation.get("trusted", False):
                gaps = reconciliation.get("gaps") or []
                untrusted = "reconciliation not trusted" + (": " + ", ".join(gaps) if gaps else "")
            if _same_window(reconciliation.get("period"), period):
                rows = reconciliation.get("sources", [])
            else:
                mismatch = (f"reconciliation is for {_window(reconciliation['period'])}, not {_window(period)} "
                            "(not comparable date window)")
        proven = [row for row in rows if not row["given_by_owner"] and row["state"] == "fresh" and row["spend"] is not None]
        if proven:
            amount, currency, problem = _money_total(proven)
            if currency:
                names = "+".join(dict.fromkeys(str(row["name"]) for row in proven))
                dates = ", ".join(dict.fromkeys(str(row["read_at"] or "unknown date") for row in proven))
                return {"known": True, "amount_minor": amount, "currency": currency,
                        "label": _line(f"proven read: {names} at {dates} for {_window(period)}"),
                        "reason": None, "untrusted": untrusted}
            return {"known": False, "amount_minor": None, "currency": None, "label": "spend in more than one currency",
                    "reason": problem, "untrusted": untrusted}
        owner_rows = [row for row in rows if row["given_by_owner"] and row["state"] == "fresh" and row["spend"] is not None]
        if owner_rows:
            amount, currency, problem = _money_total(owner_rows)
            if currency:
                dates = ", ".join(dict.fromkeys(str(row["read_at"] or "unknown date") for row in owner_rows))
                return {"known": True, "amount_minor": amount, "currency": currency,
                        "label": _line(f"given by the owner at {dates} for {_window(period)}"),
                        "reason": None, "untrusted": untrusted}
            return {"known": False, "amount_minor": None, "currency": None, "label": "spend in more than one currency",
                    "reason": problem, "untrusted": untrusted}
        stored = self._stored_owner_spend(client_id, run_id, period, location_id)
        if stored["known"]:
            stored["untrusted"] = untrusted
            return stored
        stale = any(row["state"] == "stale" and row["spend"] is not None for row in rows)
        if mismatch:
            return {"known": False, "amount_minor": None, "currency": None, "label": "spend not comparable",
                    "reason": mismatch, "untrusted": untrusted}
        if stale:
            return {"known": False, "amount_minor": None, "currency": None, "label": "spend source is stale",
                    "reason": "the only spend source is stale; spend unknown", "untrusted": untrusted}
        if stored["reason"]:
            return {"known": False, "amount_minor": None, "currency": None, "label": stored["label"],
                    "reason": stored["reason"], "untrusted": untrusted}
        return {"known": False, "amount_minor": None, "currency": None, "label": "nobody has given the spend",
                "reason": None, "untrusted": untrusted}

    def _stored_owner_spend(self, client_id, run_id, period, location_id=None):
        unknown = {"known": False, "amount_minor": None, "currency": None,
                   "label": "nobody has given the spend", "reason": None}
        if self.store is None:
            return unknown
        try:
            stored = self.store.find(client_id, OWNER_SPEND_KIND, run_id=run_id) or []
        except NotAvailable:
            return {**unknown, "reason": "the spend store is unavailable"}
        matched, other = [], False
        for record in stored:
            if location_id and record.get("location_id") != location_id:
                continue
            body = _owner_spend_body(record)
            if not _same_window(body["period"], period):
                other = True
                continue
            matched.append(body)
        if not matched:
            if other:
                return {**unknown, "reason": "owner-given spend is for another period (not comparable date window)"}
            return unknown
        by_currency = {}
        for body in matched:
            currency = body["spend"]["currency"]
            old = by_currency.get(currency)
            if old is None or (body["given_at"], body["spend"]["amount_minor"]) >= (old["given_at"], old["spend"]["amount_minor"]):
                by_currency[currency] = body
        currencies = sorted(by_currency)
        if len(currencies) > 1:
            return {**unknown, "label": "spend in more than one currency",
                    "reason": f"given by the owner in more than one currency ({', '.join(currencies)}); not added"}
        body = by_currency[currencies[0]]
        return {"known": True, "amount_minor": body["spend"]["amount_minor"], "currency": body["spend"]["currency"],
                "label": _line(f"given by the owner at {body['given_at']} for {_window(period)}"), "reason": None}

    # ---- helpers ----------------------------------------------------------------------------------------
    def _location(self, client_id, run_id):
        if self.location_id:
            return self.location_id
        if self.store is not None:
            campaign = self.store.get(client_id, "campaign", run_id)
            if campaign:
                return campaign.get("location_id")
        return None

    def _now_text(self):
        moment = self.now() if callable(self.now) else self.now
        if moment is None:
            return None
        if isinstance(moment, str):
            return moment if _moment(moment) else None
        if getattr(moment, "tzinfo", None) is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return records.time_text(moment)
