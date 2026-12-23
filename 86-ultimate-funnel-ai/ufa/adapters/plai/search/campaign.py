"""Google Search campaign building and matching (F18).

Builds keyword and intent groups, one separate keyword fallback, the Search ad copy and each
group's final URL from F21's link list. Every final URL is that page's own Convert & Flow address
with the approved audience tag and Google ValueTrack labels for keyword, campaign, ad group and
ad; no personal detail enters a link. A keyword label is matched to an intent group by Google's
exact, phrase and broad precedence; anything unmatched, excluded by a negative keyword, missing or
tied goes to the separate fallback group, which must be the destination's default page.
"""
from __future__ import annotations

from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ufa.core.contracts import records

from .limits import (
    DEFAULT_TRACKING_LABELS,
    INTENT_PATTERN,
    OPTIONAL_TRACKING_LABELS,
    SearchRefusal,
    check_keywords,
    check_locations,
    check_negatives,
    check_objective,
    check_tracking_labels,
    find_personal_details,
    keyword_matches,
    normalise_keyword,
    tracking_labels,
    validate_google_search,
)

GOOGLE_PLACE = "google_search"
ALLOWED_LINK_KEYS = frozenset(DEFAULT_TRACKING_LABELS) | frozenset(OPTIONAL_TRACKING_LABELS) | {"aud"}
MATCH_RANK = {"exact": 3, "phrase": 2, "broad": 1}


def _split_url(url: Any, where: str = "address"):
    if not isinstance(url, str):
        raise SearchRefusal(f"{where} must be text")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise SearchRefusal(f"{where} {url!r} must be an https address")
    if parts.username or parts.password:
        raise SearchRefusal(f"{where} never carries a sign-in")
    return parts


def _same_page(first: str, second: str) -> bool:
    a, b = _split_url(first), _split_url(second)
    return ((a.hostname.lower(), a.port, a.path.rstrip("/") or "/")
            == (b.hostname.lower(), b.port, b.path.rstrip("/") or "/"))


def _check_query_pairs(pairs: list[tuple[str, str]], where: str) -> None:
    problems = []
    for key, value in pairs:
        if key not in ALLOWED_LINK_KEYS or key == "pick":
            problems.append(f"{where} carries {key!r}, which is not an approved Google Search label")
        if not value.strip():
            problems.append(f"{where} leaves {key!r} empty")
    problems += find_personal_details(pairs, where)
    if problems:
        raise SearchRefusal(f"{where} is not a clean approved link", problems)


def build_final_url(page: Mapping[str, Any], link: Mapping[str, Any], labels: Mapping[str, str]) -> str:
    """The page's own address with its approved audience tag and the checked tracking labels."""
    records.check_shape("link", link)
    if link["place"] != GOOGLE_PLACE:
        raise SearchRefusal(f"a final URL for Google Search uses a google_search link, not {link['place']!r}")
    if page.get("state") != "published":
        raise SearchRefusal(f"page {page.get('page_key')!r} is not published; only a published page takes traffic")
    page_address = page.get("address")
    _split_url(page_address, "page address")
    page_tag = (page.get("rules") or {}).get("audience_tag")
    if link["audience_tag"] != page_tag:
        raise SearchRefusal(f"the link's audience tag {link['audience_tag']!r} is not the page's tag {page_tag!r}")
    if not _same_page(link["address"], page_address):
        raise SearchRefusal("the link address is not the page's own Convert & Flow address")
    labels = check_tracking_labels(labels)

    page_pairs = parse_qsl(urlsplit(page_address).query, keep_blank_values=True)
    link_pairs = parse_qsl(urlsplit(link["address"]).query, keep_blank_values=True)
    _check_query_pairs(page_pairs, "the page address")
    _check_query_pairs(link_pairs, "the Google Search link")

    ordered: list[tuple[str, str]] = []

    def put(key: str, value: str, where: str) -> None:
        for held_key, held_value in ordered:
            if held_key == key:
                if held_value != value:
                    raise SearchRefusal(f"{where} sets {key!r} to {value!r}, conflicting with {held_value!r}")
                return
        ordered.append((key, value))

    for key, value in (*page_pairs, *link_pairs):
        if key == "aud":
            continue
        put(key, value, "the page or link")
    if page_tag is not None:
        put("aud", page_tag, "the page's approved audience tag")
    elif any(key == "aud" for key, _ in (*page_pairs, *link_pairs)):
        raise SearchRefusal("a page without an approved audience tag cannot carry aud")
    for key, value in labels.items():
        put(key, value, "the tracking labels")
    _check_query_pairs(ordered, "the final URL")

    base = _split_url(page_address)
    query = urlencode(ordered, safe="{}")
    final_url = urlunsplit((base.scheme, base.netloc, base.path, query, base.fragment))
    records.check_shape("link", {"page_key": page["page_key"], "audience_tag": page_tag,
                                 "place": GOOGLE_PLACE, "address": final_url})
    return final_url


def _find_link(links: list[Mapping[str, Any]], page_key: str, audience_tag: Optional[str]) -> Mapping[str, Any]:
    found = []
    for link in links:
        records.check_shape("link", link)
        if (link["place"], link["page_key"], link["audience_tag"]) == (GOOGLE_PLACE, page_key, audience_tag):
            found.append(link)
    if not found:
        raise SearchRefusal(f"no google_search link for page {page_key!r} with tag {audience_tag!r}")
    addresses = {link["address"] for link in found}
    if len(addresses) > 1:
        raise SearchRefusal(f"the google_search links for page {page_key!r} point at different addresses")
    return found[0]


def _published_page(pages: Mapping[str, Mapping[str, Any]], page_key: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(page_key, str) or page_key not in pages:
        raise SearchRefusal(f"{where} names page {page_key!r}, which is not in the destination pages")
    page = pages[page_key]
    if page.get("state") != "published":
        raise SearchRefusal(f"{where} names page {page_key!r}, which is not published")
    if not page.get("address"):
        raise SearchRefusal(f"{where} names page {page_key!r}, which has no Convert & Flow address yet")
    return page


def _page_tag(destination: Mapping[str, Any], page: Mapping[str, Any]) -> Optional[str]:
    tag = (page.get("rules") or {}).get("audience_tag")
    if tag is not None and tag not in destination["approved_tags"]:
        raise SearchRefusal(f"page {page['page_key']!r} carries tag {tag!r}, which the owner did not approve")
    return tag


def build_campaign(spec: Mapping[str, Any]) -> dict:
    """Build one checked Google Search campaign plan from the destination, links and approved copy.

    Required in `spec`: destination (F21's Destination record), links (F21's link shapes),
    objective, locations, ad {headlines, descriptions, paths}, intent_groups and a separate
    keyword_fallback. Nothing is sent and nothing is written by this function.
    """
    if not isinstance(spec, Mapping):
        raise SearchRefusal("a Google Search campaign spec must be an object")
    destination = spec.get("destination")
    if not isinstance(destination, Mapping):
        raise SearchRefusal("the spec names no destination record")
    records.check("destination", destination)
    links = spec.get("links")
    if not isinstance(links, list):
        raise SearchRefusal("the spec names no links list")
    for link in links:
        records.check_shape("link", link)

    objective = check_objective(spec.get("objective"))
    locations = check_locations(spec.get("locations"))
    labels = tracking_labels(spec.get("tracking_labels"))
    ad = validate_google_search(spec.get("ad"))

    pages = {page["page_key"]: page for page in destination["pages"]}
    if not pages:
        raise SearchRefusal("a Google Search campaign needs at least one audience page in the destination")

    raw_groups = spec.get("intent_groups")
    if not isinstance(raw_groups, list) or not raw_groups:
        raise SearchRefusal("intent_groups must hold at least one keyword and intent group")
    problems: list[str] = []
    groups: list[dict] = []
    intents: set[str] = set()
    keyword_owner: dict[str, str] = {}
    for number, raw in enumerate(raw_groups, 1):
        if not isinstance(raw, Mapping):
            problems.append(f"intent group {number} must be an object")
            continue
        intent = raw.get("intent")
        if not isinstance(intent, str) or not INTENT_PATTERN.match(intent):
            problems.append(f"intent group {number} needs a short lower-case intent id, not {intent!r}")
            continue
        if intent == "fallback":
            problems.append("intent group 'fallback' is reserved for the separate keyword fallback")
        if intent in intents:
            problems.append(f"intent {intent!r} appears twice")
        intents.add(intent)
        keywords = check_keywords(raw.get("keywords"), field=f"intent {intent} keywords")
        if not keywords:
            problems.append(f"intent {intent!r} names no keywords")
        negatives = check_keywords(raw.get("negative_keywords", []), field=f"intent {intent} negative_keywords")
        check_negatives(negatives, keywords)
        for keyword in keywords:
            key = normalise_keyword(keyword["text"])
            if key in keyword_owner and keyword_owner[key] != intent:
                problems.append(f"keyword {keyword['text']!r} appears in both {keyword_owner[key]!r} and {intent!r}")
            keyword_owner[key] = intent
        try:
            page = _published_page(pages, raw.get("page_key"), f"intent {intent!r}")
            tag = _page_tag(destination, page)
            link = _find_link(links, page["page_key"], tag)
            final_url = build_final_url(page, link, labels)
        except SearchRefusal as exc:
            problems.extend(exc.problems or [str(exc)])
            continue
        groups.append({
            "intent": intent,
            "page_key": page["page_key"],
            "audience_tag": tag,
            "keywords": keywords,
            "negative_keywords": negatives,
            "page_address": page["address"],
            "final_url": final_url,
        })

    raw_fallback = spec.get("keyword_fallback")
    if not isinstance(raw_fallback, Mapping):
        problems.append("a separate keyword_fallback object is required")
    if problems:
        raise SearchRefusal("the Google Search campaign is not valid", problems)

    default_key = destination.get("default_page_key")
    fallback_key = raw_fallback.get("page_key", default_key)
    if default_key is None:
        raise SearchRefusal("the destination names no default page for the keyword fallback")
    if fallback_key != default_key:
        raise SearchRefusal(f"the keyword fallback must use the destination's default page {default_key!r}, "
                            f"not {fallback_key!r}")
    fb_page = _published_page(pages, fallback_key, "the keyword fallback")
    fb_tag = _page_tag(destination, fb_page)
    fb_link = _find_link(links, fb_page["page_key"], fb_tag)
    fb_url = build_final_url(fb_page, fb_link, labels)
    fb_keywords = check_keywords(raw_fallback.get("keywords", []), field="keyword_fallback keywords")
    fb_negatives = check_keywords(raw_fallback.get("negative_keywords", []), field="keyword_fallback negative_keywords")
    check_negatives(fb_negatives, fb_keywords)
    for keyword in fb_keywords:
        key = normalise_keyword(keyword["text"])
        if key in keyword_owner:
            raise SearchRefusal(f"keyword {keyword['text']!r} is in both {keyword_owner[key]!r} and the keyword fallback")
    fallback = {
        "intent": "fallback",
        "page_key": fb_page["page_key"],
        "audience_tag": fb_tag,
        "keywords": fb_keywords,
        "negative_keywords": fb_negatives,
        "page_address": fb_page["address"],
        "final_url": fb_url,
    }

    plan = {
        "channel": GOOGLE_PLACE,
        "client_id": destination["client_id"],
        "workspace_id": destination["workspace_id"],
        "location_id": destination["location_id"],
        "run_id": destination["run_id"],
        "promise_id": destination["promise_id"],
        "destination_id": destination["destination_id"],
        "default_page_key": default_key,
        "objective": objective,
        "locations": locations,
        "ad": ad,
        "tracking_labels": labels,
        "intent_groups": groups,
        "keyword_fallback": fallback,
    }
    return validate_plan(plan)


def _check_final_url(url: Any, page_address: Any, audience_tag: Optional[str], labels: Mapping[str, str]) -> None:
    if not isinstance(url, str) or not isinstance(page_address, str):
        raise SearchRefusal("a final URL and its page address must be text")
    if not _same_page(url, page_address):
        raise SearchRefusal(f"final URL {url!r} does not match its page address {page_address!r}")
    pairs = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    _check_query_pairs(pairs, "the final URL")
    held: dict[str, str] = {}
    for key, value in pairs:
        if held.get(key, value) != value:
            raise SearchRefusal(f"final URL {url!r} holds {key!r} twice with different values")
        held[key] = value
    if audience_tag is None:
        if "aud" in held:
            raise SearchRefusal("a page without an audience tag cannot carry aud")
    elif held.get("aud") != audience_tag:
        raise SearchRefusal(f"final URL {url!r} does not carry the approved tag {audience_tag!r}")
    for key, value in labels.items():
        if held.get(key) != value:
            raise SearchRefusal(f"final URL {url!r} is missing the tracking label {key!r}={value!r}")
    records.check_shape("link", {"page_key": "page", "audience_tag": audience_tag, "place": GOOGLE_PLACE,
                                 "address": url})


def validate_plan(plan: Any) -> dict:
    """Re-check a stored Google Search plan before it is handed anywhere."""
    if not isinstance(plan, Mapping):
        raise SearchRefusal("a Google Search plan must be an object")
    problems: list[str] = []
    if plan.get("channel") != GOOGLE_PLACE:
        problems.append(f"channel must be {GOOGLE_PLACE!r}")
    for field in ("client_id", "workspace_id", "location_id", "run_id", "promise_id", "default_page_key"):
        if not isinstance(plan.get(field), str) or not plan[field].strip():
            problems.append(f"{field} is missing")
    try:
        objective = check_objective(plan.get("objective"))
    except SearchRefusal as exc:
        problems.extend(exc.problems or [str(exc)])
        objective = None
    try:
        locations = check_locations(plan.get("locations"))
    except SearchRefusal as exc:
        problems.extend(exc.problems or [str(exc)])
        locations = []
    try:
        labels = check_tracking_labels(plan.get("tracking_labels"))
    except SearchRefusal as exc:
        problems.extend(exc.problems or [str(exc)])
        labels = {}

    ad = None
    try:
        ad = validate_google_search(plan.get("ad"))
    except SearchRefusal as exc:
        problems.extend(exc.problems or [str(exc)])

    raw_groups = plan.get("intent_groups")
    groups: list[dict] = []
    intents: set[str] = set()
    keyword_owner: dict[str, str] = {}
    if not isinstance(raw_groups, list) or not raw_groups:
        problems.append("intent_groups must hold at least one keyword and intent group")
        raw_groups = []
    for number, raw in enumerate(raw_groups, 1):
        if not isinstance(raw, Mapping):
            problems.append(f"intent group {number} must be an object")
            continue
        intent = raw.get("intent")
        if not isinstance(intent, str) or not INTENT_PATTERN.match(intent) or intent == "fallback":
            problems.append(f"intent group {number} has a bad intent id {intent!r}")
            continue
        if intent in intents:
            problems.append(f"intent {intent!r} appears twice")
        intents.add(intent)
        if not isinstance(raw.get("page_key"), str) or not raw["page_key"].strip():
            problems.append(f"intent {intent!r} names no page")
        if raw.get("audience_tag") is not None and not isinstance(raw.get("audience_tag"), str):
            problems.append(f"intent {intent!r} has a bad audience tag")
        try:
            keywords = check_keywords(raw.get("keywords"), field=f"intent {intent} keywords")
            if not keywords:
                problems.append(f"intent {intent!r} names no keywords")
            negatives = check_keywords(raw.get("negative_keywords", []), field=f"intent {intent} negative_keywords")
            check_negatives(negatives, keywords)
            for keyword in keywords:
                key = normalise_keyword(keyword["text"])
                if key in keyword_owner and keyword_owner[key] != intent:
                    problems.append(f"keyword {keyword['text']!r} appears in both {keyword_owner[key]!r} and {intent!r}")
                keyword_owner[key] = intent
            _check_final_url(raw.get("final_url"), raw.get("page_address"), raw.get("audience_tag"), labels)
        except SearchRefusal as exc:
            problems.extend(exc.problems or [str(exc)])
            continue
        groups.append({
            "intent": intent,
            "page_key": raw.get("page_key"),
            "audience_tag": raw.get("audience_tag"),
            "keywords": keywords,
            "negative_keywords": negatives,
            "page_address": raw.get("page_address"),
            "final_url": raw.get("final_url"),
        })

    fallback = None
    raw_fallback = plan.get("keyword_fallback")
    if not isinstance(raw_fallback, Mapping):
        problems.append("a separate keyword_fallback object is required")
    else:
        if raw_fallback.get("intent") != "fallback":
            problems.append("the keyword_fallback intent must be 'fallback'")
        try:
            fb_keywords = check_keywords(raw_fallback.get("keywords", []), field="keyword_fallback keywords")
            fb_negatives = check_keywords(raw_fallback.get("negative_keywords", []),
                                          field="keyword_fallback negative_keywords")
            check_negatives(fb_negatives, fb_keywords)
            for keyword in fb_keywords:
                key = normalise_keyword(keyword["text"])
                if key in keyword_owner:
                    problems.append(f"keyword {keyword['text']!r} is in both {keyword_owner[key]!r} and the keyword fallback")
            _check_final_url(raw_fallback.get("final_url"), raw_fallback.get("page_address"),
                             raw_fallback.get("audience_tag"), labels)
            if not isinstance(raw_fallback.get("page_key"), str) or not raw_fallback["page_key"].strip():
                problems.append("the keyword fallback names no page")
            if raw_fallback.get("page_key") != plan.get("default_page_key"):
                problems.append("the keyword fallback must use the destination's default page "
                                f"{plan.get('default_page_key')!r}, not {raw_fallback.get('page_key')!r}")
            for group in groups:
                if (group["page_key"] != raw_fallback.get("page_key")
                        and _same_page(group["page_address"], raw_fallback["page_address"])):
                    problems.append(f"the keyword fallback shares the page address of intent {group['intent']!r}, "
                                    "which is another page")
            if raw_fallback.get("audience_tag") is not None and not isinstance(raw_fallback.get("audience_tag"), str):
                problems.append("the keyword fallback has a bad audience tag")
            fallback = {
                "intent": "fallback",
                "page_key": raw_fallback.get("page_key"),
                "audience_tag": raw_fallback.get("audience_tag"),
                "keywords": fb_keywords,
                "negative_keywords": fb_negatives,
                "page_address": raw_fallback.get("page_address"),
                "final_url": raw_fallback.get("final_url"),
            }
        except SearchRefusal as exc:
            problems.extend(exc.problems or [str(exc)])

    if problems:
        raise SearchRefusal("the Google Search plan is not valid", problems)
    checked = {
        "channel": GOOGLE_PLACE,
        "client_id": plan["client_id"],
        "workspace_id": plan["workspace_id"],
        "location_id": plan["location_id"],
        "run_id": plan["run_id"],
        "promise_id": plan["promise_id"],
        "destination_id": plan.get("destination_id"),
        "default_page_key": plan["default_page_key"],
        "objective": objective,
        "locations": locations,
        "ad": ad,
        "tracking_labels": labels,
        "intent_groups": groups,
        "keyword_fallback": fallback,
    }
    return checked


def fallback_choice(plan: Mapping[str, Any], reason: str) -> dict:
    """The separate keyword fallback's choice, shaped as F21's page_choice plus its final URL."""
    plan = validate_plan(plan)
    fallback = plan["keyword_fallback"]
    choice = {
        "intent": "fallback",
        "page_key": fallback["page_key"],
        "final_url": fallback["final_url"],
        "source_precision": "default",
        "reason": reason,
        "matched": None,
    }
    records.check_shape("page_choice", {key: choice[key] for key in ("page_key", "source_precision", "reason")})
    return choice


def resolve_keyword(plan: Mapping[str, Any], keyword_label: Any) -> dict:
    """Choose the intent group for a keyword label, or the separate fallback.

    Exact beats phrase beats broad; the longest (most words, then characters) matching keyword wins
    within those. A negative keyword excludes its group. No match, every group excluded, a tie
    between groups, or no label at all uses the separate fallback on the default page, with F21's
    source_precision 'default'. A match returns source_precision 'keyword'.
    """
    plan = validate_plan(plan)
    fallback = plan["keyword_fallback"]
    label = keyword_label.strip() if isinstance(keyword_label, str) else ""
    if not label:
        return fallback_choice(plan, "No keyword label arrived on the click, so the separate keyword fallback was used.")

    candidates: list[tuple[tuple[int, int, int], Mapping[str, Any], Mapping[str, str]]] = []
    excluded = False
    for group in plan["intent_groups"]:
        if any(keyword_matches(label, negative["text"], negative["match"])
               for negative in group["negative_keywords"]):
            excluded = True
            continue
        best_score, best_keyword = None, None
        for keyword in group["keywords"]:
            if keyword_matches(label, keyword["text"], keyword["match"]):
                normalised = normalise_keyword(keyword["text"])
                score = (MATCH_RANK[keyword["match"]], len(normalised.split()), len(normalised))
                if best_score is None or score > best_score:
                    best_score, best_keyword = score, keyword
        if best_keyword is not None:
            candidates.append((best_score, group, best_keyword))

    if not candidates:
        matched_fallback = [keyword for keyword in fallback["keywords"]
                            if keyword_matches(label, keyword["text"], keyword["match"])]
        if matched_fallback:
            reason = (f"The keyword matched the separate fallback keyword {matched_fallback[0]['text']!r}; "
                      "the fallback page was used.")
        elif excluded:
            reason = ("Negative keywords excluded every intent group for this click; the separate keyword "
                      "fallback was used.")
        else:
            reason = "No intent keyword matched; the separate keyword fallback was used."
        return fallback_choice(plan, reason)

    candidates.sort(key=lambda item: item[0], reverse=True)
    top_score = candidates[0][0]
    tied = [item for item in candidates if item[0] == top_score]
    if len(tied) > 1:
        return fallback_choice(plan, "The keyword matched more than one intent group equally; "
                                     "the separate keyword fallback was used.")
    _, group, keyword = candidates[0]
    choice = {
        "intent": group["intent"],
        "page_key": group["page_key"],
        "final_url": group["final_url"],
        "source_precision": "keyword",
        "reason": f"The keyword matched {keyword['text']!r} ({keyword['match']}) in the {group['intent']} intent group.",
        "matched": {"text": keyword["text"], "match": keyword["match"]},
    }
    records.check_shape("page_choice", {key: choice[key] for key in ("page_key", "source_precision", "reason")})
    return choice
