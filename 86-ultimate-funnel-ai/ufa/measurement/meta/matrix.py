"""F34: the Meta sender matrix, the trace of one action and its blocking rules.

The matrix names, for each of the seven Meta actions (PageView, ViewContent, checkout, Lead,
registration, bookings and paid outcomes), which of the four senders may carry it: the Meta Pixel,
Google Tag Manager, Convert & Flow's native Events and the Conversions API (a server workflow).

The rules held here come from the REA (sections 7 and 14):

  * verified native coverage is preferred where it exists: HighLevel Events for PageView,
    ViewContent and checkout;
  * server workflows carry the eligible downstream outcomes: Lead, registration, bookings and
    paid outcomes;
  * a permitted dual send is a browser/server pair, and only when both legs share the dataset,
    the event name and the stable event ID source;
  * any other overlap between owners is blocked, and so are mismatched identifiers, a native
    action turned into a website view, and personal detail in a pixel event;
  * a form action from a website needs F24's form dependency plan: the opaque visit reference
    and the hidden version tags are proven there and nowhere else.

Offline only: nothing here calls Meta, Convert & Flow or any provider, and nothing is written.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Dict, List, NamedTuple, Optional, Sequence, Tuple

from ufa.core.contracts import interfaces, records, validate

SOURCE_NAME = "meta"
ACTIONS: Tuple[str, ...] = ("PageView", "ViewContent", "checkout", "Lead", "registration", "bookings", "paid_outcomes")
SENDERS: Tuple[str, ...] = ("pixel", "gtm", "native_events", "capi")
BROWSER_SENDERS: Tuple[str, ...] = ("gtm", "pixel")
VERIFIED_ACTIONS: Tuple[str, ...] = ("Lead", "registration", "bookings", "paid_outcomes")
FORMS_ACTIONS: Tuple[str, ...] = ("Lead", "registration")
SITES: Tuple[str, ...] = ("website", "native")
ENVIRONMENTS: Tuple[str, ...] = ("live", "test")
CONSENT_KEYS: Tuple[str, ...] = ("ad_storage", "ad_user_data", "ad_personalization")
CAPI_CONSENT_KEYS: Tuple[str, ...] = ("ad_user_data", "ad_personalization")
EVENT_ID_SOURCES: Tuple[str, ...] = ("outcome_key", "unit_id")
DECLARATION_KEYS = frozenset({"sender", "action", "dataset_id", "event_name", "event_id_source", "site", "page_key",
                              "trigger", "enabled", "workflow_id"})

# The Meta standard event each action sends.
META_EVENT: Dict[str, str] = {
    "PageView": "PageView",
    "ViewContent": "ViewContent",
    "checkout": "InitiateCheckout",
    "Lead": "Lead",
    "registration": "CompleteRegistration",
    "bookings": "Schedule",
    "paid_outcomes": "Purchase",
}

# The internal event dictionary events (F33) that carry each Meta action. A refund is kept separate
# and never becomes a Meta conversion; a native lead and a web registration both count as a Lead.
UFA_EVENTS: Dict[str, Tuple[str, ...]] = {
    "PageView": ("ufa_page_view",),
    "ViewContent": (),
    "checkout": (),
    "Lead": ("ufa_native_lead", "ufa_registration_confirmed"),
    "registration": ("ufa_registration_confirmed",),
    "bookings": ("ufa_appointment_booked",),
    "paid_outcomes": ("ufa_purchase",),
}

VERIFIED_OUTCOME: Dict[str, bool] = {action: action in VERIFIED_ACTIONS for action in ACTIONS}

# What each action needs as proof, one plain line (REA 7 and 14).
PROOF: Dict[str, str] = {
    "PageView": "Observe a permitted interface action once; a PageView cannot trigger the confirmed-lead metric.",
    "ViewContent": "Observe a permitted view once; it cannot trigger the confirmed-lead metric.",
    "checkout": "Observe a permitted checkout start once; a checkout start is never a paid outcome.",
    "Lead": "A verified form-specific submission or the native lead record, using its own lead ID and consent.",
    "registration": "A verified event-specific submission mapped to the selected registration action once.",
    "bookings": "The confirmed calendar ID and the booking occurrence from the calendar record.",
    "paid_outcomes": "A successful transaction with its exact value and currency; refunds stay separate.",
}

_INTERFACE_COVERAGE: Dict[str, Tuple[str, str]] = {
    "pixel": ("allowed", "one elected owner when HighLevel Events is not used"),
    "gtm": ("allowed", "one elected owner; when GTM already owns the Meta Pixel, turn the other path off with permission"),
    "native_events": ("preferred", "prefer HighLevel Events where supported for PageView, ViewContent and checkout"),
    "capi": ("not_supported", "Conversions API workflows are for eligible confirmed downstream outcomes"),
}
_OUTCOME_COVERAGE: Dict[str, Tuple[str, str]] = {
    "pixel": ("allowed", "one elected owner, or the browser half of a permitted dual send"),
    "gtm": ("allowed", "one elected owner, or the browser half of a permitted dual send"),
    "native_events": ("allowed", "verified native coverage; never a website view for a native action"),
    "capi": ("preferred", "use server workflows for eligible downstream outcomes"),
}
# Coverage per action and sender: (preferred | allowed | not_supported, the reason in plain words).
COVERAGE: Dict[str, Dict[str, Tuple[str, str]]] = {
    action: dict(_OUTCOME_COVERAGE if action in VERIFIED_ACTIONS else _INTERFACE_COVERAGE) for action in ACTIONS}
# Who is asked to own an action first; the rest are fallbacks when the preferred sender is not there.
PREFERENCE: Dict[str, Tuple[str, ...]] = {
    action: (("capi", "native_events", "gtm", "pixel") if action in VERIFIED_ACTIONS else ("native_events", "gtm", "pixel"))
    for action in ACTIONS}

ID_SCHEMA, ID_FILE = validate.resolve("#/$defs/id", "common.json")
LINE_SCHEMA, LINE_FILE = validate.resolve("#/$defs/line", "common.json")
EMAIL_RE = re.compile(r"\b[^@\s]+@[^@\s]+\.[^@\s]+\b")
PHONE_RE = re.compile(r"\+?[0-9][0-9 ().-]{7,}[0-9]")
_STRUCTURAL_CODES = frozenset({"unknown_field", "missing", "wrong_type", "bad_form", "not_allowed", "not_supported",
                               "pii", "secret", "native_website_view", "invalid_input"})


class Problem(NamedTuple):
    where: str
    code: str
    message: str

    def __str__(self) -> str:
        return f"{self.where or 'the meta sender'}: {self.message}"


class MetaRefusal(interfaces.Refusal):
    """The Meta step was refused and nothing was sent or changed. `code` is a Result failure_code."""

    def __init__(self, message: str, *, code: str = "invalid_input", problems: Sequence[Problem] = ()):
        self.problems = [p if isinstance(p, Problem) else Problem("", "invalid_input", str(p)) for p in problems]
        self.code = code
        text = message if not self.problems else f"{message}: " + "; ".join(str(p) for p in self.problems)
        super().__init__(text)


def _named(client_id: Any) -> str:
    if not isinstance(client_id, str) or not client_id.strip():
        raise interfaces.NoClient("no client is named")
    return client_id


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and not validate.problems(value, ID_SCHEMA, ID_FILE)


def _pii_problems(text: str, where: str) -> List[Problem]:
    found = []
    if EMAIL_RE.search(text):
        found.append(Problem(where, "pii", "looks like an e-mail address; personal detail never goes into a pixel event"))
    if PHONE_RE.search(text):
        found.append(Problem(where, "pii", "looks like a phone number; personal detail never goes into a pixel event"))
    return found


def refusal_code(problems: Sequence[Problem]) -> str:
    """One Result failure_code for a list of problems: structural first, then missing, then authority."""
    codes = {problem.code for problem in problems}
    if codes & _STRUCTURAL_CODES:
        return "invalid_input"
    if "missing_prerequisite" in codes:
        return "missing_prerequisite"
    if codes & {"not_authorized", "consent_denied", "consent_unknown"}:
        return "not_authorized"
    return "conflict"


# ---- the matrix ----------------------------------------------------------------------------------------
def matrix() -> Dict[str, Any]:
    """A fresh copy of the sender matrix: one row per Meta action with every sender's coverage."""
    return {
        "actions": list(ACTIONS),
        "senders": list(SENDERS),
        "rows": [
            {"action": action, "meta_event": META_EVENT[action], "verified_outcome": VERIFIED_OUTCOME[action],
             "ufa_events": list(UFA_EVENTS[action]), "proof": PROOF[action], "preference": list(PREFERENCE[action]),
             "dual_send_allowed": action in VERIFIED_ACTIONS,
             "senders": {sender: {"coverage": COVERAGE[action][sender][0], "reason": COVERAGE[action][sender][1]}
                         for sender in SENDERS}}
            for action in ACTIONS
        ],
    }


def meta_event_for(action: str) -> str:
    """The Meta standard event one action sends; an action not on the matrix is refused."""
    if action not in META_EVENT:
        raise MetaRefusal(f"{action!r} is not one of the seven Meta actions", code="unsupported",
                          problems=[Problem("action", "not_supported", f"must be one of {', '.join(ACTIONS)}")])
    return META_EVENT[action]


# ---- the binding and the declarations ----------------------------------------------------------------------
def binding_problems(binding: Any) -> List[Problem]:
    """Every reason this binding cannot carry Meta sends; empty when it names the client's own Meta dataset."""
    if not isinstance(binding, dict):
        return [Problem("binding", "wrong_type", "the binding must be an object")]
    found = []
    if binding.get("channel") != "meta":
        found.append(Problem("binding.channel", "missing_prerequisite", "the binding's channel is not meta"))
    if not binding.get("dataset_id"):
        found.append(Problem("binding.dataset_id", "missing_prerequisite",
                             "the binding names no Meta dataset; a dataset is never borrowed from another client"))
    return found


def checked_binding(binding: Any) -> Dict[str, Any]:
    """The checked binding record, or MetaRefusal when it is not a Meta binding with its own dataset."""
    if not isinstance(binding, dict):
        raise MetaRefusal("a binding record is required", problems=[Problem("binding", "wrong_type", "must be an object")])
    binding = records.check("binding", binding)
    found = binding_problems(binding)
    if found:
        raise MetaRefusal("the client's binding is not ready for Meta", code=refusal_code(found), problems=found)
    return binding


def _declaration_problems(raw: Dict[str, Any], where: str) -> List[Problem]:
    """Every way one sender declaration breaks the Meta sender rules; empty when it is whole."""
    found = []
    for key in raw:
        if key not in DECLARATION_KEYS:
            found.append(Problem(f"{where}.{key}", "unknown_field", "is not a field of a sender declaration"))
    for key in ("sender", "action", "dataset_id", "event_name"):
        if key not in raw:
            found.append(Problem(f"{where}.{key}", "missing", "is required"))
    if found:
        return found
    sender, action = raw["sender"], raw["action"]
    if sender not in SENDERS:
        found.append(Problem(f"{where}.sender", "not_allowed", f"must be one of {', '.join(SENDERS)}"))
    if action not in ACTIONS:
        found.append(Problem(f"{where}.action", "not_allowed", f"must be one of {', '.join(ACTIONS)}"))
    if not _is_id(raw["dataset_id"]):
        found.append(Problem(f"{where}.dataset_id", "bad_form", "must be an opaque id"))
    if not isinstance(raw["event_name"], str) or not raw["event_name"].strip() or len(raw["event_name"]) > 100:
        found.append(Problem(f"{where}.event_name", "bad_form", "must be a non-empty event name"))
    elif action in ACTIONS and raw["event_name"] != META_EVENT[action]:
        found.append(Problem(f"{where}.event_name", "mismatched_event_name",
                             f"{raw['event_name']!r} does not name the Meta event {META_EVENT[action]!r} for {action}"))
    if raw.get("event_id_source") is not None and raw["event_id_source"] not in EVENT_ID_SOURCES:
        found.append(Problem(f"{where}.event_id_source", "not_allowed",
                             f"must be one of {', '.join(EVENT_ID_SOURCES)}"))
    site = raw.get("site", "website")
    if site not in SITES:
        found.append(Problem(f"{where}.site", "not_allowed", "must be website or native"))
    if raw.get("page_key") is not None and not _is_id(raw["page_key"]):
        found.append(Problem(f"{where}.page_key", "bad_form", "must be an opaque id"))
    if raw.get("trigger") is not None:
        found += [Problem(f"{where}.trigger", p.code, p.message)
                  for p in validate.problems(raw["trigger"], LINE_SCHEMA, LINE_FILE)]
        if isinstance(raw["trigger"], str):
            found += _pii_problems(raw["trigger"], f"{where}.trigger")
    if "enabled" in raw and not isinstance(raw["enabled"], bool):
        found.append(Problem(f"{where}.enabled", "wrong_type", "must be true or false"))
    if raw.get("workflow_id") is not None and not _is_id(raw["workflow_id"]):
        found.append(Problem(f"{where}.workflow_id", "bad_form", "must be an opaque id"))
    if sender in SENDERS and action in ACTIONS:
        coverage = COVERAGE[action][sender][0]
        if coverage == "not_supported":
            found.append(Problem(where, "not_supported", COVERAGE[action][sender][1]))
        if site == "native":
            if sender != "native_events":
                found.append(Problem(where, "native_website_view",
                                     "a native form or chat has no website view; only the native record sends it"))
            elif not VERIFIED_OUTCOME[action]:
                found.append(Problem(where, "native_website_view",
                                     "a native form or chat sends no website view; it reports qualified outcomes only"))
        if sender == "capi" and not raw.get("workflow_id"):
            found.append(Problem(f"{where}.workflow_id", "missing_prerequisite",
                                 "a Conversions API send is a server workflow; name its workflow_id"))
    return found


def forms_plan_problems(forms_plan: Any, page_key: Optional[str] = None) -> List[Problem]:
    """Every problem with F24's form dependency plan for a Meta form action; empty when it is safe."""
    if not isinstance(forms_plan, dict):
        return [Problem("forms_plan", "wrong_type", "the form dependency plan must be an object")]
    found = []
    if forms_plan.get("kind") != "form_dependency_plan":
        found.append(Problem("forms_plan.kind", "bad_form", "not a form dependency plan (F24)"))
    plan_page = forms_plan.get("page_key")
    if page_key is not None and plan_page is not None and plan_page != page_key:
        found.append(Problem("forms_plan.page_key", "mismatched_page",
                             f"the form plan is for page {plan_page!r}, not {page_key!r}"))
    public = forms_plan.get("public_tracking")
    if not isinstance(public, dict) or public.get("contains_contact_data") is not False:
        found.append(Problem("forms_plan.public_tracking", "pii",
                             "public tracking carries no contact data; the plan does not say so"))
    visit = forms_plan.get("visit_reference")
    if not isinstance(visit, dict):
        found.append(Problem("forms_plan.visit_reference", "missing", "the opaque visit reference is not planned"))
    else:
        if visit.get("placement") != "hidden":
            found.append(Problem("forms_plan.visit_reference.placement", "pii", "the visit reference must be a hidden field"))
        if visit.get("opaque") is not True or visit.get("never_from_contact") is not True:
            found.append(Problem("forms_plan.visit_reference", "pii",
                                 "the visit reference must be opaque and never taken from contact data"))
        if not isinstance(visit.get("query_key"), str) or not visit["query_key"].strip():
            found.append(Problem("forms_plan.visit_reference.query_key", "missing", "the visit reference names no query key"))
        elif visit["query_key"] != "visit_ref":
            found.append(Problem("forms_plan.visit_reference.query_key", "bad_form",
                                 "the visit reference travels under the visit_ref query key"))
    return found


def _blank_rows(action: str) -> Dict[str, Dict[str, Any]]:
    return {sender: {"sender": sender, "coverage": COVERAGE[action][sender][0],
                     "role": "not_supported" if COVERAGE[action][sender][0] == "not_supported" else "off",
                     "declaration": None}
            for sender in SENDERS}


def _assess(binding: Dict[str, Any], declarations: Any, page_key: Optional[str]):
    """(plan, problems, scoped): the owner election of the enabled declarations for one client's binding.

    `problems` lists every block in order; `scoped` keeps them by action (key "" means the whole
    request), so one action's trace never reports another action's block."""
    plan: Dict[str, Any] = {"client_id": binding.get("client_id"), "binding_id": binding.get("binding_id"),
                            "location_id": binding.get("location_id"), "dataset_id": binding.get("dataset_id"),
                            "page_key": page_key, "actions": {}}
    if not isinstance(declarations, (list, tuple)):
        found = [Problem("declarations", "wrong_type", "a list of sender declarations is required")]
        return plan, found, {"": found}
    problems: List[Problem] = []
    scoped: Dict[str, List[Problem]] = {}
    entries: List[Dict[str, Any]] = []
    for index, raw in enumerate(declarations):
        where = f"declarations[{index}]"
        if isinstance(raw, dict):
            declared_page = raw.get("page_key")
            # When a page is named, only that page's declarations (and funnel-wide ones, which
            # name no page) are weighed; with no page named every declaration passed is weighed.
            if page_key is not None and declared_page not in (None, page_key):
                continue
        if not isinstance(raw, dict):
            found = [Problem(where, "wrong_type", "a sender declaration must be an object")]
        else:
            found = _declaration_problems(raw, where)
            if not found and raw.get("enabled", True) is not False and raw["dataset_id"] != binding.get("dataset_id"):
                found.append(Problem(f"{where}.dataset_id", "mismatched_dataset",
                                     f"the sender writes to dataset {raw['dataset_id']!r}, not this client's "
                                     f"{binding.get('dataset_id')!r}; never borrow another client's pixel"))
        scope = raw.get("action") if isinstance(raw, dict) and raw.get("action") in ACTIONS else ""
        scoped.setdefault(scope, []).extend(found)
        problems.extend(found)
        entries.append({"raw": raw, "problems": found})

    def note(action: str, found: List[Problem]) -> None:
        scoped.setdefault(action, []).extend(found)
        problems.extend(found)

    for action in ACTIONS:
        rows = _blank_rows(action)
        matching = [entry for entry in entries if isinstance(entry["raw"], dict)
                    and entry["raw"].get("action") == action and entry["raw"].get("sender") in SENDERS]
        blocked_senders, valid = set(), []
        for entry in matching:
            raw = entry["raw"]
            sender = raw["sender"]
            row = rows[sender]
            if entry["problems"]:
                if row["declaration"] is None:
                    row["declaration"] = copy.deepcopy(raw)
                if row["role"] != "not_supported":
                    blocked_senders.add(sender)
            elif raw.get("enabled", True) is False:
                if row["declaration"] is None:
                    row["declaration"] = copy.deepcopy(raw)
                row["role"] = "off"
            else:
                row["declaration"] = copy.deepcopy(raw)
                valid.append(raw)
        for sender in blocked_senders:
            rows[sender]["role"] = "blocked"
        valid = [raw for raw in valid if raw["sender"] not in blocked_senders]
        counts = {sender: sum(1 for raw in valid if raw["sender"] == sender) for sender in SENDERS}
        duplicates = sorted(sender for sender, count in counts.items() if count > 1)
        for sender in duplicates:
            note(action, [Problem(action, "overlapping_owners", f"the sender {sender} declares {action} more than once")])
            rows[sender]["role"] = "blocked"
        unique = [raw for raw in valid if raw["sender"] not in duplicates]
        owner, dual = None, None
        if len(unique) == 1:
            sender = unique[0]["sender"]
            if rows[sender]["role"] not in ("not_supported", "blocked"):
                rows[sender]["role"], owner = "owner", sender
        elif len(unique) > 1:
            senders_here = [raw["sender"] for raw in unique]
            capi_raw = next((raw for raw in unique if raw["sender"] == "capi"), None)
            browser_raw = next((raw for raw in unique if raw["sender"] in BROWSER_SENDERS), None)
            if len(unique) == 2 and capi_raw is not None and browser_raw is not None:
                mismatch = []
                if capi_raw["dataset_id"] != browser_raw["dataset_id"]:
                    mismatch.append(Problem(action, "mismatched_dataset",
                                            "the browser and the server send to different datasets"))
                if capi_raw["event_name"] != browser_raw["event_name"]:
                    mismatch.append(Problem(action, "mismatched_event_name",
                                            "the browser and the server send different event names"))
                if not capi_raw.get("event_id_source") or capi_raw.get("event_id_source") != browser_raw.get("event_id_source"):
                    mismatch.append(Problem(action, "mismatched_event_id",
                                            "a permitted dual send needs the same stable event ID source on the browser and the server side"))
                if mismatch:
                    note(action, mismatch)
                    for sender in senders_here:
                        rows[sender]["role"] = "blocked"
                else:
                    dual = {"browser": browser_raw["sender"], "server": "capi", "dataset_id": capi_raw["dataset_id"],
                            "event_name": capi_raw["event_name"], "event_id_source": capi_raw["event_id_source"]}
                    for sender in senders_here:
                        rows[sender]["role"] = "dual"
            else:
                note(action, [Problem(action, "overlapping_owners",
                                      f"{action} is claimed by {', '.join(sorted(senders_here))}; elect one owner and "
                                      f"turn the competing path off with the owner's permission")])
                for sender in senders_here:
                    rows[sender]["role"] = "blocked"
        plan["actions"][action] = {"action": action, "meta_event": META_EVENT[action],
                                   "verified_outcome": VERIFIED_OUTCOME[action], "owner": owner, "dual": dual,
                                   "senders": rows, "problems": [p._asdict() for p in scoped.get(action, [])]}
    return plan, problems, scoped


def plan_senders(binding: Dict[str, Any], declarations: Sequence[Dict[str, Any]], *,
                 page_key: Optional[str] = None) -> Dict[str, Any]:
    """The checked Meta sender plan: one owner (or a permitted dual pair) for every configured action.

    Raises MetaRefusal when anything is blocked: overlapping owners, a mismatched dataset, event
    name or event ID source, a native action turned into a website view, an unsupported sender, or
    a Conversions API declaration without its workflow.
    """
    binding = checked_binding(binding)
    plan, problems, _ = _assess(binding, declarations, page_key)
    if problems:
        raise MetaRefusal("the Meta sender plan is blocked", code=refusal_code(problems), problems=problems)
    return plan


# ---- the trace of one action ------------------------------------------------------------------------------
def trace_action(action: str, *, binding: Dict[str, Any], declarations: Sequence[Dict[str, Any]],
                 tracking_plan: Optional[Dict[str, Any]] = None, forms_plan: Optional[Dict[str, Any]] = None,
                 page_key: Optional[str] = None, environment: str = "live") -> Dict[str, Any]:
    """Trace one Meta action through the Pixel, GTM, native Events and the Conversions API.

    Returns the trace with a row for every sender (declared or not), the elected owner or permitted
    dual pair, the shared identifiers, the evidence from F33's tracking plan and F24's form plan,
    and every block. Nothing is sent or written; a block is reported in `blocks` and `blocked`.
    """
    if action not in ACTIONS:
        raise MetaRefusal(f"{action!r} is not one of the seven Meta actions", code="unsupported",
                          problems=[Problem("action", "not_supported", f"must be one of {', '.join(ACTIONS)}")])
    if environment not in ENVIRONMENTS:
        raise MetaRefusal("the environment must be live or test", problems=[Problem("environment", "not_allowed", "live or test")])
    if not isinstance(declarations, (list, tuple)):
        raise MetaRefusal("a list of sender declarations is required",
                          problems=[Problem("declarations", "wrong_type", "a list of sender declarations is required")])
    binding = checked_binding(binding)
    plan, _, scoped = _assess(binding, declarations, page_key)
    problems: List[Problem] = list(scoped.get("", [])) + list(scoped.get(action, []))
    tracking = records.check_shape("tracking_tags", tracking_plan) if tracking_plan is not None else None

    gtm_tags: List[str] = []
    version_tags: List[str] = []
    if tracking is not None:
        for tag in tracking["tags"]:
            if tag["event"] in UFA_EVENTS[action]:
                if tag["sender"] == "gtm":
                    gtm_tags.append(tag["tag_id"])
                elif tag["sender"] == "convert_and_flow":
                    version_tags.append(tag["tag_id"])
        gtm_tags, version_tags = sorted(set(gtm_tags)), sorted(set(version_tags))

    action_plan = plan["actions"][action]
    rows = action_plan["senders"]

    def active_senders() -> List[str]:
        return [sender for sender in SENDERS
                if rows[sender]["declaration"] is not None and rows[sender]["declaration"].get("enabled", True) is not False
                and rows[sender]["role"] != "not_supported"]

    for sender in active_senders():
        row = rows[sender]
        if sender == "gtm":
            if tracking is None:
                problems.append(Problem("tracking_plan", "missing_prerequisite",
                                        "the page's tracking plan (F33) is needed to trace the GTM path"))
                row["role"] = "blocked"
            elif UFA_EVENTS[action] and not gtm_tags:
                problems.append(Problem("tracking_plan", "missing_prerequisite",
                                        f"the page's tracking plan (F33) has no GTM tag for "
                                        f"{', '.join(UFA_EVENTS[action])}; GTM cannot send {action} on this page"))
                row["role"] = "blocked"

    web_senders = [sender for sender in active_senders()
                   if rows[sender]["declaration"].get("site", "website") == "website"]
    forms_problems: List[Problem] = []
    if forms_plan is not None:
        forms_problems = forms_plan_problems(forms_plan, page_key=page_key)
    elif action in FORMS_ACTIONS and web_senders:
        forms_problems = [Problem("forms_plan", "missing_prerequisite",
                                  "the form dependency plan (F24) is needed for a form action; the visit reference and hidden tags are not proven")]
    if forms_problems:
        problems.extend(forms_problems)
        for sender in web_senders:
            rows[sender]["role"] = "blocked"

    blocked = bool(problems)
    owner = None if blocked else action_plan["owner"]
    dual = None if blocked else action_plan["dual"]
    if blocked:
        for row in rows.values():
            if row["role"] in ("owner", "dual"):
                row["role"] = "blocked"
    dedupe = None
    if not blocked and dual is not None:
        dedupe = {"dataset_id": dual["dataset_id"], "event_name": dual["event_name"], "event_id_source": dual["event_id_source"]}
    elif not blocked and owner is not None:
        own = rows[owner]["declaration"]
        source = own.get("event_id_source") or ("outcome_key" if owner == "capi" else None)
        dedupe = {"dataset_id": own["dataset_id"], "event_name": own["event_name"], "event_id_source": source}

    senders: Dict[str, Dict[str, Any]] = {}
    for sender in SENDERS:
        row = rows[sender]
        raw = row["declaration"] or {}
        supported = row["coverage"] != "not_supported"
        if sender == "gtm":
            evidence = {"path": "GTM container tag", "gtm_tags": gtm_tags, "tracking_plan": tracking is not None}
        elif sender == "capi":
            evidence = {"path": "Conversions API server workflow", "workflow_id": raw.get("workflow_id"),
                        "version_tags": version_tags}
        elif sender == "native_events":
            evidence = {"path": "Convert & Flow native Events / native lead record"}
        else:
            evidence = {"path": "Meta Pixel browser code"}
        senders[sender] = {
            "sender": sender, "coverage": row["coverage"], "declared": row["declaration"] is not None,
            "role": row["role"], "site": raw.get("site", "website") if raw else None,
            "dataset_id": raw.get("dataset_id"), "event_name": raw.get("event_name"),
            "event_id_source": raw.get("event_id_source"), "trigger": raw.get("trigger"),
            "workflow_id": raw.get("workflow_id"),
            "consent_required": list(CAPI_CONSENT_KEYS if sender == "capi" else CONSENT_KEYS) if supported else [],
            "evidence": evidence,
        }

    forms_evidence = None
    if isinstance(forms_plan, dict):
        visit = forms_plan.get("visit_reference") if isinstance(forms_plan.get("visit_reference"), dict) else {}
        forms_evidence = {"page_key": forms_plan.get("page_key"), "visit_reference": visit.get("query_key"),
                          "tags": [tag.get("name") for tag in forms_plan.get("tags", []) if isinstance(tag, dict)]}
    return {
        "action": action, "meta_event": META_EVENT[action], "verified_outcome": VERIFIED_OUTCOME[action],
        "proof": PROOF[action], "environment": environment,
        "client_id": binding["client_id"], "location_id": binding["location_id"], "binding_id": binding["binding_id"],
        "dataset_id": binding["dataset_id"], "page_key": page_key,
        "owner": owner, "dual": dual, "dedupe": dedupe, "senders": senders,
        "evidence": {"binding": {"binding_id": binding["binding_id"], "dataset_id": binding["dataset_id"],
                                 "channel": binding["channel"]},
                     "tracking_plan": ({"gtm_tags": gtm_tags, "version_tags": version_tags} if tracking is not None else None),
                     "forms_plan": forms_evidence},
        "blocks": [{"where": problem.where, "code": problem.code, "message": problem.message} for problem in problems],
        "blocked": blocked,
    }
