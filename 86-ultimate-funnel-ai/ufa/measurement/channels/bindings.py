"""Per-client Google and TikTok tracking bindings (F35).

`bind_google` and `bind_tiktok` return checked binding dicts. `bind_all` checks a set and refuses
any account, Pixel, advertiser or conversion label bound to two different clients, so one client's
traffic can never reach another client's destination. Nothing here calls, publishes or writes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from ufa.core.contracts import interfaces

from .rules import (
    ADS_ID_RE, ADS_LABEL_RE, BOUND_AT, ChannelRefusal, EVENT_NAME_RE, GA4_ID_RE,
    GOOGLE_ACTION_EVENT, GOOGLE_EVENTS, GOOGLE_PRIMARY_GOALS, GOOGLE_TAGS, INTERFACE_EVENTS, NATIVE_EVENTS,
    NATIVE_FORMS, PII_KEYS, PLATFORMS, Problem, TIKTOK_ADVERTISER_RE, TIKTOK_EVENTS, TIKTOK_PIXEL_RE,
    TIKTOK_TAGS, VIDEO_VIEW_EVENT, ga4_event_name, google_action, plain_id, plain_time, secret_key,
    tiktok_action, unsafe_text,
)

GOOGLE_ALLOWED_EVENTS = (*INTERFACE_EVENTS, *GOOGLE_EVENTS, VIDEO_VIEW_EVENT)
TIKTOK_ALLOWED_EVENTS = (*INTERFACE_EVENTS, *TIKTOK_EVENTS)
GOOGLE_NATIVE_EXCEPTIONS = {"convert_and_flow_native": "convert_and_flow"}
TIKTOK_NATIVE_EXCEPTIONS = {"tiktok_in_app": "tiktok_native", "convert_and_flow_native": "convert_and_flow"}
SENDERS = ("convert_and_flow", "tiktok_native")


def _refuse(message: str, problems: Sequence[Problem] = (), code: str = "invalid_input") -> None:
    raise ChannelRefusal(message, code=code, problems=problems)


def _named(client_id: Any, location_id: Any) -> None:
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    if not plain_id(client_id):
        _refuse("client_id must be an opaque id")
    if not plain_id(location_id):
        _refuse("location_id must be an opaque id")


ID_VALUE_FIELDS = {"advertiser_id", "ga4_measurement_id", "ads_customer_id", "pixel_id", "conversion_id",
                   "conversion_label", "destination_id", "binding_id", "client_id", "location_id", "converted_at",
                   "primary_destination_id", "event", "action", "ga4_event", "primary_goal", "allowed_events", "events"}


def _text_problems(value: Any, where: str, known_id: bool = False) -> List[Problem]:
    """No secret, personal detail or client identity text may sit inside a binding."""
    found: List[Problem] = []
    if isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{key}" if where else str(key)
            if secret_key(key) and item is not None:
                found.append(Problem(inside, "secret", "a secret field never goes into a binding"))
            if str(key).lower() in PII_KEYS:
                found.append(Problem(inside, "pii", "a raw personal detail field never goes into a binding"))
            found += _text_problems(item, inside, key in ID_VALUE_FIELDS)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += _text_problems(item, f"{where}[{i}]", known_id)
    elif isinstance(value, str):
        kind = unsafe_text(value)
        # A phone-shaped number in a field whose own pattern is already checked (an advertiser ID) is not PII.
        if kind == "secret" or (kind == "pii" and not known_id):
            found.append(Problem(where, f"{kind}", "looks like a secret or raw personal detail"))
    return found


def _pairing_problems(binding: Dict[str, Any]) -> List[Problem]:
    pairing = binding.get("pairing")
    if not isinstance(pairing, dict):
        return [Problem("pairing", "missing", "a TikTok binding names its Pixel and Events API pair")]
    wanted = {"browser": "pixel", "server": "events_api", "event_id_field": "event_id",
              "dedupe_key": "event_id", "same_event_name": True, "events": list(TIKTOK_EVENTS)}
    found = []
    for field, value in wanted.items():
        if pairing.get(field) != value:
            found.append(Problem(f"pairing.{field}", "not_allowed", f"must be {value!r}"))
    return found


def _consent_problems(binding: Dict[str, Any], tags: Sequence[str], analytics: bool) -> List[Problem]:
    consent = binding.get("consent")
    if not isinstance(consent, dict):
        return [Problem("consent", "missing", "a binding names its required consent categories")]
    found = []
    if consent.get("required_advertising") != list(tags):
        found.append(Problem("consent.required_advertising", "not_allowed", "must list the platform's advertising consent keys"))
    if analytics and consent.get("required_analytics") != ["analytics_storage"]:
        found.append(Problem("consent.required_analytics", "not_allowed", "GA4 needs analytics_storage"))
    if consent.get("default") != "denied":
        found.append(Problem("consent.default", "consent_order", "consent defaults are denied before anything is sent"))
    return found


def _native_exception_problems(binding: Dict[str, Any]) -> List[Problem]:
    exceptions = binding.get("native_form_exceptions")
    if not isinstance(exceptions, dict):
        return [Problem("native_form_exceptions", "missing", "a binding names which native form exceptions it allows")]
    found = []
    for form, sender in exceptions.items():
        if form not in NATIVE_FORMS:
            found.append(Problem(f"native_form_exceptions.{form}", "not_allowed", "not a known native form"))
        elif sender is not None and sender not in SENDERS:
            found.append(Problem(f"native_form_exceptions.{form}", "not_allowed", "not a known sender"))
    if binding["platform"] == "google":
        if exceptions.get("convert_and_flow_native") != "convert_and_flow":
            found.append(Problem("native_form_exceptions.convert_and_flow_native", "missing", "a Convert & Flow lead uses its own record"))
        if exceptions.get("tiktok_in_app") is not None:
            found.append(Problem("native_form_exceptions.tiktok_in_app", "not_allowed", "Google has no route for a TikTok in-app form"))
    else:
        if exceptions.get("tiktok_in_app") != "tiktok_native":
            found.append(Problem("native_form_exceptions.tiktok_in_app", "missing", "a TikTok lead form uses its native lead record"))
        if exceptions.get("convert_and_flow_native") != "convert_and_flow":
            found.append(Problem("native_form_exceptions.convert_and_flow_native", "missing", "a Convert & Flow lead uses its own record"))
    return found


def _action_problems(binding: Dict[str, Any], platform: str) -> List[Problem]:
    found: List[Problem] = []
    actions = binding.get("actions")
    goal = binding.get("primary_goal")
    events = GOOGLE_EVENTS if platform == "google" else TIKTOK_EVENTS
    if goal not in events:
        found.append(Problem("primary_goal", "not_allowed", "the primary goal is one of this platform's conversion events"))
    if not isinstance(actions, list) or len(actions) != len(events):
        found.append(Problem("actions", "wrong_count", "a binding holds one action for each conversion event"))
        return found
    seen_events, seen_destinations, primaries = set(), set(), []
    for i, action in enumerate(actions):
        where = f"actions[{i}]"
        if not isinstance(action, dict):
            found.append(Problem(where, "wrong_type", "an action is an object"))
            continue
        event = action.get("event")
        if event not in events:
            found.append(Problem(f"{where}.event", "not_allowed", "not a conversion event of this platform"))
            continue
        if event in seen_events:
            found.append(Problem(f"{where}.event", "duplicate", "an event is listed twice"))
        seen_events.add(event)
        expected_action = google_action(event) if platform == "google" else tiktok_action(event)
        if action.get("action") != expected_action:
            found.append(Problem(f"{where}.action", "not_allowed", f"must be {expected_action!r}"))
        if platform == "google":
            if action.get("ga4_event") != ga4_event_name(event):
                found.append(Problem(f"{where}.ga4_event", "not_allowed", "must be the GA4 event name F33's template sends"))
            if action.get("conversion_id") != binding.get("ads_customer_id"):
                found.append(Problem(f"{where}.conversion_id", "not_allowed", "must be this client's Ads account"))
            label = action.get("conversion_label")
            if not isinstance(label, str) or not ADS_LABEL_RE.match(label):
                found.append(Problem(f"{where}.conversion_label", "bad_form", "not in the required form"))
            destination = f"{action.get('conversion_id')}:{label}"
        else:
            destination = f"{binding.get('pixel_id')}:{event}"
        if action.get("destination_id") != destination:
            found.append(Problem(f"{where}.destination_id", "not_allowed", "must name this client's own destination"))
        if not isinstance(action.get("primary"), bool):
            found.append(Problem(f"{where}.primary", "wrong_type", "must be true or false"))
        elif action["primary"]:
            primaries.append(action)
        if destination in seen_destinations:
            found.append(Problem(f"{where}.destination_id", "duplicate", "a destination is listed twice"))
        seen_destinations.add(destination)
    if len(primaries) != 1:
        found.append(Problem("actions", "duplicate_primary", "exactly one primary conversion source is allowed"))
    else:
        primary = primaries[0]
        expected = google_action(goal) if platform == "google" and goal in events else (tiktok_action(goal) if goal in events else None)
        if primary.get("action") != expected:
            found.append(Problem("primary_goal", "not_allowed", "the primary goal names the one primary action"))
        if binding.get("primary_destination_id") != primary.get("destination_id"):
            found.append(Problem("primary_destination_id", "not_allowed", "must be the primary action's destination"))
    return found


def binding_problems(binding: Any) -> List[Problem]:
    """Every way a binding breaks F35's rules; an empty list means it is safe to use."""
    if not isinstance(binding, dict):
        return [Problem("", "wrong_type", "a binding is an object")]
    found: List[Problem] = []
    platform = binding.get("platform")
    if binding.get("schema_version") != "1.0":
        found.append(Problem("schema_version", "unsupported_version", "must be 1.0"))
    if platform not in PLATFORMS:
        return found + [Problem("platform", "not_allowed", "a binding is google or tiktok")]
    for field in ("client_id", "location_id", "binding_id"):
        if not plain_id(binding.get(field)):
            found.append(Problem(field, "bad_form", "must be an opaque id"))
    if not plain_time(binding.get("converted_at")):
        found.append(Problem("converted_at", "bad_form", "must be a UTC time"))
    allowed = binding.get("allowed_events")
    if not isinstance(allowed, list) or any(not isinstance(e, str) or not EVENT_NAME_RE.match(e) for e in allowed) or len(set(allowed)) != len(allowed):
        found.append(Problem("allowed_events", "bad_form", "must be unique internal event names"))
        allowed = []
    if any(event in NATIVE_EVENTS for event in allowed):
        found.append(Problem("allowed_events", "not_allowed", "a web tag never claims a native lead or chat reply"))
    if platform == "google":
        if not isinstance(binding.get("ga4_measurement_id"), str) or not GA4_ID_RE.match(binding["ga4_measurement_id"]):
            found.append(Problem("ga4_measurement_id", "bad_form", "a GA4 measurement ID looks like G-XXXX"))
        if not isinstance(binding.get("ads_customer_id"), str) or not ADS_ID_RE.match(binding["ads_customer_id"]):
            found.append(Problem("ads_customer_id", "bad_form", "an Ads account looks like AW-1234567"))
        if set(allowed) != set(GOOGLE_ALLOWED_EVENTS):
            found.append(Problem("allowed_events", "not_allowed", "a Google binding carries the web events, the two conversions and video views apart"))
        views = binding.get("video_views")
        if not isinstance(views, dict) or views.get("separate") is not True or views.get("event") != VIDEO_VIEW_EVENT \
                or views.get("counts_as_primary") is not False or views.get("click_credit") is not False:
            found.append(Problem("video_views", "not_allowed", "video views stay separate from clicks and primary conversions"))
        found += _consent_problems(binding, GOOGLE_TAGS, True)
    else:
        if not isinstance(binding.get("pixel_id"), str) or not TIKTOK_PIXEL_RE.match(binding["pixel_id"]):
            found.append(Problem("pixel_id", "bad_form", "a TikTok Pixel ID is letters and digits"))
        if not isinstance(binding.get("advertiser_id"), str) or not TIKTOK_ADVERTISER_RE.match(binding["advertiser_id"]):
            found.append(Problem("advertiser_id", "bad_form", "a TikTok advertiser ID is digits"))
        if set(allowed) != set(TIKTOK_ALLOWED_EVENTS):
            found.append(Problem("allowed_events", "not_allowed", "a TikTok binding carries the web events and the two conversions"))
        found += _pairing_problems(binding)
        found += _consent_problems(binding, TIKTOK_TAGS, False)
    found += _native_exception_problems(binding)
    found += _action_problems(binding, platform)
    found += _text_problems(binding, "")
    return found


def bind_google(client_id: str, location_id: str, *, ga4_measurement_id: str, ads_customer_id: str,
                registration_label: str, purchase_label: str, primary_goal: str,
                binding_id: Optional[str] = None, converted_at: str = BOUND_AT) -> Dict[str, Any]:
    """One client's GA4 property and Google Ads account, two conversion actions and one primary goal."""
    _named(client_id, location_id)
    problems: List[Problem] = []
    if not isinstance(ga4_measurement_id, str) or not GA4_ID_RE.match(ga4_measurement_id):
        problems.append(Problem("ga4_measurement_id", "bad_form", "a GA4 measurement ID looks like G-XXXX"))
    if not isinstance(ads_customer_id, str) or not ADS_ID_RE.match(ads_customer_id):
        problems.append(Problem("ads_customer_id", "bad_form", "an Ads account looks like AW-1234567"))
    for where, label in (("registration_label", registration_label), ("purchase_label", purchase_label)):
        if not isinstance(label, str) or not ADS_LABEL_RE.match(label):
            problems.append(Problem(where, "bad_form", "a conversion label is 3 to 64 letters, digits, _ or -"))
    if registration_label == purchase_label and isinstance(registration_label, str):
        problems.append(Problem("purchase_label", "duplicate", "an account needs two distinct conversion labels"))
    if primary_goal not in GOOGLE_PRIMARY_GOALS:
        problems.append(Problem("primary_goal", "not_allowed", "the primary goal is a registration or a purchase"))
    if not plain_time(converted_at):
        problems.append(Problem("converted_at", "bad_form", "must be a UTC time"))
    binding_id = binding_id or f"binding:google:{client_id}:{location_id}"
    if not plain_id(binding_id):
        problems.append(Problem("binding_id", "bad_form", "must be an opaque id"))
    if problems:
        _refuse("the Google binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems)
    primary_action = google_action(primary_goal)
    actions = []
    for action in ("reg", "purchase"):
        event = GOOGLE_ACTION_EVENT[action]
        label = registration_label if action == "reg" else purchase_label
        actions.append({
            "action": action, "event": event, "ga4_event": ga4_event_name(event),
            "conversion_id": ads_customer_id, "conversion_label": label,
            "destination_id": f"{ads_customer_id}:{label}", "primary": action == primary_action,
        })
    binding = {
        "schema_version": "1.0",
        "platform": "google",
        "client_id": client_id,
        "location_id": location_id,
        "binding_id": binding_id,
        "ga4_measurement_id": ga4_measurement_id,
        "ads_customer_id": ads_customer_id,
        "actions": actions,
        "allowed_events": list(GOOGLE_ALLOWED_EVENTS),
        "native_form_exceptions": dict(GOOGLE_NATIVE_EXCEPTIONS),
        "video_views": {
            "separate": True, "event": VIDEO_VIEW_EVENT, "senders": ["gtm"], "counts_as_primary": False,
            "click_credit": False,
            "note": "YouTube video views are counted apart from clicks and are never a primary conversion.",
        },
        "consent": {"required_advertising": list(GOOGLE_TAGS), "required_analytics": ["analytics_storage"],
                    "default": "denied"},
        "primary_goal": primary_goal,
        "primary_destination_id": next(a["destination_id"] for a in actions if a["primary"]),
        "converted_at": converted_at,
    }
    problems = binding_problems(binding)
    if problems:
        _refuse("the Google binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems)
    return binding


def bind_tiktok(client_id: str, location_id: str, *, pixel_id: str, advertiser_id: str, primary_goal: str,
                binding_id: Optional[str] = None, converted_at: str = BOUND_AT) -> Dict[str, Any]:
    """One client's TikTok Pixel, advertiser and the intent to pair Pixel and Events API on event_id."""
    _named(client_id, location_id)
    problems: List[Problem] = []
    if not isinstance(pixel_id, str) or not TIKTOK_PIXEL_RE.match(pixel_id):
        problems.append(Problem("pixel_id", "bad_form", "a TikTok Pixel ID is 10 to 32 capital letters or digits"))
    if not isinstance(advertiser_id, str) or not TIKTOK_ADVERTISER_RE.match(advertiser_id):
        problems.append(Problem("advertiser_id", "bad_form", "a TikTok advertiser ID is digits"))
    if primary_goal not in TIKTOK_EVENTS:
        problems.append(Problem("primary_goal", "not_allowed", "the primary goal is a registration or a purchase"))
    if not plain_time(converted_at):
        problems.append(Problem("converted_at", "bad_form", "must be a UTC time"))
    binding_id = binding_id or f"binding:tiktok:{client_id}:{location_id}"
    if not plain_id(binding_id):
        problems.append(Problem("binding_id", "bad_form", "must be an opaque id"))
    if problems:
        _refuse("the TikTok binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems)
    primary_action = tiktok_action(primary_goal)
    actions = [{
        "action": tiktok_action(event), "event": event, "destination_id": f"{pixel_id}:{event}",
        "primary": tiktok_action(event) == primary_action,
    } for event in TIKTOK_EVENTS]
    binding = {
        "schema_version": "1.0",
        "platform": "tiktok",
        "client_id": client_id,
        "location_id": location_id,
        "binding_id": binding_id,
        "pixel_id": pixel_id,
        "advertiser_id": advertiser_id,
        "actions": actions,
        "allowed_events": list(TIKTOK_ALLOWED_EVENTS),
        "native_form_exceptions": dict(TIKTOK_NATIVE_EXCEPTIONS),
        "pairing": {"browser": "pixel", "server": "events_api", "event_id_field": "event_id",
                    "dedupe_key": "event_id", "same_event_name": True, "events": list(TIKTOK_EVENTS)},
        "consent": {"required_advertising": list(TIKTOK_TAGS), "default": "denied"},
        "primary_goal": primary_goal,
        "primary_destination_id": next(a["destination_id"] for a in actions if a["primary"]),
        "converted_at": converted_at,
    }
    problems = binding_problems(binding)
    if problems:
        _refuse("the TikTok binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems)
    return binding


def bind_all(bindings: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Refuse any account, Pixel, advertiser or conversion label bound to two different clients."""
    if not isinstance(bindings, (list, tuple)):
        _refuse("bindings must be a list")
    seen: Dict[tuple, str] = {}
    labels = {"ga4_measurement_id": "GA4 measurement ID", "ads_customer_id": "Ads account",
              "pixel_id": "TikTok Pixel", "advertiser_id": "TikTok advertiser", "conversion_label": "conversion label"}
    for binding in bindings:
        problems = binding_problems(binding)
        if problems:
            _refuse("a binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems)
        values = [(field, binding[field]) for field in ("ga4_measurement_id", "ads_customer_id", "pixel_id", "advertiser_id")
                  if field in binding]
        values += [("conversion_label", action["conversion_label"]) for action in binding["actions"]
                   if "conversion_label" in action]
        for field, value in values:
            key = (field, value)
            if key in seen and seen[key] != binding["client_id"]:
                raise interfaces.Conflict(f"the {labels[field]} {value!r} is already bound to another client")
            seen[key] = binding["client_id"]
    return [dict(binding) for binding in bindings]
