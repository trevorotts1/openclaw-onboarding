#!/usr/bin/env python3
"""Skill 66 -> Skill 74 bridge. STDLIB ONLY. Finds the sibling kie_live_adapter.py and runs one subcommand.

The adapter is optional: absent, unreachable, slow or broken -> every function returns None and the caller
falls back to models.json. Never raises. Never prints or handles a key (the adapter resolves it itself).
Env: KIE_LIVE_ADAPTER_PATH overrides the adapter location; set it to the empty string to disable the bridge.
"""
import json
import os
import subprocess
import sys

TIMEOUT = 60  # first call may read the live catalog and two schemas (spaced 1.1 s); later calls hit the cache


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


def run(args, stdin=None, timeout=TIMEOUT):
    """-> (returncode, parsed JSON dict) or None when the adapter cannot answer."""
    path = find_adapter()
    if not path:
        return None
    try:
        p = subprocess.run([sys.executable, path] + list(args), input=stdin, capture_output=True, text=True,
                           timeout=timeout, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return p.returncode, json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def latest_family(family, current=None):
    """Newest generation of a family per Skill 74 `latest-family` -> data dict, or None."""
    args = ["latest-family", "--family", family, "--json"] + (["--current-default", current] if current else [])
    got = run(args)
    if got and got[1].get("state") == "success" and isinstance(got[1].get("data"), dict):
        return got[1]["data"]
    return None


def validate(model, input_obj):
    """Skill 74 `validate` against the live schema (registry fallback) -> result dict or None."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "input.json")
        with open(f, "w") as fh:
            json.dump(input_obj, fh)
        got = run(["validate", "--model", model, "--payload", f, "--json"])
    return got[1] if got else None

def _answer(args):
    got = run(args)
    if not got:
        return False, None
    j = got[1]
    return True, j if isinstance(j, dict) else None

def catalog_model(model):
    """Skill 74 `catalog --model ID` -> {"reachable": bool, "record": dict|None, "error": str|None}."""
    reachable, j = _answer(["catalog", "--model", model, "--json"])
    rec, err = None, None
    if reachable and j is not None:
        if j.get("state") == "success" and isinstance(j.get("data"), dict):
            rows = j["data"].get("models") or []
            rec = rows[0] if rows and isinstance(rows[0], dict) else None
        elif isinstance(j.get("error"), dict):
            err = j["error"].get("msg")
    return {"reachable": reachable, "record": rec, "error": err}

def catalog_discover(modality="image", limit=500):
    """Skill 74 `discover --modality image` rows [{model,title,provider,taskType,pricingDesc}], or None when down."""
    reachable, j = _answer(["discover", "--modality", modality, "--limit", str(limit), "--json"])
    if reachable and j is not None and j.get("state") == "success" and isinstance(j.get("data"), dict):
        rows = j["data"].get("models") or []
        return [r for r in rows if isinstance(r, dict) and r.get("model")]
    return None
