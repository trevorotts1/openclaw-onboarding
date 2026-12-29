#!/usr/bin/env python3
"""Skill 62 -> Skill 74 bridge. STDLIB ONLY. Finds the sibling kie_live_adapter.py and reads its one model list.

Same shape as 66-kie-image/scripts/adapter_bridge.py and 67/68: the adapter is optional. Absent,
unreachable or broken -> registry_models() returns None and ModelRegistry keeps its local pins.
Never raises. Never prints or handles a key.
Env: KIE_LIVE_ADAPTER_PATH overrides the adapter location (script path); set it to the empty string to disable.
"""
import json
import os
import subprocess
import sys

TIMEOUT = 60  # first call may read the live catalog; later calls hit the Skill 74 cache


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


def run(args, timeout=TIMEOUT):
    """-> (returncode, parsed JSON dict) or None when the adapter cannot answer."""
    path = find_adapter()
    if not path:
        return None
    try:
        p = subprocess.run([sys.executable, path] + list(args), capture_output=True, text=True,
                           timeout=timeout, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        return p.returncode, json.loads(p.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def registry_path():
    """Skill 74's one model list, resolved the same way the adapter resolves it."""
    env = os.environ.get("KIE_LIVE_REGISTRY")
    if env:
        return env if os.path.isfile(env) else None
    path = find_adapter()
    if not path:
        return None
    p = os.path.join(os.path.dirname(os.path.abspath(path)), "..", "references", "kie-model-registry.json")
    return p if os.path.isfile(p) else None


def registry_models():
    """Rows of 74-kie-live-adapter/references/kie-model-registry.json -> list, or None when absent/broken."""
    p = registry_path()
    if not p:
        return None
    try:
        with open(p, "r", encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return None
    rows = d.get("models") if isinstance(d, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    ids = [row.get("id") if isinstance(row, dict) else None for row in rows]
    if not all(isinstance(model_id, str) and model_id.strip() for model_id in ids) or len(set(ids)) != len(ids):
        return None
    return rows


def catalog_model(model):
    """Skill 74 `catalog --model ID` -> {"reachable": bool, "record": dict|None, "error": str|None}."""
    got = run(["catalog", "--model", model, "--json"])
    rec, err, reachable = None, None, got is not None
    if got and isinstance(got[1], dict):
        j = got[1]
        if j.get("state") == "success" and isinstance(j.get("data"), dict):
            rows = j["data"].get("models") or []
            rec = rows[0] if rows and isinstance(rows[0], dict) else None
        elif isinstance(j.get("error"), dict):
            err = j["error"].get("msg")
    return {"reachable": reachable, "record": rec, "error": err}


def price(model):
    """Skill 74 `price --model ID --json` -> result dict or None."""
    got = run(["price", "--model", model, "--json"])
    return got[1] if got and isinstance(got[1], dict) else None
