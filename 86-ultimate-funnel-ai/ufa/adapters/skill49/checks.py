"""The offer review and the page checks of a multi-step page set (F23).

* Price and fulfillment consistency (F23-A1) is checked on Skill 49's launch record across every
  step the set pitches: one currency, an approved price for every offer, a repeating price names
  its interval, an installment schedule adds up to the price, the bump is priced when it is on,
  every offer grants what the buyer gets, and what an offer requires is granted by an earlier
  purchase in the set. An order view built from a verified purchase snapshot is checked against
  the same approved prices and entitlements.
* No imitation payment inputs (F23-A2): every step page's own code is scanned for a card number,
  expiry or security-code field. Payments happen on the native Convert & Flow order form only.
* A sale is never inferred from a thank-you view (F23-A2): a confirmed sale is a paid line of an
  order view built from a verified purchase snapshot. A thank-you page view or a confirmation
  shown is ignored, and anything claiming a sale from it is refused.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

RECURRING_INTERVALS = ("week", "month", "quarter", "year")
BILLING_TYPES = ("one_time", "recurring", "installment")
# The order in which a buyer meets the launch record's offer slots.
SLOT_ORDER = ("main", "bump", "upsell_1", "downsell_1", "upsell_2")
NO_THANK_YOU_SALE = "a sale is never inferred from a thank-you view"


def _is_amount(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_currency(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Z]{3}", value))


def _is_approved_price(price):
    """The one test of an approved price, for the offer review and for the paid lines of an order."""
    return price.get("approval_status") == "approved" and _is_amount(price.get("amount_minor")) \
        and _is_currency(price.get("currency")) and price.get("billing_type") in BILLING_TYPES


def offer_problems(launch, steps, *, location_id=None):
    """Every price and fulfillment inconsistency of the launch record across this step set; [] when it holds."""
    problems = []
    if not isinstance(launch, dict):
        return ["the launch record is not a JSON object"]
    status = launch.get("status")
    if status not in ("approved", "building"):
        problems.append(f"the launch record is {status!r}; a page set is built only from an approved launch "
                        "(approved or building)")
    loc = launch.get("location_id")
    if location_id and loc != location_id:
        problems.append(f"the launch record is for location {loc!r}, not this campaign's {location_id!r}")
    by_slot = {}
    for offer in launch.get("offers") or []:
        if isinstance(offer, dict):
            by_slot.setdefault(offer.get("slot"), []).append(offer)
    wanted = set(steps)
    needed = []
    if "main" in wanted or "checkout" in wanted:
        needed.append(("main", "the main page" if "main" in wanted else "the order form"))
    if "checkout" in wanted and launch.get("bump_enabled") is True:
        needed.append(("bump", "the order bump on checkout"))
    if "upsell" in wanted:
        needed.append(("upsell_1", "upsell"))
    if "downsell" in wanted or "downsell_2" in wanted:
        needed.append(("downsell_1", "downsell"))
    if "upsell_2" in wanted:
        needed.append(("upsell_2", "upsell_2"))
    needed_slots = set()
    for slot, why in needed:
        if slot in needed_slots:
            continue
        needed_slots.add(slot)
        if not by_slot.get(slot):
            problems.append(f"the set pitches {why} but the launch record has no offer in slot {slot!r}")
    currencies = set()
    for slot in needed_slots:
        for offer in by_slot.get(slot) or []:
            oid = offer.get("offer_id") or f"offer in slot {slot}"
            entitlements = [e for e in (offer.get("entitlement_ids") or []) if isinstance(e, str) and e.strip()]
            if not entitlements:
                problems.append(f"offer {oid} grants no entitlement: the buyer would pay for nothing")
            prices = [p for p in (offer.get("prices") or []) if isinstance(p, dict)]
            if not prices:
                problems.append(f"offer {oid} has no price")
                continue
            for price in prices:
                currency, amount = price.get("currency"), price.get("amount_minor")
                if _is_currency(currency):
                    currencies.add(currency)
                else:
                    problems.append(f"offer {oid} names currency {currency!r}; a price needs a 3-letter currency code")
                if not _is_amount(amount):
                    problems.append(f"offer {oid} has price amount_minor {amount!r}")
                billing = price.get("billing_type")
                if billing not in BILLING_TYPES:
                    problems.append(f"offer {oid} has billing_type {billing!r}, not one of {list(BILLING_TYPES)}")
                elif billing == "recurring":
                    interval = price.get("recurring_interval") or price.get("interval")
                    if interval not in RECURRING_INTERVALS:
                        problems.append(f"offer {oid} is billed on a repeating price and names recurring_interval "
                                        f"{interval!r}; it must be one of {list(RECURRING_INTERVALS)}")
                elif billing == "installment":
                    parts = [s.get("amount_minor") if isinstance(s, dict) else None for s in (price.get("schedule") or [])]
                    total = sum(p for p in parts if _is_amount(p))
                    if not all(_is_amount(p) for p in parts):
                        problems.append(f"offer {oid} is paid in parts and a part names no amount")
                    elif not parts or not (_is_amount(amount) and total == amount):
                        problems.append(f"offer {oid} is paid in parts whose schedule adds up to {total}, "
                                        f"not the price {amount!r}")
            if not any(_is_approved_price(p) for p in prices):
                problems.append(f"offer {oid} has no approved price (approval_status approved)")
    if len(currencies) > 1:
        problems.append("the set mixes currencies (" + ", ".join(sorted(currencies)) + "); one cart uses one currency")
    granted = set()
    for slot in SLOT_ORDER:
        if slot not in needed_slots:
            continue
        for offer in by_slot.get(slot) or []:
            oid = offer.get("offer_id") or f"offer in slot {slot}"
            required = [r for r in (offer.get("requires") or []) if isinstance(r, str) and r.strip()]
            missing = sorted(r for r in required if r not in granted)
            if missing:
                problems.append(f"offer {oid} requires {', '.join(missing)}, which no earlier purchase in this set grants")
            granted.update(e for e in (offer.get("entitlement_ids") or []) if isinstance(e, str))
    return problems


# ---- no imitation payment inputs on any step page (F23-A2) -------------------------------------------

_FIELD_WORD = re.compile(
    r"(?:credit|debit)?card[\s_.\-]*(?:number|num|no|#|pan|holder(?:name)?|name|exp\w*|"
    r"security[\s_.\-]*code|verification[\s_.\-]*\w*|cvc2?|cvv2?|csc)"
    r"|cc[\s_.\-]*(?:number|num|no|#|exp\w*|name|csc|cvc|cvv|type)"
    r"|(?:expiry|expiration|expires|exp)[\s_.\-]*(?:date|month|year)?"
    r"|mm\s*/\s*y{2,4}|cvc2?|cvv2?|csc|cid|security[\s_.\-]*code|name[\s_.\-]*on[\s_.\-]*card|cardholder",
    re.I)
_ATTR_WORD = re.compile(
    r"(?:card(?:number|no|num|holder|exp)|cc(?:number|num|exp|csc|cvc|cvv|name)|cvc|cvv|csc|"
    r"security[\s_.\-]*code|expir\w*|expdate|nameoncard|mm/?yy)", re.I)
_CC_TOKEN = re.compile(r"(?<![\w-])cc-(?:name|given-name|additional-name|family-name|number|exp(?:-month|-year)?|csc|type)(?![\w-])", re.I)
_MMYY = re.compile(r"\bmm\s*[/\-]\s*yy(?:yy)?\b", re.I)
_ASK = re.compile(r"(?:^|[.!?]\s+)(?:please\s+)?(?:enter|type|provide|input|fill in|put in|key in)\b[^.!?]{0,40}?"
                  r"\b(?:card[\s_\-]*(?:number|no)|cvc|cvv|csc|security[\s_\-]*code|expir\w*|expiry|mm/yy)", re.I)
_INPUT_TAG = re.compile(r"<\s*(?:input|select|textarea)\b[^>]*>", re.I)
_BLANK = re.compile(r"[\s_•*xX#0-9\-\[\]()/.]*")
_ATTRS = ("name", "id", "placeholder", "aria-label", "title", "autocomplete")


def _squeeze(text):
    text = unicodedata.normalize("NFKC", str(text)).lower()
    return re.sub(r"[\s_.\-]+", "", text)


def _is_field_label(text):
    return bool(_FIELD_WORD.fullmatch(_squeeze(re.sub(r"[*`:()\[\]]|required|optional", "", text or "", flags=re.I))))


def card_field_hits(text):
    """The imitation payment input constructs in a page's HTML or copy: card number, expiry, cvc,
    cc-* autocomplete and the like. Reassurance prose such as 'we never store your credit card' is
    not a field and passes."""
    hits = []
    if not isinstance(text, str) or not text:
        return hits
    for match in _INPUT_TAG.finditer(text):
        tag = match.group(0)
        for attr in _ATTRS:
            for found in re.finditer(rf"\b{attr}\s*=\s*(?:[\"']([^\"']*)[\"']|([^\s\"'>]+))", tag, re.I):
                value = found.group(1) or found.group(2) or ""
                if attr == "autocomplete":
                    if _CC_TOKEN.search(value):
                        hits.append(f"autocomplete={value!r}")
                elif _ATTR_WORD.search(_squeeze(value)):
                    hits.append(f"{attr}={value!r}")
    plain = re.sub(r"<[^>]*>", " ", text)
    for raw in plain.splitlines() + [""]:
        line = " ".join(raw.split())
        if not line:
            continue
        if _CC_TOKEN.search(line) or _MMYY.search(line) or _ASK.search(line):
            hits.append(line[:120])
            continue
        pieces = {line, *(g for m in re.findall(r"\[([^\]]*)\]|\(([^)]*)\)", line) for g in m if g)}
        label, _, rest = line.partition(":")
        if _BLANK.fullmatch(rest):
            pieces.add(label)
        pieces.update(p for piece in list(pieces) for p in piece.split(":"))
        if any(_is_field_label(re.sub(r"^[\s>#*+\-\d.]+", "", p)) for p in pieces):
            hits.append(line[:120])
    return hits


# ---- a sale is never inferred from a thank-you view (F23-A2) ----------------------------------------

def _read_json(path):
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def sale_evidence(work_dir):
    """(evidence, problems): what of the run's order evidence counts as a confirmed sale.

    `evidence` is {"confirmed_sales": int | None, "source": "verified_order" | "none",
    "thank_you_views_ignored": int, "paid_items": [...]}. Nothing known reads None (never nought).
    A thank-you page view or a confirmation shown is never a sale; an order view that was not
    built from a verified purchase snapshot, or a record claiming a sale from a thank-you view, is
    a problem.
    """
    work = Path(work_dir)
    problems = []
    evidence = {"confirmed_sales": None, "source": "none", "thank_you_views_ignored": 0, "paid_items": []}
    view = _read_json(work / "thank-you-view.json")
    if isinstance(view, dict):
        views = view.get("views", view.get("visits", view.get("confirmation_shown", 0)))
        if _is_amount(views):
            evidence["thank_you_views_ignored"] = int(views)
        for key in ("sale_inferred_from_thank_you_view", "sale", "purchased", "purchase"):
            if view.get(key):
                problems.append(NO_THANK_YOU_SALE + ": the thank-you view claims a sale")
                break
        if view.get("source") == "thank_you_view" and view.get("confirmed_sale"):
            problems.append(NO_THANK_YOU_SALE)
    order = _read_json(work / "order-view.json")
    if isinstance(order, dict):
        prov = order.get("provenance") if isinstance(order.get("provenance"), dict) else {}
        confirmation = order.get("confirmation") if isinstance(order.get("confirmation"), dict) else {}
        items = [i for i in (order.get("items") or []) if isinstance(i, dict)]
        paid = [i for i in items if i.get("display_status") == "paid"]
        if confirmation.get("status") == "confirmed" or paid:
            if prov.get("built_from_verified_snapshot") is not True:
                problems.append(NO_THANK_YOU_SALE + ": the order view was not built from a verified purchase snapshot")
            else:
                if confirmation.get("status") == "confirmed" and not paid:
                    problems.append("the order view says the purchase is confirmed but shows no paid line")
                evidence.update(confirmed_sales=len(paid), source="verified_order",
                                paid_items=[{"offer_id": i.get("offer_id"), "slot": i.get("slot"),
                                             "amount_minor": i.get("amount_minor"), "currency": i.get("currency"),
                                             "entitlement_ids": list(i.get("entitlement_ids") or [])} for i in paid])
    return evidence, problems


def order_problems(evidence, launch):
    """Every paid line that is not an approved price and entitlement of its offer slot; [] when it holds."""
    problems = []
    if not isinstance(launch, dict) or evidence.get("source") != "verified_order":
        return problems
    offers = [o for o in (launch.get("offers") or []) if isinstance(o, dict)]
    for item in evidence.get("paid_items") or []:
        slot = item.get("slot")
        group = [o for o in offers if o.get("slot") == slot and o.get("offer_id") == item.get("offer_id")]
        if not group:
            problems.append(f"a paid line is for {item.get('offer_id')!r} in slot {slot!r}, "
                            "which the launch record does not price")
            continue
        price_ok = any(isinstance(p, dict) and _is_approved_price(p) and p.get("currency") == item.get("currency")
                       and p.get("amount_minor") == item.get("amount_minor")
                       for o in group for p in (o.get("prices") or []))
        if not price_ok:
            problems.append(f"paid line {item.get('offer_id')!r} is {item.get('amount_minor')!r} "
                            f"{item.get('currency')!r}, which is not an approved price of slot {slot!r}")
        if not item.get("entitlement_ids"):
            problems.append(f"paid line {item.get('offer_id')!r} grants no entitlement: the buyer paid for nothing")
        granted = {e for o in group for e in (o.get("entitlement_ids") or []) if isinstance(e, str)}
        unknown = sorted(e for e in (item.get("entitlement_ids") or []) if isinstance(e, str) and e not in granted)
        if unknown:
            problems.append(f"paid line {item.get('offer_id')!r} grants {', '.join(unknown)}, "
                            f"which the offer in slot {slot!r} does not include")
    return problems
