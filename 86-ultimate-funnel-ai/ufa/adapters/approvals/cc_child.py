#!/usr/bin/env python3
"""The one child process that talks to Command Center's owner-approval routes.

Run by the Approvals adapter through the host's `run_child`, with Command Center's address
(`MISSION_CONTROL_URL`) and bearer (`MC_API_TOKEN`) named as settings, plus the optional
`CC_BOARD_TIMEOUT`. These routes are named here and nowhere else in `ufa/`: the engine only asks
and reads, and never writes an owner's yes into Command Center.

stdin is one JSON message: {"op": "ask" | "request" | "approval", "args": {...}}. stdout is one
JSON line: {"state": "ok", "value": {"http": ..., "body": {...}}}, {"state": "refused", ...},
{"state": "not_found", ...}, {"state": "unreachable", ...} or {"state": "unavailable", ...}.
No secret value is ever printed.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# On a box with a register of tenants, a call to Command Center on this machine must carry its public Host.
sys.path.append(str(Path(__file__).resolve().parents[4] / "shared-utils"))
try:
    from cc_loopback_host import host_header_for
except ImportError:  # a box whose shared tools are older
    def host_header_for(_url):
        return {}

REQUEST_PATH = "/api/approval-requests"                    # POST: ask the owner for a yes
REQUEST_STATUS_PATH = "/api/approval-requests/{request_id}"  # GET: pending, approved or expired
APPROVAL_PATH = "/api/launch-approvals/{approval_id}"      # GET: the recorded owner answer
LOOPBACK = ("localhost", "127.0.0.1", "::1")
DEFAULT_TIMEOUT = 10
OPS = ("ask", "request", "approval")


class _Unreachable(Exception):
    """No HTTP answer came back, or it could not be read."""


def _base_and_token(env):
    base = str(env.get("MISSION_CONTROL_URL") or "").strip().rstrip("/")
    token = str(env.get("MC_API_TOKEN") or "").strip()
    parts = urllib.parse.urlsplit(base)
    if not (base and token and parts.hostname and (
            parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOOPBACK))):
        return None, None
    return base, token


def _timeout(env):
    try:
        value = int(env.get("CC_BOARD_TIMEOUT") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


class _SameAddress(urllib.request.HTTPRedirectHandler):
    """Command Center's token goes to Command Center only: a redirect is an answer here, and is never followed."""

    def redirect_request(self, *_):
        return None


def _urllib_request(method, url, headers, body, timeout):
    """One JSON request; (status, parsed JSON or None). Raises _Unreachable when no answer comes."""
    req = urllib.request.Request(url, data=body, headers={**headers, **host_header_for(url)}, method=method)
    try:
        with urllib.request.build_opener(_SameAddress).open(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
            status = resp.getcode()
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace") if exc.fp else ""
        status = exc.code
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise _Unreachable(type(exc).__name__) from None
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    return status, parsed


def _call(method, path, body, env, request):
    base, token = _base_and_token(env)
    if not base:
        return {"state": "unavailable",
                "line": "Command Center's address and bearer are not set on this machine."}
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    if raw is not None:
        headers["Content-Type"] = "application/json"
    try:
        status, parsed = request(method, base + path, headers, raw, _timeout(env))
    except (_Unreachable, OSError, ValueError):
        return {"state": "unreachable", "line": "Command Center could not be reached."}
    if 200 <= status < 300:
        if not isinstance(parsed, dict):
            return {"state": "unreachable", "line": "Command Center gave no readable answer."}
        return {"state": "ok", "value": {"http": status, "body": parsed}}
    if status == 404 and isinstance(parsed, dict):  # Command Center's own answer, not a page of what stands before it
        return {"state": "not_found", "http": status}
    if 400 <= status < 500:
        reason = ""
        if isinstance(parsed, dict):
            reason = str(parsed.get("detail") or parsed.get("error") or parsed.get("reason")
                         or parsed.get("message") or "")[:300]
        return {"state": "refused", "http": status, "reason": reason}
    return {"state": "unreachable", "line": "Command Center could not store or read it."}


def execute(text, environ=None, request=None):
    """Answer one message. Never raises for a Command Center problem and never prints a secret."""
    env = dict(os.environ if environ is None else environ)
    ask = request or _urllib_request
    try:
        message = json.loads(text)
    except (TypeError, ValueError):
        return {"state": "refused", "reason": "the message was not readable JSON"}
    if (not isinstance(message, dict) or message.get("op") not in OPS
            or not isinstance(message.get("args"), dict)):
        return {"state": "refused", "reason": "the message names no known approval operation"}
    op, args = message["op"], message["args"]
    if op == "ask":
        body = args.get("body")
        if not isinstance(body, dict):
            return {"state": "refused", "reason": "no approval request body was given"}
        return _call("POST", REQUEST_PATH, body, env, ask)
    field = "request_id" if op == "request" else "approval_id"
    ident = args.get(field)
    if not isinstance(ident, str) or not ident or any(ch in ident for ch in "/?#"):
        return {"state": "refused", "reason": "the id is missing or malformed"}
    quoted = urllib.parse.quote(ident, safe="")
    path = REQUEST_STATUS_PATH.format(request_id=quoted) if op == "request" else APPROVAL_PATH.format(approval_id=quoted)
    return _call("GET", path, None, env, ask)


def main():
    print(json.dumps(execute(sys.stdin.read(), os.environ), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
