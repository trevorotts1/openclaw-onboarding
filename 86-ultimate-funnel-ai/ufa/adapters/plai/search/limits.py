"""Google Search ad limits and field checks (F18).

These are Google's own Responsive Search Ad limits: 3 to 15 headlines of 30 characters, 2 to 4
descriptions of 90 characters, up to two display paths of 15 characters, and keywords of at most
80 characters and 10 words. None of Skill 48's Meta limits (its 125-character hook, three calls
to action, headline shapes, placements or ten-ad batch) is reused here. A Meta-only field is
refused by name rather than being accepted or mapped.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

from ufa.core.contracts.interfaces import Refusal

GOOGLE_SEARCH_LIMITS = {
    "min_headlines": 3,
    "max_headlines": 15,
    "headline_chars": 30,
    "min_descriptions": 2,
    "max_descriptions": 4,
    "description_chars": 90,
    "max_paths": 2,
    "path_chars": 15,
    "keyword_chars": 80,
    "keyword_words": 10,
}

MATCH_TYPES = ("broad", "phrase", "exact")

# Explicit Google Search objectives. "traffic", "awareness", "engagement" and the other Meta
# objectives are not accepted: there is no default traffic objective.
SUPPORTED_OBJECTIVES = (
    "search_leads",
    "search_sales",
    "search_website_traffic",
    "search_local_visits",
    "search_phone_calls",
)
META_OBJECTIVES = ("traffic", "awareness", "engagement", "video_views", "messages", "lead_generation",
                   "app_promotion", "catalog_sales", "store_traffic")

SEARCH_AD_FIELDS = ("headlines", "descriptions", "paths")
# A Meta creative's fields, which have no place in a Google Search ad.
META_ONLY_FIELDS = ("primary_text", "overlay", "image", "image_url", "media_id", "placements",
                    "call_to_action", "cta", "ad_set_id", "creative_ids", "compatible_with",
                    "allowed_combinations")

# The tracking labels every Google Search final URL carries. The UTM labels serve analytics and
# the plain labels are the ones F21 reads from the link (keyword, campaign, ad_group, ad). All
# values are Google ValueTrack placeholders or fixed tokens; nothing personal is ever put here.
DEFAULT_TRACKING_LABELS = {
    "utm_source": "google",
    "utm_medium": "cpc",
    "utm_campaign": "{campaignid}",
    "utm_term": "{keyword}",
    "utm_content": "{adgroupid}",
    "keyword": "{keyword}",
    "campaign": "{campaignid}",
    "ad_group": "{adgroupid}",
    "ad": "{creative}",
}
TRACKING_LABEL_RULES = {
    "utm_source": ({"google"}, "utm_source must be google"),
    "utm_medium": ({"cpc"}, "utm_medium must be cpc"),
    "utm_campaign": (None, "utm_campaign must carry {campaignid} or {campaign}, or a plain campaign token"),
    "utm_term": ({"{keyword}"}, "utm_term must be {keyword}"),
    "utm_content": ({"{adgroupid}", "{adgroup}", "{creative}"},
                    "utm_content must carry an ad group or ad ValueTrack value"),
    "keyword": ({"{keyword}"}, "keyword must be {keyword}"),
    "campaign": ({"{campaignid}", "{campaign}"}, "campaign must be {campaignid} or {campaign}"),
    "ad_group": ({"{adgroupid}", "{adgroup}"}, "ad_group must be {adgroupid} or {adgroup}"),
    "ad": ({"{creative}"}, "ad must be {creative}"),
}
OPTIONAL_TRACKING_LABELS = {
    "matchtype": {"{matchtype}"},
    "network": {"{network}"},
    "device": {"{device}"},
    "loc_physical_ms": {"{loc_physical_ms}"},
    "gclid": {"{gclid}"},
    "gbraid": {"{gbraid}"},
    "wbraid": {"{wbraid}"},
}
VALUETRACK_PLACEHOLDERS = frozenset({
    "{keyword}", "{searchterm}", "{campaignid}", "{campaign}", "{adgroupid}", "{adgroup}",
    "{creative}", "{matchtype}", "{network}", "{device}", "{devicemodel}",
    "{targetid}", "{loc_physical_ms}", "{loc_interest_ms}", "{placement}", "{gclid}",
    "{gbraid}", "{wbraid}", "{ifsearch}", "{ifcontent}", "{ifmobile}", "{ifnotmobile}",
})
SAFE_CAMPAIGN_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
PLACEHOLDER_TOKEN = re.compile(r"\{[^{}\s]+\}")
LOCATION_PATTERN = re.compile(r"^geoTargetConstants/[0-9]{1,12}$")
INTENT_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
EMAIL_LIKE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
PLACEHOLDER_TEXT = re.compile(r"(?i)^(?:headline|description|keyword|text)[ _-]?\d+$")
DEFAULT_WORDS = {"all", "any", "default", "global", "all locations", "worldwide", "*"}
PERSONAL_KEY_WORDS = ("email", "e-mail", "mail", "phone", "mobile", "name", "address", "ssn", "dob",
                      "birth", "contact")


class SearchRefusal(Refusal):
    """The campaign, ad or handoff input is refused and nothing is sent or written."""

    code = "invalid_input"

    def __init__(self, message, problems: Sequence[str] = ()):
        self.problems = list(problems)
        if self.problems:
            message = f"{message}: " + "; ".join(self.problems)
        super().__init__(message)


def _looks_like_placeholder(text: str) -> bool:
    stripped = text.strip()
    lowered = stripped.lower()
    return (bool(PLACEHOLDER_TEXT.match(stripped)) or "lorem ipsum" in lowered
            or stripped.startswith("{{") or stripped.endswith("}}"))


def _clean_line(text: Any, field: str, limit: int, problems: list) -> Optional[str]:
    if not isinstance(text, str):
        problems.append(f"{field} must be text")
        return None
    if "\n" in text or "\r" in text:
        problems.append(f"{field} must be one line")
        return None
    cleaned = text.strip()
    if not cleaned:
        problems.append(f"{field} is empty")
        return None
    if len(cleaned) > limit:
        problems.append(f"{field} is {len(cleaned)} characters; Google Search allows {limit}: {cleaned!r}")
    if _looks_like_placeholder(cleaned):
        problems.append(f"{field} looks like a placeholder, not approved words: {cleaned!r}")
    return cleaned


def check_headlines(headlines: Any) -> list[str]:
    """The headlines, in order, when they fit Google Search's 3 to 15 by 30 characters."""
    problems: list[str] = []
    if not isinstance(headlines, (list, tuple)):
        raise SearchRefusal("headlines must be a list of 3 to 15 lines")
    limit = GOOGLE_SEARCH_LIMITS
    if not limit["min_headlines"] <= len(headlines) <= limit["max_headlines"]:
        problems.append(f"a Google Search ad holds {limit['min_headlines']} to {limit['max_headlines']} "
                        f"headlines, not {len(headlines)}")
    cleaned = [_clean_line(item, f"headline {number}", limit["headline_chars"], problems)
               for number, item in enumerate(headlines, 1)]
    if problems:
        raise SearchRefusal("the headlines do not fit Google Search", problems)
    return cleaned


def check_descriptions(descriptions: Any) -> list[str]:
    """The descriptions, in order, when they fit Google Search's 2 to 4 by 90 characters."""
    problems: list[str] = []
    if not isinstance(descriptions, (list, tuple)):
        raise SearchRefusal("descriptions must be a list of 2 to 4 lines")
    limit = GOOGLE_SEARCH_LIMITS
    if not limit["min_descriptions"] <= len(descriptions) <= limit["max_descriptions"]:
        problems.append(f"a Google Search ad holds {limit['min_descriptions']} to {limit['max_descriptions']} "
                        f"descriptions, not {len(descriptions)}")
    cleaned = [_clean_line(item, f"description {number}", limit["description_chars"], problems)
               for number, item in enumerate(descriptions, 1)]
    if problems:
        raise SearchRefusal("the descriptions do not fit Google Search", problems)
    return cleaned


def check_paths(paths: Any) -> list[str]:
    """Up to two display paths of 15 characters each."""
    if paths is None:
        return []
    problems: list[str] = []
    if not isinstance(paths, (list, tuple)):
        raise SearchRefusal("paths must be a list")
    limit = GOOGLE_SEARCH_LIMITS
    if len(paths) > limit["max_paths"]:
        problems.append(f"a Google Search ad holds at most {limit['max_paths']} display paths, not {len(paths)}")
    cleaned = []
    for number, item in enumerate(paths, 1):
        value = _clean_line(item, f"path {number}", limit["path_chars"], problems)
        if value is not None:
            if any(char.isspace() for char in value) or any(char in "/?#" for char in value):
                problems.append(f"path {number} must be one plain path part: {value!r}")
        cleaned.append(value)
    if problems:
        raise SearchRefusal("the display paths do not fit Google Search", problems)
    return cleaned


def validate_google_search(ad: Any) -> dict:
    """A Google Search ad with its headlines, descriptions and display paths checked.

    A Meta-only field is refused by name, and the limits above are Google's, never Meta's.
    """
    if not isinstance(ad, Mapping):
        raise SearchRefusal("a Google Search ad must be an object")
    problems: list[str] = []
    for field in ad:
        if field in META_ONLY_FIELDS:
            problems.append(f"{field} is a Meta field and is not part of a Google Search ad")
        elif field not in SEARCH_AD_FIELDS:
            problems.append(f"{field} is not a Google Search ad field")
    if problems:
        raise SearchRefusal("the ad is not a Google Search ad", problems)
    if "headlines" not in ad or "descriptions" not in ad:
        raise SearchRefusal("a Google Search ad names headlines and descriptions")
    return {
        "headlines": check_headlines(ad["headlines"]),
        "descriptions": check_descriptions(ad["descriptions"]),
        "paths": check_paths(ad.get("paths")),
    }


def normalise_keyword(text: str) -> str:
    """Lower-case word tokens with punctuation and extra spaces gone, for matching only."""
    return " ".join(re.findall(r"[^\W_]+", text.lower(), re.UNICODE))


def keyword_matches(query: str, keyword: str, match: str) -> bool:
    """Whether a search phrase fits a keyword under broad, phrase or exact matching."""
    query_tokens, keyword_tokens = normalise_keyword(query).split(), normalise_keyword(keyword).split()
    if not query_tokens or not keyword_tokens:
        return False
    if match == "exact":
        return query_tokens == keyword_tokens
    if match == "phrase":
        width = len(keyword_tokens)
        return any(query_tokens[i:i + width] == keyword_tokens for i in range(len(query_tokens) - width + 1))
    if match == "broad":
        return all(token in query_tokens for token in keyword_tokens)
    return False


def check_keywords(keywords: Any, *, field: str = "keywords") -> list[dict]:
    """Keywords as {'text', 'match'} records, each inside Google's limits."""
    if keywords is None:
        return []
    if not isinstance(keywords, (list, tuple)):
        raise SearchRefusal(f"{field} must be a list")
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    cleaned: list[dict] = []
    limit = GOOGLE_SEARCH_LIMITS
    for number, item in enumerate(keywords, 1):
        if isinstance(item, str):
            text, match = item, "broad"
        elif isinstance(item, Mapping):
            extra = set(item) - {"text", "match"}
            if extra:
                problems.append(f"{field} {number} has unknown field(s): {', '.join(sorted(extra))}")
            text, match = item.get("text"), item.get("match", "broad")
        else:
            problems.append(f"{field} {number} must be text or an object with text and match")
            continue
        if not isinstance(text, str):
            problems.append(f"{field} {number} is missing its text")
            continue
        if match not in MATCH_TYPES:
            problems.append(f"{field} {number} match {match!r} is not one of {', '.join(MATCH_TYPES)}")
            continue
        if "\n" in text or "\r" in text:
            problems.append(f"{field} {number} must be one line")
            continue
        normalised = " ".join(text.strip().split())
        if not normalised:
            problems.append(f"{field} {number} is empty")
            continue
        if normalised.startswith("-"):
            problems.append(f"{field} {number} starts with '-'; give negatives in negative_keywords with a match type")
        if any(char in normalised for char in '[]"'):
            problems.append(f"{field} {number} carries match-type punctuation; give the match type separately")
        if len(normalised) > limit["keyword_chars"]:
            problems.append(f"{field} {number} is {len(normalised)} characters; Google Search allows "
                            f"{limit['keyword_chars']}")
        if len(normalised.split()) > limit["keyword_words"]:
            problems.append(f"{field} {number} has {len(normalised.split())} words; Google Search allows "
                            f"{limit['keyword_words']}")
        if _looks_like_placeholder(normalised):
            problems.append(f"{field} {number} looks like a placeholder: {normalised!r}")
        key = (normalise_keyword(normalised), match)
        if key in seen:
            problems.append(f"{field} {number} repeats {normalised!r} ({match})")
        seen.add(key)
        cleaned.append({"text": normalised, "match": match})
    if problems:
        raise SearchRefusal(f"the {field} do not fit Google Search", problems)
    return cleaned


def check_negatives(negatives: Sequence[dict], positives: Sequence[dict]) -> None:
    """Refuse a negative keyword that blocks one of the group's own positive keywords."""
    problems = []
    for negative in negatives:
        for positive in positives:
            if keyword_matches(positive["text"], negative["text"], negative["match"]):
                problems.append(f"negative keyword {negative['text']!r} ({negative['match']}) blocks "
                                f"the group's own keyword {positive['text']!r} ({positive['match']})")
    if problems:
        raise SearchRefusal("the negative keywords block their own group", problems)


def check_objective(objective: Any) -> str:
    """An explicit Google Search objective; no Meta objective and no default traffic objective."""
    if objective is None or (isinstance(objective, str) and not objective.strip()):
        raise SearchRefusal("objective is required; no default traffic objective is assumed for Google Search")
    if not isinstance(objective, str):
        raise SearchRefusal("objective must be text")
    value = objective.strip()
    if value in META_OBJECTIVES:
        raise SearchRefusal(f"{value!r} is a Meta objective and is not used for Google Search")
    if value not in SUPPORTED_OBJECTIVES:
        raise SearchRefusal(f"{value!r} is not a supported Google Search objective",
                            [f"use one of: {', '.join(SUPPORTED_OBJECTIVES)}"])
    return value


def check_locations(locations: Any) -> list[str]:
    """One or more explicit Google geo targets; no blank and no default/worldwide location."""
    if not isinstance(locations, (list, tuple)) or not locations:
        raise SearchRefusal("locations must name at least one Google geo target")
    problems: list[str] = []
    cleaned: list[str] = []
    for number, item in enumerate(locations, 1):
        if not isinstance(item, str):
            problems.append(f"location {number} must be text")
            continue
        value = item.strip()
        if not value:
            problems.append(f"location {number} is empty")
        elif value.lower() in DEFAULT_WORDS:
            problems.append(f"location {number} is the default {value!r}; name the real Google geo target")
        elif not LOCATION_PATTERN.match(value):
            problems.append(f"location {number} {value!r} is not a Google geo target constant "
                            f"(geoTargetConstants/<number>)")
        elif value in cleaned:
            problems.append(f"location {number} repeats {value!r}")
        else:
            cleaned.append(value)
    if problems:
        raise SearchRefusal("the locations are not valid Google Search targeting", problems)
    return cleaned


def _pii_in_key(key: str) -> bool:
    lowered = key.lower()
    return any(word in lowered for word in PERSONAL_KEY_WORDS)


def _pii_problems(pairs: Sequence[tuple[str, str]], where: str) -> list[str]:
    problems = []
    for key, value in pairs:
        if _pii_in_key(key):
            problems.append(f"{where} carries personal detail under {key!r}")
        if EMAIL_LIKE.search(value):
            problems.append(f"{where} carries an e-mail address under {key!r}")
    return problems


def find_personal_details(pairs: Sequence[tuple[str, str]], where: str = "link") -> list[str]:
    """Personal-detail keys or e-mail values found in URL labels; empty when clean."""
    return _pii_problems(pairs, where)


def check_tracking_labels(labels: Any) -> dict:
    """The tracking labels every Google Search final URL carries, checked against ValueTrack."""
    if not isinstance(labels, Mapping):
        raise SearchRefusal("tracking_labels must be an object")
    problems: list[str] = []
    cleaned: dict[str, str] = {}
    allowed = set(TRACKING_LABEL_RULES) | set(OPTIONAL_TRACKING_LABELS)
    for key, value in labels.items():
        if not isinstance(key, str) or key not in allowed:
            problems.append(f"tracking label {key!r} is not an approved Google Search tracking label")
            continue
        if not isinstance(value, str) or not value.strip():
            problems.append(f"tracking label {key!r} is empty")
            continue
        value = value.strip()
        if _pii_in_key(key) or EMAIL_LIKE.search(value):
            problems.append(f"tracking label {key!r} carries personal detail")
        for token in PLACEHOLDER_TOKEN.findall(value):
            if token not in VALUETRACK_PLACEHOLDERS:
                problems.append(f"tracking label {key!r} uses unknown ValueTrack placeholder {token!r}")
        if key in TRACKING_LABEL_RULES:
            allowed_values, rule_text = TRACKING_LABEL_RULES[key]
            if allowed_values is not None and value not in allowed_values:
                problems.append(f"{rule_text}; got {value!r}")
            elif key == "utm_campaign" and allowed_values is None:
                if not ("{campaignid}" in value or "{campaign}" in value or SAFE_CAMPAIGN_TOKEN.match(value)):
                    problems.append(rule_text)
        elif key in OPTIONAL_TRACKING_LABELS and value not in OPTIONAL_TRACKING_LABELS[key]:
            problems.append(f"{key} must be one of {', '.join(sorted(OPTIONAL_TRACKING_LABELS[key]))}; got {value!r}")
        cleaned[key] = value
    missing = [key for key in DEFAULT_TRACKING_LABELS if key not in cleaned]
    if missing:
        problems.append(f"missing tracking label(s): {', '.join(missing)}")
    if problems:
        raise SearchRefusal("the tracking labels are not valid for Google Search", problems)
    return {key: cleaned[key] for key in (*DEFAULT_TRACKING_LABELS, *(k for k in sorted(cleaned) if k not in DEFAULT_TRACKING_LABELS))}


def tracking_labels(overrides: Optional[Mapping] = None) -> dict:
    """The defaults, with any approved overrides, checked together."""
    labels = dict(DEFAULT_TRACKING_LABELS)
    if overrides is not None:
        if not isinstance(overrides, Mapping):
            raise SearchRefusal("tracking_labels must be an object")
        labels.update(overrides)
    return check_tracking_labels(labels)
