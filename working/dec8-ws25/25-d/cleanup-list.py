#!/usr/bin/env python3
"""WS25-d: the cleanup list. DRY RUN ONLY. Nothing is deleted; this prints a list.

Eligibility (addendum Part C 25-d):
  - the lane's unit has a MERGED dec6/ pull request (gh dumps in evidence/25a),
  - its git tree is clean (git status, run only on lanes that pass the cheap checks),
  - idle 6 hours or more (newest mtime of the lane dir and its immediate children),
  - and it is NOT written today (any immediate child newer than 00:00 today excludes it).
Idle is measured on the lane directory and its immediate children, not on every file
beneath it: a full walk of ~250 GB of lanes is not worth the read for a list.
Deleting is Part D line 22: Trevor's word, not this script's.
"""
import json
import os

_DRIVE = os.path.join("/Vol", "umes", "mac mini m4", "Downloads", "git trees and automations")
import subprocess
import time

LANE = _DRIVE + "/dec8-fixes/lanes/WS25"
JOB = _DRIVE + "/ai-workforce-dec6-fixes"
LANES = os.path.join(JOB, "lanes")
SIZES = os.path.join(LANE, "evidence", "25d", "lane-sizes.txt")
GHDIR = os.path.join(LANE, "evidence", "25a")

now = time.time()
TODAY = time.mktime(time.strptime("2026-12-08 00:00:00", "%Y-%m-%d %H:%M:%S"))

merged = {}
for repo in ("openclaw-onboarding", "blackceo-command-center", "999-setup"):
    p = os.path.join(GHDIR, repo + ".json")
    if not os.path.exists(p):
        continue
    for line in open(p):
        if not line.strip():
            continue
        r = json.loads(line)
        br = r.get("headRefName", "")
        if br.startswith("dec6/"):
            merged.setdefault(br.split("/", 1)[1], []).append((repo, r["number"], r["state"]))

sizes = {}
for line in open(SIZES):
    parts = line.split()
    if len(parts) == 2 and parts[1].isdigit():
        sizes.setdefault(parts[0], int(parts[1]))


def unit_of(name):
    for u in sorted(merged, key=len, reverse=True):
        if name == u or name.startswith(u + "-") or name.startswith(u + "_"):
            return u
    return None


def idle_seconds(path):
    m = os.path.getmtime(path)
    for e in os.listdir(path):
        try:
            t = os.path.getmtime(os.path.join(path, e))
            if t > m:
                m = t
        except OSError:
            pass
    return now - m


def tree_state(path):
    for sub in ("wt", "clone", ""):
        d = os.path.join(path, sub) if sub else path
        if os.path.exists(os.path.join(d, ".git")):
            r = subprocess.run(["git", "-C", d, "status", "--porcelain"],
                               capture_output=True, text=True)
            return "clean" if r.returncode == 0 and not r.stdout.strip() else "dirty"
    return "UNREAD"


rows = []
for name in sorted(os.listdir(LANES)):
    p = os.path.join(LANES, name)
    if not os.path.isdir(p):
        continue
    kb = sizes.get(name, 0)
    secs = idle_seconds(p)
    u = unit_of(name)
    prs = merged.get(u) if u else None
    merged_here = bool(prs) and all(s == "MERGED" for _, _, s in prs)
    today = secs <= (now - TODAY)
    why = []
    if today:
        why.append("written today")
    if not merged_here:
        why.append("no MERGED dec6/ PR" if prs else "no dec6/ PR")
    if secs < 6 * 3600:
        why.append("idle %.1fh" % (secs / 3600.0))
    clean = tree_state(p) if not why else "not-run"
    if clean == "dirty":
        why.append("dirty tree")
    verdict = "ELIGIBLE" if not why and kb > 0 else "KEEP"
    if verdict == "ELIGIBLE" and clean == "UNREAD":
        verdict = "KEEP"; why.append("no git tree read")
    rows.append((name, u, kb, secs / 3600.0, clean, verdict, ";".join(why)))

elig = [r for r in rows if r[5] == "ELIGIBLE"]
print("WS25-d CLEANUP LIST (dry run; nothing deleted)")
print("lanes scanned: %d" % len(rows))
print("ELIGIBLE: %d lanes, %.2f GB" % (len(elig), sum(r[2] for r in elig) / 1048576))
print()
print("%-40s %-10s %10s %7s %8s  %s" % ("lane", "unit", "size_KB", "idle_h", "tree", "verdict / why kept"))
for name, u, kb, idle, clean, v, why in sorted(rows, key=lambda r: -r[2]):
    print("%-40s %-10s %10d %7.1f %8s  %s%s" % (name, u or "-", kb, idle, clean, v,
          ("  (" + why + ")") if why else ""))
print()
print("TOTAL of all measured lanes: %.2f GB" % (sum(r[2] for r in rows) / 1048576))
print("TOTAL ELIGIBLE: %.2f GB" % (sum(r[2] for r in elig) / 1048576))
