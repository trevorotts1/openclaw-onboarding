"""Normalize only a verified HighLevel SMS and independent provider readback."""
from __future__ import annotations

from datetime import datetime
import re
import time

from .journal import InstallationBlocked

E164 = re.compile(r"\+[1-9][0-9]{7,14}")
STOP = re.compile(r"^\s*(?:stopall|stop|unsubscribe|cancel|end|quit)\b", re.IGNORECASE)
OWNERS = {"none", "human", "native_ghl", "openclaw", "other-bot", "suppressed", "crm_sender_pro"}
DELIVERY_KIND = "inbound-sms-destination"
# "Came in through the texting app in this account": a name, never a number.
APP_KIND = "inbound-app-account"
APP_KEYS = frozenset(("kind", "channel", "direction", "evidenceRef", "observedAtMs", "dateAdded", "locationId",
                      "messageId", "conversationId", "contactId", "conversationProviderId", "from",
                      "recipientLabel"))
DELIVERY_CHANNEL = "SMS"


class MissingDeliveryReadback(InstallationBlocked):
    """The independent per-message destination proof was not supplied."""


class OutsideWindow(InstallationBlocked):
    """An ordinary text past the two-minute claim window."""


def opted_out(webhook, record=None, permission=None):
    """A STOP or a CRM opt-out record. It has no age limit: it is handed on however late."""
    return (bool(STOP.match(str(webhook.get("body") or ""))) or webhook.get("status") == "opt_out"
            or isinstance(record, dict) and record.get("status") == "opt_out"
            or isinstance(permission, dict) and permission.get("smsOptOut") is True)


def labeled_recipient(value):
    """An opaque recipient label has letters but no phone digits or plus sign."""
    return (isinstance(value, str) and value == value.strip() and 0 < len(value) < 256
            and value.isprintable() and any(c.isalpha() for c in value)
            and not any(c.isnumeric() or c == "+" for c in value))


def _conflict(condition, message):
    # Match provider_feed.require: invalid evidence is a ValueError. A missing
    # delivery readback is a MissingDeliveryReadback so the receiver records a
    # delivery_readback_missing issue for the operator.
    if not condition:
        raise ValueError(message)


def _field(value, description):
    if not isinstance(value, str) or not 0 < len(value) < 256 or any(ord(c) < 32 for c in value):
        raise InstallationBlocked(f"Missing verified {description}")
    return value


def _timestamp(value):
    if not isinstance(value, str):
        raise InstallationBlocked("Convert and Flow Go High Level message timestamp is missing")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError
        return int(parsed.timestamp() * 1000)
    except (ValueError, OverflowError, OSError):
        raise InstallationBlocked("Convert and Flow Go High Level message timestamp is invalid") from None


def _fresh(record, label, now, message_at):
    if not isinstance(record, dict):
        raise InstallationBlocked(f"Trusted {label} readback is missing")
    _field(record.get("evidenceRef"), f"{label} evidence reference")
    observed = record.get("observedAtMs")
    if type(observed) is not int or not now - 120_000 <= observed <= now + 5_000 or observed < message_at - 5_000:
        raise InstallationBlocked(f"Trusted {label} provider readback is stale")
    return record


def _delivery(original, target, labels, observed, now, at):
    """Validate a fresh per-message inbound-sms-destination observation."""
    if observed.get("delivery") is None:
        raise MissingDeliveryReadback("Independent inbound delivery readback is missing")
    delivery = _fresh(observed.get("delivery"), "SMS delivery", now, at)
    app = delivery.get("kind") == APP_KIND
    _conflict(app or delivery.get("kind") == DELIVERY_KIND,
              "Inbound delivery readback has an unexpected kind")
    _conflict(delivery.get("channel") == DELIVERY_CHANNEL,
              "Inbound delivery readback does not name the SMS channel")
    _conflict(delivery.get("direction") == "inbound",
              "Inbound delivery readback is not for an inbound message")
    if app:
        record = (observed.get("message") or {}).get("record") or {}
        provider = delivery.get("conversationProviderId")
        _conflict(set(delivery) == APP_KEYS and isinstance(provider, str) and provider.strip() != ""
                  and delivery["recipientLabel"] == original.get("to") == record.get("to"),
                  "Texting app delivery readback is incomplete or names a different recipient")
    else:
        _conflict(delivery.get("to") == target and isinstance(target, str) and E164.fullmatch(target),
                  "Inbound delivery readback does not verify the configured receiving number")
    _conflict(delivery.get("recipientLabel") in labels
              and labeled_recipient(delivery.get("recipientLabel")),
              "Inbound delivery readback does not bind the callback recipient label")
    line, message = observed.get("line"), observed.get("message")
    _conflict(isinstance(line, dict) and isinstance(message, dict),
              "Independent message and line readback is missing")
    _conflict(delivery.get("evidenceRef") != line.get("evidenceRef")
              and delivery.get("evidenceRef") != message.get("evidenceRef"),
              "Inbound delivery readback is not a separate observation")
    _conflict(abs(_timestamp(delivery.get("dateAdded")) - at) <= 1000,
              "Inbound delivery readback is for a different message time")
    for key in ("locationId", "messageId", "conversationId", "contactId", "from", "conversationProviderId"):
        _conflict(delivery.get(key) == original.get(key),
                  "Inbound delivery readback belongs to a different message")
    return delivery


def confirm_delivery(original, candidate, observed, route, *, now_ms=None):
    """Resolve an opaque recipient label only from a fresh per-message destination receipt.

    The signed callback's recipient may be an opaque label. The lookup event
    (candidate) carries only the approved route's configured E.164 as a lookup
    hint. It becomes a destination only when a fresh independent
    inbound-sms-destination observation names the exact channel, location,
    contact, message, conversation and provider, and confirms the E.164 line.
    Send From, a label, a suffix, an outbound delivery or a configured number
    alone can never resolve the recipient.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    message = observed.get("message") if isinstance(observed, dict) else None
    record = message.get("record") if isinstance(message, dict) else None
    if (not isinstance(record, dict) or not isinstance(candidate, dict)
            or not isinstance(original, dict)):
        raise InstallationBlocked("Independent inbound message readback is missing")
    target = candidate.get("to")
    # HighLevel signs a texting app's text as "Custom" with no `to` and no `from`; the record names both.
    if original.get("messageType") == "Custom" and (observed.get("delivery") or {}).get("kind") == APP_KIND:
        original = {**original, **{key: record.get(key) for key in ("to", "from")
                                   if original.get(key) in (None, "")}}
    parties = (original.get("to"), record.get("to"))
    if parties == (target, target):
        return observed
    if not (isinstance(route, dict) and route.get("messageRead") == "managed"
            and target == route.get("number") and isinstance(target, str)
            and E164.fullmatch(target) and sms_kind(record, webhook=False) == 20
            and sms_kind(original, webhook=True) in (20, "SMS")):
        raise InstallationBlocked("An opaque recipient label requires a managed per-message destination binding")
    labels = {value for value in parties if value != target}
    if len(labels) != 1 or not labeled_recipient(next(iter(labels))):
        raise InstallationBlocked("The inbound recipient label is missing or conflicts with the message record")
    _delivery(original, target, labels, observed, now, _timestamp(original.get("dateAdded")))
    return {**observed, "message": {**message, "record": {**record, "to": target}}}


def sms_kind(record, *, webhook):
    """Accept exact SMS labels only. A generic SMS webhook can have either subtype."""
    label = record.get("messageType")
    # "Custom" is a signed copy's label only; the CRM records must still say kind 20 themselves.
    if label not in ("SMS", "TYPE_SMS", "CUSTOM_SMS", "TYPE_CUSTOM_SMS") and not (webhook and label == "Custom"):
        return None
    subtype = {"TYPE_SMS": 2, "CUSTOM_SMS": 20, "TYPE_CUSTOM_SMS": 20, "Custom": 20}.get(label)
    if record.get("messageTypeString") is not None:
        name = record["messageTypeString"]
        if name not in ("TYPE_SMS", "TYPE_CUSTOM_SMS"):
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting channel types")
        code = 2 if name == "TYPE_SMS" else 20
        if subtype is not None and subtype != code:
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting channel types")
        subtype = code
    for key in (("messageTypeId",) if webhook else ("messageTypeId", "type")):
        # Only the optional messageTypeId may be null; a present primary readback type must stay an int.
        if key == "messageTypeId" and record.get(key) is None:
            continue
        if key not in record:
            continue
        code = record[key]
        if type(code) is not int or code not in (2, 20) or subtype not in (None, code):
            raise InstallationBlocked("Convert and Flow Go High Level SMS has conflicting numeric channel")
        subtype = code
    if subtype == 20 and not _field(record.get("conversationProviderId"), "SMS provider").strip():
        raise InstallationBlocked("Convert and Flow Go High Level custom SMS has no provider identifier")
    return subtype if subtype is not None else ("SMS" if webhook else 2)


def inbound_sms_event(event):
    return (event.get("type") == "InboundMessage" and event.get("direction") == "inbound"
            and sms_kind(event, webhook=True) is not None)


def highlevel_sms(job, webhook, capture, *, now_ms=None):
    """Map source-authenticated provider records. This function performs no I/O.

    The caller verifies the source HMAC. The source itself verifies the
    HighLevel webhook and fetches fresh readback with independent credentials.
    A different direction, channel or receiving line is an ignore decision.
    """
    now = int(time.time() * 1000) if now_ms is None else now_ms
    if (not isinstance(webhook, dict) or not isinstance(capture, dict)
            or capture.get("schema") != "ats.ghl.inbound-readback.v1"
            or capture.get("providerWebhookVerified") is not True):
        raise InstallationBlocked("Convert and Flow Go High Level callback authentication evidence is missing")
    location = _field(job.get("locationId"), "CRM location")
    number = _field(job.get("number"), "receiving number")
    if not E164.fullmatch(number) or type(job.get("pilot")) is not bool:
        raise InstallationBlocked("Campaign SMS channel scope is incomplete")
    if webhook.get("locationId") != location:
        raise InstallationBlocked("Convert and Flow Go High Level callback belongs to a different location")
    if not inbound_sms_event(webhook):
        return None
    to = _field(webhook.get("to"), "Convert and Flow Go High Level receiving number")
    sender = _field(webhook.get("from"), "Convert and Flow Go High Level sender")
    if not E164.fullmatch(to) or not E164.fullmatch(sender):
        raise InstallationBlocked("Convert and Flow Go High Level SMS numbers must be verified E.164")
    if to != number:
        return None
    # Managed snapshot reads also enforce the signed roster. Neither an
    # external snapshot nor a matching prefix can choose a different line.
    from .registered_lines import registered_number
    registered_number(location, to, pilot=job["pilot"])
    contact = _field(webhook.get("contactId"), "contact")
    conversation = _field(webhook.get("conversationId"), "conversation")
    message = _field(webhook.get("messageId"), "message")
    body = webhook.get("body", "")
    if not isinstance(body, str) or len(body) >= 16_000:
        raise InstallationBlocked("Convert and Flow Go High Level message body violates the scope limit")
    at = _timestamp(webhook.get("dateAdded"))
    late = "Convert and Flow Go High Level inbound SMS is outside the live claim window"
    if at > now + 5_000:
        raise InstallationBlocked(late)

    _field(capture.get("webhookEvidenceRef"), "authenticated webhook reference")
    native_message = _fresh(capture.get("message"), "message", now, at).get("record")
    if (not isinstance(native_message, dict) or native_message.get("id") != message
            or native_message.get("contactId") != contact or native_message.get("conversationId") != conversation
            or native_message.get("locationId") != location or sms_kind(native_message, webhook=False) is None
            or native_message.get("direction") != "inbound" or native_message.get("to") != to
            or native_message.get("from") != sender or native_message.get("body", "") != body
            or abs(_timestamp(native_message.get("dateAdded")) - at) > 1000):
        raise InstallationBlocked("Convert and Flow Go High Level message readback differs from the verified inbound callback")
    if sms_kind(webhook, webhook=True) not in ("SMS", sms_kind(native_message, webhook=False)):
        raise InstallationBlocked("Convert and Flow Go High Level SMS subtype differs from the verified callback")
    if webhook.get("conversationProviderId") != native_message.get("conversationProviderId"):
        raise InstallationBlocked("Convert and Flow Go High Level conversation delivery provider does not match readback")

    line = _fresh(capture.get("line"), "receiving line", now, at)
    if (line.get("locationId") != location or line.get("phoneNumber") != number
            or line.get("active") is not True or line.get("smsCapable") is not True):
        raise InstallationBlocked("Provider cannot confirm the active campaign SMS line")
    contact_read = _fresh(capture.get("contact"), "contact", now, at)
    if (contact_read.get("locationId") != location or contact_read.get("contactId") != contact
            or contact_read.get("verifiedSender") != sender):
        raise InstallationBlocked("Provider contact readback does not bind the verified sender")
    permission = _fresh(capture.get("permission"), "messaging permission", now, at)
    ownership = _fresh(capture.get("ownership"), "conversation ownership", now, at)
    for record in (permission, ownership):
        if (record.get("locationId") != location or record.get("contactId") != contact
                or record.get("conversationId") != conversation or record.get("receivingNumber") != to):
            raise InstallationBlocked("Provider permissions or ownership belong to another conversation")
    flags = ("replyPermitted", "globalDnd", "smsDnd", "locationSuppressed", "smsOptOut")
    if any(type(permission.get(key)) is not bool for key in flags):
        raise InstallationBlocked("Verified provider SMS permission or suppression is unknown")
    owner = ownership.get("owner")
    if not isinstance(owner, str) or owner not in OWNERS:
        raise InstallationBlocked("Verified provider conversation ownership is unknown")

    optout = opted_out(webhook, native_message, permission)
    if not optout and at < now - 120_000:
        raise OutsideWindow(late)
    suppressed = (permission["globalDnd"] or permission["smsDnd"] or permission["locationSuppressed"]
                  or owner == "suppressed" or optout)
    if not suppressed and owner == "none" and ownership.get("activeAgentId") is not None:
        raise InstallationBlocked("Inbound conversation ownership conflicts with an active agent")
    if not body and not suppressed:
        return None
    # A provider status opt-out can have an empty message body. Preserve its
    # suppression through the same signed transaction without substituting text.
    active_agent = ownership.get("activeAgentId") if owner == "native_ghl" else None
    if active_agent is not None:
        active_agent = _field(active_agent, "active conversation agent")
    return {**({"activeAgentId": active_agent} if active_agent is not None else {}),
            "locationId": location, "contactId": contact, "conversationId": conversation,
            "messageId": message, "atMs": at, "to": to, "body": body, "direction": "inbound", "channel": "SMS",
            "pilot": job["pilot"], "provider": job["provider"], "owner": owner,
            "replyPermitted": permission["replyPermitted"] and not suppressed,
            "suppressed": suppressed, "optOut": optout}
