"""Exact signed outcome-evidence shape shared by trusted producers and source validation.

Evidence is issued only inside the authenticated producer path after actual
provider reads. Only the opaque observation digest is retained; raw field
values, message bodies and provider records never enter durable records.
"""
from __future__ import annotations

import hashlib
import json
import re
import time

EVIDENCE_SCHEMA = "ats.outcome-evidence.v1"
EVIDENCE_KINDS = ("qualified", "assisted")
EVIDENCE_KEYS = ("schema", "companyId", "locationId", "campaignId", "revision",
                 "conversationId", "contactId", "eventId", "source", "kind",
                 "atMs", "evidenceRef")
FRESH_MS = 120_000
FUTURE_MS = 5_000
MAX_SAFE_INTEGER = 2 ** 53 - 1
_SOURCE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_OPAQUE = re.compile(r"[a-z][a-z0-9_-]{0,31}:[0-9a-f]{64}")


def _field(value, label):
    # Same grammar as Command Center field().
    if (not isinstance(value, str) or not (0 < len(value) < 256)
            or value != value.strip() or any(ord(c) < 32 for c in value)):
        raise ValueError(f"invalid evidence field {label}")
    return value


def _positive_int(value, label):
    if type(value) is not int or not (0 < value <= MAX_SAFE_INTEGER):
        raise ValueError(f"invalid evidence integer {label}")
    return value


def _source(value):
    if not isinstance(value, str) or not _SOURCE.fullmatch(value):
        raise ValueError("invalid evidence source")
    return value


def opaque_reference(source: str, raw_observation) -> str:
    """Return '<source>:<64 lowercase hex sha256 of canonical JSON observation>'."""
    source = _source(source)
    try:
        encoded = json.dumps(
            raw_observation, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError("invalid evidence observation") from None
    return f"{source}:{hashlib.sha256(encoded).hexdigest()}"


def _validate(evidence, *, company_id, location_id, campaign_id, revision,
              conversation_id, contact_id, event_id, source, kind, at_ms):
    if not isinstance(evidence, dict) or set(evidence) != set(EVIDENCE_KEYS):
        raise ValueError("evidence keys differ from the exact 12-key shape")
    if evidence["schema"] != EVIDENCE_SCHEMA:
        raise ValueError("invalid evidence schema")
    for key in ("companyId", "locationId", "campaignId", "conversationId",
                "contactId", "eventId"):
        _field(evidence[key], key)
    _source(evidence["source"])
    if evidence["kind"] not in EVIDENCE_KINDS:
        raise ValueError("invalid evidence kind")
    _positive_int(evidence["revision"], "revision")
    _positive_int(evidence["atMs"], "atMs")
    ref = evidence["evidenceRef"]
    if not isinstance(ref, str) or not _OPAQUE.fullmatch(ref):
        raise ValueError("invalid opaque evidenceRef")
    if not ref.startswith(evidence["source"] + ":"):
        raise ValueError("evidenceRef prefix does not match source")

    for key, expected in (
            ("companyId", company_id), ("locationId", location_id),
            ("campaignId", campaign_id), ("conversationId", conversation_id),
            ("contactId", contact_id), ("eventId", event_id)):
        _field(expected, key)
        if evidence[key] != expected:
            raise ValueError(f"evidence {key} does not match its binding")
    _source(source)
    if evidence["source"] != source:
        raise ValueError("evidence source does not match its binding")
    if kind not in EVIDENCE_KINDS or evidence["kind"] != kind:
        raise ValueError("evidence kind does not match its binding")
    _positive_int(revision, "revision")
    if evidence["revision"] != revision:
        raise ValueError("evidence revision does not match its binding")
    _positive_int(at_ms, "atMs")
    if evidence["atMs"] != at_ms:
        raise ValueError("evidence atMs does not match its binding")
    return evidence


def make_evidence(*, company_id: str, location_id: str, campaign_id: str,
                  revision: int, conversation_id: str, contact_id: str,
                  event_id: str, source: str, kind: str, at_ms: int,
                  evidence_ref: str, now_ms=None) -> dict:
    """Build and validate the exact 12-key evidence dict; raise ValueError if invalid.

    Applies the live freshness window to ``at_ms`` unless a caller-supplied
    ``now_ms`` is provided for a synthetic check.
    """
    evidence = {
        "schema": EVIDENCE_SCHEMA,
        "companyId": company_id,
        "locationId": location_id,
        "campaignId": campaign_id,
        "revision": revision,
        "conversationId": conversation_id,
        "contactId": contact_id,
        "eventId": event_id,
        "source": source,
        "kind": kind,
        "atMs": at_ms,
        "evidenceRef": evidence_ref,
    }
    _validate(
        evidence,
        company_id=company_id, location_id=location_id,
        campaign_id=campaign_id, revision=revision,
        conversation_id=conversation_id, contact_id=contact_id,
        event_id=event_id, source=source, kind=kind, at_ms=at_ms)
    now = int(time.time() * 1000) if now_ms is None else _positive_int(now_ms, "nowMs")
    if not (at_ms >= now - FRESH_MS and at_ms <= now + FUTURE_MS):
        raise ValueError("evidence timestamp is outside the live freshness window")
    return evidence


def validate_evidence(evidence, *, company_id: str, location_id: str,
                      campaign_id: str, revision: int, conversation_id: str,
                      contact_id: str, event_id: str, source: str,
                      kind: str, at_ms: int) -> dict:
    """Reject missing/extra keys, wrong schema/types, wrong bindings, bad opaque ref.

    Callers apply the live freshness window for live records. Raise ValueError
    and return the exact evidence object when valid.
    """
    return _validate(
        evidence,
        company_id=company_id, location_id=location_id,
        campaign_id=campaign_id, revision=revision,
        conversation_id=conversation_id, contact_id=contact_id,
        event_id=event_id, source=source, kind=kind, at_ms=at_ms)
