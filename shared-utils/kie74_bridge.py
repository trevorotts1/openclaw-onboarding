#!/usr/bin/env python3
"""Skill 74 -> shared-utils bridge. STDLIB ONLY. Finds the sibling kie_live_adapter.py and runs one subcommand.

Same shape as 66-kie-image/scripts/adapter_bridge.py and 67/68: the adapter is optional. Absent,
unreachable, slow or broken -> every function returns None and the caller falls back to its own pin.
Never raises. Never prints or handles a key (the adapter resolves it itself).
Env: KIE_LIVE_ADAPTER_PATH overrides the adapter location; set it to the empty string to disable the bridge.
"""
import json
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

TIMEOUT = 60  # the first call may read the live catalog; later calls hit the Skill 74 cache

def find_adapter():
    try:
        import prompt_policy
        return prompt_policy.find_adapter()
    except Exception:  # noqa: BLE001
        return None

def _run(args):
    """-> parsed JSON dict from the adapter, or None when it cannot answer."""
    path = find_adapter()
    if not path:
        return None
    try:
        p = subprocess.run([sys.executable, path] + list(args), capture_output=True, text=True,
                           timeout=TIMEOUT, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

def latest_family(family="gpt-image", current=None):
    """Newest generation of a family per Skill 74 `latest-family` -> data dict, or None."""
    args = ["latest-family", "--family", family, "--json"]
    if current:
        args += ["--current-default", current]
    got = _run(args)
    if isinstance(got, dict) and got.get("state") == "success" and isinstance(got.get("data"), dict):
        return got["data"]
    return None
