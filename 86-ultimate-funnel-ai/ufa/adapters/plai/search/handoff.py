"""Google Search handoff, capability checks and the guarded live rewrite (F18).

Every provider action is routed through the common authorized PLAi transport (the F16 transport),
given to these functions as an object with `capability(action)` and `send(request)`. This module
never calls a provider itself. An action the capability report or the transport has not proven
for this exact account and action stays disabled and says why; with no transport the handoff is
a review-only export. PLAi's automatic Optimize for Me live rewrite is always disabled. A launch,
and changing keywords, locations or headlines on a live campaign, is refused unless F03's Authority
gives a current owner's paid_launch grant at the moment of action; no caller can hand a grant in.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Protocol, Sequence
from urllib.parse import urlsplit

from ufa.core.contracts import records, validate
from ufa.core.contracts.interfaces import NotAuthorized, Refusal

from .campaign import GOOGLE_PLACE, validate_plan
from .limits import (
    SearchRefusal,
    check_headlines,
    check_keywords,
    check_locations,
)

SUPPORTED_PROVIDER_ACTIONS = ("ads.draft", "ads.launch", "ads.read_delivery")
LIVE_REWRITE_ACTION = "ads.live_rewrite"
# Provider actions this adapter deliberately keeps switched off, with the plain reason.
UNSUPPORTED_PROVIDER_ACTIONS = {
    "ads.optimize_for_me": "Automatic live rewrites are switched off: Google Search keywords, locations and headlines are never changed without an owner's yes.",
    "ads.performance_max": "Performance Max is outside this Google Search adapter.",
    "ads.youtube": "YouTube is a separate channel (F19).",
    "ads.tiktok": "TikTok is a separate channel (F19).",
    "meta.direct_launch": "Google Search never falls through to a direct Meta launch.",
}
LIVE_REWRITE_KINDS = ("keywords", "locations", "headlines")


class AuthorizedPLAiTransport(Protocol):
    """The common authorized PLAi transport (F16). F18 routes every provider action through it."""

    def capability(self, action: str) -> Optional[Mapping[str, Any]]:
        """The account's capability for this exact action (F02's operation entry), or None."""

    def send(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        """Send one checked request. Answers with state done, refused, failed or unknown."""


def _now_text(now: Optional[datetime]) -> str:
    return records.time_text(now or datetime.now(timezone.utc))


def _scope_problems(binding: Mapping[str, Any], access_report: Mapping[str, Any],
                    plan: Optional[Mapping[str, Any]] = None) -> list[str]:
    problems = []
    if (binding["client_id"], binding["location_id"], binding["binding_id"]) != (
            access_report["client_id"], access_report["location_id"], access_report["binding_id"]):
        problems.append("the binding and the capability report are not for one client, location and binding")
    if plan is not None:
        if (plan.get("client_id"), plan.get("workspace_id"), plan.get("location_id")) != (
                binding["client_id"], binding["workspace_id"], binding["location_id"]):
            problems.append("the plan is for another client, workspace or location than the binding")
    return problems


def _binding_action_problem(action: str, binding: Mapping[str, Any], access_report: Mapping[str, Any]) -> tuple[Optional[str], Optional[str]]:
    if action in UNSUPPORTED_PROVIDER_ACTIONS:
        return UNSUPPORTED_PROVIDER_ACTIONS[action], "unsupported"
    if action not in SUPPORTED_PROVIDER_ACTIONS:
        return f"{action!r} is not an action this Google Search adapter knows", "unsupported"
    if _scope_problems(binding, access_report):
        return "the binding and the capability report are not for one client", "not_authorized"
    if binding["channel"] != "google_search":
        return f"the binding is for {binding['channel']!r}, not google_search", "not_authorized"
    if not binding.get("ad_account_id"):
        return "the binding names no Google ad account", "missing_prerequisite"
    if action not in binding["permitted_operations"]:
        return f"the binding does not permit {action}", "not_authorized"
    if access_report["missing_prerequisites"]:
        return "missing prerequisites: " + "; ".join(access_report["missing_prerequisites"]), "missing_prerequisite"
    operation = next((op for op in access_report["operations"] if op["operation"] == action), None)
    if operation is None:
        return f"the capability report does not name {action}", "unavailable"
    if operation["state"] != "available":
        reason = f"capability for {action} is {operation['state']}"
        if operation.get("next_step"):
            reason += f": {operation['next_step']}"
        return reason, "unavailable"
    return None, None


def _transport_problem(action: str, transport: Optional[AuthorizedPLAiTransport]) -> tuple[Optional[str], Optional[str]]:
    if transport is None:
        return "no authorized PLAi connection is proven on this machine; review-only export", "unavailable"
    capability = transport.capability(action)
    if not isinstance(capability, Mapping):
        return f"the common authorized PLAi transport reports nothing for {action}", "unavailable"
    if capability.get("state") != "available":
        reason = f"the common authorized PLAi transport reports {action} as {capability.get('state') or 'unknown'}"
        if capability.get("next_step"):
            reason += f": {capability['next_step']}"
        return reason, "unavailable"
    return None, None


def action_statuses(binding: Mapping[str, Any], access_report: Mapping[str, Any],
                    transport: Optional[AuthorizedPLAiTransport] = None) -> dict[str, dict]:
    """Every supported and deliberately unsupported action, available or disabled with its reason."""
    records.check("binding", binding)
    records.check_shape("access_report", access_report)
    statuses: dict[str, dict] = {}
    for action in SUPPORTED_PROVIDER_ACTIONS:
        reason, code = _binding_action_problem(action, binding, access_report)
        if reason is None:
            reason, code = _transport_problem(action, transport)
        statuses[action] = {"available": reason is None, "reason": reason, "failure_code": code}
    for action, reason in UNSUPPORTED_PROVIDER_ACTIONS.items():
        statuses[action] = {"available": False, "reason": reason, "failure_code": "unsupported"}
    return statuses


def disabled_actions(statuses: Mapping[str, Mapping[str, Any]]) -> list[dict]:
    return [{"action": action, "reason": status["reason"], "failure_code": status["failure_code"]}
            for action, status in statuses.items() if not status["available"]]


def review_only_export(plan: Mapping[str, Any]) -> dict:
    """What a handoff returns when no PLAi connection is proven: the checked plan, labelled."""
    return {"mode": "review_only_export", "channel": GOOGLE_PLACE, "plan": validate_plan(plan)}


def _domain_ok(host: Optional[str], domain: Optional[str]) -> bool:
    if not host or not domain:
        return False
    clean_host, clean_domain = host.lower().strip("."), domain.lower().strip(".")
    return (clean_host == clean_domain or clean_host == "www." + clean_domain
            or clean_domain == "www." + clean_host)


def _domain_problems(plan: Mapping[str, Any], binding: Mapping[str, Any]) -> list[str]:
    domain = binding.get("domain")
    if not domain:
        return ["the binding names no domain, so no final URL can be matched to it"]
    problems = []
    for group in (*plan["intent_groups"], plan["keyword_fallback"]):
        host = urlsplit(group["final_url"]).hostname
        if not _domain_ok(host, domain):
            problems.append(f"the final URL for {group['intent']!r} is on {host!r}, not on the bound domain {domain!r}")
    return problems


def _grant_shape_problem(grant: Any, client_id: str, location_id: str, action: str,
                         object_ref: Mapping[str, Any], now: Optional[datetime], *,
                         amount: Optional[Mapping[str, Any]] = None, check_amount: bool = False) -> tuple[Optional[str], Optional[Mapping[str, Any]]]:
    if grant is None:
        return "spending, launch and live edits need their own explicit paid_launch grant", None
    try:
        grant = records.check_shape("grant", grant)
    except records.ContractError as exc:
        return f"the owner grant is not valid: {exc}", None
    if (grant["client_id"], grant["location_id"]) != (client_id, location_id):
        return "the owner grant is for another client or location", None
    if grant["kind"] != "paid_launch":
        return f"the owner grant is a {grant['kind']} yes, not a paid_launch yes", None
    if grant["action"] != action:
        return f"the owner grant names {grant['action']}, not {action}", None
    if grant["object"] != object_ref:
        return "the owner grant is for another object", None
    if grant["expires_at"] <= _now_text(now):
        return "the owner grant has run out", None
    if check_amount:
        problems = validate.problems(amount, validate.resolve("common.json#/$defs/money", "common.json")[0],
                                     "common.json", "amount")
        if problems:
            return "a launch needs an explicit budget amount covered by the owner's yes", None
        limit = grant["amount"]
        if limit is None:
            return "the owner grant sets no budget amount, so it does not cover this launch", None
        if limit["currency"] != amount["currency"] or amount["amount_minor"] > limit["amount_minor"]:
            return "the launch budget is outside the amount the owner approved", None
    return None, grant


def _check_object_ref(object_ref: Any, what: str) -> None:
    problems = validate.problems(object_ref, validate.resolve("common.json#/$defs/object_ref", "common.json")[0],
                                 "common.json", "object_ref")
    if problems:
        raise SearchRefusal(f"{what} names an invalid object", [str(problem) for problem in problems])


def _launch_grant(binding: Mapping[str, Any], run_id: str, command: Optional[Mapping[str, Any]], authority: Any,
                  object_ref: Optional[Mapping[str, Any]], amount: Optional[Mapping[str, Any]],
                  now: Optional[datetime]) -> tuple[Optional[str], Optional[str], Optional[Mapping[str, Any]]]:
    """(reason, failure code, grant): the paid_launch grant Authority gives for this very launch, now."""
    if authority is None or command is None or object_ref is None:
        return ("a launch needs its own explicit paid_launch grant: name the authority, the command and "
                "the object it launches"), "not_authorized", None
    records.check("command", command)
    _check_object_ref(object_ref, "the launch")
    reason = None
    if command["action"] != "ads.launch":
        reason = f"{command['action']} is not an ads.launch command"
    elif (command["run_id"] != run_id
          or any(command[key] != binding[key] for key in ("client_id", "workspace_id", "location_id", "binding_id"))):
        reason = "the launch command is for another client, binding or campaign than the plan"
    elif (object_ref["kind"], object_ref["id"]) != (command["target"]["kind"], command["target"]["id"]):
        reason = "the object named for the launch is not the one the command launches"
    elif amount != command["inputs"]["budget"]:
        reason = "a launch needs an explicit budget amount, the same one its command names"
    if reason is not None:
        return reason, "not_authorized", None
    try:
        grant = authority.check(command, "paid_launch", object_ref, amount=amount)
    except Refusal as exc:
        return str(exc), exc.code, None
    reason, grant = _grant_shape_problem(grant, binding["client_id"], binding["location_id"], "ads.launch",
                                         object_ref, now, amount=amount, check_amount=True)
    return reason, "not_authorized" if reason else None, grant


def _refused(action: str, failure_code: str, reasons: Sequence[str], disabled: list[dict]) -> dict:
    return {"allowed": False, "state": "refused", "action": action, "failure_code": failure_code,
            "mode": None, "sent": False, "reasons": list(reasons), "disabled_actions": disabled,
            "request": None, "provider_result": None, "recovery_action": None, "review_export": None}


def _sent(action: str, request: Mapping[str, Any], answer: Any, disabled: list[dict]) -> dict:
    if not isinstance(answer, Mapping):
        answer = {"state": "unknown", "line": "The transport returned no answer."}
    state = answer.get("state")
    if state not in ("done", "refused", "failed", "unknown"):
        state = "unknown"
    if state == "done":
        failure_code, recovery, reasons = None, None, []
    elif state == "unknown":
        failure_code = "unknown_outcome"
        recovery = answer.get("recovery_action") or "Read the provider before anything is sent again."
        reasons = [str(answer.get("line") or "The request was sent and no answer came back.")]
    elif state == "refused":
        failure_code = answer.get("failure_code") or "not_authorized"
        recovery = answer.get("recovery_action") or "Read the provider answer."
        reasons = [str(answer.get("line") or "The provider refused it.")]
    else:
        failure_code = answer.get("failure_code") or "provider_refused"
        recovery = answer.get("recovery_action") or "Read the provider answer."
        reasons = [str(answer.get("line") or "The provider failed it.")]
    return {"allowed": state == "done", "state": state, "action": action, "failure_code": failure_code,
            "mode": answer.get("mode"), "sent": True, "reasons": reasons, "disabled_actions": disabled,
            "request": dict(request), "provider_result": dict(answer), "recovery_action": recovery,
            "review_export": None}


def route_request(action: str, payload: Mapping[str, Any], *, binding: Mapping[str, Any],
                  access_report: Mapping[str, Any], transport: Optional[AuthorizedPLAiTransport] = None,
                  authority: Any = None, command: Optional[Mapping[str, Any]] = None,
                  object_ref: Optional[Mapping[str, Any]] = None, amount: Optional[Mapping[str, Any]] = None,
                  now: Optional[datetime] = None, export: Optional[Mapping[str, Any]] = None) -> dict:
    """Route one checked action through the common authorized PLAi transport, or say why not.

    A draft or a launch carries a plan, which is checked again here. A launch also names F03's
    authority, its command and the object it launches, and Authority is asked at that moment.
    """
    if not isinstance(payload, Mapping):
        raise SearchRefusal("a routed request must carry an object payload")
    records.check("binding", binding)
    records.check_shape("access_report", access_report)
    statuses = action_statuses(binding, access_report, transport)
    disabled = disabled_actions(statuses)

    scope = _scope_problems(binding, access_report)
    if action in ("ads.draft", "ads.launch"):
        payload = validate_plan(payload)
        scope = _scope_problems(binding, access_report, payload) + _domain_problems(payload, binding)
    if scope:
        return _refused(action, "not_authorized", scope, disabled)
    if action in UNSUPPORTED_PROVIDER_ACTIONS or action not in SUPPORTED_PROVIDER_ACTIONS:
        reason = UNSUPPORTED_PROVIDER_ACTIONS.get(action) or f"{action!r} is not an action this Google Search adapter knows"
        return _refused(action, "unsupported", [reason], disabled)
    reason, code = _binding_action_problem(action, binding, access_report)
    if reason is not None:
        return _refused(action, code or "unavailable", [reason], disabled)

    checked_grant = None
    if action == "ads.launch":
        reason, code, checked_grant = _launch_grant(binding, payload["run_id"], command, authority, object_ref,
                                                    amount, now)
        if reason is not None:
            return _refused(action, code, [reason], disabled)

    if transport is None:
        return {"allowed": False, "state": "review_only_export", "action": action, "failure_code": "unavailable",
                "mode": "review_only_export", "sent": False,
                "reasons": ["no authorized PLAi connection is proven on this machine; review-only export"],
                "disabled_actions": disabled, "request": None, "provider_result": None,
                "recovery_action": "Connect a proven PLAi connection for this exact action before sending.",
                "review_export": dict(export) if export is not None else None}
    reason, code = _transport_problem(action, transport)
    if reason is not None:
        return _refused(action, code or "unavailable", [reason], disabled)

    request = {
        "channel": GOOGLE_PLACE,
        "action": action,
        "binding_id": binding["binding_id"],
        "client_id": binding["client_id"],
        "workspace_id": binding["workspace_id"],
        "location_id": binding["location_id"],
        "run_id": payload.get("run_id"),
        "approval_refs": [checked_grant["approval_id"]] if checked_grant else [],
        "payload": payload,
    }
    return _sent(action, request, transport.send(request), disabled)


def handoff(plan: Mapping[str, Any], binding: Mapping[str, Any], access_report: Mapping[str, Any],
            transport: Optional[AuthorizedPLAiTransport] = None, *, action: str = "ads.draft",
            authority: Any = None, command: Optional[Mapping[str, Any]] = None,
            object_ref: Optional[Mapping[str, Any]] = None, amount: Optional[Mapping[str, Any]] = None,
            now: Optional[datetime] = None) -> dict:
    """Check the plan and binding, then route the action through the common authorized transport."""
    checked = validate_plan(plan)
    records.check("binding", binding)
    records.check_shape("access_report", access_report)
    statuses = action_statuses(binding, access_report, transport)
    disabled = disabled_actions(statuses)
    scope = _scope_problems(binding, access_report, checked)
    if scope:
        return _refused(action, "not_authorized", scope, disabled)
    if action in UNSUPPORTED_PROVIDER_ACTIONS or action not in SUPPORTED_PROVIDER_ACTIONS:
        return route_request(action, checked, binding=binding, access_report=access_report, transport=transport,
                             authority=authority, command=command, object_ref=object_ref, amount=amount, now=now,
                             export=review_only_export(checked))
    domains = _domain_problems(checked, binding)
    if domains:
        return _refused(action, "not_authorized", domains, disabled)
    return route_request(action, checked, binding=binding, access_report=access_report, transport=transport,
                         authority=authority, command=command, object_ref=object_ref, amount=amount, now=now,
                         export=review_only_export(checked))


def _normalise_rewrite(change: Any) -> dict:
    if not isinstance(change, Mapping):
        raise SearchRefusal("a live rewrite must be an object")
    extra = set(change) - {"kind", "before", "after"}
    if extra:
        raise SearchRefusal("a live rewrite holds only kind, before and after", [f"unknown field: {name}" for name in sorted(extra)])
    kind = change.get("kind")
    if kind not in LIVE_REWRITE_KINDS:
        raise SearchRefusal(f"a live rewrite changes one of {', '.join(LIVE_REWRITE_KINDS)}, not {kind!r}")

    def clean(value: Any, field: str) -> list:
        if kind == "headlines":
            return check_headlines(value)
        if kind == "locations":
            return check_locations(value)
        cleaned = check_keywords(value, field=field)
        if not cleaned and field == "after":
            raise SearchRefusal("a live rewrite cannot leave the campaign with no keywords")
        return cleaned

    before = clean(change.get("before"), "before")
    after = clean(change.get("after"), "after")
    if records.canonical(before) == records.canonical(after):
        raise SearchRefusal("the live rewrite changes nothing")
    return {"kind": kind, "before": before, "after": after}


def apply_live_rewrite(change: Mapping[str, Any], *, command: Mapping[str, Any],
                       authority: Any, object_ref: Mapping[str, Any], transport: Optional[AuthorizedPLAiTransport] = None,
                       amount: Optional[Mapping[str, Any]] = None, now: Optional[datetime] = None) -> dict:
    """Change keywords, locations or headlines of a live campaign, only with a current owner grant.

    Authority is asked again at the moment of action. Without it nothing is sent. The automatic
    Optimize for Me rewrite is never called from here or anywhere else.
    """
    rewrite = _normalise_rewrite(change)
    records.check("command", command)
    if command.get("action") != "ads.launch":
        return _refused(LIVE_REWRITE_ACTION, "not_authorized",
                        ["a live rewrite is covered only by an ads.launch paid_launch approval"], [])
    _check_object_ref(object_ref, "the live rewrite")
    try:
        grant = authority.check(command, "paid_launch", object_ref, amount=amount)
    except NotAuthorized as exc:
        return _refused(LIVE_REWRITE_ACTION, "not_authorized", [str(exc)], [])
    except Refusal as exc:
        return _refused(LIVE_REWRITE_ACTION, getattr(exc, "code", "not_authorized"), [str(exc)], [])
    reason, checked_grant = _grant_shape_problem(grant, command["client_id"], command["location_id"],
                                                 "ads.launch", object_ref, now, amount=amount, check_amount=False)
    if reason is not None:
        return _refused(LIVE_REWRITE_ACTION, "not_authorized", [reason], [])
    if amount is not None and checked_grant is not None and checked_grant["amount"] is not None:
        if (checked_grant["amount"]["currency"] != amount["currency"]
                or amount["amount_minor"] > checked_grant["amount"]["amount_minor"]):
            return _refused(LIVE_REWRITE_ACTION, "not_authorized",
                            ["the change is outside the amount the owner approved"], [])
    if transport is None:
        unsupported = [{"action": name, "reason": why, "failure_code": "unsupported"}
                       for name, why in UNSUPPORTED_PROVIDER_ACTIONS.items()]
        return {"allowed": False, "state": "review_only_export", "action": LIVE_REWRITE_ACTION,
                "failure_code": "unavailable", "mode": "review_only_export", "sent": False,
                "reasons": ["no authorized PLAi connection is proven on this machine; review-only export"],
                "disabled_actions": unsupported,
                "request": None, "provider_result": None,
                "recovery_action": "Connect a proven PLAi connection for this exact action before sending.",
                "review_export": {"mode": "review_only_export", "change": rewrite}}
    reason, code = _transport_problem(LIVE_REWRITE_ACTION, transport)
    if reason is not None:
        return _refused(LIVE_REWRITE_ACTION, code or "unavailable", [reason], [])
    request = {
        "channel": GOOGLE_PLACE,
        "action": LIVE_REWRITE_ACTION,
        "binding_id": command["binding_id"],
        "client_id": command["client_id"],
        "workspace_id": command["workspace_id"],
        "location_id": command["location_id"],
        "run_id": command["run_id"],
        "object_ref": dict(object_ref),
        "approval_refs": [grant["approval_id"]],
        "change": rewrite,
    }
    return _sent(LIVE_REWRITE_ACTION, request, transport.send(request), [])
