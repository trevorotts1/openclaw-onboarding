"""What the offer intake keeps, and what it refuses to invent (F06-A1, F06-A2).

A fact is one plain thing the intake knows, with the document or address it came from. Facts from
the owner or an approved profile are confirmed; facts read from a website wait unconfirmed until
the owner confirms or corrects them. Testimonials, terms, urgency, claims and protected-trait
targeting are never made up here: a confirmed one names the owner, an approved profile or the page
it came from, and every fact names its source.
"""
from __future__ import annotations

import re
from datetime import datetime

from ufa.core.contracts import records, tables
from ufa.core.contracts.interfaces import Refusal

OWNER_SOURCE = "owner answer"
OVERRIDE_SOURCE = "client override"
# The skill that produces the product bio is decided by the frozen which-skill table, never from memory.
BIO_SOURCE = tables.skill_for("offer_facts")["folder"]
INTERVIEW_SOURCE = "workforce-interview"
APPROVED_SOURCES = (OWNER_SOURCE, OVERRIDE_SOURCE, BIO_SOURCE, INTERVIEW_SOURCE)
NOT_FOUND = "not found"

PROTECTED_WORDS = frozenset((
    "age", "gender", "sex", "race", "ethnicity", "ethnic", "religion", "religious", "faith", "disability",
    "disabled", "medical", "health", "marital", "pregnancy", "pregnant", "national_origin", "nationality",
    "citizenship", "sexual_orientation", "veteran", "genetic", "skin_colour", "skin_color",
))
TARGET_WORD = re.compile(r"(?i)(target|exclude|exclusion|filter)")
PROTECTED_TARGET_TEXT = re.compile(
    r"(?i)\b(women|woman|men|man|blacks?|whites?|asians?|hispanics?|latinos?|latinas?|muslims?|jews?|jewish|"
    r"christians?|seniors?|elderly|disabled|pregnant|immigrants?|gays?|lesbians?|transgender|nonbinary|veterans?)\b")
CLAIM_WORDS = frozenset((
    "testimonial", "testimonials", "testimony", "review", "reviews", "claim", "claims", "guarantee", "guarantees",
    "terms", "urgency", "scarcity", "countdown", "deadline",
))
SOURCE_STUBS = frozenset(("", "unknown", "none", "n/a", "guess", "assumed", "default", "tbd"))
INVENTED_CLAIM = re.compile(
    r"(?i)(\bguarantee[ds]?\b|\b100\s?%|\brisk[-\s]?free\b|\bproven to\b|\bcures?[sd]?\b|\bdouble your\b|"
    r"\bget rich\b|\blose \d+\s*(?:pounds?|lbs?|kg|kilos?)\b|\bno[- ]risk\b)")
URGENCY_TEXT = re.compile(
    r"(?i)(\bonly \d+ (?:spots?|seats?|places?) left\b|\blimited time\b|\bact now\b|\bhurry\b|"
    r"\bends (?:today|tonight|soon|friday|sunday)\b|\blast chance\b|\btoday only\b|\bcountdown\b|"
    r"\bexpires (?:today|tonight)\b)")

CATEGORIES = (
    ("housing", ("real estate", "property", "properties", "listing", "listings", "rental", "for rent", "apartment",
                 "house for sale", "home for sale", "mortgage")),
    ("employment", ("hiring", "job opening", "job openings", "jobs", "employment", "recruiting", "staffing",
                    "career opening", "work from home")),
    ("financial", ("credit", "loan", "loans", "invest", "insurance", "trading", "crypto", "finance", "financial",
                   "debt", "tax", "retirement")),
)


def line(text, limit=300):
    """One plain line no longer than `limit`, for a message, a question or a refused reason."""
    text = " ".join(str(text).split())
    if len(text) > limit:
        text = text[:limit - 3].rstrip() + "..."
    return text or "No answer."


def make_fact(name, value, source, state):
    """A checked fact. A blank source or value is refused by the frozen shape itself."""
    return records.check_shape("fact", {"name": name, "value": value, "source": source, "state": state})


def not_found(name, source):
    """A fact that could not be found: says 'not found' and where it was looked for (F06-A3)."""
    return make_fact(name, NOT_FOUND, source, "not_found")


def check_fact(fact):
    """Raise Refusal for a fact the intake must never hold (F06-A2).

    A protected trait is never a fact or a targeting rule. Testimonials, terms, urgency and claims
    are confirmed only from the owner or an approved profile; a page's words stay unconfirmed.
    """
    if str(fact["source"]).strip().lower() in SOURCE_STUBS:
        raise Refusal("every fact names the document or address it came from")
    tokens = set(re.split(r"[^a-z0-9]+", fact["name"].lower()))
    if tokens & PROTECTED_WORDS:
        raise Refusal("a protected trait is never an intake fact or a targeting rule")
    if TARGET_WORD.search(fact["name"]) and PROTECTED_TARGET_TEXT.search(fact["value"]):
        raise Refusal("no audience is targeted or excluded by a protected trait")
    claim_name = bool(tokens & CLAIM_WORDS)
    claim_text = bool(INVENTED_CLAIM.search(fact["value"]) or URGENCY_TEXT.search(fact["value"]))
    from_real = fact["source"] in APPROVED_SOURCES or str(fact["source"]).startswith(("https://", "http://"))
    if (claim_name or claim_text) and fact["state"] == "confirmed" and not from_real:
        raise Refusal("a confirmed testimonial, term, urgency or claim must name the owner or the page it came from, "
                      "not " + fact["source"])
    return fact


def restricted_category(*texts):
    """housing, employment, financial or other when the words say so; None when they do not."""
    joined = " ".join(t for t in texts if isinstance(t, str))
    for name, words in CATEGORIES:
        for word in words:
            if re.search(r"(?i)\b" + re.escape(word) + r"\b", joined):
                return name
    return None


MULTI_VALUED = ("brand_colour", "product_or_offer")


def rank(fact):
    """How strongly a fact holds its name: a client override beats the owner's answer, which beats
    the interview, which beats an approved bio or a confirmed page; a page's unread reading is lowest."""
    if fact["state"] == "not_found":
        return 0
    if fact["state"] != "confirmed":
        return 1
    if fact["source"] == OVERRIDE_SOURCE:
        return 5
    if fact["source"] == OWNER_SOURCE:
        return 4
    return 3 if fact["source"] == INTERVIEW_SOURCE else 2


def merge_facts(old, new):
    """Add `new` facts to `old`.

    One fact per name, except the names that hold several values (`brand_colour`, `product_or_offer`).
    A stronger fact replaces the old one; the same source read again replaces it too. A page that
    does not show the logo never replaces a logo found elsewhere, and the home page's reading wins
    over a later page's of equal strength.
    """
    result = [dict(f) for f in old]
    names = []
    for fact in new:
        if fact["name"] not in names:
            names.append(fact["name"])
    for name in names:
        incoming = [dict(f) for f in new if f["name"] == name]
        idx = [i for i, f in enumerate(result) if f["name"] == name]
        existing = [result[i] for i in idx]
        if not existing:
            result += incoming if name in MULTI_VALUED else [max(incoming, key=rank)]
            continue
        if name not in MULTI_VALUED:
            cur, inc = existing[0], max(incoming, key=rank)
            if rank(inc) > rank(cur) or cur["state"] == "not_found" or cur["source"] == inc["source"]:
                result[idx[0]] = inc
            continue
        found = [f for f in incoming if f["state"] != "not_found"]
        old_rank = max(rank(f) for f in existing)
        if not found:
            continue
        same_source = all(f["source"] == existing[0]["source"] for f in existing + found)
        if same_source and sorted((f["value"], f["state"]) for f in found) == sorted((f["value"], f["state"]) for f in existing):
            continue
        if max(rank(f) for f in found) > old_rank or (max(rank(f) for f in found) == old_rank and same_source):
            for i in reversed(idx):
                result.pop(i)
            result += found
    return result


# ---- dates (F06-A1) ------------------------------------------------------------------------------
def check_day(text):
    """The date as datetime.date, or Refusal unless it is written YYYY-MM-DD and is a real day."""
    if not isinstance(text, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise Refusal("give the date as YYYY-MM-DD")
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise Refusal(f"{text!r} is not a real date") from None


def day_forms(day):
    """The same day as written on a page, in terms or in a fact: ISO plus a few plain renderings."""
    return (
        day.isoformat(),
        f"{day.month:02d}/{day.day:02d}/{day.year}",
        f"{day.month}/{day.day}/{day.year}",
        f"{day.strftime('%B')} {day.day}, {day.year}",
        f"{day.strftime('%B')} {day.day} {day.year}",
        f"{day.strftime('%b')} {day.day}, {day.year}",
        f"{day.day} {day.strftime('%B %Y')}",
        f"{day.day} {day.strftime('%b %Y')}",
    )


def _day_pattern(form):
    if re.search(r"\d", form) and ("/" in form or "-" in form):
        return r"(?<![0-9/])" + re.escape(form) + r"(?![0-9/])"
    return r"\b" + re.escape(form) + r"\b"


def mentions_day(text, old):
    return any(re.search(_day_pattern(form), text) for form in day_forms(old))


def replace_day(text, old, new):
    """`text` with every written form of `old` followed to `new` (ISO, 01/10/2027, January 10, 2027...)."""
    pairs = sorted(zip(day_forms(old), day_forms(new)), key=lambda pair: len(pair[0]), reverse=True)
    for before, after in pairs:
        if before != after:
            text = re.sub(_day_pattern(before), lambda _found, new_text=after: new_text, text)
    return text
