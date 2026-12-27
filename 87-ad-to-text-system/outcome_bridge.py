"""Trusted provider outcome producer bridge for qualified and assisted goals.

This is the single top-level entry that reads the approved frozen campaign
plan and target identifiers, calls the trusted read-only provider adapter and
producer, and submits the result through the existing signed source channel
(``provider_feed.signed`` then ``provider_feed.verified``). It invents no HTTP
endpoint or provider field and never accepts caller-supplied evidence,
confirmed flags or arbitrary outcome events.
"""
from __future__ import annotations

import json
import sys
import time

import provider_feed
from crm.journal import InstallationBlocked
from crm.outcome_evidence import FRESH_MS, FUTURE_MS, MAX_SAFE_INTEGER, validate_evidence
from crm.outcome_read import OutcomeReadAdapter

REQUEST_KEYS = frozenset(("campaignId", "revision", "contactId", "conversationId"))
EVENT_KEYS = frozenset((
    "contactId", "conversationId", "kind", "eventId", "objectId",
    "atMs", "confirmed", "revision", "evidence", "objectType",
))
REQUIRED_EVENT_KEYS = EVENT_KEYS - {"objectType"}


def _reference(value, label):
    if (not isinstance(value, str) or not (0 < len(value) < 256)
            or value != value.strip() or any(ord(c) < 32 for c in value)):
        raise InstallationBlocked(f"Outcome bridge requires a valid {label}")
    return value


def _positive_int(value, label):
    if type(value) is not int or not (0 < value <= MAX_SAFE_INTEGER):
        raise InstallationBlocked(f"Outcome bridge requires a valid {label}")
    return value


def _installation():
    try:
        return provider_feed.installation()
    except Exception:
        raise InstallationBlocked("Installation identity is unavailable for outcomes") from None


def _approved_scope(plan, requested_scope):
    try:
        approved_scopes = provider_feed.scopes()
    except Exception:
        raise InstallationBlocked(
            "Approved outcome sync scopes are not provisioned for this installation") from None
    candidates = [
        item for item in approved_scopes
        if item.get("locationId") == plan["locationId"]
        and item.get("campaignId") == plan["campaignId"]
        and item.get("provider") == "ghl"
    ]
    if len(candidates) != 1:
        raise InstallationBlocked(
            "No unique approved sync scope matches the frozen campaign plan")
    scope = candidates[0]
    if requested_scope is not None:
        if not isinstance(requested_scope, dict) or requested_scope != scope:
            raise InstallationBlocked(
                "Supplied provider scope does not match the approved sync scope")
    return scope


def _approved_route(plan, scope):
    try:
        from ghl_ingress import live_routes
        routes = live_routes()
    except InstallationBlocked:
        raise
    except Exception:
        raise InstallationBlocked(
            "Approved provider route configuration is unavailable for outcomes") from None
    matches = [
        route for route in routes
        if route.get("locationId") == plan["locationId"]
        and route.get("campaignId") == plan["campaignId"]
    ]
    if len(matches) != 1:
        raise InstallationBlocked(
            "No unique approved provider route matches the frozen campaign plan")
    route = matches[0]
    if (route.get("revision") != plan["revision"]
            or route.get("pilot") is not scope["pilot"]
            or route.get("locationId") != scope["locationId"]):
        raise InstallationBlocked(
            "Frozen campaign plan revision or scope does not match the approved route")
    if "number" in plan and route.get("number") != plan["number"]:
        raise InstallationBlocked(
            "Frozen campaign plan receiving line does not match the approved route")
    return route


def _validate_plan(plan):
    if not isinstance(plan, dict):
        raise InstallationBlocked("Outcome bridge requires an approved frozen campaign plan")
    for key in ("companyId", "workspaceId", "locationId", "campaignId"):
        _reference(plan.get(key), f"plan {key}")
    revision = _positive_int(plan.get("revision"), "plan revision")
    goal = plan.get("goal")
    if goal not in ("qualify", "guide", "close"):
        raise InstallationBlocked(
            "Outcome bridge supports only approved qualify, guide and close goals")
    answers = plan.get("answers")
    if not isinstance(answers, dict):
        raise InstallationBlocked("Approved frozen plan is missing its answers mapping")
    if "goal" in answers and answers.get("goal") != goal:
        raise InstallationBlocked("Approved frozen plan answers goal conflicts with the plan")
    if "provider" in plan and plan.get("provider") != "ghl":
        raise InstallationBlocked("Approved frozen plan names an unsupported provider")
    if "number" in plan:
        number = plan.get("number")
        if not isinstance(number, str) or not number.startswith("+") or not number[1:].isdigit():
            raise InstallationBlocked("Approved frozen plan has an invalid receiving line")
    identity = _installation()
    for key in ("companyId", "workspaceId", "locationId"):
        if plan[key] != identity.get(key):
            raise InstallationBlocked(
                f"Approved frozen plan {key} does not match this installation")
    return revision, goal, answers


def _producer_for(goal):
    if goal == "qualify":
        try:
            from crm.outcome_qualify import produce_qualification
        except ImportError:
            raise InstallationBlocked(
                "Qualification producer adapter crm.outcome_qualify is not installed") from None
        if not callable(produce_qualification):
            raise InstallationBlocked("Qualification producer adapter is unavailable")
        return "qualified", produce_qualification
    try:
        from crm.outcome_assist import produce_assistance
    except ImportError:
        raise InstallationBlocked(
            "Assistance producer adapter crm.outcome_assist is not installed") from None
    if not callable(produce_assistance):
        raise InstallationBlocked("Assistance producer adapter is unavailable")
    return "assisted", produce_assistance


def _validate_produced_event(event, *, kind, scope, revision,
                             company_id, contact_id, conversation_id, now):
    if not isinstance(event, dict):
        raise InstallationBlocked("Trusted outcome producer returned a malformed event")
    keys = set(event)
    if keys - EVENT_KEYS or not REQUIRED_EVENT_KEYS <= keys:
        raise InstallationBlocked("Trusted outcome producer returned unexpected event fields")
    if "objectType" in event and event["objectType"] != kind:
        raise InstallationBlocked("Trusted outcome producer returned a conflicting objectType")
    for key, expected in (
            ("contactId", contact_id), ("conversationId", conversation_id),
            ("kind", kind)):
        if event[key] != expected:
            raise InstallationBlocked(
                f"Trusted outcome producer event {key} does not match the approved target")
    if type(event["revision"]) is not int or event["revision"] != revision:
        raise InstallationBlocked(
            "Trusted outcome producer event revision does not match the approved plan")
    if event["confirmed"] is not True:
        raise InstallationBlocked("Trusted outcome producer event requires confirmed=true")
    event_id = _reference(event["eventId"], "outcome eventId")
    object_id = _reference(event["objectId"], "outcome objectId")
    if kind == "qualified" and object_id != contact_id:
        raise InstallationBlocked(
            "Qualified outcome objectId must be the approved provider contact id")
    at_ms = _positive_int(event["atMs"], "outcome atMs")
    if not (now - FRESH_MS <= at_ms <= now + FUTURE_MS):
        raise InstallationBlocked("Trusted outcome observation is stale or outside the live window")
    evidence = event.get("evidence")
    try:
        validate_evidence(
            evidence,
            company_id=company_id,
            location_id=scope["locationId"],
            campaign_id=scope["campaignId"],
            revision=revision,
            conversation_id=conversation_id,
            contact_id=contact_id,
            event_id=event_id,
            source=scope["provider"],
            kind=kind,
            at_ms=at_ms,
        )
    except ValueError:
        raise InstallationBlocked(
            "Trusted outcome producer evidence does not bind the approved scope and event") from None
    return evidence


def produce_outcome(plan, *, contact_id, conversation_id, scope=None,
                    adapter=None, now_ms=None):
    """Produce and submit one trusted qualified or assisted outcome, or return None.

    Accepts only the approved frozen campaign plan and target identifiers. The
    caller cannot supply evidence, confirmed flags, raw bodies or arbitrary
    event fields.
    """
    revision, goal, _answers = _validate_plan(plan)
    contact_id = _reference(contact_id, "contact identifier")
    conversation_id = _reference(conversation_id, "conversation identifier")
    scope = _approved_scope(plan, scope)
    if scope["locationId"] != plan["locationId"] or scope["campaignId"] != plan["campaignId"]:
        raise InstallationBlocked("Approved scope does not match the frozen campaign plan")
    if "pilot" in plan and plan["pilot"] is not scope["pilot"]:
        raise InstallationBlocked("Frozen campaign plan pilot mode does not match the approved scope")
    if "pilotOnly" in plan and plan["pilotOnly"] is not scope["pilot"]:
        raise InstallationBlocked("Frozen campaign plan pilot mode does not match the approved scope")
    route = _approved_route(plan, scope)
    try:
        allowed = provider_feed.allowed_contact({"contactId": contact_id})
    except Exception:
        raise InstallationBlocked("Pilot contact scope is unavailable for outcomes") from None
    if not allowed:
        raise InstallationBlocked("Target contact is outside the approved pilot scope")

    kind, producer = _producer_for(goal)
    if adapter is None:
        try:
            read = OutcomeReadAdapter(scope)
        except InstallationBlocked:
            raise
        except Exception as error:
            raise InstallationBlocked(
                f"Trusted provider read adapter is unavailable ({type(error).__name__})") from error
    elif isinstance(adapter, OutcomeReadAdapter):
        read = adapter
    else:
        raise InstallationBlocked("Outcome bridge requires the trusted OutcomeReadAdapter")
    now = int(time.time() * 1000) if now_ms is None else _positive_int(now_ms, "clock")
    try:
        event = producer(
            read, scope, plan, contact_id=contact_id,
            conversation_id=conversation_id, now_ms=now_ms)
    except InstallationBlocked:
        raise
    except Exception as error:
        raise InstallationBlocked(
            f"Trusted {kind} producer failed safely ({type(error).__name__})") from error
    if event is None:
        return None

    identity = _installation()
    evidence = _validate_produced_event(
        event, kind=kind, scope=scope, revision=revision,
        company_id=identity["companyId"],
        contact_id=contact_id, conversation_id=conversation_id, now=now)
    payload = {
        **scope,
        "kind": "outcome",
        "evidenceRef": evidence["evidenceRef"],
        "event": event,
        "sentAt": int(time.time()),
        "verified": True,
    }
    try:
        envelope = provider_feed.signed(payload)
    except Exception as error:
        raise InstallationBlocked(
            "Signed source outcome transport is unavailable for this installation") from error
    try:
        data = provider_feed.verified(envelope)
        checked = {**scope, "stream": "outcome", **data["event"]}
        provider_feed.check_event(scope, checked, "outcome", live_outcome=True)
        if checked["atMs"] < plan["entryAtMs"] or route != _approved_route(plan, scope):
            raise InstallationBlocked("Outcome route or conversation has changed")
        result = provider_feed.post("events/outcomes", checked, True)
        return {key: result.get(key) is True for key in ("accepted", "duplicate", "review")}
    except InstallationBlocked:
        raise
    except Exception as error:
        raise InstallationBlocked(
            f"Provider outcome source delivery failed safely ({type(error).__name__})") from error


def validate_request(request):
    if not isinstance(request, dict) or set(request) != REQUEST_KEYS:
        raise InstallationBlocked("Only campaign revision and target identifiers are accepted")
    for k in ("contactId", "conversationId", "campaignId"):
        _reference(request[k], k)
    _positive_int(request["revision"], "revision")
    return request


def handle_request(request):
    validate_request(request)
    if not provider_feed.allowed_contact(request):
        raise InstallationBlocked("Out of scope")
    identity = _installation()
    scope = {"locationId": identity["locationId"], "campaignId": request["campaignId"],
             "provider": "ghl", "pilot": bool(provider_feed.pilot_contacts())}
    if scope not in provider_feed.scopes():
        raise InstallationBlocked("Unregistered campaign")
    query = {**scope, **request, "schema": "ats.outcome-mapping.v1"}
    plan = provider_feed.post("events/outcomes", query, True)["plan"]
    if (not isinstance(plan, dict) or plan.get("revision") != request["revision"]
            or any(plan.get(k) != v for k, v in scope.items())):
        raise InstallationBlocked("Mismatched campaign response")
    _positive_int(plan.get("entryAtMs"), "entry time")
    return produce_outcome(plan, contact_id=request["contactId"],
                           conversation_id=request["conversationId"], scope=scope)


def parse_request(raw):
    if (not isinstance(raw, (bytes, bytearray))
            or not (0 < len(raw) <= 2 * provider_feed.MAX_PAYLOAD)):
        raise InstallationBlocked("Outcome bridge request is missing or too large")
    try:
        request = provider_feed.parse(bytes(raw))
    except (ValueError, TypeError, UnicodeDecodeError):
        raise InstallationBlocked("Outcome bridge request is not strict JSON") from None
    return validate_request(request)


def main():
    try:
        result = handle_request(parse_request(sys.stdin.buffer.read(
            2 * provider_feed.MAX_PAYLOAD + 1)))
        print(json.dumps(
            {"submitted": False} if result is None else result,
            separators=(",", ":"), ensure_ascii=False, allow_nan=False))
        return 0
    except Exception as error:
        reason = "Unable to verify outcome"
        print(json.dumps({"decision": "review", "reason": reason},
                         separators=(",", ":"), ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
