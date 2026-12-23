"""The rules of the Google Tag Manager kit: what a sanitized template and event dictionary may hold.

Offline only. `inspect_artifact` lists every variable, trigger and destination with its own findings;
`validate_artifact` and `validate_dictionary` return every problem; `require_valid_artifact` raises
GtmRefusal. Nothing here calls Google, publishes a version, overwrites a default or writes a file.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from ufa.core.contracts import interfaces

KIT_DIR = Path(__file__).resolve().parents[3] / "kits" / "gtm"
TEMPLATE_FILE = KIT_DIR / "gtm-template.json"
DICTIONARY_FILE = KIT_DIR / "event-dictionary.json"

SCHEMA_VERSION = "1.0"
APPROVED_ENVIRONMENTS = ("preview", "live")
REQUIRED_EVENTS = (
    "ufa_page_view", "ufa_form_open", "ufa_cta_click", "ufa_registration_confirmed",
    "ufa_appointment_booked", "ufa_attended", "ufa_purchase", "ufa_refund",
    "ufa_native_lead", "ufa_chat_reply",
)
INTERFACE_EVENTS = ("ufa_page_view", "ufa_form_open", "ufa_cta_click")
CONSENT_KEYS = ("ad_storage", "ad_user_data", "ad_personalization", "analytics_storage")
REQUIRED_PARAMETERS = (
    "UFA_GTM_ACCOUNT_ID", "UFA_GTM_CONTAINER_ID", "UFA_GA4_MEASUREMENT_ID", "UFA_GOOGLE_ADS_ID",
    "UFA_GOOGLE_ADS_REGISTRATION_LABEL", "UFA_GOOGLE_ADS_PURCHASE_LABEL", "UFA_ENVIRONMENT",
)
PARAMETER_PATTERNS = {
    "UFA_GTM_ACCOUNT_ID": re.compile(r"^[0-9]{1,20}$"),
    "UFA_GTM_CONTAINER_ID": re.compile(r"^GTM-[A-Z0-9]{4,12}$"),
    "UFA_GA4_MEASUREMENT_ID": re.compile(r"^G-[A-Z0-9]{4,16}$"),
    "UFA_GOOGLE_ADS_ID": re.compile(r"^AW-[0-9]{4,16}$"),
    "UFA_GOOGLE_ADS_REGISTRATION_LABEL": re.compile(r"^[A-Za-z0-9_-]{3,64}$"),
    "UFA_GOOGLE_ADS_PURCHASE_LABEL": re.compile(r"^[A-Za-z0-9_-]{3,64}$"),
}
GA4_ID_REF = "{{Const - GA4 Measurement ID}}"
ADS_ID_REF = "{{Const - Google Ads ID}}"
ADS_REGISTRATION_LABEL_REF = "{{Const - Google Ads Registration Label}}"
ADS_PURCHASE_LABEL_REF = "{{Const - Google Ads Purchase Label}}"
GTM_ID_RE = re.compile(r"\bGTM-[A-Z0-9]{4,12}\b")
PLACEHOLDER_RE = re.compile(r"^\{\{(UFA_[A-Z0-9_]+)\}\}$")
PLACEHOLDER_ANY_RE = re.compile(r"\{\{(UFA_[A-Z0-9_]+)\}\}")
ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
PROVIDER_ID_RE = re.compile(
    r"\b(?:GTM-[A-Z0-9]{3,}|G-[A-Z0-9]{4,}|AW-[0-9]{4,}|UA-[0-9]+-[0-9]+|DC-[0-9]+|GT-[A-Z0-9]{4,})\b")
EMAIL_RE = re.compile(r"\b[^@\s]+@[^@\s]+\.[^@\s]+\b")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ().-]{8,}[0-9]$")
SECRET_KEY_RE = re.compile(
    r"(?i)^(token|bearer|(.*_)?(password|passwd|secret|api_?key|access_token|refresh_token|auth_token|"
    r"bearer_token|private_key|authorization|cookie))$")
SECRET_VALUE_RE = re.compile(
    r"(?i)^\s*bearer\s+\S|\b(sk|pk|rk)[-_][A-Za-z0-9_-]{20,}|\bpit-[0-9a-f]{8}-|\bgh[opsur]_[A-Za-z0-9]{20,}|"
    r"\bxox[abprs]-\S{8,}|\beyJ[\w-]{10,}\.[\w-]{10,}\.|-----BEGIN [A-Z ]*KEY")
PII_KEYS = {
    "email", "e_mail", "phone", "phone_number", "mobile", "first_name", "last_name", "full_name",
    "contact_name", "customer_name", "home_address", "message_text", "chat_content", "answers",
}
CLIENT_ID_KEYS = {"client_id", "workspace_id", "location_id", "binding_id", "run_id"}
PLACEHOLDER_ONLY_KEYS = {"accountId", "containerId", "publicId"}
KNOWN_TAG_PARAMETERS = {
    "consent_default": set(CONSENT_KEYS),
    "gaawc": {"measurementId", "sendPageView"},
    "gaawe": {"measurementId", "eventName", "value", "currency", "transaction_id"},
    "awct": {"conversionId", "conversionLabel"},
}
KNOWN_VARIABLE_PARAMETERS = {"c": {"value"}, "d": {"dataLayerVersion", "name"}}
REQUIRED_CONSENT = {
    "gaawc": ("analytics_storage",),
    "gaawe": ("analytics_storage",),
    "awct": ("ad_storage", "ad_user_data", "ad_personalization"),
}


class GtmRefusal(interfaces.Refusal):
    """The plan or check was refused and nothing was changed."""

    def __init__(self, message: str, *, code: str = "invalid_input", problems: Sequence["Problem"] = ()):
        self.problems = list(problems)
        self.code = code
        super().__init__(message)


class Problem(NamedTuple):
    where: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.where or 'the kit'}: {self.message}"


def default_template() -> Dict[str, Any]:
    """A fresh copy of the sanitized container template in kits/gtm/."""
    return json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))


def default_dictionary() -> Dict[str, Any]:
    """A fresh copy of the event dictionary in kits/gtm/."""
    return json.loads(DICTIONARY_FILE.read_text(encoding="utf-8"))


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _strings(value: Any) -> List[str]:
    out: List[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            out.append(str(key))
            out += _strings(item)
    elif isinstance(value, list):
        for item in value:
            out += _strings(item)
    elif isinstance(value, str):
        out.append(value)
    return out


def _content_problems(value: Any, where: str = "", *, forbidden_values: Sequence[str] = ()) -> List[Problem]:
    found: List[Problem] = []

    def check_text(text: str, place: str) -> None:
        if not isinstance(text, str):
            return
        if SECRET_VALUE_RE.search(text):
            found.append(Problem(place, "secret", "looks like a token or secret; a secret never goes into a template"))
        if EMAIL_RE.search(text) or PHONE_RE.match(text.strip()):
            found.append(Problem(place, "pii", "looks like raw personal detail"))
        if PROVIDER_ID_RE.search(text) and not PLACEHOLDER_RE.match(text):
            found.append(Problem(place, "client_id", "carries a concrete account, container or property ID; use a placeholder"))
        for forbidden in forbidden_values:
            if forbidden and forbidden in text:
                found.append(Problem(place, "client_id", "carries a value named as this client's own identifier"))
                break

    def walk(item: Any, path: str) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                name = str(key)
                inside = f"{path}.{name}" if path else name
                low = name.lower()
                if SECRET_KEY_RE.match(name) and child is not None:
                    found.append(Problem(inside, "secret", "a secret field never goes into a template"))
                if low in PII_KEYS:
                    found.append(Problem(inside, "pii", "a raw personal detail field never goes into a template"))
                if low in CLIENT_ID_KEYS:
                    found.append(Problem(inside, "client_id", "a client identity field never goes into a template"))
                if name in PLACEHOLDER_ONLY_KEYS and isinstance(child, str) and not PLACEHOLDER_RE.match(child):
                    found.append(Problem(inside, "client_id", "an account or container ID must be a parameter placeholder"))
                check_text(name, inside)
                walk(child, inside)
        elif isinstance(item, list):
            for i, child in enumerate(item):
                walk(child, f"{path}[{i}]")
        elif isinstance(item, str):
            check_text(item, path)

    walk(value, where)
    return found


def _publish_flags(value: Any, where: str = "") -> List[Problem]:
    found: List[Problem] = []
    if isinstance(value, dict):
        for key, item in value.items():
            name = str(key)
            inside = f"{where}.{name}" if where else name
            low = name.lower().replace("_", "")
            if low in ("publish", "published", "publishrequested") and item is True:
                found.append(Problem(inside, "publish", "publishing by import is not allowed; the owner publishes separately"))
            if low in ("overwrite", "overwriteexisting", "overwritedefault", "overwritedefaultversion") and item is True:
                found.append(Problem(inside, "overwrite_default", "overwriting an existing or default version is not allowed"))
            found += _publish_flags(item, inside)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            found += _publish_flags(item, f"{where}[{i}]")
    return found


def _container_version(artifact: Any) -> Dict[str, Any]:
    if not isinstance(artifact, dict) or not isinstance(artifact.get("containerVersion"), dict):
        raise GtmRefusal("the artifact is not a container-version template", problems=[
            Problem("containerVersion", "wrong_type", "a container-version object is required")])
    return artifact["containerVersion"]


def _lists(artifact: Any) -> Tuple[List[Any], List[Any], List[Any]]:
    version = _container_version(artifact)
    out = []
    for key in ("variable", "trigger", "tag"):
        items = version.get(key)
        if not isinstance(items, list):
            raise GtmRefusal(f"the template names no {key} list", problems=[Problem(f"containerVersion.{key}", "wrong_type", "must be a list")])
        out.append(items)
    return out[0], out[1], out[2]


def _params(obj: Any, where: str) -> Tuple[Dict[str, Any], List[Problem]]:
    found: List[Problem] = []
    values: Dict[str, Any] = {}
    raw = obj.get("parameter", []) if isinstance(obj, dict) else []
    if not isinstance(raw, list):
        return values, [Problem(f"{where}.parameter", "wrong_type", "must be a list")]
    for i, entry in enumerate(raw):
        place = f"{where}.parameter[{i}]"
        if not isinstance(entry, dict):
            found.append(Problem(place, "wrong_type", "must be an object"))
            continue
        if set(entry) - {"type", "key", "value"}:
            found.append(Problem(place, "unknown_field", "a parameter carries only type, key and value"))
        key, value = entry.get("key"), entry.get("value")
        if not isinstance(key, str) or not key:
            found.append(Problem(place, "missing", "a parameter needs a key"))
            continue
        if key in values:
            found.append(Problem(place, "duplicate", f"the parameter {key!r} is given twice"))
        if not isinstance(value, (str, int, bool)):
            found.append(Problem(place, "wrong_type", "a parameter value must be text, a whole number or true/false"))
        values[key] = value
    return values, found


def _trigger_event(trigger: Any) -> Optional[str]:
    if not isinstance(trigger, dict) or trigger.get("type") != "customEvent":
        return None
    filters = trigger.get("customEventFilter")
    if not isinstance(filters, list) or len(filters) != 1 or not isinstance(filters[0], dict):
        return None
    condition = filters[0]
    if condition.get("type") != "equals":
        return None
    params, problems = _params({"parameter": condition.get("parameter", [])}, "filter")
    if problems or params.get("arg0") != "{{_event}}" or not isinstance(params.get("arg1"), str):
        return None
    return params["arg1"]


def _variable_problems(item: Any, where: str, dictionary: Dict[str, Any]) -> List[Problem]:
    if not isinstance(item, dict):
        return [Problem(where, "wrong_type", "a variable must be an object")]
    found: List[Problem] = []
    name, kind = item.get("name"), item.get("type")
    if not isinstance(name, str) or not name.strip():
        found.append(Problem(f"{where}.name", "missing", "a variable needs a name"))
    else:
        where = f"{where}[{name}]"
    if kind not in ("c", "d"):
        found.append(Problem(where, "unknown_type", f"variable type {kind!r} is not one of the sanitized types (c, d)"))
        return found
    params, problems = _params(item, where)
    found += problems
    extra = set(params) - KNOWN_VARIABLE_PARAMETERS[kind]
    missing = KNOWN_VARIABLE_PARAMETERS[kind] - set(params)
    if extra:
        found.append(Problem(where, "unknown_parameter", "a variable carries a parameter the inspector does not know"))
    if missing:
        found.append(Problem(where, "missing", f"the variable is missing {', '.join(sorted(missing))}"))
    if kind == "c":
        value = params.get("value")
        match = PLACEHOLDER_RE.match(value) if isinstance(value, str) else None
        if not match or match.group(1) not in REQUIRED_PARAMETERS:
            found.append(Problem(where, "client_id", "a constant must hold a named parameter placeholder, never a concrete ID"))
    else:
        if params.get("dataLayerVersion") != "2":
            found.append(Problem(where, "not_allowed", "a data layer variable must read version 2"))
        field = params.get("name")
        if field not in (dictionary.get("allowed_data_layer_fields") or []):
            found.append(Problem(where, "pii", "a data layer variable reads a field the dictionary does not allow"))
    return found


def _trigger_problems(item: Any, where: str, dictionary: Dict[str, Any]) -> Tuple[List[Problem], Optional[str]]:
    if not isinstance(item, dict):
        return [Problem(where, "wrong_type", "a trigger must be an object")], None
    found: List[Problem] = []
    name, kind = item.get("name"), item.get("type")
    if not isinstance(name, str) or not name.strip():
        found.append(Problem(f"{where}.name", "missing", "a trigger needs a name"))
    else:
        where = f"{where}[{name}]"
    if kind not in ("consentInit", "init", "customEvent"):
        found.append(Problem(where, "unknown_type", f"trigger type {kind!r} is not one of the sanitized types"))
        return found, None
    if kind == "customEvent":
        event = _trigger_event(item)
        events = {row["event"]: row for row in dictionary.get("events", []) if isinstance(row, dict) and "event" in row}
        if event is None:
            found.append(Problem(where, "bad_filter", "a custom event trigger needs one equals filter on {{_event}} and an event name"))
        elif event not in events:
            found.append(Problem(where, "unknown_event", f"the trigger names an event not in the dictionary: {event!r}"))
        elif not events[event].get("on_page", False):
            found.append(Problem(where, "not_allowed", "an off-page event must not be triggered by a web tag"))
        return found, event
    if item.get("customEventFilter"):
        found.append(Problem(where, "not_allowed", "only a custom event trigger carries a customEventFilter"))
    return found, None


def _tag_destination(tag: Any) -> Tuple[Optional[str], Optional[str]]:
    """(sender, destination) from a tag, as far as its type and parameters state them."""
    if not isinstance(tag, dict):
        return None, None
    kind = tag.get("type")
    params, _ = _params(tag, "tag")
    if kind in ("gaawc", "gaawe"):
        return "ga4", str(params.get("measurementId"))
    if kind == "awct":
        return "google_ads", f"{params.get('conversionId')}:{params.get('conversionLabel')}"
    if kind == "consent_default":
        return "consent", "consent_defaults"
    return None, None


def _tag_problems(item: Any, where: str, dictionary: Dict[str, Any], trigger_events: Dict[str, Optional[str]],
                  trigger_types: Dict[str, str], variable_names: Dict[str, Any]) -> List[Problem]:
    if not isinstance(item, dict):
        return [Problem(where, "wrong_type", "a tag must be an object")]
    found: List[Problem] = []
    name, kind = item.get("name"), item.get("type")
    if not isinstance(name, str) or not name.strip():
        found.append(Problem(f"{where}.name", "missing", "a tag needs a name"))
    else:
        where = f"{where}[{name}]"
    if kind not in KNOWN_TAG_PARAMETERS:
        found.append(Problem(where, "unknown_type", f"tag type {kind!r} is not one of the inspected destinations"))
        return found
    params, problems = _params(item, where)
    found += problems
    extra = set(params) - KNOWN_TAG_PARAMETERS[kind]
    if extra:
        found.append(Problem(where, "unknown_parameter", "a tag carries a parameter the inspector does not know"))
    triggers = item.get("firingTriggerId")
    if not isinstance(triggers, list) or not triggers or not all(isinstance(t, str) for t in triggers):
        found.append(Problem(where, "missing", "a tag needs at least one firing trigger"))
        triggers = []
    for trigger in triggers:
        if trigger not in trigger_events:
            found.append(Problem(where, "unknown_trigger", f"the tag names a trigger that is not in the template: {trigger!r}"))
    if item.get("firingOption") not in ("once", "unlimited"):
        found.append(Problem(where, "not_allowed", "firingOption must be once or unlimited"))
    priority = item.get("priority")
    if not isinstance(priority, int) or isinstance(priority, bool) or priority < 0:
        found.append(Problem(where, "invalid_priority", "a tag needs a whole priority of zero or more"))

    if kind == "consent_default":
        if item.get("paused") is not False:
            found.append(Problem(where, "consent_order", "the consent default tag must fire, and no other tag may fire unpaused"))
        if item.get("consentStatus") != "not_needed":
            found.append(Problem(where, "consent_order", "the consent default tag is not a consent-gated destination"))
        if not triggers or not all(trigger_types.get(t) == "consentInit" for t in triggers):
            found.append(Problem(where, "consent_order", "consent defaults must fire on the Consent Initialization trigger"))
        for key in CONSENT_KEYS:
            if params.get(key) != "denied":
                found.append(Problem(where, "consent_order", f"consent default {key} must be denied"))
        return found

    if item.get("paused") is not True:
        found.append(Problem(where, "publish", "every destination tag ships paused; import must not activate a send"))
    if item.get("consentStatus") != "needed":
        found.append(Problem(where, "consent_order", "every destination tag must require consent before it fires"))
    consent = item.get("consent")
    granted: set = set()
    if not isinstance(consent, list) or not consent:
        found.append(Problem(where, "consent_order", "a destination tag needs an explicit consent requirement"))
    else:
        for i, entry in enumerate(consent):
            if not isinstance(entry, dict) or set(entry) != {"key", "value"} or entry.get("value") != "granted":
                found.append(Problem(f"{where}.consent[{i}]", "consent_order", "consent requirement must be key and granted"))
            elif entry["key"] in CONSENT_KEYS:
                granted.add(entry["key"])
            else:
                found.append(Problem(f"{where}.consent[{i}]", "unknown_parameter", "unknown consent key"))
        for key in REQUIRED_CONSENT[kind]:
            if key not in granted:
                found.append(Problem(where, "consent_order", f"the tag must require {key} granted"))
    if any(trigger_types.get(t) == "consentInit" for t in triggers):
        found.append(Problem(where, "consent_order", "a destination tag must not fire before the consent default has run"))

    if kind in ("gaawc", "gaawe"):
        if params.get("measurementId") != GA4_ID_REF:
            found.append(Problem(where, "destination", "a GA4 tag must use the parameterized Constant - GA4 Measurement ID"))
        if variable_names.get("Const - GA4 Measurement ID") != "c":
            found.append(Problem(where, "destination", "the GA4 measurement ID constant is missing"))
    if kind == "gaawc":
        if params.get("sendPageView") != "false":
            found.append(Problem(where, "duplicate", "automatic page views are suppressed; the page_view event sends once"))
        if not triggers or not all(trigger_types.get(t) == "init" for t in triggers):
            found.append(Problem(where, "destination", "the GA4 configuration tag fires once on initialization"))
    if kind == "gaawe":
        event = trigger_events.get(triggers[0]) if triggers else None
        event_name = params.get("eventName")
        if not isinstance(event_name, str) or not event_name:
            found.append(Problem(where, "missing", "a GA4 event tag needs an event name"))
        known = {row["event"]: row for row in dictionary.get("events", []) if isinstance(row, dict) and "event" in row}
        if event not in known:
            found.append(Problem(where, "unknown_event", "a GA4 event tag must fire on a custom event from the dictionary"))
        else:
            for field in ("value", "currency", "transaction_id"):
                value = params.get(field)
                if value is not None and not (isinstance(value, str) and value.startswith("{{DLV - ") and value.endswith("}}")):
                    found.append(Problem(where, "pii", f"{field} must come from an allowed data layer variable"))
            if event == "ufa_purchase":
                for field in ("value", "currency", "transaction_id"):
                    if field not in params:
                        found.append(Problem(where, "missing", "a purchase event needs value, currency and transaction_id"))
    if kind == "awct":
        if params.get("conversionId") != ADS_ID_REF:
            found.append(Problem(where, "destination", "a Google Ads tag must use the parameterized Constant - Google Ads ID"))
        if variable_names.get("Const - Google Ads ID") != "c":
            found.append(Problem(where, "destination", "the Google Ads ID constant is missing"))
        event = trigger_events.get(triggers[0]) if triggers else None
        known = {row["event"]: row for row in dictionary.get("events", []) if isinstance(row, dict) and "event" in row}
        row = known.get(event)
        if row is None or not row.get("confirmed_lead_metric") or not row.get("verified_outcome"):
            found.append(Problem(where, "confirmed_metric", "an Ads conversion fires only on a verified confirmed-lead event"))
        elif event == "ufa_registration_confirmed" and params.get("conversionLabel") != ADS_REGISTRATION_LABEL_REF:
            found.append(Problem(where, "destination", "registration conversion must use the registration label constant"))
        elif event == "ufa_purchase" and params.get("conversionLabel") != ADS_PURCHASE_LABEL_REF:
            found.append(Problem(where, "destination", "purchase conversion must use the purchase label constant"))
    if item.get("publish") is True:
        found.append(Problem(where, "publish", "publishing by import is not allowed"))
    return found


def _inspect_objects(artifact: Any, dictionary: Dict[str, Any]) -> Dict[str, Any]:
    """Every variable, trigger and tag (destination) with its own findings. Never skips an item."""
    variables, triggers, tags = _lists(artifact)
    variable_names = {}
    for item in variables:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            variable_names[item["name"]] = item.get("type")
    trigger_events: Dict[str, Optional[str]] = {}
    trigger_types: Dict[str, str] = {}
    trigger_rows = []
    for i, item in enumerate(triggers):
        problems, event = _trigger_problems(item, f"containerVersion.trigger[{i}]", dictionary)
        name = item.get("name") if isinstance(item, dict) else None
        if isinstance(name, str) and name:
            trigger_events[name] = event
            trigger_types[name] = item.get("type") if isinstance(item, dict) else ""
        trigger_rows.append({"name": name, "type": item.get("type") if isinstance(item, dict) else None,
                             "event": event, "findings": [dict(p._asdict()) for p in problems]})
    variable_rows = []
    for i, item in enumerate(variables):
        problems = _variable_problems(item, f"containerVersion.variable[{i}]", dictionary)
        variable_rows.append({"name": item.get("name") if isinstance(item, dict) else None,
                              "type": item.get("type") if isinstance(item, dict) else None,
                              "findings": [dict(p._asdict()) for p in problems]})
    destination_rows = []
    for i, item in enumerate(tags):
        problems = _tag_problems(item, f"containerVersion.tag[{i}]", dictionary, trigger_events, trigger_types, variable_names)
        sender, destination = _tag_destination(item)
        triggers_fired = item.get("firingTriggerId", []) if isinstance(item, dict) else []
        event = None
        if isinstance(triggers_fired, list):
            event = next((trigger_events.get(t) for t in triggers_fired if trigger_events.get(t)), None)
        destination_rows.append({
            "name": item.get("name") if isinstance(item, dict) else None,
            "type": item.get("type") if isinstance(item, dict) else None,
            "sender": sender, "destination": destination, "event": event,
            "paused": item.get("paused") if isinstance(item, dict) else None,
            "findings": [dict(p._asdict()) for p in problems],
        })
    return {"variables": variable_rows, "triggers": trigger_rows, "destinations": destination_rows}


def inspect_artifact(artifact: Any, dictionary: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """List every variable, trigger and destination with what was found for each. Raises GtmRefusal when a
    list itself is missing. Every item in the three lists is reported, including an unknown type."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    rows = _inspect_objects(artifact, dictionary)
    findings = sum(len(row["findings"]) for kind in ("variables", "triggers", "destinations") for row in rows[kind])
    return {
        **rows,
        "summary": {"variables": len(rows["variables"]), "triggers": len(rows["triggers"]),
                    "destinations": len(rows["destinations"]), "findings": findings},
    }


def validate_dictionary(dictionary: Any, *, forbidden_values: Sequence[str] = ()) -> List[Problem]:
    """Every problem with an event dictionary. It carries the ten proposed events and no personal field."""
    found: List[Problem] = []
    if not isinstance(dictionary, dict):
        return [Problem("dictionary", "wrong_type", "the event dictionary must be an object")]
    if dictionary.get("schema_version") != SCHEMA_VERSION:
        found.append(Problem("dictionary.schema_version", "unsupported_version", "must be 1.0"))
    approved = dictionary.get("approved_environments")
    if not isinstance(approved, list) or not approved or any(e not in APPROVED_ENVIRONMENTS for e in approved) or len(set(approved)) != len(approved):
        found.append(Problem("dictionary.approved_environments", "environment", "only preview and live are approved environments"))
    allowed = dictionary.get("allowed_data_layer_fields")
    if not isinstance(allowed, list) or not allowed or any(not isinstance(x, str) or not ID_RE.match(x) for x in allowed) or len(set(allowed)) != len(allowed):
        found.append(Problem("dictionary.allowed_data_layer_fields", "invalid_field", "allowed data layer fields must be unique opaque field names"))
        allowed = allowed if isinstance(allowed, list) else []
    if set(allowed) & PII_KEYS:
        found.append(Problem("dictionary.allowed_data_layer_fields", "pii", "a raw personal detail field may never enter the data layer"))
    events = dictionary.get("events")
    if not isinstance(events, list) or not events:
        found.append(Problem("dictionary.events", "missing", "the dictionary needs its events"))
        events = []
    names = []
    for i, row in enumerate(events):
        where = f"dictionary.events[{i}]"
        if not isinstance(row, dict):
            found.append(Problem(where, "wrong_type", "an event row must be an object"))
            continue
        name = row.get("event")
        if not isinstance(name, str) or not re.match(r"^ufa_[a-z][a-z0-9_]{0,34}$", name):
            found.append(Problem(f"{where}.event", "bad_form", "an internal event is named ufa_ followed by lower-case words"))
        else:
            where = f"dictionary.events[{name}]"
            names.append(name)
        for field in ("proof", "policy"):
            text = row.get(field)
            if not isinstance(text, str) or not text.strip() or "\n" in text or "\r" in text or len(text) > 300:
                found.append(Problem(f"{where}.{field}", "bad_form", "proof and policy are one plain line each"))
        for field in ("on_page", "verified_outcome", "confirmed_lead_metric"):
            if not isinstance(row.get(field), bool):
                found.append(Problem(f"{where}.{field}", "wrong_type", "must be true or false"))
        senders = row.get("senders")
        if not isinstance(senders, list) or not senders or any(not isinstance(s, str) or not ID_RE.match(s) for s in senders) or len(set(senders)) != len(senders):
            found.append(Problem(f"{where}.senders", "invalid_field", "senders must be unique opaque names"))
            senders = []
        if row.get("default_sender") not in senders:
            found.append(Problem(f"{where}.default_sender", "not_allowed", "the default sender must be one of the event's senders"))
        gtm_tags = row.get("gtm_tags")
        if not isinstance(gtm_tags, list) or any(not isinstance(t, str) or not t.strip() for t in gtm_tags) or len(set(gtm_tags)) != len(gtm_tags):
            found.append(Problem(f"{where}.gtm_tags", "invalid_field", "gtm_tags must be unique tag names"))
            gtm_tags = []
        if not row.get("on_page") and gtm_tags:
            found.append(Problem(f"{where}.gtm_tags", "not_allowed", "a web tag must not claim an off-page or in-app event"))
        if name in INTERFACE_EVENTS:
            if row.get("confirmed_lead_metric"):
                found.append(Problem(f"{where}.confirmed_lead_metric", "confirmed_metric", "an interface signal cannot trigger the confirmed-lead metric"))
            if row.get("verified_outcome"):
                found.append(Problem(f"{where}.verified_outcome", "confirmed_metric", "a visitor signal is never a verified business outcome"))
        if row.get("confirmed_lead_metric") and not row.get("verified_outcome"):
            found.append(Problem(f"{where}.verified_outcome", "confirmed_metric", "a confirmed-lead metric needs a verified outcome"))
        fields = row.get("fields")
        if not isinstance(fields, list) or any(f not in allowed for f in fields) or len(set(fields)) != len(fields):
            found.append(Problem(f"{where}.fields", "not_allowed", "event fields must come from allowed_data_layer_fields"))
    if len(set(names)) != len(names):
        found.append(Problem("dictionary.events", "duplicate", "one event is listed twice"))
    missing = [name for name in REQUIRED_EVENTS if name not in names]
    extra = [name for name in names if name not in REQUIRED_EVENTS]
    if missing:
        found.append(Problem("dictionary.events", "missing", "missing proposed events: " + ", ".join(missing)))
    if extra:
        found.append(Problem("dictionary.events", "unknown_event", "events not in the locked proposed list: " + ", ".join(extra)))
    found += _content_problems(dictionary, "dictionary", forbidden_values=forbidden_values)
    return found


def _tags_by_name(tags: Iterable[Any]) -> Dict[str, Any]:
    return {t["name"]: t for t in tags if isinstance(t, dict) and isinstance(t.get("name"), str)}


def validate_artifact(artifact: Any, dictionary: Optional[Dict[str, Any]] = None, *,
                      forbidden_values: Sequence[str] = ()) -> List[Problem]:
    """Every problem with one sanitized container template. Empty list: it is safe to plan with."""
    dictionary = dictionary if dictionary is not None else default_dictionary()
    found: List[Problem] = []
    try:
        variables, triggers, tags = _lists(artifact)
    except GtmRefusal as exc:
        return list(exc.problems)
    if artifact.get("schema_version") != SCHEMA_VERSION:
        found.append(Problem("schema_version", "unsupported_version", "must be 1.0"))
    if artifact.get("format") != "ufa.gtm.container_template":
        found.append(Problem("format", "not_allowed", "must be ufa.gtm.container_template"))
    version = artifact["containerVersion"]
    container = version.get("container")
    if not isinstance(container, dict):
        found.append(Problem("containerVersion.container", "missing", "the container block is required"))
        container = {}
    for key in ("accountId", "containerId"):
        value = version.get(key)
        if not (isinstance(value, str) and PLACEHOLDER_RE.match(value)):
            found.append(Problem(f"containerVersion.{key}", "client_id", "must be a parameter placeholder, never a concrete ID"))
    if not (isinstance(container.get("publicId"), str) and PLACEHOLDER_RE.match(container["publicId"])):
        found.append(Problem("containerVersion.container.publicId", "client_id", "must be a parameter placeholder"))
    if container.get("environment") != "{{UFA_ENVIRONMENT}}":
        found.append(Problem("containerVersion.container.environment", "environment", "the environment must be the UFA_ENVIRONMENT placeholder"))

    found += validate_dictionary(dictionary, forbidden_values=forbidden_values)
    rows = _inspect_objects(artifact, dictionary)
    for category in ("variables", "triggers", "destinations"):
        for row in rows[category]:
            for item in row["findings"]:
                found.append(Problem(item["where"], item["code"], item["message"]))
    names = []
    for category_items, label in ((variables, "variable"), (triggers, "trigger"), (tags, "tag")):
        seen = set()
        for item in category_items:
            name = item.get("name") if isinstance(item, dict) else None
            if isinstance(name, str):
                if name in seen:
                    found.append(Problem(f"containerVersion.{label}[{name}]", "duplicate", f"two {label}s share this name"))
                seen.add(name)
                names.append(name)
    if len(set(names)) != len(names):
        found.append(Problem("containerVersion", "duplicate", "a name is used for more than one object"))

    placeholders = set()
    for text in _strings(artifact):
        placeholders.update(PLACEHOLDER_ANY_RE.findall(text))
    for required in REQUIRED_PARAMETERS:
        if required not in placeholders:
            found.append(Problem("containerVersion", "missing_parameter", f"the template does not use {required}"))
    for name in sorted(placeholders - set(REQUIRED_PARAMETERS)):
        found.append(Problem("containerVersion", "unknown_parameter", f"the template uses an unknown placeholder {name}"))

    trigger_types = {t.get("name"): t.get("type") for t in triggers if isinstance(t, dict)}
    trigger_events = {t.get("name"): _trigger_event(t) for t in triggers if isinstance(t, dict)}
    tags_named = _tags_by_name(tags)
    consent_tags = [t for t in tags if isinstance(t, dict) and t.get("type") == "consent_default"]
    if len(consent_tags) != 1:
        found.append(Problem("containerVersion.tag", "consent_order", "exactly one consent default tag is required"))
    elif isinstance(consent_tags[0].get("priority"), int):
        for tag in tags:
            if tag is not consent_tags[0] and isinstance(tag, dict) and isinstance(tag.get("priority"), int) and tag["priority"] >= consent_tags[0]["priority"]:
                found.append(Problem(f"containerVersion.tag[{tag.get('name')}]", "consent_order", "the consent default must fire before every destination tag"))

    events = {row["event"]: row for row in dictionary.get("events", []) if isinstance(row, dict) and "event" in row}
    for name, event in events.items():
        row_tags = event.get("gtm_tags", [])
        if event.get("on_page"):
            if not row_tags:
                found.append(Problem(f"dictionary.events[{name}].gtm_tags", "missing", "an on-page event needs at least one GTM tag"))
            for tag_name in row_tags:
                tag = tags_named.get(tag_name)
                if tag is None:
                    found.append(Problem("containerVersion.tag", "missing", f"the template lacks the tag {tag_name!r} named for {name}"))
                elif trigger_events.get((tag.get("firingTriggerId") or [None])[0]) != name:
                    found.append(Problem(f"containerVersion.tag[{tag_name}]", "destination", f"this tag must fire on the {name} event"))
        else:
            for tag_name in row_tags:
                found.append(Problem(f"dictionary.events[{name}].gtm_tags", "not_allowed", "an off-page event names no web tag"))
    for tag in tags:
        if isinstance(tag, dict) and tag.get("type") in ("gaawe", "awct"):
            event = trigger_events.get((tag.get("firingTriggerId") or [None])[0])
            if event in events and tag.get("name") not in events[event].get("gtm_tags", []):
                found.append(Problem(f"containerVersion.tag[{tag.get('name')}]", "destination", "a destination tag must be declared by the event it fires on"))

    found += _content_problems(artifact, "containerVersion", forbidden_values=forbidden_values)
    found += _publish_flags(artifact, "containerVersion")
    return found


def require_valid_artifact(artifact: Any, dictionary: Optional[Dict[str, Any]] = None, *,
                           forbidden_values: Sequence[str] = ()) -> Dict[str, Any]:
    problems = validate_artifact(artifact, dictionary, forbidden_values=forbidden_values)
    if problems:
        raise GtmRefusal("the template is not safe to use: " + "; ".join(str(p) for p in problems[:5]), problems=problems)
    return artifact
