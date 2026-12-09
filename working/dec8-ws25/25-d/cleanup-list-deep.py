#!/usr/bin/env python3
"""WS25-d: the cleanup list, deep pass. DRY RUN ONLY. Prints lists; deletes nothing.

The earlier cleanup-list.py judges 'clean' by the first worktree it finds and
measures idle on immediate children only. This pass fixes both:
  - every registered worktree of a lane is checked with git status --porcelain,
  - idle is the newest mtime of ANY file under the lane.

Eligibility (addendum Part C 25-d):
  MERGED  : every PR recorded for the lane's branch reads MERGED (gh dumps, evidence/25a)
  clean   : every worktree of the lane returns no line from git status --porcelain
  idle    : newest file mtime >= 6 h before now
  today   : written at or after local 00:00 today -> excluded by name, listed
Sizes: du -sk. Deleting is Part D line 22 (Trevor's word).
"""
import json
import multiprocessing as mp
import os
import subprocess
import time

LANE = "/Volumes/mac mini m4/Downloads/git trees and automations/dec8-fixes/lanes/WS25"
JOB = "/Volumes/mac mini m4/Downloads/git trees and automations/ai-workforce-dec6-fixes"
LANES = os.path.join(JOB, "lanes")
GHDIR = "/Volumes/mac mini m4/Downloads/git trees and automations/dec8-fixes/lanes/WS25/evidence/25d"
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".next", "dist", "build", ".turbo", "coverage"}
TODAY = time.mktime(time.strptime(time.strftime("%Y-%m-%d") + " 00:00:00", "%Y-%m-%d %H:%M:%S"))


def walk_lane(name):
    p = os.path.join(LANES, name)
    mx = 0
    kb = 0
    r = subprocess.run(["du", "-sk", p], capture_output=True, text=True)
    try:
        kb = int(r.stdout.split("\t")[0])
    except (IndexError, ValueError):
        kb = 0
    stack = [p]
    while stack:
        cur = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in SKIP:
                            stack.append(e.path)
                    else:
                        t = e.stat(follow_symlinks=False).st_mtime
                        if t > mx:
                            mx = t
                except OSError:
                    pass
    wts = []
    brs = set()
    r = subprocess.run(["git", "--no-optional-locks", "-C", p, "worktree", "list", "--porcelain"],
                       capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.startswith("worktree "):
            wts.append(line[10:])
        elif line.startswith("branch "):
            brs.add(line[7:].replace("refs/heads/", ""))
    status = []
    for wt in wts:
        rs = subprocess.run(["git", "--no-optional-locks", "-C", wt, "status", "--porcelain"],
                            capture_output=True, text=True)
        status.append({"path": wt, "lines": [x for x in rs.stdout.splitlines() if x.strip()]})
    return {"lane": name, "kb": kb, "newest": int(mx), "worktrees": wts, "status": status, "branches": sorted(brs)}


def main():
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
            if br:
                merged.setdefault(br, []).append((repo, r["number"], r["state"]))

    names = sorted(n for n in os.listdir(LANES) if os.path.isdir(os.path.join(LANES, n)))
    with mp.Pool(8) as pool:
        rows = pool.map(walk_lane, names, chunksize=1)

    now = time.time()
    tier_a, tier_b, excluded_today, open_or_nopr = [], [], [], []
    for r in rows:
        if r["newest"] >= TODAY:
            excluded_today.append(r)
            continue
        prs = []
        for b in r["branches"]:
            for (repo, num, state) in merged.get(b, []):
                prs.append((repo, num, state, b))
        merged_all = bool(prs) and all(p[2] == "MERGED" for p in prs)
        dirty = any(s["lines"] for s in r["status"])
        idle = (now - r["newest"]) / 3600.0
        rec = {"lane": r["lane"], "kb": r["kb"], "idle_h": round(idle, 1),
               "newest": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(r["newest"])),
               "prs": sorted({"%s#%s:%s" % (p[0], p[1], p[2]) for p in prs}),
               "dirty": dirty, "untracked": sum(1 for s in r["status"] for l in s["lines"] if l.startswith("??")),
               "modified": sum(1 for s in r["status"] for l in s["lines"] if not l.startswith("??"))}
        if merged_all and idle >= 6 and not dirty:
            tier_a.append(rec)
        elif merged_all and idle >= 6:
            tier_b.append(rec)
        else:
            open_or_nopr.append(rec)

    def dump(title, rows_):
        print("\n== %s (%d lanes, %.2f GB)" % (title, len(rows_), sum(x["kb"] for x in rows_) / 1048576.0))
        for x in sorted(rows_, key=lambda y: -y["kb"]):
            print("  %-28s %9.1f MB  idle %5.1f h  %s  %s" % (
                x["lane"], x["kb"] / 1024.0, x["idle_h"], x["newest"], ",".join(x["prs"])))

    print("WS25-d CLEANUP LIST (dry run; nothing deleted). lanes read: %d" % len(rows))
    dump("LIST 1 merged + clean + idle >=6h (eligible)", tier_a)
    dump("LIST 2 merged + idle but NOT clean - HELD by the .hygiene-keep rule", tier_b)
    dump("EXCLUDED - written today", excluded_today)
    print("\nELIGIBLE IF TREVOR SAYS GO: %.2f GB" % (sum(x["kb"] for x in tier_a) / 1048576.0))
    print("HELD: %.2f GB" % (sum(x["kb"] for x in tier_b) / 1048576.0))
    print("Deleting is Part D line 22. Nothing was deleted by this script.")


if __name__ == "__main__":
    main()
