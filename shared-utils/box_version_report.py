#!/usr/bin/env python3
"""box_version_report.py — say which version a box is actually on.

Order O10 ("The box says which version it is on"). The live skills dir
carries `<skills-dir>/.onboarding-version` — the only artifact a completed
update certifies. Everything else is a copy a past install left behind:

  <openclaw root>/version                                <- O10 evidence
  <openclaw root>/onboarding/version                     <- September copy
  <openclaw root>/onboarding/.onboarding-version         <- older still
  $HOME/Downloads/openclaw-master-files/.onboarding-version
  updater copies: onboarding/, fleet-refresh/onboarding/,
                  scripts/, skills/scripts/

The updater deliberately does not restamp a tree it does not refresh
(update-skills.sh, Bug E note), so those copies stay honestly stale and
nobody is told about them. This tool only reports — it never writes:
no stamp is touched, nothing is renamed, nothing is deleted.

A stale copy is REPORTED when its version (or, when the updater copy
carries no parseable version constant, its mtime) is older than the
live stamp, or when two non-stale sources disagree.

Exit codes: 0 = box version is consistent (or no stamps at all);
8 = stale copies reported. Other failures print a reason and exit 1.
"""
from __future__ import annotations

import argparse
import os
import re
import sys

VER_RE = re.compile(r"v?\d+\.\d+\.\d+")
UPDATER_VER_RE = re.compile(rb'^ONBOARDING_VERSION="?v?(\d+\.\d+\.\d+)"?', re.M)


def read_version(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            txt = fh.read().strip()
    except OSError:
        return None
    m = VER_RE.search(txt)
    return ("v" + m.group(0).lstrip("v")) if m else None


def updater_version(path: str) -> str | None:
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 20)
    except OSError:
        return None
    m = UPDATER_VER_RE.search(head)
    return ("v" + m.group(1).decode()) if m else None


def mtime(path: str) -> int | None:
    try:
        return int(os.stat(path).st_mtime)
    except OSError:
        return None


def candidates(root: str, skills: str, home: str) -> list[dict]:
    """Ordered (name, path) candidates. First existing is the live stamp."""
    specs = [
        ("live-skills-stamp", os.path.join(skills, ".onboarding-version")),
        ("root-version", os.path.join(root, "version")),
        ("onboarding-copy-version", os.path.join(root, "onboarding", "version")),
        ("onboarding-copy-stamp", os.path.join(root, "onboarding", ".onboarding-version")),
        ("master-files-stamp", os.path.join(home, "Downloads", "openclaw-master-files",
                                             ".onboarding-version")),
    ]
    out = []
    for name, path in specs:
        if os.path.exists(path):
            out.append({"name": name, "path": path, "version": read_version(path),
                        "mtime": mtime(path)})
    updaters = [
        ("updater-onboarding-copy", os.path.join(root, "onboarding", "update-skills.sh")),
        ("updater-fleet-refresh", os.path.join(root, "fleet-refresh", "onboarding",
                                                "update-skills.sh")),
        ("updater-scripts", os.path.join(root, "scripts", "update-skills.sh")),
        ("updater-skills-scripts", os.path.join(skills, "scripts", "update-skills.sh")),
    ]
    for name, path in updaters:
        if os.path.exists(path):
            out.append({"name": name, "path": path, "version": updater_version(path),
                        "mtime": mtime(path)})
    return out


def _vtuple(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.lstrip("v").split("."))


def classify(entry: dict, live_version: str | None, live_mtime: int | None) -> str:
    """-> 'ok' | 'STALE' (older than live) | 'MISMATCH' (differs, not older)."""
    ver, live = entry.get("version"), live_version
    if ver and live:
        if ver == live:
            return "ok"
        return "STALE" if _vtuple(ver) < _vtuple(live) else "MISMATCH"
    # No version constant: fall back to mtime. Same age is not stale.
    if entry.get("mtime") is not None and live_mtime is not None:
        if entry["mtime"] < live_mtime:
            return "STALE"
    return "ok"


def report(root: str, skills: str) -> tuple[list[dict], list[dict]]:
    cands = candidates(root, skills, os.path.expanduser("~"))
    live = next((c for c in cands if c["name"] == "live-skills-stamp"), None)
    stale = []
    if live:
        for c in cands:
            if c is live:
                continue
            c["state"] = classify(c, live["version"], live.get("mtime"))
            if c["state"] != "ok":
                stale.append(c)
    return cands, stale


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--openclaw-root", default=None,
                    help="box openclaw root (default: /data/.openclaw if present, else ~/.openclaw)")
    ap.add_argument("--skills-dir", default=None,
                    help="skills dir (default: <root>/skills)")
    args = ap.parse_args(argv)

    root = args.openclaw_root or ("/data/.openclaw" if os.path.isdir("/data/.openclaw")
                                  else os.path.expanduser("~/.openclaw"))
    skills = args.skills_dir or os.path.join(root, "skills")
    cands, stale = report(root, skills)

    live = next((c for c in cands if c["name"] == "live-skills-stamp"), None)
    if live is None:
        print("BOX-VERSION: no-stamps (no live .onboarding-version found)")
        return 0
    print(f"BOX-VERSION: live={live['version']} ({live['path']})")
    for c in cands:
        if c is live:
            continue
        print(f"  {c.get('state', 'ok')}: {c['name']}={c['version']} ({c['path']})")
    if stale:
        print(f"BOX-VERSION: STALE-COPIES={len(stale)} (report only; nothing was changed)")
        return 8
    print("BOX-VERSION: consistent (no stale copies)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
