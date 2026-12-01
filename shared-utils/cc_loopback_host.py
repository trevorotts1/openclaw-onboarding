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
"""
import json
import sys
from urllib.parse import urlparse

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


if __name__ == "__main__":
    if len(sys.argv) == 2:
        sys.stdout.write(loopback_host(_read(sys.argv[1])))
