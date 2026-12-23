"""The industry and goal rules (F10): which playbook one confirmed offer follows, what counts as its
result, and whether it must be reviewed before draft routing.

    from ufa.campaign.playbooks import Playbooks
    found = Playbooks(intake).rules("client-a", "run-a")     # a playbook_rules shape, or None

The six paths are the industry playbooks of the SuperFunnel REA, section 3. The rules are read from
F06's confirmed offer and nothing else: a path is taken only from the offer's own words, and anything
the words do not settle keeps `needs_review` true.
"""
from __future__ import annotations

import re

from ufa.core.contracts import records
from ufa.core.contracts.interfaces import NoClient, NotAvailable, Refusal

# path: the record that proves one, the event that shows its quality, and the words that name it.
# `primary_record` and `quality_event` are ids of the playbook_rules shape. Every word settles its own
# path: one word of two playbooks in one offer is not guessed (see classify).
PLAYBOOKS = {
    "author_chapter": {
        "primary_record": "delivery", "quality_event": "purchase",
        "words": ("chapter", "readership", "excerpt"),
    },
    "author_class": {
        "primary_record": "registration", "quality_event": "attendance",
        "words": ("free class", "live class", "online class", "evening class", "class registration", "masterclass",
                  "master class", "group class"),
    },
    "coaching": {
        "primary_record": "appointment", "quality_event": "qualified_call",
        "words": ("coaching", "coach", "discovery call", "strategy call", "consultation", "clarity call", "1:1", "one to one"),
    },
    "workshop": {
        "primary_record": "inquiry", "quality_event": "proposal",
        "words": ("professional development", "team workshop", "team training", "corporate training", "staff training",
                  "agent training", "trainer", "training workshop", "practice difficult conversations"),
    },
    "property": {
        "primary_record": "tour_request", "quality_event": "attended_tour",
        "words": ("property", "listing", "listed home", "open house", "home tour", "house tour", "tour request",
                  "request a tour", "apartment", "condo", "for sale"),
    },
    "generic": {"primary_record": "saved_outcome", "quality_event": "quality_check", "words": ()},
}
PATHS = tuple(PLAYBOOKS)
# Industry words that make an offer a restricted category, by the platform category guides (REA 3).
# "real estate" alone is an industry, not an offer of housing: training for agents must not be read as
# advertising housing (F10-A1), so housing takes only words about a property itself.
CATEGORY_WORDS = {
    "housing": ("property", "listing", "listed home", "open house", "home tour", "house tour", "tour request",
                "request a tour", "apartment", "condo", "mortgage", "rental", "homes for sale", "houses for sale",
                "sell your home", "sell your house", "buy a home", "buy a house"),
    "employment": ("jobs", "job opening", "hiring", "career", "employment", "recruit", "recruiting", "staffing", "vacancy"),
    "financial": ("loan", "credit", "insurance", "investment", "investing", "mortgage", "financial", "retirement", "wealth"),
}
# Any mention of age or older people in a text: the 55+ goal is a design goal for the page (F10-A2).
AGE_WORDS = re.compile(r"(?i)(?<![a-z0-9])(55\+|55 and over|55 and older|55-or-older|seniors?|older adults?|elderly|"
                       r"retirees?|age[- ]friendly|large[- ]print|bigger text|big text)(?![a-z0-9])")
# What an audience-facing object may never carry: any way of aiming at a group of people.
FILTER_KEYS = frozenset((
    "audience", "audiences", "audience_filter", "audience_filters", "filter", "filters", "targeting", "target", "targets",
    "target_group", "demographic", "demographics", "age", "ages", "age_min", "age_max", "age_range", "min_age", "max_age",
    "gender", "sex", "segment", "segments", "criteria", "criterion", "exclusions", "exclude", "include", "interests",
    "protected_trait", "protected_traits", "optimization_goal",
))


def _named(client_id):
    if not isinstance(client_id, str) or not client_id.strip():
        raise NoClient("no client is named")
    return client_id


def _restricted(text, flagged):
    """Every restricted category the offer's own words or its intake flag name, in a fixed order."""
    named = [category for category in ("housing", "employment", "financial") if any(word in text for word in CATEGORY_WORDS[category])]
    named += [category for category in flagged if category not in named]
    return named


def classify(offer):
    """The reading behind one `playbook_rules` answer, for one confirmed offer of F06.

    The offer is a stored_record whose body is the `offer` shape. `matched` holds the words the path
    was taken from; `candidates` every path whose words the offer uses. `unknown` is true when the
    words do not settle one path: no playbook word, words of two playbooks, or one word only.
    """
    records.check("stored_record", offer)
    body = offer["body"]
    if offer["kind"] != "offer":
        raise records.ContractError("offer", ["kind: the playbook rules are read from an offer"])
    if not body["confirmed"]:
        raise records.ContractError("offer", ["body.confirmed: the playbook rules are read from a confirmed offer only"])
    # only confirmed facts name the path: what the owner has not confirmed classifies nothing
    text = " ".join([body["name"] or ""] + [fact["value"] for fact in body["facts"] if fact["state"] == "confirmed"]
                    + [body["primary_action"] or ""]).lower()
    used = {path: [word for word in PLAYBOOKS[path]["words"] if word in text] for path in PATHS}
    used = {path: words for path, words in used.items() if words}
    restricted = _restricted(text, [body["restricted_category"]] if body["restricted_category"] else [])
    path, matched, unknown = None, [], True
    if len(used) == 1:
        path, matched = next(iter(used.items()))
        unknown = False
    return {"path": path, "matched": matched, "candidates": sorted(used), "unknown": unknown,
            "restricted_categories": restricted, "needs_review": unknown or bool(restricted)}


def rules(offer):
    """The `playbook_rules` shape for one confirmed offer of F06, checked before it is returned."""
    found = classify(offer)
    book = PLAYBOOKS[found["path"] or "generic"]
    restricted = found["restricted_categories"]
    return records.check_shape("playbook_rules", {
        "path": found["path"] or "generic",
        "primary_record": book["primary_record"],
        "quality_event": book["quality_event"],
        "restricted_category": restricted[0] if restricted else None,
        "needs_review": found["needs_review"],
    })


def age_mentions(value, where=""):
    """Every field of `value` that mentions people 55+ or a way to make a page easier for them.

    Returns [(where, text)]. Those words are a design goal for the page, never a rule about who sees it.
    """
    if isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{key}" if where else str(key)
            if isinstance(key, str) and AGE_WORDS.search(key):
                yield inside, key
            yield from age_mentions(item, inside)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from age_mentions(item, f"{where}[{i}]")
    elif isinstance(value, str) and AGE_WORDS.search(value):
        yield where, value


def audience_filter_problems(candidate, where=""):
    """[(where, why)] for every way a candidate handed to audiences, ads, pages or routing filters people.

    F10-A2: usability for people 55+ is a design goal for the page and never audience filtering, so an
    age mention in any text of the candidate is refused, as is any field that aims at an audience.
    `candidate` is any plain value (dict, list, text). An empty list: the candidate filters nobody.
    """
    found = []
    if isinstance(candidate, dict):
        for key, item in candidate.items():
            inside = f"{where}.{key}" if where else str(key)
            if isinstance(key, str) and key.lower() in FILTER_KEYS:
                found.append((inside, f"'{key}' aims at an audience; playbook rules say what the offer is and never filter people"))
                if (isinstance(key, str) and AGE_WORDS.search(key)) or any(True for _ in age_mentions(item, inside)):
                    found.append((inside, "usability for people 55+ is a design goal for the page, never audience filtering"))
                continue
            found += audience_filter_problems(item, inside)
    elif isinstance(candidate, list):
        for i, item in enumerate(candidate):
            found += audience_filter_problems(item, f"{where}[{i}]")
    elif isinstance(candidate, str) and AGE_WORDS.search(candidate):
        found.append((where, "usability for people 55+ is a design goal for the page, never audience filtering"))
    return found


class Playbooks:
    """The `playbooks` interface of the frozen contracts: the rules a campaign's playbook follows (F10).

    `intake` is F06's module (or its stand-in): the rules are read from the client's confirmed offer for
    the run and from nothing else. No offer, or one the intake holds as unconfirmed, is not known: None.
    """
    module = "playbooks"

    def __init__(self, intake):
        self.intake = intake

    def rules(self, client_id, run_id):
        """The `playbook_rules` shape for this client's run, or None when there is no confirmed offer."""
        _named(client_id)
        try:
            offer = self.intake.offer(client_id, run_id)
        except NotAvailable as exc:
            raise NotAvailable(f"the confirmed offer cannot be read: {exc}") from None
        if offer is None:
            return None
        records.check("stored_record", offer)
        if offer["client_id"] != client_id or offer["kind"] != "offer" or not offer["body"]["confirmed"]:
            return None
        answer = rules(offer)
        found = audience_filter_problems(answer)
        if found:  # a rule that would filter an audience is refused, never returned
            raise Refusal("; ".join(why for _, why in found))
        return answer
