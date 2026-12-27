"""Trusted confirmed assistance next-step outcome producer over authenticated reads.

The producer turns an observed provider outbound SMS that carries the exact
owner-approved destination URL in the exact scoped conversation, contact and
campaign line into a signed-channel ``assisted`` outcome event. It requires the
approved plan goal (``guide`` or ``close``), exact destination URL, the guide
next step for guide campaigns (close campaigns use their approved checkout or
closer URL), verified contact permission (DND/opt-out/suppression) and a fresh
provider timestamp. It never infers assistance from inbound text, clicks, intent,
uncorrelated messages or natural language, and performs no sending or CRM
writes. Raw message bodies and raw URLs never leave this module or enter the
event or evidence; only an opaque bounded digest reference is returned.

When several distinct outbound messages satisfy the exact approved action,
recipient and permission checks, the latest by ``(atMs, message id)`` is chosen
deterministically. Explicit contact suppression or a provider opt-out signal
returns ``None`` (no emit); missing, malformed, ambiguous, foreign or stale
provider data raises ``InstallationBlocked``.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import re
import time

from .inbound import E164, sms_kind
from .journal import InstallationBlocked
from .outcome_evidence import (
    EVIDENCE_KEYS, FRESH_MS, make_evidence, opaque_reference,
)
from .plan import https

FUTURE_SKEW_MS = 5_000
MAX_SAFE_INTEGER = 2 ** 53 - 1
SOURCE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")
OPAQUE_REFERENCE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}:[0-9a-f]{64}")
GOALS = ("guide", "close")
KIND = "assisted"
OPTOUT_SIGNAL_KEYS = (
    "smsOptOut", "optOut", "optedOut", "locationSuppressed", "suppressed",
)
LEADING_PUNCTUATION = "([{<\"'"
TRAILING_PUNCTUATION = ".,;:!?)]}>\",'"
_MISSING = object()


def _valid_reference(value):
    return (isinstance(value, str) and 0 < len(value) < 256
            and value == value.strip()
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def _reference(value, label):
    if not _valid_reference(value):
        raise InstallationBlocked(f"Invalid assistance {label}")
    return value


def _safe_positive_integer(value, label):
    if type(value) is not int or value < 1 or value > MAX_SAFE_INTEGER:
        raise InstallationBlocked(f"Invalid assistance {label}")
    return value


def _clock(now_ms):
    if now_ms is None:
        return int(time.time() * 1000)
    return _safe_positive_integer(now_ms, "clock observation")


def _validate_scope_and_plan(scope, plan):
    if not isinstance(scope, dict):
        raise InstallationBlocked("Assistance requires the approved provider scope")
    for key in ("campaignId", "locationId", "provider", "pilot"):
        if key not in scope:
            raise InstallationBlocked(f"Assistance scope is missing {key}")
    campaign_id = _reference(scope["campaignId"], "scope campaignId")
    location_id = _reference(scope["locationId"], "scope locationId")
    source = _reference(scope["provider"], "scope provider")
    if not SOURCE_PATTERN.fullmatch(source):
        raise InstallationBlocked("Unsupported assistance provider scope")
    if source != "ghl":
        raise InstallationBlocked(
            "Assistance producer only supports the approved ghl provider scope")
    if type(scope["pilot"]) is not bool:
        raise InstallationBlocked("Invalid assistance pilot scope")

    if not isinstance(plan, dict):
        raise InstallationBlocked("Assistance requires an approved frozen campaign plan")
    company_id = _reference(plan.get("companyId"), "plan companyId")
    workspace_id = _reference(plan.get("workspaceId"), "plan workspaceId")
    plan_location = _reference(plan.get("locationId"), "plan locationId")
    plan_campaign = _reference(plan.get("campaignId"), "plan campaignId")
    revision = _safe_positive_integer(plan.get("revision"), "plan revision")
    goal = plan.get("goal")
    if goal not in GOALS:
        raise InstallationBlocked(
            "Assistance producer requires an approved guide or close campaign plan")
    if plan_location != location_id or plan_campaign != campaign_id:
        raise InstallationBlocked("Assistance scope does not match the approved campaign plan")
    for key, expected, label in (
            ("companyId", company_id, "companyId"),
            ("locationId", location_id, "locationId"),
            ("campaignId", campaign_id, "campaignId"),
            ("workspaceId", workspace_id, "workspaceId")):
        if key in scope and (not isinstance(scope[key], str) or scope[key] != expected):
            raise InstallationBlocked(f"Assistance scope {label} conflicts with the approved plan")
    if "revision" in scope:
        if type(scope["revision"]) is not int or scope["revision"] != revision:
            raise InstallationBlocked("Assistance scope revision conflicts with the approved plan")
    if "pilot" in plan and type(plan["pilot"]) is not bool:
        raise InstallationBlocked("Assistance plan pilot scope is invalid")
    if "pilot" in plan and plan["pilot"] != scope["pilot"]:
        raise InstallationBlocked("Assistance plan pilot scope conflicts with the approved scope")
    if "provider" in plan and plan.get("provider") != source:
        raise InstallationBlocked("Assistance plan provider conflicts with the approved scope")

    answers = plan.get("answers")
    if not isinstance(answers, dict):
        raise InstallationBlocked("Assistance plan is missing the approved answers mapping")
    if "goal" in answers and answers.get("goal") != goal:
        raise InstallationBlocked("Assistance plan answers goal conflicts with the approved plan")
    return company_id, location_id, campaign_id, revision, source, goal, answers


def _approved_action(answers, plan, goal=None):
    if goal is None and isinstance(plan, dict):
        goal = plan.get("goal")
    destination = answers.get("destination")
    if not isinstance(destination, str) or not destination.strip():
        raise InstallationBlocked("Assistance plan is missing the exact approved destination URL")
    destination = destination.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in destination):
        raise InstallationBlocked("Assistance destination URL contains control characters")
    try:
        parsed = https(destination)
    except InstallationBlocked:
        raise
    except Exception:
        raise InstallationBlocked(
            "An approved credential-free HTTPS destination URL is required") from None
    if (not parsed.hostname or parsed.username or parsed.password or parsed.fragment
            or parsed.scheme != "https"):
        raise InstallationBlocked(
            "An approved credential-free HTTPS destination URL is required")
    if goal == "guide":
        next_step = answers.get("nextStep")
        if not isinstance(next_step, str) or not next_step.strip():
            raise InstallationBlocked("Assistance plan is missing the approved next step")
        next_step = next_step.strip()
    else:
        for field in ("price", "terms", "paymentSource", "successEvent"):
            value = answers.get(field)
            if not isinstance(value, str) or not value.strip():
                raise InstallationBlocked(
                    f"Assistance plan is missing the approved {field}")
        next_step = None
    number = plan.get("number")
    if not isinstance(number, str) or E164.fullmatch(number) is None:
        raise InstallationBlocked("Assistance plan is missing the verified campaign line")
    if "line" in answers and answers.get("line") != number:
        raise InstallationBlocked("Assistance plan line conflicts with the verified campaign line")
    return destination, next_step, number


def _provider_read(read, name, label, *args):
    if read is None:
        raise InstallationBlocked(f"Trusted provider read adapter cannot read {label}")
    method = getattr(read, name, None)
    if not callable(method):
        raise InstallationBlocked(f"Trusted provider read adapter cannot read {label}")
    try:
        return method(*args)
    except InstallationBlocked:
        raise
    except Exception as exc:
        raise InstallationBlocked(
            f"Provider {label} read failed ({type(exc).__name__})") from None


def _contact_suppressed(contact):
    dnd = contact.get("dnd")
    if type(dnd) is not bool:
        raise InstallationBlocked("Provider contact DND status is unknown")
    suppressed = dnd
    settings = contact.get("dndSettings", _MISSING)
    if settings is not _MISSING:
        if not isinstance(settings, dict):
            raise InstallationBlocked("Provider contact DND settings are malformed")
        for key in ("sms", "SMS"):
            if key not in settings:
                continue
            sms = settings[key]
            if not isinstance(sms, dict):
                raise InstallationBlocked("Provider contact SMS DND settings are malformed")
            status = sms.get("status")
            if status not in ("active", "permanent", "inactive"):
                raise InstallationBlocked("Provider contact SMS DND status is unknown")
            if status != "inactive":
                suppressed = True
    for key in OPTOUT_SIGNAL_KEYS:
        if key in contact:
            flag = contact[key]
            if type(flag) is not bool:
                raise InstallationBlocked(
                    "Provider contact opt-out or suppression status is unknown")
            if flag:
                suppressed = True
    return suppressed


def _verified_contact_phone(read, contact_id, location_id):
    contact = _provider_read(read, "contact", "contact", contact_id)
    if not isinstance(contact, dict):
        raise InstallationBlocked("Provider contact response is malformed")
    if contact.get("id") != contact_id or contact.get("locationId") != location_id:
        raise InstallationBlocked(
            "Provider contact does not match the approved contact and location scope")
    if "contactId" in contact and contact.get("contactId") != contact_id:
        raise InstallationBlocked("Provider contact identifies a different contact")
    if _contact_suppressed(contact):
        return None
    phone = contact.get("phone")
    if not isinstance(phone, str) or E164.fullmatch(phone) is None:
        raise InstallationBlocked("Provider contact has no verified E.164 phone")
    return phone


def _record_identifier(record):
    values = []
    for key in ("id", "messageId"):
        if key in record and record[key] is not None:
            values.append(record[key])
    if not values:
        raise InstallationBlocked("Provider conversation message identifier is missing")
    if any(not _valid_reference(value) for value in values) or len(set(values)) != 1:
        raise InstallationBlocked(
            "Provider conversation message identifier is malformed or conflicting")
    return values[0]


def _conversation_messages(read, conversation_id, location_id, contact_id):
    messages = _provider_read(
        read, "conversation_messages", "conversation messages", conversation_id)
    if not isinstance(messages, (tuple, list)):
        raise InstallationBlocked("Provider conversation messages are missing or malformed")
    records, seen, opt_out = [], set(), False
    for record in messages:
        if not isinstance(record, dict):
            raise InstallationBlocked("Provider conversation contains a malformed message record")
        if (record.get("locationId") != location_id
                or record.get("contactId") != contact_id
                or record.get("conversationId") != conversation_id):
            raise InstallationBlocked(
                "Provider conversation message belongs to another location, contact or thread")
        message_id = _record_identifier(record)
        if message_id in seen:
            raise InstallationBlocked("Provider conversation has duplicate message identifiers")
        seen.add(message_id)
        status = record.get("status")
        if isinstance(status, str) and status.strip().lower() in ("opt_out", "opt-out"):
            opt_out = True
        records.append(record)
    return records, opt_out


def _parse_timestamp(value):
    if type(value) is int:
        if value <= 0 or value > MAX_SAFE_INTEGER:
            raise ValueError
        return value
    if not isinstance(value, str):
        raise TypeError
    text = value.strip()
    if not text:
        raise ValueError
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError
    stamp = int(parsed.timestamp() * 1000)
    if type(stamp) is not int or stamp <= 0 or stamp > MAX_SAFE_INTEGER:
        raise ValueError
    return stamp


def _message_timestamp(record):
    for key in ("dateAdded",):
        if key in record and record[key] is not None:
            try:
                return _parse_timestamp(record[key])
            except (ValueError, OverflowError, OSError, TypeError):
                raise InstallationBlocked(
                    f"Provider outbound message timestamp is unparsable ({key})") from None
    raise InstallationBlocked(
        "Provider outbound message timestamp is missing; assistance freshness cannot be proven")


def _contains_exact_destination(body, destination):
    """True only when the exact approved URL occurs as a bounded URL token."""
    if not isinstance(body, str) or not body:
        return False
    for token in body.split():
        if token == destination:
            return True
        if (token.lstrip(LEADING_PUNCTUATION).rstrip(TRAILING_PUNCTUATION)
                == destination):
            return True
    return False


def produce_assistance(read, scope, plan, *, contact_id, conversation_id,
                       now_ms=None):
    """Return a complete assisted outcome event for an observed approved next step.

    Returns ``None`` when the scoped contact is explicitly suppressed/opted out,
    or when no outbound provider SMS in the exact conversation carries the exact
    approved destination URL to the verified recipient from the campaign line.
    Raises ``InstallationBlocked`` with a clear reason when the approved
    plan/action/permission mapping is missing or ambiguous, or when provider
    data is malformed, foreign or stale. Performs no sending or writes.
    """
    company_id, location_id, campaign_id, revision, source, goal, answers = \
        _validate_scope_and_plan(scope, plan)
    contact_id = _reference(contact_id, "contactId")
    conversation_id = _reference(conversation_id, "conversationId")
    destination, _next_step, number = _approved_action(answers, plan, goal)
    now = _clock(now_ms)

    phone = _verified_contact_phone(read, contact_id, location_id)
    if phone is None:
        return None
    records, opted_out = _conversation_messages(
        read, conversation_id, location_id, contact_id)
    if opted_out:
        return None

    eligible = []
    for record in records:
        if record.get("direction") != "outbound":
            continue
        if sms_kind(record, webhook=False) is None:
            continue
        status = record.get("status")
        if not isinstance(status, str) or status.lower() not in ("sent", "delivered"):
            continue
        if record.get("to") != phone or record.get("from") != number:
            continue
        body = record.get("body")
        if not isinstance(body, str) or not _contains_exact_destination(body, destination):
            continue
        at_ms = _message_timestamp(record)
        _safe_positive_integer(at_ms, "provider message timestamp")
        eligible.append((at_ms, _record_identifier(record)))

    if not eligible:
        return None
    at_ms, message_id = max(eligible, key=lambda item: (item[0], item[1]))
    if at_ms < now - FRESH_MS or at_ms > now + FUTURE_SKEW_MS:
        raise InstallationBlocked(
            "Provider assistance observation is stale or outside the live freshness window")

    observation = {
        "schema": "ats.assistance-observation.v1",
        "source": source,
        "provider": source,
        "companyId": company_id,
        "locationId": location_id,
        "campaignId": campaign_id,
        "revision": revision,
        "contactId": contact_id,
        "conversationId": conversation_id,
        "messageId": message_id,
        "recipient": phone,
        "goal": goal,
        "destinationDigest": hashlib.sha256(destination.encode("utf-8")).hexdigest(),
        "action": "approved-next-step",
        "atMs": at_ms,
        "decision": KIND,
    }
    evidence_ref = opaque_reference(source, observation)
    if (not isinstance(evidence_ref, str)
            or not OPAQUE_REFERENCE_PATTERN.fullmatch(evidence_ref)
            or not evidence_ref.startswith(source + ":")):
        raise InstallationBlocked(
            "Assistance evidence reference is not an opaque bound digest")
    event_id = f"{KIND}:{evidence_ref.rsplit(':', 1)[1]}"

    kwargs = {
        "company_id": company_id,
        "location_id": location_id,
        "campaign_id": campaign_id,
        "revision": revision,
        "conversation_id": conversation_id,
        "contact_id": contact_id,
        "event_id": event_id,
        "source": source,
        "kind": KIND,
        "at_ms": at_ms,
        "evidence_ref": evidence_ref,
    }
    try:
        evidence = make_evidence(**kwargs, now_ms=now)
    except TypeError:
        # The shared helper's optional now_ms keyword is permitted by contract,
        # not required; fall back to its default live-clock freshness check.
        try:
            evidence = make_evidence(**kwargs)
        except InstallationBlocked:
            raise
        except Exception:
            raise InstallationBlocked("Assistance evidence failed validation") from None
    except InstallationBlocked:
        raise
    except Exception:
        raise InstallationBlocked("Assistance evidence failed validation") from None
    if (not isinstance(evidence, dict)
            or set(evidence) != set(EVIDENCE_KEYS)
            or evidence.get("eventId") != event_id
            or evidence.get("kind") != KIND
            or evidence.get("source") != source
            or evidence.get("atMs") != at_ms
            or evidence.get("revision") != revision
            or evidence.get("conversationId") != conversation_id
            or evidence.get("contactId") != contact_id
            or evidence.get("campaignId") != campaign_id
            or evidence.get("locationId") != location_id
            or evidence.get("companyId") != company_id
            or evidence.get("evidenceRef") != evidence_ref):
        raise InstallationBlocked("Assistance evidence binding is inconsistent")

    return {
        "contactId": contact_id,
        "conversationId": conversation_id,
        "kind": KIND,
        "eventId": event_id,
        "objectId": message_id,
        "atMs": at_ms,
        "confirmed": True,
        "revision": revision,
        "evidence": evidence,
    }
