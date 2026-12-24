"""The rule model of promise routing (F21): which page a click goes to, and which promise a link names.

One pure function makes the page choice, `choose_page`, so the engine and the chooser script of F43 follow
the same rules. Every function here takes plain records and returns plain shapes; nothing is read, written
or sent. A page inside Convert & Flow cannot learn where a visitor is, so `place` is not a rule section:
it is aimed in the ad platform and that ad set gets its own tag.
"""
from __future__ import annotations

import hashlib
from datetime import date

from ...core.contracts import records, validate

RULE_SECTIONS = ("audience_tag", "keyword", "campaign", "ad_group", "ad", "device", "dates", "days", "hours")
PLACES = ("meta", "google_search", "youtube", "tiktok", "email", "text")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
# An experiment's split runs from when it is started until F45 stops it: the native splitter keeps sending
# visitors to version B while the analysis cohort is closed, matured or awaiting its decision.
SPLITTING_STATES = ("collecting", "holding", "closed_to_analysis", "awaiting_outcome_maturity", "awaiting_decision")
PRECISION_TRUST = ("own_answer", "known_contact_link", "ad_set", "ad", "keyword", "campaign", "visit", "default", "unknown")
PLACE_REASON = ("place is not a rule section: a page inside Convert & Flow cannot learn where a visitor is "
                "without a service outside it. Aim place in the ad platform and give that ad set its own tag.")


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def rule_problems(rules):
    """Every reason `rules` cannot be a page's rule sections, in plain words (empty when they can)."""
    if not isinstance(rules, dict):
        return ["rules must be an object of rule sections"]
    found = []
    for key in sorted(rules):
        if key == "place":
            found.append(PLACE_REASON)
        elif key not in RULE_SECTIONS:
            found.append(f"{key} is not a rule section. A page can set {', '.join(RULE_SECTIONS)}.")
    if not found:
        schema, name = validate.resolve("#/properties/pages/items/properties/rules", "destination.json")
        found.extend(str(problem) for problem in validate.problems(rules, schema, name, "rules"))
    return found


def _approved_tag(destination, labels):
    tag = labels.get("aud") if isinstance(labels, dict) else None
    return tag if isinstance(tag, str) and tag in destination["approved_tags"] else None


def _visit(local_time):
    """What the visit itself tells the rules: the device, the local date, the weekday and the hour."""
    try:
        day = date(int(local_time[0:4]), int(local_time[5:7]), int(local_time[8:10]))
    except ValueError:
        day = None
    return {"date": local_time[:10], "weekday": WEEKDAYS[day.weekday()] if day else None, "hour": int(local_time[11:13])}


def _section_matches(section, wanted, values):
    if section == "device":
        return values.get("device") in wanted
    if section == "dates":
        got = values.get("date")
        return isinstance(got, str) and wanted["from"] <= got <= wanted["to"]
    if section == "days":
        return values.get("weekday") in wanted
    if section == "hours":
        return values.get("hour") in wanted
    got = values.get(section)
    return got is not None and got in wanted


def _fits(rule_sections, values, tag):
    """Rule 1: a click fits a page only when every section the page has set matches. An empty section fits all."""
    for section, wanted in rule_sections.items():
        if section == "audience_tag":
            if tag is None or wanted != tag:
                return False
        elif not _section_matches(section, wanted, values):
            return False
    return True


def _rules_precision(rule_sections):
    """The most trusted signal by which a page with these rule sections is picked."""
    if "audience_tag" in rule_sections or "ad_group" in rule_sections:
        return "ad_set"
    for section in ("ad", "keyword", "campaign"):
        if section in rule_sections:
            return section
    return "visit" if rule_sections else "default"


def destination_precision(pages):
    """The source precision of a destination's mapping: the best signal any of its pages can be picked by."""
    precisions = [_rules_precision(page["rules"]) for page in pages if page["rules"]] or ["default"]
    return min(precisions, key=PRECISION_TRUST.index)


def _choice(page_key, precision, reason):
    return records.check_shape("page_choice", {"page_key": page_key, "source_precision": precision, "reason": reason})


def _shared(destination, share_key, pool):
    """Rule 3: pages that fit equally share traffic evenly, always the same way for one visit key."""
    if len(pool) == 1:
        return pool[0]
    ordered = sorted(pool, key=lambda page: page["page_key"])
    digest = hashlib.sha256(records.canonical([destination["destination_id"], share_key,
                                               [page["page_key"] for page in ordered]]).encode("utf-8")).hexdigest()
    return ordered[int(digest, 16) % len(ordered)]


def _default_choice(destination, live_by_key):
    key = destination["default_page_key"]
    if key in live_by_key:
        return _choice(key, "default", "Nothing fits better, so this is the main page.")
    return _choice(None, "default", "Nothing fits and the default page is not published, so no page takes traffic.")


def _precision(click, page, tag):
    if tag is not None and page["rules"].get("audience_tag") == tag:
        if click["labels"].get("pick") == "1":
            return "own_answer"
        return "known_contact_link" if click["link_from"] == "message" else "ad_set"
    return _rules_precision(page["rules"])


def choose_page(destination, click):
    """The one pure function that makes the page choice (F21 rules 1 to 7) for one click on one destination."""
    records.check("destination", destination)
    records.check_shape("click", click)
    live = [page for page in destination["pages"] if page["state"] == "published"]
    live_by_key = {page["page_key"]: page for page in live}
    if not destination["pages"]:
        return _choice(None, "default", "This promise has one target and no audience pages to choose between.")
    labels, values = click["labels"], {**click["labels"], "device": click["device"], **_visit(click["local_time"])}
    tag = _approved_tag(destination, labels)
    own, remembered = labels.get("pick") == "1", click["remembered_page"]

    # Rule 3 and rule 7: a returning visitor keeps the page first shown; a tag from an ad or message link
    # does not replace it, but the person's own answer (pick=1) does.
    if remembered in live_by_key and not (own and tag is not None):
        return _choice(remembered, "visit", "The page this visitor saw before.")

    fitting = [page for page in live if _fits(page["rules"], values, tag)]
    if tag is not None:
        tagged = [page for page in fitting if page["rules"].get("audience_tag") == tag]
        if tagged:
            fitting = tagged  # rule 7: a page whose tag matches outranks every page without a tag
    if not fitting:
        return _default_choice(destination, live_by_key)

    # Rules 2 and 3: the closest fit wins; equal fits share traffic.
    top = max(len(page["rules"]) for page in fitting)
    pool = [page for page in fitting if len(page["rules"]) == top]
    chosen = _shared(destination, click["share_key"], pool)
    precision = _precision(click, chosen, tag)
    if own and precision == "own_answer":
        reason = f"The person's own answer names the tag {tag}."
    elif top == 0:
        reason = "Nothing fits better, so this is the main page."
    elif len(pool) > 1:
        reason = f"Pages fit equally, and the visit key picked this one ({plural(top, 'rule section')} match)."
    else:
        reason = f"This page fits the click best ({plural(top, 'rule section')} match)."
    return _choice(chosen["page_key"], precision, reason)


def _source(promise_id, destination_id, precision, link_version):
    return records.check_shape("resolved_source", {"promise_id": promise_id, "destination_id": destination_id,
                                                   "source_precision": precision, "link_version": link_version})


def _default_source(destinations):
    """The approved generic default for an unknown, wrong or conflicting label, or unknown when there is none."""
    for destination in destinations:
        if destination["approved_default"]["approval_id"] is not None:
            return _source(destination["promise_id"], destination["destination_id"], "default", destination["link_version"])
    return _source(None, None, "unknown", None)


def resolve_source(destinations, labels):
    """The resolved_source shape for labels on a link: which promise and destination the link names.

    Labels are matched against the pages' rule sections only (a link carries no device, day or hour). The
    most specific fitting page names its destination; two promises fitting equally well are a conflict and
    give the approved default, marked `default`, or `unknown` when the owner has approved none.
    """
    labels = labels if isinstance(labels, dict) else {}
    checked = [records.check("destination", destination) for destination in destinations]
    scored = []
    for destination in checked:
        tag = _approved_tag(destination, labels)
        fitting = [page for page in destination["pages"] if _fits(page["rules"], labels, tag)]
        if tag is not None:
            tagged = [page for page in fitting if page["rules"].get("audience_tag") == tag]
            if tagged:
                fitting = tagged  # rule 7: a page whose tag matches outranks every page without a tag
        if fitting:
            best = max(len(page["rules"]) for page in fitting)
            scored.append((best, destination, [page for page in fitting if len(page["rules"]) == best], tag))
    if scored:
        top = max(item[0] for item in scored)
        winners = [item for item in scored if item[0] == top]
        if len(winners) == 1:
            _, destination, pages, tag = winners[0]
            precisions = []
            for page in pages:
                if tag is not None and page["rules"].get("audience_tag") == tag:
                    precisions.append("own_answer" if labels.get("pick") == "1" else "ad_set")
                else:
                    precisions.append(_rules_precision(page["rules"]))
            precision = min(precisions, key=PRECISION_TRUST.index)
            return _source(destination["promise_id"], destination["destination_id"], precision, destination["link_version"])
    return _default_source(checked)


def _with_tag(address, tag):
    """The page's own address with its approved tag on it, keeping any fragment last."""
    if not tag:
        return address
    base, mark, fragment = address.partition("#")
    return f"{base}{'&' if '?' in base else '?'}aud={tag}{mark}{fragment}"


def links_for(destination):
    """The link list of one destination: each page's own Convert & Flow address, with its approved tag, for every place."""
    records.check("destination", destination)
    links = []
    for page in destination["pages"]:
        if not page["address"]:
            continue
        tag = page["rules"].get("audience_tag")
        address = _with_tag(page["address"], tag)
        for place in PLACES:
            links.append(records.check_shape("link", {"page_key": page["page_key"], "audience_tag": tag,
                                                      "place": place, "address": address}))
    return links


def page_versions(destination, page_key, test):
    """A page_versions shape: which versions take this page's visitors while `test`, the page's own Experiment
    or None, runs. Only a published page takes traffic, and only a running test of this page sends any to B."""
    records.check("destination", destination)
    if test is not None:
        records.check("experiment", test)
    page = next((item for item in destination["pages"] if item["page_key"] == page_key), None)
    letters = [version["version"] for version in page["versions"]] if page else []
    live = page is not None and page["state"] == "published" and "A" in letters
    split = (live and test is not None and test["state"] in SPLITTING_STATES
             and test["route"] == {"destination_id": destination["destination_id"], "page_key": page_key}
             and sorted(letters) == ["A", "B"])
    return records.check_shape("page_versions", {"takes_traffic": live, "versions": ["A", "B"] if split else (["A"] if live else [])})
