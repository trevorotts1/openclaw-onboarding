"""Invoke queued EVENT-lane outcome checks through the trusted outcome bridge.

This is the only link that drains durable pending outcome references and calls
``outcome_bridge.handle_request`` with the exact four-key request. It never
uses history/backfill flags or history actions, never mutates the bridge or its
request contract, and performs no provider or service calls of its own.
"""
from __future__ import annotations

import re
from urllib.error import HTTPError, URLError

import outcome_bridge
import outcome_pending
from crm.journal import InstallationBlocked

RESULT_KEYS = ("accepted", "duplicate", "review")
RESULT_KEY_SET = frozenset(RESULT_KEYS)
MAX_LIMIT = 10
BASE_RETRY = 30
MAX_RETRY = 3600

_REVOKED = re.compile(r"\brevok\w*|\brevocation\b")
_PROVIDER_STATUS = re.compile(
    r"(?:provider\s+status|http\s+error)\D{0,4}(\d{3})\b", re.IGNORECASE)
_TRANSIENT_MARKERS = (
    "unavailable",
    "stale",
    "freshness",
    "timeout",
    "timed out",
    "provider outcome is uncertain",
    "unexpected service response",
    "connectionerror",
    "connection reset",
    "connection refused",
    "connection aborted",
    "temporarily",
)


def _retry_delay(attempts):
    if type(attempts) is not int or attempts < 1:
        attempts = 1
    exponent = min(attempts - 1, 8)
    return min(MAX_RETRY, BASE_RETRY * (1 << exponent))


def _status_code(error):
    for name in ("status", "code"):
        value = getattr(error, name, None)
        if type(value) is int and 100 <= value <= 599:
            return value
    match = _PROVIDER_STATUS.search(str(error))
    if match:
        code = int(match.group(1))
        if 100 <= code <= 599:
            return code
    return None


def _is_transient_status(status):
    return status in (408, 425, 429) or (status is not None and 500 <= status <= 599)


def _chain(error):
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        cause = current.__cause__
        current = cause if cause is not None else current.__context__


def _is_transient(error):
    status = _status_code(error)
    if status is not None and 400 <= status <= 599:
        return _is_transient_status(status)
    message = str(error).lower()
    if any(marker in message for marker in _TRANSIENT_MARKERS):
        return True
    if isinstance(error, HTTPError):
        return False
    if isinstance(error, (TimeoutError, ConnectionError, URLError, OSError)):
        return True
    return False


def _classify(error):
    """Return (action, token) for an error raised by the bridge.

    ``action`` is ``defer`` for transient provider conditions and ``reject``
    for terminal invalid, out-of-scope, unregistered, revoked, or changed
    route/mapping conditions.
    """
    chain = tuple(_chain(error))
    for item in chain:
        message = str(item).lower()
        if _REVOKED.search(message) or "no longer authorized" in message:
            return "reject", "revoked"
        if _status_code(item) in (401, 403):
            return "reject", "revoked"
    if isinstance(error, InstallationBlocked):
        status = _status_code(error)
        if _is_transient_status(status) or any(
                _is_transient(item) for item in chain[1:]):
            return "defer", "error"
        return "reject", "rejected"
    if _is_transient(error):
        return "defer", "error"
    status = _status_code(error)
    if status is not None and 400 <= status <= 499:
        return "reject", "rejected"
    if isinstance(error, (ValueError, TypeError, KeyError, LookupError,
                          AttributeError, IndexError, AssertionError)):
        return "reject", "rejected"
    return "defer", "error"


def drain(limit=1, *, now=None):
    """Process leased requests serially. Provider I/O never holds a SQLite transaction."""
    if type(limit) is not int or limit < 1:
        return {"processed": 0, "results": {}}
    results = {}
    for item in outcome_pending.pending(limit=min(limit, MAX_LIMIT), now=now):
        claim = outcome_pending.attempt(item["key"], now=now)
        if claim is None:
            continue
        try:
            result = outcome_bridge.handle_request(claim["request"])
        except Exception as error:
            action, token = _classify(error)
            if isinstance(error, HTTPError):
                error.close()
            state = "pending" if action == "defer" else "rejected"
        else:
            if result is None:
                state, token = "pending", "no-change"
            elif (isinstance(result, dict) and set(result) == RESULT_KEY_SET
                  and all(type(flag) is bool for flag in result.values()) and sum(result.values()) == 1):
                state, token = "acked", next(k for k in RESULT_KEYS if result[k])
            else:
                state, token = "rejected", "rejected"
        delay = _retry_delay(claim["attempts"]) if state == "pending" else 0
        saved = outcome_pending.settle(claim, state, token, delay=delay, now=now)
        if saved:
            results[claim["key"]] = ("rejected" if state == "rejected" else
                                     "deferred" if token == "error" else token)
    return {"processed": len(results), "results": results}
