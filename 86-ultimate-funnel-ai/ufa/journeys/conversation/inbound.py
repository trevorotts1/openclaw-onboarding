"""Read and classify inbound Messenger and Instagram webhook events (F28).

Meta sends one flat `messaging` item for every event on a page or Instagram profile. Only a
real message from the person is accepted. Agent echoes (the page's own sent message), delivery
notices, read receipts and simple opens are ignored: never a lead, never a responder. A
referral is read from the item or its message; when none arrived the channel is reported only.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from ufa.core.contracts import records

from . import workflows

OBJECT_CHANNELS = {"page": "messenger", "instagram": "instagram"}
# Convert & Flow's flat Customer Replied webhook names the channel itself; the same two channels.
FLAT_CHANNELS = {"fb": "messenger", "facebook": "messenger", "messenger": "messenger",
                 "instagram": "instagram", "ig": "instagram"}
_OPEN_THREAD = re.compile(r"\bOPEN_THREAD\b", re.IGNORECASE)


def _ms_to_time(value):
    """Meta's millisecond timestamp as the one UTC record time, or None."""
    if isinstance(value, bool):
        return None
    try:
        stamp = float(value) / 1000.0
    except (TypeError, ValueError):
        return None
    try:
        return records.time_text(datetime.fromtimestamp(stamp, tz=timezone.utc))
    except (OverflowError, OSError, ValueError):
        return None


def _nonempty(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _thread_id(item, sender_id):
    for key in ("thread_id", "conversation_id", "conversationId"):
        found = _nonempty(item.get(key))
        if found:
            return found
    return sender_id


def _referral_of(item, message):
    for source in (item, message or {}):
        if isinstance(source, dict) and isinstance(source.get("referral"), dict) and source["referral"]:
            return source["referral"]
    postback = item.get("postback") if isinstance(item.get("postback"), dict) else None
    if postback and isinstance(postback.get("referral"), dict) and postback["referral"]:
        return postback["referral"]
    return None


def _event(kind, *, channel, reason, thread_id=None, message_id=None, occurred_at=None,
           sender_id=None, referral_block=None, text=None):
    return {"kind": kind, "accepted": kind == "message", "lead": kind == "message", "channel": channel,
            "thread_id": thread_id, "message_id": message_id, "occurred_at": occurred_at,
            "sender_id": sender_id, "referral": referral_block, "text": text, "reason": reason}


def _flat_events(payload, own_ids):
    """Events from Convert & Flow's flat Customer Replied webhook body, or None for another body."""
    channel = FLAT_CHANNELS.get(str(payload.get("channel") or "").strip().lower())
    if channel is None or not any(key in payload for key in ("message_id", "message_body", "contact_id")):
        return None
    thread_id = _nonempty(payload.get("conversation_id") or payload.get("conversationId")
                          or payload.get("contact_id"))
    message_id = _nonempty(payload.get("message_id"))
    sender_id = _nonempty(payload.get("sender_id") or payload.get("from_id"))
    if (payload.get("is_echo") is True or str(payload.get("direction") or "").lower() in ("outbound", "outgoing")
            or (sender_id and sender_id in {str(value) for value in own_ids})):
        return [_event("echo", channel=channel, thread_id=thread_id, message_id=message_id, sender_id=sender_id,
                       reason="An agent echo is ignored.")]
    notice = str(payload.get("event") or payload.get("message_type") or "").strip().lower()
    if notice in ("delivery", "delivery_notice"):
        return [_event("delivery", channel=channel, thread_id=thread_id, reason="A delivery notice is ignored.")]
    if notice in ("read", "open", "simple_open"):
        return [_event("read" if notice == "read" else "open", channel=channel, thread_id=thread_id,
                       reason="A read receipt or simple open is ignored.")]
    if not message_id or not thread_id:
        return [_event("ignored", channel=channel, thread_id=thread_id, message_id=message_id,
                       reason="A message without its id or thread is ignored.")]
    text = payload.get("message_body") if isinstance(payload.get("message_body"), str) else None
    block = payload.get("referral") if isinstance(payload.get("referral"), dict) else None
    return [_event("message", channel=channel, thread_id=thread_id, message_id=message_id, sender_id=sender_id,
                   referral_block=block or None, text=text, reason="A real inbound message.")]


def read_payload(payload, *, own_ids=()):
    """Every event a Messenger or Instagram webhook body carries, classified.

    A real inbound message has kind `message` (accepted, lead). Echoes, delivery notices,
    read receipts, simple opens and anything else are ignored with a reason and never become
    a lead. A channel the W03 workflow does not receive is ignored.
    """
    if not isinstance(payload, dict):
        return [_event("ignored", channel=None, reason="Not a Messenger or Instagram webhook body.")]
    if payload.get("object") not in OBJECT_CHANNELS:
        flat = _flat_events(payload, own_ids)
        events = flat if flat is not None else [
            _event("ignored", channel=None, reason="Not a Messenger or Instagram webhook body.")]
        for event in events:
            if event["channel"] and not workflows.channel_allowed(event["channel"]):
                event.update(kind="ignored", accepted=False, lead=False, reason="This channel is not part of W03.")
        return events
    channel = OBJECT_CHANNELS[payload["object"]]
    events = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        own = set(str(value) for value in own_ids)
        if isinstance(entry.get("id"), str):
            own.add(entry["id"])
        for item in entry.get("messaging") or []:
            if not isinstance(item, dict):
                continue
            sender = item.get("sender") if isinstance(item.get("sender"), dict) else {}
            sender_id = _nonempty(sender.get("id"))
            message = item.get("message") if isinstance(item.get("message"), dict) else None
            postback = item.get("postback") if isinstance(item.get("postback"), dict) else None
            occurred_at = _ms_to_time(item.get("timestamp"))
            thread_id = _thread_id(item, sender_id)
            if "delivery" in item:
                events.append(_event("delivery", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                     occurred_at=occurred_at, reason="A delivery notice is ignored."))
                continue
            if "read" in item:
                events.append(_event("read", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                     occurred_at=occurred_at, reason="A read receipt or simple open is ignored."))
                continue
            if message is not None:
                message_id = _nonempty(message.get("mid"))
                if message.get("is_echo") is True or (sender_id and sender_id in own):
                    events.append(_event("echo", channel=channel, thread_id=thread_id, message_id=message_id,
                                         sender_id=sender_id, occurred_at=occurred_at,
                                         reason="An agent echo is ignored."))
                    continue
                if message_id is None:
                    events.append(_event("ignored", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                         occurred_at=occurred_at, reason="A message without its id is ignored."))
                    continue
                block = _referral_of(item, message)
                text = message.get("text") if isinstance(message.get("text"), str) else None
                events.append(_event("message", channel=channel, thread_id=thread_id, message_id=message_id,
                                     sender_id=sender_id, occurred_at=occurred_at, referral_block=block, text=text,
                                     reason="A real inbound message."))
                continue
            block = _referral_of(item, None)
            if block is not None and postback is None:
                events.append(_event("open", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                     occurred_at=occurred_at, referral_block=block,
                                     reason="A conversation open alone is no lead."))
                continue
            if postback is not None:
                if block is not None and _OPEN_THREAD.search(str(postback.get("payload") or "")):
                    events.append(_event("open", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                         occurred_at=occurred_at, referral_block=block,
                                         reason="A conversation open alone is no lead."))
                else:
                    events.append(_event("ignored", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                         occurred_at=occurred_at, reason="A postback is not a message."))
                continue
            events.append(_event("ignored", channel=channel, thread_id=thread_id, sender_id=sender_id,
                                 occurred_at=occurred_at, reason="This item is not an inbound message."))
    if not events:
        events.append(_event("ignored", channel=channel, reason="The webhook body carries no messaging item."))
    for event in events:
        if event["channel"] and not workflows.channel_allowed(event["channel"]):
            event.update(kind="ignored", accepted=False, lead=False, reason="This channel is not part of W03.")
    return events
