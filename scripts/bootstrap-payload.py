#!/usr/bin/env python3
"""bootstrap-payload.py - how many characters every agent carries on start-up.

Trevor's order (Dec 8 2026, audit row A29 / P9#R49): "a new and improved zero
human company that responds faster". The audit could not measure it: what was
measured pointed the other way -- each agent's start-up carried AGENTS.md
127,829 bytes plus an IDENTITY.md of up to 389,496 bytes.

This tool answers that question with a number, per agent, on the box itself:

  * The six files OpenClaw loads into an agent's context before its first turn,
    the same six docs/COMPACT-CORE-SOP.md names and validate-core-references.py
    budgets: AGENTS.md, TOOLS.md, USER.md, MEMORY.md, SOUL.md, IDENTITY.md.
  * Their real sizes, read from each agent's own workspace, as the agent would
    load them. Characters, which is what the caps count.
  * The box's own caps, read from openclaw.json and never hardcoded:
    ``agents.defaults.bootstrapMaxChars`` per file and
    ``agents.defaults.bootstrapTotalMaxChars`` for the six together. A file past
    the per-file cap is truncated; the six past the total cap are truncated as a
    set. Both are the slow-start defect this tool makes visible.

A workspace more than one agent shares is measured ONCE and its payload reported
for each agent, so a box with 70 agents on 3 workspaces reads 3 sets of files,
not 210.

UNREAD IS NOT A PASS. A missing config, a broken config, a workspace that does
not exist, or a bootstrap file that cannot be read makes the run exit 2 and say
so. The only exit 0 is "every registered agent's payload was read and none is
over a cap".

Last line, every mode, always::

    BOOTSTRAP-PAYLOAD: agents=<n> workspaces=<n> worst=<id> worst_chars=<n> total_chars=<n> over=<n> unread=<n>

Exit: 0 clean, 1 over a cap, 2 unread or refused (nothing measured is reported
as a pass).

Usage::

    python3 scripts/bootstrap-payload.py                  # this box
    python3 scripts/bootstrap-payload.py --config PATH    # another config
    python3 scripts/bootstrap-payload.py --json           # machine-readable
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BOOTSTRAP_FILES = ("AGENTS.md", "TOOLS.md", "USER.md", "MEMORY.md", "SOUL.md", "IDENTITY.md")

# OpenClaw's own defaults when a box sets neither (install.sh writes 200000 /
# 400000). Reported as the cap with `cap_source: "default"` so a reader can tell
# a measured cap from an assumed one.
DEFAULT_PER_FILE = 200000
DEFAULT_TOTAL = 400000


class Refused(Exception):
    """A precondition failed. Nothing is reported as measured."""


def load_config(path):
    """Strict: a broken file is refused, never read as empty."""
    p = Path(os.path.expanduser(str(path)))
    if not p.is_file():
        raise Refused("openclaw.json not found at %s" % p)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise Refused("openclaw.json is unreadable: %s" % exc)
    if raw.startswith(b"\xef\xbb\xbf"):
        raise Refused("openclaw.json starts with a byte-order mark")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise Refused("openclaw.json is not strict JSON: %s" % exc)
    if not isinstance(data, dict):
        raise Refused("openclaw.json is not a JSON object")
    return data


def read_live_roster(config):
    """(id, entry) for every registered agent, both roster shapes."""
    agents = config.get("agents") if isinstance(config, dict) else None
    if not isinstance(agents, dict):
        return []
    out, seen = [], set()
    entries = agents.get("entries")
    for key, row in (entries.items() if isinstance(entries, dict) else ()):
        if isinstance(row, dict) and str(key).lower() not in seen:
            out.append((str(key), row))
            seen.add(str(key).lower())
    for row in (agents.get("list") if isinstance(agents.get("list"), list) else ()):
        if isinstance(row, dict) and row.get("id") and str(row["id"]).lower() not in seen:
            out.append((str(row["id"]), row))
            seen.add(str(row["id"]).lower())
    return out


def caps_of(config):
    """(per_file, total, source) read from this box's config; never hardcoded."""
    defaults = {}
    if isinstance(config.get("agents"), dict):
        d = config["agents"].get("defaults")
        if isinstance(d, dict):
            defaults = d
    per = defaults.get("bootstrapMaxChars")
    total = defaults.get("bootstrapTotalMaxChars")
    source = "config"
    if not isinstance(per, int) or per <= 0:
        per = DEFAULT_PER_FILE
        source = "default"
    if not isinstance(total, int) or total <= 0:
        total = DEFAULT_TOTAL
        source = "default"
    return per, total, source


def workspace_of(entry):
    if not isinstance(entry, dict):
        return None
    raw = entry.get("workspace") or entry.get("agentDir")
    if not raw:
        return None
    return Path(os.path.expanduser(str(raw)))


def measure(workspace):
    """(files, total, unread) for one workspace. Never writes, never guesses."""
    files, total, unread = {}, 0, []
    for name in BOOTSTRAP_FILES:
        path = workspace / name
        if not path.is_file():
            # Absent is a real, reportable state (a box need not carry all six),
            # and it contributes 0 to the payload. It is not unread.
            files[name] = {"present": False, "chars": 0}
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            files[name] = {"present": True, "chars": None, "unread": str(exc)}
            unread.append("%s/%s: %s" % (workspace, name, exc))
            continue
        size = len(text)
        total += size
        files[name] = {"present": True, "chars": size}
    return files, total, unread


def evaluate(config):
    per_cap, total_cap, cap_source = caps_of(config)
    live = read_live_roster(config)
    if not live:
        raise Refused("no registered agent could be read from the config")

    by_real = {}
    agents = []
    unread = []
    for agent_id, entry in live:
        ws = workspace_of(entry)
        if ws is None:
            unread.append("%s: no workspace set on its entry" % agent_id)
            agents.append({"agent": agent_id, "workspace": None, "chars": None,
                           "over_file": [], "over_total": False})
            continue
        try:
            real = ws.resolve()
        except OSError:
            real = ws
        key = str(real)
        if key not in by_real:
            if not real.is_dir():
                by_real[key] = None
                unread.append("%s: workspace does not exist: %s" % (agent_id, real))
            else:
                by_real[key] = measure(real)
        result = by_real[key]
        if result is None:
            agents.append({"agent": agent_id, "workspace": key, "chars": None,
                           "over_file": [], "over_total": False})
            continue
        files, total, ws_unread = result
        for item in ws_unread:
            if item not in unread:
                unread.append(item)
        over_file = [name for name, row in files.items()
                     if row.get("chars") is not None and row["chars"] > per_cap]
        agents.append({"agent": agent_id, "workspace": key, "chars": total,
                       "over_file": over_file, "over_total": total > total_cap,
                       "files": files})

    measured = [a for a in agents if a["chars"] is not None]
    worst = max(measured, key=lambda a: a["chars"]) if measured else None
    over = [a for a in measured if a["over_total"] or a["over_file"]]
    return {
        "agents": agents,
        "agent_count": len(agents),
        "workspace_count": len([1 for v in by_real.values() if v is not None]),
        "per_file_cap": per_cap,
        "total_cap": total_cap,
        "cap_source": cap_source,
        "worst": worst,
        "over": over,
        "unread": unread,
    }


def report(result):
    out = ["bootstrap-payload - characters every agent carries on start-up", ""]
    out.append("%-34s %10s  %s" % ("AGENT", "CHARS", "WORKSPACE"))
    for a in result["agents"]:
        if a["chars"] is None:
            out.append("%-34s %10s  %s" % (a["agent"], "UNREAD", a.get("workspace") or "-"))
            continue
        flag = ""
        if a["over_total"]:
            flag = "  <== OVER total cap (%d)" % result["total_cap"]
        if a["over_file"]:
            flag += "  <== OVER per-file cap: %s (%d)" % (", ".join(a["over_file"]),
                                                           result["per_file_cap"])
        out.append("%-34s %10d  %s%s" % (a["agent"], a["chars"],
                                         a["workspace"] or "-", flag))
    out.append("")
    out.append("caps: per-file %d, total %d (source: %s)"
               % (result["per_file_cap"], result["total_cap"], result["cap_source"]))
    if result["worst"]:
        out.append("worst: %s at %d characters"
                   % (result["worst"]["agent"], result["worst"]["chars"]))
    for item in result["unread"]:
        out.append("UNREAD: %s" % item)
    out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="characters every agent carries on start-up")
    ap.add_argument("--config", help="openclaw.json (default: this box's)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args(argv)

    config_path = a.config or os.environ.get("BOOTSTRAP_PAYLOAD_CONFIG") or (
        "/data/.openclaw/openclaw.json" if os.path.isfile("/data/.openclaw/openclaw.json")
        else os.path.expanduser("~/.openclaw/openclaw.json"))

    try:
        result = evaluate(load_config(config_path))
    except Refused as exc:
        print("BOOTSTRAP-PAYLOAD: refused reason=%s" % exc, file=sys.stderr)
        print("BOOTSTRAP-PAYLOAD: agents=0 workspaces=0 worst=- worst_chars=0 "
              "total_chars=0 over=0 unread=1")
        return 2

    if a.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(report(result))

    over = len(result["over"])
    unread = len(result["unread"])
    total = sum(x["chars"] for x in result["agents"] if x["chars"] is not None)
    print("BOOTSTRAP-PAYLOAD: agents=%d workspaces=%d worst=%s worst_chars=%d "
          "total_chars=%d over=%d unread=%d"
          % (result["agent_count"], result["workspace_count"],
             result["worst"]["agent"] if result["worst"] else "-",
             result["worst"]["chars"] if result["worst"] else 0,
             total, over, unread))
    if unread:
        return 2
    return 1 if over else 0


if __name__ == "__main__":
    sys.exit(main())
