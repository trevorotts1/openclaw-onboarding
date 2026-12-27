"""Trusted qualification outcome producer over authenticated GHL reads.

The producer only turns an observed, exact contact custom-field decision into a
signed-channel outcome event when the owner-approved campaign plan carries an
explicit structured positive-value mapping. It performs no sending and no CRM
writes. The contact's native field metadata, contact record and update
timestamp are read through the single trusted read adapter supplied by the
caller. Raw field values never leave this module; only an opaque digest is
included in the event evidence.
"""
from __future__ import annotations

from datetime import datetime
import re
import time

from .journal import InstallationBlocked
from .outcome_evidence import FRESH_MS, make_evidence, opaque_reference

FUTURE_SKEW_MS = 5_000
MAX_SAFE_INTEGER = 2 ** 53 - 1
SOURCE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}")
OPAQUE_REFERENCE_PATTERN = re.compile(r"[a-z][a-z0-9_-]{0,31}:[0-9a-f]{64}")
TIMESTAMP_KEYS = (
    "updatedAt", "dateUpdated", "dateUpdatedAt", "updatedAtMs",
    "dateUpdatedMs", "updated_at", "date_updated",
)
KIND = "qualified"


def _reference(value, label):
    if (not isinstance(value, str) or not (0 < len(value) < 256)
            or value != value.strip() or any(ord(c) < 32 for c in value)):
        raise InstallationBlocked(f"Invalid qualification {label}")
    return value


def _safe_positive_integer(value, label):
    if type(value) is not int or value < 1 or value > MAX_SAFE_INTEGER:
        raise InstallationBlocked(f"Invalid qualification {label}")
    return value


def _clock(now_ms):
    if now_ms is None:
        return int(time.time() * 1000)
    return _safe_positive_integer(now_ms, "clock observation")


def _validate_scope_and_plan(scope, plan):
    if not isinstance(scope, dict):
        raise InstallationBlocked("Qualification requires the approved provider scope")
    for key in ("campaignId", "locationId", "provider", "pilot"):
        if key not in scope:
            raise InstallationBlocked(f"Qualification scope is missing {key}")
    campaign_id = _reference(scope["campaignId"], "scope campaignId")
    location_id = _reference(scope["locationId"], "scope locationId")
    source = _reference(scope["provider"], "scope provider")
    if not SOURCE_PATTERN.fullmatch(source):
        raise InstallationBlocked("Unsupported qualification provider scope")
    if source != "ghl":
        raise InstallationBlocked(
            "Qualification producer only supports the approved ghl provider scope")
    if type(scope["pilot"]) is not bool:
        raise InstallationBlocked("Invalid qualification pilot scope")

    if not isinstance(plan, dict):
        raise InstallationBlocked("Qualification requires an approved frozen campaign plan")
    company_id = _reference(plan.get("companyId"), "plan companyId")
    _reference(plan.get("workspaceId"), "plan workspaceId")
    plan_location = _reference(plan.get("locationId"), "plan locationId")
    plan_campaign = _reference(plan.get("campaignId"), "plan campaignId")
    revision = _safe_positive_integer(plan.get("revision"), "plan revision")
    if plan.get("goal") != "qualify":
        raise InstallationBlocked("Qualification producer requires a qualify campaign plan")
    if plan_location != location_id or plan_campaign != campaign_id:
        raise InstallationBlocked("Qualification scope does not match the approved campaign plan")
    for key, expected, label in (
            ("companyId", company_id, "companyId"),
            ("locationId", location_id, "locationId"),
            ("campaignId", campaign_id, "campaignId"),
            ("workspaceId", plan["workspaceId"], "workspaceId")):
        if key in scope and (not isinstance(scope[key], str) or scope[key] != expected):
            raise InstallationBlocked(f"Qualification scope {label} conflicts with the approved plan")
    if "revision" in scope:
        if type(scope["revision"]) is not int or scope["revision"] != revision:
            raise InstallationBlocked("Qualification scope revision conflicts with the approved plan")

    answers = plan.get("answers")
    if not isinstance(answers, dict):
        raise InstallationBlocked("Qualification plan is missing the approved answers mapping")
    if "goal" in answers and answers.get("goal") != "qualify":
        raise InstallationBlocked("Qualification plan answers goal conflicts with the approved plan")
    return company_id, location_id, campaign_id, revision, source, answers


def _exact_lines(value, field, *, required):
    if value is None:
        if required:
            raise InstallationBlocked(
                "Qualification integration contract is missing the owner-approved structured "
                f"decision mapping ({field}); natural-language or generic-answer guessing is disabled")
        return ()
    if not isinstance(value, str):
        raise InstallationBlocked(
            f"Qualification integration contract requires {field} to be newline-separated text")
    lines = tuple(part.strip() for part in value.splitlines() if part.strip())
    if required and not lines:
        raise InstallationBlocked(
            "Qualification integration contract requires at least one exact positive value in "
            "qualifyPositiveValues; the producer does not fall back to natural-language answers")
    return lines


def _resolve_native_field(read, configured):
    if not callable(getattr(read, "location_contact_fields", None)):
        raise InstallationBlocked(
            "Trusted provider read adapter cannot read location contact-field metadata")
    try:
        metadata = read.location_contact_fields()
    except InstallationBlocked:
        raise
    except Exception as exc:
        raise InstallationBlocked(
            f"Location contact-field metadata read failed ({type(exc).__name__})") from None
    if not isinstance(metadata, (tuple, list)):
        raise InstallationBlocked("Location contact-field metadata response is malformed")
    records = tuple(metadata)
    if not records:
        raise InstallationBlocked("Location contact-field metadata is unavailable")
    matches = []
    for record in records:
        if not isinstance(record, dict):
            raise InstallationBlocked("Location contact-field metadata is malformed")
        matched = False
        for key in ("id", "name", "fieldKey"):
            value = record.get(key)
            if isinstance(value, str) and value.strip() == configured:
                matched = True
        if matched:
            matches.append(record)
    if not matches:
        raise InstallationBlocked(
            "No location contact field matches the approved campaign crmField")
    if len(matches) != 1:
        raise InstallationBlocked(
            "The approved campaign crmField matches multiple location contact fields (ambiguous metadata)")
    native_id = _reference(matches[0].get("id"), "native contact field id")
    return native_id


def _contact_field_value(read, contact_id, location_id, native_field_id):
    if not callable(getattr(read, "contact", None)):
        raise InstallationBlocked("Trusted provider read adapter cannot read contacts")
    try:
        contact = read.contact(contact_id)
    except InstallationBlocked:
        raise
    except Exception as exc:
        raise InstallationBlocked(
            f"Provider contact read failed ({type(exc).__name__})") from None
    if not isinstance(contact, dict):
        raise InstallationBlocked("Provider contact response is malformed")
    if contact.get("id") != contact_id or contact.get("locationId") != location_id:
        raise InstallationBlocked(
            "Provider contact does not match the approved contact and location scope")

    custom_fields = contact.get("customFields")
    if custom_fields is None:
        return None, None, contact
    if not isinstance(custom_fields, list):
        raise InstallationBlocked("Provider contact customFields is malformed")
    entries = []
    for entry in custom_fields:
        if not isinstance(entry, dict):
            raise InstallationBlocked("Provider contact customFields entry is malformed")
        if entry.get("id") == native_field_id:
            entries.append(entry)
    if not entries:
        return None, None, contact
    if len(entries) > 1:
        raise InstallationBlocked(
            "Provider contact has multiple customFields entries for the approved native field")
    entry = entries[0]
    value = entry.get("fieldValue")
    if value is None:
        return None, None, contact
    if not isinstance(value, str):
        raise InstallationBlocked("Provider contact custom field value is malformed")
    trimmed = value.strip()
    if not trimmed:
        return None, None, contact
    return value, trimmed, contact


def _provider_timestamp(contact):
    present = [(key, contact[key]) for key in TIMESTAMP_KEYS
               if key in contact and contact[key] is not None]
    if not present:
        raise InstallationBlocked(
            "Provider contact update timestamp is missing; qualification freshness cannot be proven")
    parsed = []
    for key, value in present:
        try:
            stamp = _parse_timestamp(value)
        except (ValueError, OverflowError, OSError, TypeError):
            raise InstallationBlocked(
                f"Provider contact update timestamp is unparsable ({key})") from None
        parsed.append(stamp)
    if len(set(parsed)) != 1:
        raise InstallationBlocked("Provider contact carries conflicting update timestamps")
    return parsed[0]


def _parse_timestamp(value):
    if type(value) is int:
        if value <= 0:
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


def _transition(scope, plan, field, contact, thread, positive, updated, now):
    from contextlib import closing
    from provider_feed import database, installation, retention
    import hashlib, hmac, json
    from provider_feed import source_key
    raw = json.dumps([installation(), scope, plan["revision"], plan["entryAtMs"],
                      field, contact, thread], sort_keys=True).encode()
    key = hmac.new(source_key(), raw, hashlib.sha256).hexdigest()
    # Store anonymous timestamps only. Keep the first positive timestamp stable for retries.
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT negative,positive FROM qualification_baseline WHERE binding=? AND seen>=?",
                         (key, now//1000-retention())).fetchone()
        if not positive:
            if not row or now > max(row):
                db.execute("INSERT OR REPLACE INTO qualification_baseline VALUES(?,?,0,?)",
                           (key, now, now//1000))
            return False
        if not row or updated <= row[0] or updated < plan["entryAtMs"]:
            return False
        if row[1]:
            return row[1] == updated
        db.execute("UPDATE qualification_baseline SET positive=?,seen=? WHERE binding=?",
                   (updated, now//1000, key))
        return True


def produce_qualification(read, scope, plan, *, contact_id, conversation_id,
                          now_ms=None):
    """Return a complete qualified outcome event for an exact approved decision.

    Returns ``None`` when the scoped contact's native custom-field value is
    absent, empty, unknown, or disqualifying. Raises
    ``InstallationBlocked`` with an explicit reason when the approved structured
    decision mapping, field metadata or provider data is missing, malformed,
    ambiguous or stale, or when the exact scope/campaign binding fails. The
    producer never guesses from natural language and never treats contact
    assignment/owner as qualification. Only anonymous observation timestamps are retained locally.
    """
    company_id, location_id, campaign_id, revision, source, answers = \
        _validate_scope_and_plan(scope, plan)
    contact_id = _reference(contact_id, "contactId")
    conversation_id = _reference(conversation_id, "conversationId")

    configured_field = answers.get("crmField")
    if (not isinstance(configured_field, str) or not configured_field.strip()
            or len(configured_field.strip()) >= 256
            or any(ord(c) < 32 for c in configured_field.strip())):
        raise InstallationBlocked(
            "Qualification integration contract is missing a valid approved crmField")
    configured_field = configured_field.strip()

    positive_values = _exact_lines(
        answers.get("qualifyPositiveValues"), "qualifyPositiveValues", required=True)
    disqualifying_values = set(_exact_lines(
        answers.get("qualifyDisqualifyingValues"), "qualifyDisqualifyingValues", required=False))

    now = _clock(now_ms)

    native_field_id = _resolve_native_field(read, configured_field)
    field_value, trimmed_value, contact = _contact_field_value(
        read, contact_id, location_id, native_field_id)
    if trimmed_value not in positive_values or trimmed_value in disqualifying_values:
        # Only an observed field can establish a baseline. A partial contact
        # without that field cannot prove a later change.
        if any(row.get("id") == native_field_id and "fieldValue" in row
               for row in contact.get("customFields") or []):
            _transition(scope, plan, native_field_id, contact_id, conversation_id, False, 0, now)
        return None

    at_ms = _provider_timestamp(contact)
    _safe_positive_integer(at_ms, "provider timestamp")
    if at_ms < now - FRESH_MS or at_ms > now + FUTURE_SKEW_MS:
        raise InstallationBlocked(
            "Provider qualification observation is stale or outside the live freshness window")
    if not _transition(scope, plan, native_field_id, contact_id, conversation_id, True, at_ms, now):
        return None

    observation = {
        "schema": "ats.qualification-observation.v1",
        "source": source,
        "provider": source,
        "companyId": company_id,
        "locationId": location_id,
        "campaignId": campaign_id,
        "revision": revision,
        "conversationId": conversation_id,
        "contactId": contact_id,
        "fieldId": native_field_id,
        "fieldValue": field_value,
        "atMs": at_ms,
        "decision": KIND,
    }
    evidence_ref = opaque_reference(source, observation)
    if (not isinstance(evidence_ref, str)
            or not OPAQUE_REFERENCE_PATTERN.fullmatch(evidence_ref)
            or not evidence_ref.startswith(source + ":")):
        raise InstallationBlocked("Qualification evidence reference is not an opaque bound digest")
    event_id = f"{KIND}:{evidence_ref.rsplit(':', 1)[1]}"

    try:
        evidence = make_evidence(
            company_id=company_id,
            location_id=location_id,
            campaign_id=campaign_id,
            revision=revision,
            conversation_id=conversation_id,
            contact_id=contact_id,
            event_id=event_id,
            source=source,
            kind=KIND,
            at_ms=at_ms,
            evidence_ref=evidence_ref,
            now_ms=now,
        )
    except TypeError:
        # The shared helper's optional now_ms keyword is permitted by contract,
        # not required; fall back to its default live-clock freshness check.
        evidence = make_evidence(
            company_id=company_id,
            location_id=location_id,
            campaign_id=campaign_id,
            revision=revision,
            conversation_id=conversation_id,
            contact_id=contact_id,
            event_id=event_id,
            source=source,
            kind=KIND,
            at_ms=at_ms,
            evidence_ref=evidence_ref,
        )
    if (not isinstance(evidence, dict)
            or evidence.get("eventId") != event_id
            or evidence.get("kind") != KIND
            or evidence.get("source") != source
            or evidence.get("atMs") != at_ms
            or evidence.get("revision") != revision
            or evidence.get("evidenceRef") != evidence_ref):
        raise InstallationBlocked("Qualification evidence binding is inconsistent")

    return {
        "contactId": contact_id,
        "conversationId": conversation_id,
        "kind": KIND,
        "eventId": event_id,
        "objectId": contact_id,
        "atMs": at_ms,
        "confirmed": True,
        "revision": revision,
        "evidence": evidence,
    }
