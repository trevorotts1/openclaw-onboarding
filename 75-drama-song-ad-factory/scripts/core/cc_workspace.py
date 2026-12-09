"""cc_workspace.py — the box's own Command Center workspace for Skill 75.

G12 / ROW-G3: Skill 75's approval card path used to run only when an operator
hand-set ``CC_WORKSPACE``. It is not set on any box, so every approval ask
skipped its card and a reply of "YES" to a paused card answered "nothing is
waiting". This module answers the one question that gate was standing in for:
which workspace does THIS box's Command Center report for Skill 75?

Rules (spec WS15-b):
  * an explicit ``CC_WORKSPACE`` always wins; this module is only consulted
    when it is empty;
  * the value is never written to a settings file, an env file or a receipt;
  * no Command Center, no answer: the caller behaves exactly as today (chat
    only, card skipped, no error);
  * stdlib only, short timeout, never raises.

WS16's shared ``shared-utils/cc_paths.py`` is not on main yet, so this carries
the same discovery rule locally (spec Part 3.0's file-collision note): read the
``dir=`` line of ``<root>/skills/.command-center-state`` only to notice a box
that hosts a Command Center, and talk to the same base URL ``cc_sync`` will use
(CC_BASE_URL, then COMMAND_CENTER_URL, then MISSION_CONTROL_URL, then
http://127.0.0.1:<CC_PORT or 4000>).

The workspace is chosen by the Skill 75 department, not by guessing: the
adapter files every campaign under ``department="video"`` (media_campaign_adapter),
so the workspace whose slug is ``video`` is the one; failing that, the one whose
slug or name carries "drama". Anything else is "no answer", never a guess.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

TIMEOUT = 3
SKILL75_DEPARTMENT = "video"

def _base_url():
    default_url = "http://127.0.0.1:%s" % (os.environ.get("CC_PORT") or "4000")
    return (os.environ.get("CC_BASE_URL")
            or os.environ.get("COMMAND_CENTER_URL")
            or os.environ.get("MISSION_CONTROL_URL")
            or default_url).rstrip("/")

def _get(path):
    """One read-only GET with the same bearer cc_sync sends; None on any failure."""
    token = os.environ.get("MC_API_TOKEN", "")
    req = urllib.request.Request(_base_url() + path, method="GET")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except (urllib.error.URLError, OSError, ValueError):
        return None

def workspaces():
    """The Command Center's workspace rows, or None when it cannot be reached."""
    data = _get("/api/workspaces")
    if isinstance(data, list):
        return [w for w in data if isinstance(w, dict)]
    if isinstance(data, dict) and isinstance(data.get("workspaces"), list):
        return [w for w in data["workspaces"] if isinstance(w, dict)]
    return None

def pick(rows):
    """The Skill 75 workspace id from the board's own rows, or '' (never a guess)."""
    rows = rows or []
    for w in rows:
        if str(w.get("slug") or "").strip().lower() == SKILL75_DEPARTMENT:
            return str(w.get("id") or w.get("slug") or "").strip()
    for w in rows:
        hay = (str(w.get("slug") or "") + " " + str(w.get("name") or "")).lower()
        if "drama" in hay:
            return str(w.get("id") or w.get("slug") or "").strip()
    return ""

def resolve_workspace():
    """The workspace the card path should bind: env first, then the board, else ''."""
    explicit = (os.environ.get("CC_WORKSPACE") or "").strip()
    if explicit:
        return explicit
    return pick(workspaces())

def command_center_present():
    """True when this box answers as a Command Center at the cc_sync base URL."""
    return workspaces() is not None
