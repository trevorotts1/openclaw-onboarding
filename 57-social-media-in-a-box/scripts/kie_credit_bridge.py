#!/usr/bin/env python3
"""Skill 57 -> Skill 74 bridge. STDLIB ONLY. Finds the sibling kie_live_adapter.py and runs one subcommand.

The adapter is optional: absent, unreachable, slow or broken -> every function returns None and the caller
fails closed (the Kie credit balance then cannot be confirmed). Never raises. Never prints or stores the key;
the resolved client key is passed in the child environment only.
Named apart from the adapter_bridge.py of Skills 35 and 66-68, so one Python process can hold both.
Env: KIE_LIVE_ADAPTER_PATH overrides the adapter location; set it to the empty string to disable the bridge.
"""
import json
import os
import subprocess
import sys

TIMEOUT = 60  # first call may read the live catalog (spaced 1.1 s); later calls hit the cache

def find_adapter():
    env = os.environ.get("KIE_LIVE_ADAPTER_PATH")
    if env is not None:
        return env if env and os.path.isfile(env) else None
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [os.path.abspath(os.path.join(here, "..", "..")), os.path.join(os.path.expanduser("~"), ".openclaw", "skills"),
             "/data/.openclaw/skills"]
    for r in roots:
        for name in ("74-kie-live-adapter", "kie-live-adapter"):
            p = os.path.join(r, name, "scripts", "kie_live_adapter.py")
            if os.path.isfile(p):
                return p
    return None

def run(args, key=None, timeout=TIMEOUT):
    """-> (returncode, parsed JSON dict) or None when the adapter cannot answer."""
    path = find_adapter()
    if not path:
        return None
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    if key:
        env["KIE_API_KEY"] = key
    try:
        p = subprocess.run([sys.executable, path] + list(args), capture_output=True, text=True,
                           timeout=timeout, env=env)
        return p.returncode, json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

def credits(key=None):
    """Skill 74 `credits` (GET /api/v1/chat/credit with the body code checked by the adapter) -> result dict or None."""
    got = run(["credits", "--json"], key=key)
    return got[1] if got and isinstance(got[1], dict) else None
