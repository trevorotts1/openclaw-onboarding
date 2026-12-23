"""Conversation rules (F28): the 24 hour reply window, opt-out words and a single responder."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from ufa.core.contracts import records

ACTIVE_RESPONDERS = ("person", "agent")
RESPONSE_WINDOW_HOURS = 24
WINDOW_SECONDS = RESPONSE_WINDOW_HOURS * 3600

# Opt-out phrases honoured for Messenger and Instagram messages (whole words, case-insensitive).
OPT_OUT_PHRASES = ("stop", "stop messages", "stop messaging", "unsubscribe", "opt out", "opt-out",
                   "optout", "remove me", "take me off", "do not message", "don't message")
_OPT_OUT = re.compile(
    r"\b(" + "|".join(re.escape(phrase).replace(r"\ ", r"\s+") for phrase in OPT_OUT_PHRASES) + r")\b",
    re.IGNORECASE)


def plain(text):
    """One plain line for a Result: no line breaks, at most 300 characters."""
    return " ".join(str(text).split())[:300]


def parse_time(text):
    """A UTC record time as a datetime."""
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def window_expires_at(last_inbound_at):
    """The end of the 24 hour standard reply window, from the person's last message."""
    if not last_inbound_at:
        return None
    return records.time_text(parse_time(last_inbound_at) + timedelta(seconds=WINDOW_SECONDS))


def window_open(last_inbound_at, at):
    """True while `at` is inside the reply window the person's last message opened."""
    if not last_inbound_at or not at:
        return False
    return at < window_expires_at(last_inbound_at)


def opt_out_requested(text):
    """True when the person's message asks to stop being messaged."""
    return bool(isinstance(text, str) and _OPT_OUT.search(text))
