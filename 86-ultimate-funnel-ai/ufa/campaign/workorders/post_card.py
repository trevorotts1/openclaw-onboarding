#!/usr/bin/env python3
"""K06's board poster: the one child process that posts a work order to Command Center.

Run by `WorkOrders` through the host's `run_child`, with Command Center's address
(`MISSION_CONTROL_URL`) and bearer (`MC_API_TOKEN`) named as settings, plus the optional
`WEBHOOK_SECRET` / `CC_WEBHOOK_SECRET`, `FUNNEL_BOARD_DISABLED` and `CC_BOARD_TIMEOUT`.

stdin is one JSON message from `WorkOrders`: the run, campaign row, stage, department, job, title,
description, idempotency key and source. stdout is one JSON line: {"state": "posted", "card_id": ...}
or {"state": "disabled" | "absent" | "unreachable" | "waiting" | "refused", "line": ...}.

The work order is tucked under its stage card. The child finds that card the way the board page
finds it: `GET /api/tasks?campaign_id=ufa-<run id>` lists the campaign's `funnel-campaign` cards,
and the stage card is the one whose stage slug or title (Plan, Ads, Pictures, Pages, Follow-up and
tracking) is this stage. Its id is the ingest payload's `parent_task_id`. When the stage card is
not on the board yet, nothing is posted: the job stays queued and a later call tries again.

Standard library only. No requester address is ever sent and no secret value is ever printed.
"""
from __future__ import annotations

import hashlib
import hmac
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

DEFAULT_TIMEOUT = 8
SOURCE = "funnel-work-order"
STAGE_TITLES = {"plan": "Plan", "ads": "Ads", "pictures": "Pictures", "pages": "Pages",
                "follow-up": "Follow-up and tracking"}
OFF_WORDS = ("1", "true", "yes", "on")
MESSAGE_FIELDS = ("run_id", "campaign_id", "stage", "department", "title", "description", "idempotency_key")


class BoardUnreachable(Exception):
    """Command Center could not be reached, or the child could not talk to it."""


def _auth_headers(token, secret="", raw=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if secret and raw is not None:
        headers["x-webhook-signature"] = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return headers


class _SameAddress(urllib.request.HTTPRedirectHandler):
    """Command Center's token goes to Command Center only: a redirect is an answer here, and is never followed."""

    def redirect_request(self, *_):
        return None


def _urllib_request(method, url, headers, body, timeout):
    """One JSON request; raises BoardUnreachable when no HTTP answer comes back."""
    req = urllib.request.Request(url, data=body, headers={**headers, **host_header_for(url)}, method=method)
    try:
        with urllib.request.build_opener(_SameAddress).open(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
            status = resp.getcode()
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace") if exc.fp else ""
        status = exc.code
    except (urllib.error.URLError, OSError) as exc:
        raise BoardUnreachable(str(exc)) from None
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    return status, parsed


def _is_off(environ):
    return str(environ.get("FUNNEL_BOARD_DISABLED", "")).strip().lower() in OFF_WORDS


def _timeout(environ):
    try:
        value = int(environ.get("CC_BOARD_TIMEOUT") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return value if value > 0 else DEFAULT_TIMEOUT


def find_stage_card(tasks, stage, title=None):
    """The funnel-campaign stage card for `stage` among the campaign's tasks, or None."""
    wanted = str(title or STAGE_TITLES.get(stage, "")).strip().lower()
    found = []
    for task in tasks if isinstance(tasks, list) else ():
        if not isinstance(task, dict) or not task.get("id") or task.get("parent_task_id"):
            continue
        if str(task.get("source") or "").strip().lower() != "funnel-campaign":
            continue
        slug = str(task.get("stage_slug") or "").strip().lower()
        name = str(task.get("title") or "").strip().lower()
        if slug == stage or (wanted and name == wanted):
            found.append(task)
    found.sort(key=lambda task: str(task["id"]))
    return found[0] if found else None


def build_ingest_payload(message, parent_id):
    """The POST /api/tasks/ingest body: department named, stage card as parent, no requester address."""
    return {
        "title": message["title"],
        "description": message["description"],
        "source": message.get("source") or SOURCE,
        "department_slug": message["department"],
        "parent_task_id": parent_id,
        "idempotency_key": message["idempotency_key"],
    }


def execute(text, environ=None, request=None):
    """Answer one work-order message. Never raises for a board problem."""
    env = dict(os.environ if environ is None else environ)
    ask = request or _urllib_request
    if _is_off(env):
        return {"state": "disabled", "line": "The board is switched off."}
    base = str(env.get("MISSION_CONTROL_URL") or "").strip().rstrip("/")
    if not base:
        return {"state": "absent", "line": "Command Center is not set up on this machine."}
    try:
        message = json.loads(text)
    except (TypeError, ValueError):
        return {"state": "refused", "line": "The work order could not be read."}
    if not isinstance(message, dict) or not all(isinstance(message.get(key), str) and message.get(key)
                                                for key in MESSAGE_FIELDS):
        return {"state": "refused", "line": "The work order is missing a field."}
    token = str(env.get("MC_API_TOKEN") or "").strip()
    secret = str(env.get("WEBHOOK_SECRET") or env.get("CC_WEBHOOK_SECRET") or "").strip()
    timeout = _timeout(env)
    campaign = urllib.parse.quote(message["campaign_id"], safe="")
    try:
        status, body = ask("GET", f"{base}/api/tasks?campaign_id={campaign}", _auth_headers(token), None, timeout)
    except (BoardUnreachable, OSError):
        return {"state": "unreachable", "line": "Command Center could not be reached."}
    if not 200 <= status < 300:
        state = "refused" if 400 <= status < 500 else "unreachable"
        return {"state": state, "line": "Command Center did not list the campaign's cards."}
    tasks = body if isinstance(body, list) else body.get("tasks") if isinstance(body, dict) else None
    if not isinstance(tasks, list):
        return {"state": "unreachable", "line": "Command Center's card list could not be read."}
    parent = find_stage_card(tasks, message["stage"], message.get("stage_title"))
    if parent is None:
        return {"state": "waiting", "line": "The stage card is not on the board yet."}
    payload = build_ingest_payload(message, parent["id"])
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    headers = _auth_headers(token, secret, raw)
    headers["Content-Type"] = "application/json"
    try:
        status, body = ask("POST", f"{base}/api/tasks/ingest", headers, raw, timeout)
    except (BoardUnreachable, OSError):
        return {"state": "unreachable", "line": "Command Center could not be reached."}
    if status in (200, 201) and isinstance(body, dict) and isinstance(body.get("task_id"), str) and body["task_id"]:
        return {"state": "posted", "card_id": body["task_id"]}
    if 200 <= status < 500:
        return {"state": "refused", "line": "Command Center refused this work order."}
    return {"state": "unreachable", "line": "Command Center could not store this work order."}


def main():
    answer = execute(sys.stdin.read(), os.environ)
    print(json.dumps(answer, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
