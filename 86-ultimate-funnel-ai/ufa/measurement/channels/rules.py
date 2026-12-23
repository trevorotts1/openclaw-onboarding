"""The rules of the Google and TikTok tracking bindings (F35). Offline only: no call, publish or write.

Every binding is per client and every account, Pixel and conversion label is unique across clients, so
one client can never point at another client's tracking destination. Bad shapes and refusals raise
ChannelRefusal before anything is returned. The patterns are the same ones F33's Tag Manager kit uses.
"""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Optional, Sequence

from ufa.core.contracts import interfaces, validate

# ---- shape patterns (same forms as F33's kit) ---------------------------------------------------------------
EMAIL_RE = re.compile(r"\b[^@\s]+@[^@\s]+\.[^@\s]+\b")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ().-]{8,}[0-9]$")
SECRET_VALUE_RE = re.compile(
    r"(?i)^\s*bearer\s+\S|\b(sk|pk|rk)[-_][A-Za-z0-9_-]{20,}|\bpit-[0-9a-f]{8}-|\bgh[opsur]_[A-Za-z0-9]{20,}|"
    r"\bxox[abprs]-\S{8,}|\beyJ[\w-]{10,}\.[\w-]{10,}\.|-----BEGIN [A-Z ]*KEY")
SECRET_KEY_RE = re.compile(
    r"(?i)^(token|bearer|(.*_)?(password|passwd|secret|api_?key|access_token|refresh_token|auth_token|"
    r"bearer_token|private_key|authorization|cookie))$")
PII_KEYS = {"email", "e_mail", "phone", "phone_number", "mobile", "first_name", "last_name", "full_name",
            "contact_name", "customer_name", "home_address", "message_text", "chat_content", "answers"}

GA4_ID_RE = re.compile(r"^G-[A-Z0-9]{4,16}$")
ADS_ID_RE = re.compile(r"^AW-[0-9]{4,16}$")
ADS_LABEL_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")
TIKTOK_PIXEL_RE = re.compile(r"^[A-Z0-9]{10,32}$")
TIKTOK_ADVERTISER_RE = re.compile(r"^[0-9]{5,20}$")

GCLID_RE = re.compile(r"^[A-Za-z0-9_~.-]{10,256}$")
GBRAID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
WBRAID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
TTCLID_RE = re.compile(r"^[A-Za-z0-9_-]{10,128}$")
AD_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}$")
EVENT_NAME_RE = re.compile(r"^ufa_[a-z][a-z0-9_]{0,34}$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

ID_SCHEMA, ID_FILE = validate.resolve("#/$defs/id", "common.json")
TIME_SCHEMA, TIME_FILE = validate.resolve("#/$defs/time", "common.json")
MONEY_SCHEMA, MONEY_FILE = validate.resolve("#/$defs/money", "common.json")

PLATFORMS = ("google", "tiktok")
GOOGLE_EVENTS = ("ufa_registration_confirmed", "ufa_purchase")
GOOGLE_PRIMARY_GOALS = GOOGLE_EVENTS
GOOGLE_ACTION_EVENT = {"reg": "ufa_registration_confirmed", "purchase": "ufa_purchase"}
GOOGLE_EVENT_ACTION = {"ufa_registration_confirmed": "reg", "ufa_purchase": "purchase"}
TIKTOK_EVENTS = ("ufa_registration_confirmed", "ufa_purchase")
TIKTOK_ACTIONS = {"ufa_registration_confirmed": "reg", "ufa_purchase": "purchase"}
INTERFACE_EVENTS = ("ufa_page_view", "ufa_form_open", "ufa_cta_click")
VIDEO_VIEW_EVENT = "ufa_video_view"
NATIVE_EVENTS = ("ufa_native_lead", "ufa_chat_reply")
NATIVE_FORMS = ("tiktok_in_app", "convert_and_flow_native")
APPROVED_ENVIRONMENTS = ("preview", "live")
BOUND_AT = "2026-12-22T00:00:00Z"

# Which consent category a click identifier needs before it may be kept, per platform.
CLICK_REF_KINDS = ("gclid", "gbraid", "wbraid", "ttclid")
AD_ID_FIELDS = {"google": ("gclid", "gbraid", "wbraid", "ad_id"), "tiktok": ("ttclid", "ad_id")}
CLICK_PATTERNS = {"gclid": GCLID_RE, "gbraid": GBRAID_RE, "wbraid": WBRAID_RE, "ttclid": TTCLID_RE}
KEPT_WITHOUT_AD_CONSENT = ("ufa_click_id",)
DATA_LAYER_KEYS = ("promise", "release", "experiment", "arm")

GOOGLE_TAGS = ("ad_storage", "ad_user_data", "ad_personalization", "analytics_storage")
TIKTOK_TAGS = ("ad_storage", "ad_user_data", "ad_personalization")


class ChannelRefusal(interfaces.Refusal):
    """The plan or binding was refused and nothing was sent or written."""

    def __init__(self, message: str, *, code: str = "invalid_input", problems: Sequence["Problem"] = ()):
        self.problems = list(problems)
        self.code = code
        super().__init__(message)


class Problem(NamedTuple):
    where: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.where or 'the binding'}: {self.message}"


def plain_id(value: Any) -> bool:
    return isinstance(value, str) and value != "" and not validate.problems(value, ID_SCHEMA, ID_FILE)


def plain_time(value: Any) -> bool:
    return isinstance(value, str) and not validate.problems(value, TIME_SCHEMA, TIME_FILE)


def plain_money(value: Any) -> bool:
    return isinstance(value, dict) and not validate.problems(value, MONEY_SCHEMA, MONEY_FILE)


def unsafe_text(value: Any) -> Optional[str]:
    """'secret' or 'pii' when a text may never enter a tracking URL, event name or plan field."""
    if not isinstance(value, str):
        return None
    if SECRET_VALUE_RE.search(value):
        return "secret"
    if EMAIL_RE.search(value) or PHONE_RE.match(value.strip()):
        return "pii"
    return None


def secret_key(name: Any) -> bool:
    return isinstance(name, str) and bool(SECRET_KEY_RE.match(name))


def google_action(event: str) -> str:
    return GOOGLE_EVENT_ACTION[event]


def ga4_event_name(event: str) -> str:
    """The GA4 event name F33's template sends: purchase stays purchase, the rest keep the ufa name."""
    return "purchase" if event == "ufa_purchase" else event


def tiktok_action(event: str) -> str:
    return TIKTOK_ACTIONS[event]


def list_ids(problems: List[Problem]) -> List[str]:
    return [problem.code for problem in problems]
