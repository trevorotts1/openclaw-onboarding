#!/usr/bin/env python3
"""Print the Host header a loopback call to the Command Center must carry.

The Command Center resolves its tenant from the Host header plus the bearer
token. In production, loopback is implicit-self ONLY when MC_TENANT_REGISTRY_JSON
is empty. Once a registry exists and has no loopback entry, a loopback call
with Host 127.0.0.1 gets HTTP 403 unverified_tenant_registration before the
route runs. The fix is to send the public tenant Host on the loopback socket
(the same contract verify-tenant-readiness.py uses).

Usage: cc_loopback_host.py <path/to/.env.local>
Prints the host (netloc) to send, or prints nothing when no override is needed
(empty or unreadable registry, or the registry already registers loopback).
Always exits 0. Reads the file as data; never prints any other value.

Python callers: host_header_for(base_url) returns {"Host": <public host>} for a
loopback base URL on a box that needs it, else {}. Merge it into the request
headers. Bash callers: shared-utils/cc-loopback-host.sh.
"""
import json
import os
import sys
from urllib.parse import urlparse

# The Command Center .env.local on a Mac box and on a Docker VPS (same as mc-route.sh).
DEFAULT_ENV_PATHS = (
    os.path.join(os.path.expanduser("~"), "projects", "command-center", ".env.local"),
    "/data/projects/command-center/.env.local",
)

LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}


def _read(path):
    env = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:].lstrip()
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                env[k.strip()] = v
    except OSError:
        pass
    return env


def _hostname(key):
    return urlparse("//" + key).hostname or key


def loopback_host(env):
    raw = env.get("MC_TENANT_REGISTRY_JSON", "").strip()
    if not raw:
        return ""
    try:
        reg = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(reg, dict) or not reg:
        return ""
    if any(_hostname(k) in LOOPBACK for k in reg):
        return ""
    public = urlparse(env.get("MC_TENANT_PUBLIC_URL", "")).netloc
    if public and public in reg:
        return public
    selfs = [k for k, v in reg.items()
             if isinstance(v, dict) and v.get("kind") == "self" and _hostname(k) not in LOOPBACK]
    return selfs[0] if len(selfs) == 1 else ""


def host_header_for(base_url, env_paths=DEFAULT_ENV_PATHS):
    """{"Host": host} when base_url is loopback and the box needs it, else {}. Never raises."""
    try:
        if (urlparse(base_url or "").hostname or "") not in LOOPBACK:
            return {}
        env = next((_read(p) for p in env_paths if os.path.isfile(p)), None)
        host = loopback_host(env if env is not None else dict(os.environ))
        return {"Host": host} if host else {}
    except Exception:
        return {}


def tenant_ref(env_paths=DEFAULT_ENV_PATHS):
    """The tenant this box's Command Center serves ("self" when it has no registry), or None when unknown.

    A registry with several companies: the host this box calls with (the public origin, or the
    loopback entry registered for it) names its own tenant; then MC_TENANT_ID. Otherwise no guess."""
    env = next((_read(p) for p in env_paths if os.path.isfile(p)), None)
    if env is None and not os.environ.get("MC_TENANT_REGISTRY_JSON"):
        return None
    source = env if env is not None else os.environ
    raw = source.get("MC_TENANT_REGISTRY_JSON", "").strip()
    if not raw:
        return "self"
    try:
        registry = json.loads(raw)
    except (ValueError, AttributeError):
        return None
    if not isinstance(registry, dict):
        return None
    tenants = {v.get("tenantId") for v in registry.values()
               if isinstance(v, dict) and isinstance(v.get("tenantId"), str) and v["tenantId"].strip()}
    if len(tenants) == 1:
        return tenants.pop()
    host = loopback_host(source)
    if host:
        entry = registry.get(host) or registry.get(_hostname(host))
    else:
        entry = next((v for k, v in registry.items() if _hostname(k) in LOOPBACK), None)
    if isinstance(entry, dict) and isinstance(entry.get("tenantId"), str) and entry["tenantId"].strip():
        return entry["tenantId"]
    own = (source.get("MC_TENANT_ID") or "").strip()
    return own if own in tenants else None


def tenant_ids(env_paths=DEFAULT_ENV_PATHS):
    """Every tenantId this box's Command Center registration lists, or None when no registry is on record."""
    env = next((_read(p) for p in env_paths if os.path.isfile(p)), None)
    if env is None and not os.environ.get("MC_TENANT_REGISTRY_JSON"):
        return None
    source = env if env is not None else os.environ
    raw = source.get("MC_TENANT_REGISTRY_JSON", "").strip()
    if not raw:
        return {"self"}
    try:
        registry = json.loads(raw)
    except (ValueError, AttributeError):
        return set()
    if not isinstance(registry, dict):
        return set()
    return {v.get("tenantId") for v in registry.values()
            if isinstance(v, dict) and isinstance(v.get("tenantId"), str) and v["tenantId"].strip()}


if __name__ == "__main__":
    if len(sys.argv) == 2:
        sys.stdout.write(loopback_host(_read(sys.argv[1])))
