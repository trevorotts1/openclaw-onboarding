"""Readable figures, combined across a client's campaigns and compared with the period before (F48).

Every value keeps what it was divided by and where it came from. A missing value stays missing:
it is never read as nought, and two currencies are never added together.
"""
from __future__ import annotations

import copy

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import Refusal

LABELS = {
    "registrations": "registrations",
    "matched_registrations": "matched registrations",
    "qualified_bookings": "qualified bookings",
    "bookings": "bookings",
    "attendees": "attendees",
    "attended": "attendees",
    "attendance_rate": "attendance",
    "show_rate": "show rate",
    "sales": "sales",
    "purchases": "purchases",
    "refunds": "refunds",
    "net_sales": "recorded net sales",
    "revenue": "recorded net sales",
    "spend": "spend",
    "ad_spend": "ad spend",
    "cost_per_registration": "per registration",
    "cost_per_attendee": "per attendee",
    "cost_per_booking": "per booking",
    "cost_per_verified_outcome": "per verified outcome",
    "roas": "back per ad dollar",
    "return_on_ad_spend": "back per ad dollar",
    "visits": "visits",
    "sign_ups": "sign-ups",
    "test_status": "test status",
    "lessons": "lessons",
    "next_test": "next test",
    "budget_request": "budget request",
}
MONEY = ("spend", "ad_spend", "net_sales", "revenue", "sales_value", "recorded_net_sales")


def clean(text, limit=300):
    """One plain line of at most `limit` characters, as the record schemas demand."""
    text = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def label(name):
    return LABELS.get(name, name.replace("_", " "))


def format_of(figure):
    """How one figure reads: cost, roas, percent, money, int or number."""
    name = figure["name"]
    if name in ("roas", "return_on_ad_spend"):
        return "roas"
    if name.startswith("cost_per") or name in ("cost", "cost_per_outcome"):
        return "cost"
    if name in MONEY or (figure.get("currency") and "per" not in name and "rate" not in name):
        return "money"
    if name.endswith("_rate") or "rate" in name.split("_") or name in ("roas_percent",):
        return "percent"
    if isinstance(figure.get("value"), float) and not float(figure["value"]).is_integer():
        return "number"
    return "int"


def _money_text(amount, currency):
    currency = currency or "USD"
    symbol = {"USD": "$", "CAD": "$", "AUD": "$", "GBP": "£", "EUR": "€"}.get(currency)
    rounded = round(float(amount), 2)
    body = str(int(rounded)) if abs(rounded - round(rounded)) < 1e-9 else f"{rounded:.2f}"
    return f"{symbol}{body}" if symbol else f"{currency} {body}"


def _short(value):
    text = f"{float(value):.1f}"
    return text[:-2] if text.endswith(".0") else text


def _percent_points(figure):
    value, count, denominator = figure.get("value"), figure.get("count"), figure.get("denominator")
    if count is not None and denominator:
        if abs(float(value)) <= 1.0 and abs(float(value) - count / denominator) < 0.01:
            return count / denominator * 100
    return float(value)


def value_text(figure, currency):
    """The bare value with its unit, for comparing with the period before."""
    fmt, value = format_of(figure), figure.get("value")
    if value is None:
        return None
    cur = figure.get("currency") or currency
    if fmt == "percent":
        return f"{_short(_percent_points(figure))}%"
    if fmt in ("cost", "roas", "money"):
        return _money_text(value, cur)
    if fmt == "int" and float(value).is_integer():
        return str(int(value))
    return _short(value) if fmt == "number" else str(value)


def figure_line(figure, currency):
    """One figure in plain words, with its denominator where it adds meaning."""
    fmt, value, name = format_of(figure), figure.get("value"), figure["name"]
    label_text = label(name)
    if value is None:
        note = clean(figure.get("note") or "").strip()
        return f"{label_text}: {note or 'not counted'}"
    cur = figure.get("currency") or currency
    count, denominator = figure.get("count"), figure.get("denominator")
    if fmt == "percent":
        text = f"{_short(_percent_points(figure))}% {label_text}"
        if count is not None and denominator:
            text += f" ({count} of {denominator})"
        return text
    if fmt == "cost":
        return f"{_money_text(value, cur)} {label_text}"
    if fmt == "roas":
        return f"{_money_text(value, cur)} {label_text} so far"
    if fmt == "money":
        return f"{_money_text(value, cur)} {label_text}"
    if fmt == "int" and float(value).is_integer():
        text = f"{int(value)} {label_text}"
        if denominator is not None and denominator != value:
            text += f" (out of {denominator})"
        return text
    return f"{_short(value)} {label_text}"


def comparison_text(figure, previous, currency):
    """How this figure stands against the period before; a missing baseline never becomes nought."""
    if previous is None or previous.get("value") is None:
        return "no baseline to compare"
    if figure.get("value") is None:
        return None
    fmt = format_of(figure)
    cur, prev_cur = figure.get("currency") or currency, previous.get("currency") or currency
    if fmt in ("money", "cost", "roas") and cur != prev_cur:
        return f"not compared: the currency changed from {prev_cur} to {cur}"
    delta = float(_percent_points(figure) if fmt == "percent" else figure["value"]) - \
        float(_percent_points(previous) if fmt == "percent" else previous["value"])
    before = value_text(previous, prev_cur)
    tolerance = 0.05 if fmt == "percent" else 0.005 if fmt in ("money", "cost", "roas") else 1e-9
    if abs(delta) < tolerance:
        return f"unchanged from {before}"
    if fmt in ("money", "cost", "roas"):
        shown = _money_text(abs(delta), cur)
    elif fmt == "percent":
        shown = f"{_short(abs(delta))} points"
    elif fmt == "int":
        shown = str(abs(int(round(delta))))
    else:
        shown = _short(abs(delta))
    word = "up" if delta > 0 else "down"
    return f"{word} from {before} ({shown})"


def _merge_sources(figures):
    sources = []
    for figure in figures:
        for part in str(figure["source"]).split("; "):
            if part and part not in sources:
                sources.append(part)
    return clean("; ".join(sources))


def _merge_notes(figures):
    notes = []
    for figure in figures:
        note = (figure.get("note") or "").strip()
        if note and note not in notes:
            notes.append(note)
    return clean("; ".join(notes)) if notes else clean(f"combined from {len(figures)} campaigns")


def _currencies(figures):
    return {figure.get("currency") for figure in figures if figure.get("currency")}


def _sum_or_none(values):
    values = list(values)
    return None if any(value is None for value in values) else sum(values)


def merge(name, figures):
    """One figure for the client from the same figure of each of the client's campaigns."""
    figures = [copy.deepcopy(figure) for figure in figures]
    if len(figures) == 1:
        return figures[0]
    currencies = _currencies(figures)
    if len(currencies) > 1:
        raise Refusal(f"figures named {name!r} are in different currencies and are never added together")
    combined_currency = next(iter(currencies), None)
    fmt = format_of(figures[0])
    base = {
        "name": name,
        "value": None,
        "count": _sum_or_none(figure.get("count") for figure in figures),
        "denominator": _sum_or_none(figure.get("denominator") for figure in figures),
        "currency": combined_currency,
        "source": _merge_sources(figures),
        "note": _merge_notes(figures),
    }
    values = [figure.get("value") for figure in figures]
    if any(value is None for value in values):
        base["count"] = None if fmt in ("cost", "roas", "percent") else base["count"]
        return records.check_shape("figure", base)
    if fmt in ("int", "money"):
        total = sum(values)
        base["value"] = int(total) if fmt == "int" and float(total).is_integer() else round(float(total), 6)
        return records.check_shape("figure", base)
    denominators = [figure.get("denominator") for figure in figures]
    if any(denominator is None for denominator in denominators):
        base["note"] = clean(_merge_notes(figures) + "; not combined: no denominator on every campaign")
        return records.check_shape("figure", base)
    total_denominator = sum(denominators)
    if total_denominator <= 0:
        base["note"] = clean(_merge_notes(figures) + "; no outcomes yet")
        return records.check_shape("figure", base)
    if fmt == "percent":
        counts = [figure.get("count") for figure in figures]
        if all(count is not None for count in counts):
            base["count"] = sum(counts)
            base["value"] = round(sum(counts) / total_denominator * 100, 4)
        else:
            base["value"] = round(sum(_percent_points(figure) * figure["denominator"] for figure in figures) / total_denominator, 4)
    else:  # cost and return on ad spend keep the same numerator per unit of the denominator
        base["value"] = round(sum(float(figure["value"]) * figure["denominator"] for figure in figures) / total_denominator, 4)
        if fmt == "cost":
            base["count"] = None
    return records.check_shape("figure", base)


def combine(entries):
    """[(campaign run id, figure)] in order, merged by name and kept in first-seen order."""
    order, gathered = [], {}
    for _, figure in entries:
        records.check_shape("figure", figure)
        name = figure["name"]
        if name not in gathered:
            gathered[name] = []
            order.append(name)
        gathered[name].append(figure)
    return [merge(name, gathered[name]) for name in order]


def derive(metrics, currency):
    """Add the worked report's per-result costs from spend and the counts, when metrics did not carry them.

    The worked report asks for cost per registration and cost per attendee; BusinessMetrics (F38) gives
    spend, registrations and the show rate. Dividing spend by each count is arithmetic on its figures.
    """
    by_name = {figure["name"]: figure for figure in metrics}
    result = list(metrics)

    def count_of(*names):
        for name in names:
            figure = by_name.get(name)
            if figure is None:
                continue
            if figure.get("count") is not None:
                return figure["count"]
            if name in ("attendees", "attended") and figure.get("value") is not None:
                return figure["value"]
            if figure.get("value") is not None and figure.get("denominator"):
                rate = figure["value"] * 100 if abs(figure["value"]) <= 1 else figure["value"]
                return round(rate / 100 * figure["denominator"])
        return None

    def add(name, value, count, denominator, source_parts, note):
        if name in by_name:
            return
        added = records.check_shape("figure", {
            "name": name, "value": value, "count": count, "denominator": denominator,
            "currency": currency if name.startswith("cost_per") else None,
            "source": clean("; ".join(source_parts)), "note": clean(note)})
        result.append(added)
        by_name[name] = added

    spend = by_name.get("spend")
    spend_value = spend.get("value") if spend else None
    registrations = count_of("registrations")
    attendees = count_of("show_rate", "attendees", "attended")
    if spend is not None and "cost_per_registration" not in by_name and registrations is not None:
        if spend_value is not None and registrations > 0:
            add("cost_per_registration", round(spend_value / registrations, 4), None, registrations,
                [spend["source"], by_name["registrations"]["source"]],
                f"calculated from spend divided by {registrations} registrations")
        elif registrations == 0:
            add("cost_per_registration", None, None, 0, [spend["source"]], "no outcomes yet")
    if spend is not None and "cost_per_attendee" not in by_name and attendees is not None:
        attendance_source = (by_name.get("show_rate") or by_name.get("attendees") or {}).get("source", "attendance")
        if spend_value is not None and attendees > 0:
            add("cost_per_attendee", round(spend_value / attendees, 4), None, attendees,
                [spend["source"], attendance_source], f"calculated from spend divided by {attendees} attendees")
        elif attendees == 0:
            add("cost_per_attendee", None, None, 0, [spend["source"]], "no outcomes yet")
    if "show_rate" not in by_name and "attendance_rate" not in by_name and registrations and attendees is not None:
        sources = [by_name["registrations"]["source"]]
        if by_name.get("attendees"):
            sources.append(by_name["attendees"]["source"])
        add("attendance_rate", round(attendees / registrations * 100, 4), attendees, registrations,
            sources, "calculated from attendees divided by registrations")
    return result
