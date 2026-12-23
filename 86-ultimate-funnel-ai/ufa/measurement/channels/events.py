"""F35: Google (GA4 and Ads) and TikTok channel plans, the sender matrix and reconciliation readings.

Every function is a pure offline plan: nothing is sent, published or registered with a provider.
A TikTok Pixel and Events API pair is intentional only when both routes carry the same event name
and the same event_id; without a shared id the server route sends alone. A native form lead is
admitted on its own lead record and never on a web tag. Video views are counted apart from clicks.
"""
from __future__ import annotations

import copy
import hashlib
import math
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from ufa.core.contracts import interfaces, records
from ufa.measurement.gtm import default_dictionary

from .bindings import bind_all, binding_problems
from .rules import (
    AD_ID_FIELDS, AD_ID_RE, APPROVED_ENVIRONMENTS, CLICK_PATTERNS, CLICK_REF_KINDS, CURRENCY_RE,
    ChannelRefusal, DATA_LAYER_KEYS, EVENT_NAME_RE, INTERFACE_EVENTS, KEPT_WITHOUT_AD_CONSENT, NATIVE_EVENTS,
    NATIVE_FORMS, PII_KEYS, PLATFORMS, Problem, VIDEO_VIEW_EVENT, plain_id, plain_money, plain_time,
    secret_key, unsafe_text,
)


def _named(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    if not plain_id(client_id):
        raise ChannelRefusal("client_id must be an opaque id")
    return client_id


def _checked_binding(binding: Any) -> Dict[str, Any]:
    problems = binding_problems(binding)
    if problems:
        raise ChannelRefusal("the binding is not valid: " + "; ".join(str(p) for p in problems[:5]), problems=problems)
    return binding


def _unsafe_problems(value: Any, where: str, known_id: bool = False) -> List[Problem]:
    found: List[Problem] = []
    if isinstance(value, dict):
        for key, item in value.items():
            inside = f"{where}.{key}" if where else str(key)
            if secret_key(key) and item is not None:
                found.append(Problem(inside, "secret", "a secret field may never enter a tracking plan"))
            if str(key).lower() in PII_KEYS:
                found.append(Problem(inside, "pii", "a raw personal detail field may never enter a tracking plan"))
            found += _unsafe_problems(item, inside, key in ("native_form", "event", "lead_id"))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += _unsafe_problems(item, f"{where}[{i}]", known_id)
    elif isinstance(value, str):
        kind = unsafe_text(value)
        if kind == "secret" or (kind == "pii" and not known_id):
            found.append(Problem(where, kind, "looks like a secret or raw personal detail"))
    return found


# ---- destination and label isolation ---------------------------------------------------------------------------
def destination_isolation(binding: Dict[str, Any], destination: Dict[str, Any]) -> Dict[str, Any]:
    """Whether this client's binding may write to one destination: own account, own label, allowed event.

    Nothing is matched by name or by another client's value. A conversion label of another client,
    another action or another platform is refused with its reason and nothing is sent.
    """
    binding = _checked_binding(binding)
    if not isinstance(destination, dict) or not isinstance(destination.get("account_id"), str) or not destination["account_id"]:
        raise ChannelRefusal("a destination names the account_id it writes to and the event")
    account, event = destination["account_id"], destination.get("event")
    if not isinstance(event, str) or not EVENT_NAME_RE.match(event):
        raise ChannelRefusal("a destination names an internal event like ufa_purchase")
    if event in NATIVE_EVENTS:
        return {"allowed": False, "reason": "native_lead_uses_lead_record"}
    if binding["platform"] == "google":
        if account not in (binding["ga4_measurement_id"], binding["ads_customer_id"]):
            return {"allowed": False, "reason": "another_account"}
        label = destination.get("conversion_label")
        if label is not None:
            action = next((a for a in binding["actions"] if a["conversion_label"] == label), None)
            if action is None:
                return {"allowed": False, "reason": "another_label"}
            if destination.get("conversion_id") not in (None, action["conversion_id"]):
                return {"allowed": False, "reason": "another_label"}
            if account != binding["ads_customer_id"]:
                return {"allowed": False, "reason": "another_account"}
            if event not in (action["event"], action["ga4_event"]):
                return {"allowed": False, "reason": "wrong_event_for_label"}
            return {"allowed": True, "reason": "label_isolated"}
        if event not in binding["allowed_events"]:
            return {"allowed": False, "reason": "event_not_allowed"}
        if account != binding["ga4_measurement_id"]:
            return {"allowed": False, "reason": "ads_conversion_needs_label"}
        return {"allowed": True, "reason": "allowed_event"}
    if account not in (binding["pixel_id"], binding["advertiser_id"]):
        return {"allowed": False, "reason": "another_account"}
    if event not in binding["allowed_events"]:
        return {"allowed": False, "reason": "event_not_allowed"}
    return {"allowed": True, "reason": "allowed_event"}


# ---- native form exceptions --------------------------------------------------------------------------------------
def native_form_lead(binding: Dict[str, Any], lead: Dict[str, Any]) -> Dict[str, Any]:
    """Admit a native form lead on its own lead record; a web tag never stands in for it."""
    binding = _checked_binding(binding)
    if not isinstance(lead, dict):
        raise ChannelRefusal("a native lead is an object with native_form, event and lead_id")
    event, form, lead_id = lead.get("event"), lead.get("native_form"), lead.get("lead_id")
    if event != "ufa_native_lead":
        raise ChannelRefusal("a native form lead is ufa_native_lead, never a web event or a chat reply")
    if form not in NATIVE_FORMS:
        raise ChannelRefusal("native_form is tiktok_in_app or convert_and_flow_native")
    if not plain_id(lead_id):
        raise ChannelRefusal("a native lead carries its own opaque lead_id")
    problems = _unsafe_problems(lead, "lead")
    if problems:
        raise ChannelRefusal("the native lead is not safe to admit: " + "; ".join(str(p) for p in problems[:3]),
                             problems=problems)
    sender = binding["native_form_exceptions"].get(form)
    return {
        "admitted": True,
        "native_form": form,
        "lead_event": event,
        "lead_id": lead_id,
        "sender": sender,
        "web_events": [],
        "page_view": False,
        "reason": "native_form_exception" if sender else "platform_has_no_route_for_this_native_form",
    }


# ---- TikTok Pixel and Events API pairing -------------------------------------------------------------------------
def tiktok_pixel_and_events_api(binding: Dict[str, Any], event: str, *, event_id: Optional[str] = None,
                                client_has_pixel_snippet: bool = True) -> Dict[str, Any]:
    """Which TikTok routes send one event: a pair only with the same event name and a shared event_id."""
    binding = _checked_binding(binding)
    if binding["platform"] != "tiktok":
        raise ChannelRefusal("Pixel and Events API pairing is a TikTok plan")
    if not isinstance(event, str) or not EVENT_NAME_RE.match(event):
        raise ChannelRefusal("an event is an internal event name like ufa_purchase")
    if event in NATIVE_EVENTS:
        raise ChannelRefusal("a native lead uses the lead record; a pixel never reports steps inside TikTok")
    if event not in binding["allowed_events"]:
        raise ChannelRefusal("this event is not allowed for this TikTok binding")
    if event_id is not None and not plain_id(event_id):
        raise ChannelRefusal("event_id must be an opaque id")
    if not isinstance(client_has_pixel_snippet, bool):
        raise ChannelRefusal("client_has_pixel_snippet is true or false")
    base = {"platform": "tiktok", "event": event, "dedupe_key": "event_id", "event_id": event_id}
    if event not in binding["pairing"]["events"]:
        return {**base, "routes": ["pixel"], "paired": False, "reason": "browser_only_signal"}
    if not client_has_pixel_snippet:
        return {**base, "routes": ["events_api"], "paired": False, "reason": "one_sender_when_the_pixel_is_not_on_the_page"}
    if event_id is None:
        return {**base, "routes": ["events_api"], "paired": False, "reason": "one_sender_without_a_shared_event_id"}
    return {**base, "routes": ["pixel", "events_api"], "paired": True, "reason": "same_event_name_and_event_id_on_both_routes"}


def event_id_for(binding: Dict[str, Any], event: str) -> str:
    """One stable event ID for this client's event, shared by the browser and server routes of a pair."""
    binding = _checked_binding(binding)
    if not isinstance(event, str) or not EVENT_NAME_RE.match(event) or event not in binding["allowed_events"]:
        raise ChannelRefusal("the event is not allowed for this binding")
    material = records.canonical({"client_id": binding["client_id"], "location_id": binding["location_id"],
                                  "platform": binding["platform"], "event": event})
    return "ev-" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:20]


# ---- click references and consent --------------------------------------------------------------------------------
def safe_click_reference(platform: str, cookies: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Keep only eligible, consented click references; missing or denied cookies never fail an event.

    GCLID, GBRAID, WBRAID (Google) or TTCLID (TikTok) are kept only when ad_storage is granted and
    the value is in its form. ad_id needs the same consent. ufa_click_id, an opaque visit reference,
    stays. Every other cookie name is ignored and its value is never copied. Nothing raises for a
    missing or empty cookie: the result simply has no click_ref and says which keys were dropped.
    """
    if platform not in PLATFORMS:
        raise ChannelRefusal("a click reference belongs to google or tiktok")
    cookies = {} if cookies is None else cookies
    if not isinstance(cookies, Mapping):
        raise ChannelRefusal("cookies must be a mapping")
    consent = cookies.get("consent") or {}
    if not isinstance(consent, Mapping):
        raise ChannelRefusal("cookies.consent must be a mapping")
    granted = consent.get("ad_storage") == "granted"
    ad_fields = AD_ID_FIELDS[platform]
    retained: Dict[str, str] = {}
    dropped: List[str] = []
    for key in sorted(cookies):
        if key == "consent":
            continue
        value = cookies[key]
        if key in ad_fields:
            if not granted:
                dropped.append(key)
                continue
            pattern = AD_ID_RE if key == "ad_id" else CLICK_PATTERNS[key]
            if isinstance(value, str) and pattern.match(value):
                retained[key] = value
            else:
                dropped.append(key)
        elif key in KEPT_WITHOUT_AD_CONSENT:
            if isinstance(value, str) and plain_id(value):
                retained[key] = value
            else:
                dropped.append(key)
    click_ref = next(({"kind": kind, "value": retained[kind]} for kind in CLICK_REF_KINDS if kind in retained), None)
    if click_ref is not None:
        precision = "ad"
    elif "ad_id" in retained:
        precision = "ad_set"
    elif "ufa_click_id" in retained:
        precision = "known_contact_link"
    else:
        precision = "visit"
    return {"cookies": retained, "click_ref": click_ref, "source_precision": precision,
            "dropped": sorted(dropped), "ad_storage": "granted" if granted else "denied"}


# ---- sender matrix, primary goals and data layer -----------------------------------------------------------------
def sender_matrix(binding: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every event of one binding with its sender; the TikTok pair shares one event_id and counts once."""
    binding = _checked_binding(binding)
    rows: List[Dict[str, Any]] = []
    if binding["platform"] == "google":
        for event in INTERFACE_EVENTS:
            rows.append({"platform": "google", "event": event, "route": "browser", "sender": "gtm",
                         "destination_id": binding["ga4_measurement_id"], "event_id_field": "event_id",
                         "primary": False, "counts_once": True})
        rows.append({"platform": "google", "event": VIDEO_VIEW_EVENT, "route": "browser", "sender": "gtm",
                     "destination_id": binding["ga4_measurement_id"], "event_id_field": "event_id",
                     "primary": False, "counts_once": True, "separate_from_clicks": True})
        for action in binding["actions"]:
            rows.append({"platform": "google", "event": action["event"], "route": "browser", "sender": "gtm",
                         "destination_id": binding["ga4_measurement_id"], "event_id_field": "event_id",
                         "primary": False, "counts_once": True, "action": action["action"]})
            rows.append({"platform": "google", "event": action["event"], "route": "browser", "sender": "gtm",
                         "destination_id": action["destination_id"], "event_id_field": "event_id",
                         "primary": action["primary"], "counts_once": True, "action": action["action"]})
        return rows
    for event in INTERFACE_EVENTS:
        rows.append({"platform": "tiktok", "event": event, "route": "browser", "sender": "pixel",
                     "destination_id": binding["pixel_id"], "event_id_field": "event_id",
                     "primary": False, "counts_once": True})
    for action in binding["actions"]:
        for route, sender in (("browser", "pixel"), ("server", "events_api")):
            rows.append({"platform": "tiktok", "event": action["event"], "route": route, "sender": sender,
                         "destination_id": binding["pixel_id"], "event_id_field": "event_id",
                         "primary": action["primary"], "counts_once": True, "action": action["action"]})
    return rows


def block_duplicate_primary(bindings: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Refuse two primary conversion sources for one outcome on one platform for one client and location.

    A Google binding may not make a second Ads conversion primary beside its one primary goal, and
    the TikTok pair counts once because both routes carry the same event_id. The returned plan names
    one primary per conversion outcome and the stable event_id each pair shares.
    """
    checked = bind_all(bindings)
    seen: Dict[tuple, str] = {}
    primaries: List[Dict[str, Any]] = []
    event_ids: Dict[str, str] = {}
    for binding in checked:
        for action in binding["actions"]:
            if not action["primary"]:
                continue
            key = (binding["client_id"], binding["location_id"], binding["platform"], action["action"])
            if key in seen and seen[key] != action["destination_id"]:
                raise interfaces.Conflict(
                    f"two primary conversion sources for {action['action']} on {binding['platform']}: "
                    f"{seen[key]} and {action['destination_id']}")
            seen[key] = action["destination_id"]
            primaries.append({"platform": binding["platform"], "client_id": binding["client_id"],
                              "location_id": binding["location_id"], "action": action["action"],
                              "event": action["event"], "destination_id": action["destination_id"]})
            event_ids[f"{binding['platform']}:{action['event']}"] = event_id_for(binding, action["event"])
    return {"bindings": len(checked), "primaries": primaries, "event_ids": event_ids, "duplicate_primary": False}


def data_layer_for_event(client_id: str, binding: Dict[str, Any], event: str, *, event_id: str,
                         properties: Optional[Dict[str, Any]] = None, environment: str = "live") -> Dict[str, Any]:
    """One data layer event: its internal name, stable event_id, environment and allowed opaque fields.

    The allowed fields are the ones F33's event dictionary gives the event; personal detail, secrets
    and unknown fields are refused. A purchase carries its exact value, currency and transaction_id.
    """
    client_id = _named(client_id)
    binding = _checked_binding(binding)
    if binding["client_id"] != client_id:
        raise ChannelRefusal("this binding belongs to another client")
    if not isinstance(event, str) or not EVENT_NAME_RE.match(event) or event not in binding["allowed_events"] or event in NATIVE_EVENTS:
        raise ChannelRefusal("this event may not be sent for this channel")
    if not plain_id(event_id):
        raise ChannelRefusal("event_id must be an opaque id")
    if environment not in APPROVED_ENVIRONMENTS:
        raise ChannelRefusal("environment must be preview or live")
    properties = {} if properties is None else properties
    if not isinstance(properties, dict):
        raise ChannelRefusal("properties must be a mapping")
    rows = {row["event"]: row for row in default_dictionary()["events"]}
    if event in rows:
        allowed = set(rows[event]["fields"]) - {"event_id", "environment"}
    else:
        allowed = set(DATA_LAYER_KEYS)
    problems: List[Problem] = []
    clean: Dict[str, Any] = {}
    for key, value in properties.items():
        if not isinstance(key, str) or key not in allowed:
            kind = "pii" if str(key).lower() in PII_KEYS else "secret" if secret_key(key) else "not_allowed"
            problems.append(Problem(f"properties.{key}", kind, "not an allowed field for this event"))
            continue
        if isinstance(value, bool) or isinstance(value, int):
            clean[key] = value
        elif isinstance(value, float):
            if not math.isfinite(value):
                problems.append(Problem(f"properties.{key}", "bad_form", "must be a finite number"))
            else:
                clean[key] = value
        elif isinstance(value, str):
            kind = unsafe_text(value)
            if not value or len(value) > 300:
                problems.append(Problem(f"properties.{key}", "bad_form", "must be 1 to 300 characters"))
            elif kind:
                problems.append(Problem(f"properties.{key}", kind, "looks like a secret or raw personal detail"))
            else:
                clean[key] = value
        else:
            problems.append(Problem(f"properties.{key}", "wrong_type", "must be text, a whole number or true/false"))
    if event == "ufa_purchase":
        for field in ("value", "currency", "transaction_id"):
            if field not in clean:
                problems.append(Problem(f"properties.{field}", "missing", "a purchase carries value, currency and transaction_id"))
        if "currency" in clean and (not isinstance(clean["currency"], str) or not CURRENCY_RE.match(clean["currency"])):
            problems.append(Problem("properties.currency", "bad_form", "must be a 3-letter currency code"))
        if "value" in clean and (isinstance(clean["value"], bool) or not isinstance(clean["value"], (int, float)) or clean["value"] < 0):
            problems.append(Problem("properties.value", "bad_form", "must be a number of zero or more"))
    if problems:
        raise ChannelRefusal("the data layer event is not valid: " + "; ".join(str(p) for p in problems[:5]),
                             problems=problems)
    return {"event": event, "event_id": event_id, "environment": environment, **clean}


# ---- reconciliation readings -------------------------------------------------------------------------------------
def channel_reading(platform: str, recorded: Optional[Sequence[Dict[str, Any]]], *, read_at: str,
                    spend: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """A `source_reading` for one channel from the events the caller read from the provider.

    None: the channel was not read. An empty list: it was read and counted nothing. Test events
    never count, an outcome_key (or its event_id) counts once however often a platform repeats it,
    and an unknown spend or count stays null, never nought.
    """
    if platform not in PLATFORMS:
        raise ChannelRefusal("a channel reading belongs to google or tiktok")
    if not plain_time(read_at):
        raise ChannelRefusal("read_at must be a UTC time")
    if spend is not None and not plain_money(spend):
        raise ChannelRefusal("spend must be money with whole minor units and a 3-letter currency")
    if recorded is None:
        return None
    if not isinstance(recorded, (list, tuple)):
        raise ChannelRefusal("recorded must be a list of events or None")
    keys = set()
    for i, item in enumerate(recorded):
        if not isinstance(item, dict):
            raise ChannelRefusal(f"recorded[{i}] is an event object")
        name, event_id = item.get("event"), item.get("event_id")
        environment, outcome_key = item.get("environment"), item.get("outcome_key")
        if not isinstance(name, str) or not EVENT_NAME_RE.match(name):
            raise ChannelRefusal(f"recorded[{i}].event must be an internal event name")
        if not plain_id(event_id):
            raise ChannelRefusal(f"recorded[{i}].event_id must be an opaque id")
        if environment not in ("live", "test"):
            raise ChannelRefusal(f"recorded[{i}].environment must be live or test")
        if outcome_key is not None and not plain_id(outcome_key):
            raise ChannelRefusal(f"recorded[{i}].outcome_key must be an opaque id")
        if environment == "test":
            continue
        keys.add(outcome_key or event_id)
    return records.check_shape("source_reading", {
        "read_at": read_at, "total": len(keys), "spend": copy.deepcopy(spend), "ids": sorted(keys),
        "given_by_owner": False,
    })


def register_channel(reconciler: Any, platform: str, read: Callable[..., Any], *,
                     now: Optional[Callable[[], datetime]] = None) -> str:
    """Register one ad channel with daily reconciliation as a claiming source, never the authority.

    `read(client_id, run_id, period)` answers with the events the provider reported for the period,
    or None when it was not read. A channel's claims are checked against the authoritative CRM ids
    and are never added to them.
    """
    if platform not in PLATFORMS:
        raise ChannelRefusal("a channel is google or tiktok")
    if not callable(read):
        raise ChannelRefusal("a channel is registered with a read function")
    name = "google_ads" if platform == "google" else "tiktok"
    clock = now or (lambda: datetime.now(timezone.utc))

    def source(client_id, run_id, period):
        answer = read(client_id, run_id, period)
        if answer is None:
            return None
        return channel_reading(platform, answer, read_at=records.time_text(clock()))

    reconciler.register_source(name, source, claims=True)
    return name
