"""Readable figures, combined across a client's campaigns and compared with the period before (F48).

The conventions are those of the business metrics (F38): money and every cost is in the currency's
smallest unit, a rate is a share from 0 to 1, and a rate, a cost or a return is its count divided by
its denominator. A missing value stays missing: it is never read as nought, and two currencies are
never added together.
"""
from __future__ import annotations

import copy

from ufa.core.contracts import records

LABELS = {
    "attendance_rate": "attendance",
    "net_sales": "recorded net sales",
    "cost_per_registration": "per registration",
    "cost_per_attendee": "per person who attended",
    "cost_per_verified_outcome": "per confirmed result",
    "cohort_verified_outcomes": "confirmed results from this period's visitors",
    "unattributed_outcomes": "results with no known source",
    "return_on_ad_spend": "back per ad dollar",
}
MONEY = ("spend", "net_sales")
RETURN = "return_on_ad_spend"
OWNER_GIVEN = "given by the owner"
SYMBOLS = {"USD": "$", "GBP": "£", "EUR": "€"}
# How many decimals the smallest unit stands for; every other currency has two.
DECIMALS = {**dict.fromkeys(("BIF", "CLP", "DJF", "GNF", "ISK", "JPY", "KMF", "KRW", "PYG", "RWF", "UGX", "UYI", "VND",
                             "VUV", "XAF", "XOF", "XPF"), 0),
            **dict.fromkeys(("BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"), 3)}


def clean(text, limit=300):
    """One plain line of at most `limit` characters, as the record schemas demand."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def label(name):
    return LABELS.get(name, name.replace("_", " "))


def format_of(figure):
    """How one figure reads: return, cost, money, percent or number."""
    name = figure["name"]
    if name == RETURN:
        return "return"
    if name.startswith("cost_per_"):
        return "cost"
    if name.endswith("_rate"):
        return "percent"
    return "money" if name in MONEY or figure.get("currency") else "number"


def _short(value):
    return f"{float(value):.1f}".removesuffix(".0")


def _money_text(amount, currency):
    """An amount in whole currency; with no currency named, none is made up."""
    text = f"{abs(amount):.2f}".removesuffix(".00")
    sign = "-" if amount < 0 and text != "0" else ""
    if currency in SYMBOLS:
        return f"{sign}{SYMBOLS[currency]}{text}"
    return f"{sign}{currency} {text}" if currency else f"{sign}{text}"


def _shown(value, fmt, currency):
    if fmt == "percent":
        return f"{_short(value * 100)}%"
    if fmt == "return":
        return _money_text(value, currency)
    if fmt in ("money", "cost"):
        return _money_text(value / 10 ** DECIMALS.get(currency, 2), currency)
    return _short(value)


def value_text(figure, currency):
    """The bare value with its unit, or None when it is not known."""
    if figure is None or figure["value"] is None:
        return None
    return _shown(figure["value"], format_of(figure), figure["currency"] or currency)


def why_not(figure):
    """Why a figure has no value, in the first words of its own note."""
    return clean((figure["note"] or "not counted").split(";")[0]).rstrip(".")


def cannot_divide(figure):
    """There is no value because there is nothing to divide yet, though every total is known."""
    return figure["value"] is None and figure["count"] is not None and (
        figure["denominator"] == 0 or (figure["name"] == RETURN and figure["count"] == 0 and figure["denominator"] is not None))


def figure_line(figure, currency):
    """One figure in plain words, with what it was divided by and whose spend it rests on."""
    name, fmt = label(figure["name"]), format_of(figure)
    if figure["value"] is None:
        return f"{name}: {why_not(figure)}"
    text = f"{value_text(figure, currency)} {name}"
    count, denominator = figure["count"], figure["denominator"]
    if fmt == "percent" and count is not None and denominator:
        text += f" ({count} of {denominator})"
    elif fmt == "number" and denominator is not None:
        text += f" (out of {denominator})"
    elif fmt == "return":
        text += " so far"
    if fmt != "number" and OWNER_GIVEN in figure["source"]:
        text += f" (spend {OWNER_GIVEN})"
    return text


def comparison_text(figure, previous, currency):
    """How this figure stands against the period before; a missing baseline never becomes nought."""
    if figure["value"] is None:
        return None
    if previous is None or previous["value"] is None:
        return "no baseline to compare"
    fmt, now_in, before_in = format_of(figure), figure["currency"] or currency, previous["currency"] or currency
    if fmt in ("money", "cost", "return") and now_in != before_in:
        return f"not compared: the currency changed from {before_in} to {now_in}"
    now, before = value_text(figure, currency), value_text(previous, currency)
    if now == before:
        return f"unchanged from {before}"
    change = figure["value"] - previous["value"]
    shown = f"{_short(abs(change) * 100)} points" if fmt == "percent" else _shown(abs(change), fmt, now_in)
    return f"{'up' if change > 0 else 'down'} from {before} ({shown})"


def _joined(parts):
    return clean("; ".join(dict.fromkeys(part for part in parts if part)))


def _sum(values):
    values = list(values)
    return None if any(value is None for value in values) else sum(values)


def _numerator(figure):
    """What a rate, a cost or a return divides, or None when that is not known."""
    if figure["value"] is None:
        return figure["count"] if cannot_divide(figure) else None
    if figure["count"] is not None:
        return figure["count"]
    return None if figure["denominator"] is None else figure["value"] * figure["denominator"]


def merge(figures):
    """One figure for the client from the same figure of each of the client's campaigns."""
    if len(figures) == 1:
        return copy.deepcopy(figures[0])
    currencies = sorted({figure["currency"] for figure in figures if figure["currency"]})
    note = f"combined from {len(figures)} campaigns"
    merged = {"name": figures[0]["name"], "value": None, "count": None, "denominator": _sum(f["denominator"] for f in figures),
              "currency": currencies[0] if len(currencies) == 1 else None, "source": _joined(f["source"] for f in figures), "note": note}
    unknown = [figure for figure in figures if figure["value"] is None and not cannot_divide(figure)]
    if len(currencies) > 1:
        merged["note"] = f"in more than one currency ({', '.join(currencies)}), so not added; {note}"
    elif unknown:
        merged["note"] = _joined([*(why_not(figure) for figure in unknown), note])
    elif format_of(figures[0]) in ("number", "money"):
        merged.update(value=_sum(f["value"] for f in figures), count=_sum(f["count"] for f in figures))
    else:
        numerator, denominator = _sum(_numerator(f) for f in figures), merged["denominator"]
        if numerator is None or denominator is None:
            merged["note"] = f"not combined: a campaign does not say what it was divided by; {note}"
        else:
            merged["count"] = numerator if isinstance(numerator, int) and numerator >= 0 else None
            if denominator == 0 or (merged["name"] == RETURN and all(f["value"] is None for f in figures)):
                merged["note"] = f"no confirmed results yet; {note}"
            else:
                merged["value"] = numerator / denominator
    return records.check_shape("figure", merged)


def combine(figures):
    """Every campaign's figures, merged by name and kept in first-seen order."""
    gathered = {}
    for figure in figures:
        gathered.setdefault(figure["name"], []).append(records.check_shape("figure", figure))
    return [merge(same) for same in gathered.values()]


def derive(figures):
    """The figures and, where spend and people are given, the cost of each registration and attendee.

    Unknown attendance is not nobody: a show rate with no value gives no cost per attendee.
    """
    by_name = {figure["name"]: figure for figure in figures}
    spend, found = by_name.get("spend"), list(figures)
    for name, people in (("cost_per_registration", by_name.get("registrations")),
                         ("cost_per_attendee", by_name.get("show_rate"))):
        if name in by_name or spend is None or people is None or people["count"] is None:
            continue
        if people["value"] is None and not cannot_divide(people):
            continue
        cost = {"name": name, "value": None, "count": None, "denominator": people["count"], "currency": spend["currency"],
                "source": spend["source"], "note": why_not(spend)}
        if spend["value"] is not None:
            cost.update(count=spend["value"], note="no confirmed results yet")
            if people["count"]:
                cost.update(value=spend["value"] / people["count"], note=f"spend divided by {people['count']}")
        found.append(records.check_shape("figure", cost))
    return found
