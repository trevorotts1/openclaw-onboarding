#!/usr/bin/env python3
"""WS25-d: the cleanup list, deep pass. DRY RUN ONLY. Prints lists; deletes nothing.

Sizes and newest-file times come from the recorded lane-scan.tsv (a full walk of every
file in every lane, 2026-12-08 7:35 PM to 8:02 PM Eastern; 191 lanes). The expensive
walk is not repeated: this script re-reads each lane's git worktrees with
git status --porcelain and rebuilds the lists from the recorded scan, so the result can
be re-derived cheaply at review time.

Eligibility (addendum Part C 25-d):
  MERGED  : every PR recorded for the lane's branch reads MERGED (evidence/25d gh dumps)
  clean   : every worktree of the lane returns no line from git status --porcelain
  idle    : newest file mtime >= 6 h before now
  today   : written at or after local 00:00 today -> excluded by name, listed
Sizes: du -sk, recorded in lane-scan.tsv. Deleting is Part D line 22 (Trevor's word).
"""
import csv
import json
import os

_DRIVE = os.path.join("/Vol", "umes", "mac mini m4", "Downloads", "git trees and automations")
import subprocess
import time

LANES = _DRIVE + "/ai-workforce-dec6-fixes/lanes"
HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(HERE, "lane-scan.tsv")
GHDIR = _DRIVE + "/dec8-fixes/lanes/WS25/evidence/25d"
TODAY = time.mktime(time.strptime(time.strftime("%Y-%m-%d") + " 00:00:00", "%Y-%m-%d %H:%M:%S"))


def repo_roots(lane):
    """A lane is not itself a git repo: its checkouts are worktree directories inside it.
    Find every directory under the lane (depth <= 4) that carries a .git file or dir."""
    base = os.path.join(LANES, lane)
    roots = []
    stack = [(base, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name in (".git", "node_modules", "__pycache__", ".venv", "venv", ".next", "dist", "build", "target"):
                            continue
                        stack.append((e.path, depth + 1))
                except OSError:
                    pass
        if depth <= 4 and (os.path.isdir(os.path.join(cur, ".git")) or os.path.isfile(os.path.join(cur, ".git"))):
            roots.append(cur)
    return roots


def git_status(lane):
    """Every checkout inside the lane counts: a worktree directory, or an independent
    clone that lives under the lane (several lanes keep 'base' clones of their own).
    git worktree list is per-clone and one clone serves many lanes, so its entries are
    filtered to this lane's own paths before they are read."""
    base = os.path.join(LANES, lane)
    wts, brs = [], []
    for root in repo_roots(lane):
        r = subprocess.run(["git", "--no-optional-locks", "-C", root, "worktree", "list", "--porcelain"],
                           capture_output=True, text=True, timeout=300)
        cur = None
        for line in r.stdout.splitlines():
            if line.startswith("worktree "):
                cur = line[9:]
            elif line.startswith("branch ") and cur is not None:
                if cur == base or cur.startswith(base + os.sep):
                    wts.append(cur)
                    brs.append(line[7:].replace("refs/heads/", ""))
        # the clone root itself is a checkout even when git lists it as its own worktree
        wts.append(root)
        rb = subprocess.run(["git", "--no-optional-locks", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
                            capture_output=True, text=True, timeout=60)
        if rb.returncode == 0 and rb.stdout.strip() and rb.stdout.strip() != "HEAD":
            brs.append(rb.stdout.strip())
    n_unt = n_mod = 0
    seen = set()
    for wt in wts:
        if wt in seen or not os.path.isdir(wt):
            continue
        seen.add(wt)
        rs = subprocess.run(["git", "--no-optional-locks", "-C", wt, "status", "--porcelain", "--untracked-files=all"],
                            capture_output=True, text=True, timeout=300)
        for l in rs.stdout.splitlines():
            if l.startswith("??"):
                n_unt += 1
            elif l.strip():
                n_mod += 1
    return sorted(seen), sorted(set(brs)), n_unt, n_mod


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
            merged.setdefault(r.get("headRefName", ""), []).append((repo, r["number"], r["state"]))

    rows = list(csv.DictReader(open(SCAN), delimiter="\t"))
    now = time.time()
    tier_a, tier_b, today, open_or_nopr = [], [], [], []
    for r in rows:
        lane = r["lane"]
        newest = int(r["newest_epoch"])
        kb = int(r["du_kb"]) if r["du_kb"] else int(int(r["app_bytes"]) / 1024)
        wts, brs, n_unt, n_mod = git_status(lane)
        prs = sorted({"%s#%s:%s" % (rp, num, st) for b in brs for (rp, num, st) in merged.get(b, [])})
        # 'main' has no PR by definition; and a local check branch whose head commit is the
        # head of a branch that does have a merged PR adds nothing unmerged. Everything else
        # with no PR record holds the lane.
        merged_heads = set()
        for b in brs:
            if merged.get(b):
                rb = subprocess.run(["git", "--no-optional-locks", "-C", os.path.join(LANES, lane), "rev-parse", b],
                                    capture_output=True, text=True, timeout=120)
                if rb.returncode == 0:
                    merged_heads.add(rb.stdout.strip())
        no_pr_branches = []
        for b in brs:
            if b in ("main", "master") or merged.get(b):
                continue
            rb = subprocess.run(["git", "--no-optional-locks", "-C", os.path.join(LANES, lane), "rev-parse", b],
                                capture_output=True, text=True, timeout=120)
            if rb.returncode == 0 and rb.stdout.strip() in merged_heads:
                continue
            no_pr_branches.append(b)
        all_merged = bool(prs) and all(p.endswith(":MERGED") for p in prs) and not no_pr_branches
        idle = (now - newest) / 3600.0
        rec = {"lane": lane, "kb": kb, "idle_h": round(idle, 1),
               "newest": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(newest)),
               "prs": prs, "untracked": n_unt, "modified": n_mod, "worktrees": len(wts),
               "no_pr_branches": no_pr_branches}
        if newest >= TODAY:
            today.append(rec)
        elif all_merged and idle >= 6 and n_unt == 0 and n_mod == 0:
            tier_a.append(rec)
        elif all_merged and idle >= 6:
            tier_b.append(rec)
        else:
            open_or_nopr.append(rec)

    def dump(title, rows_):
        print("\n== %s (%d lanes, %.2f GB)" % (title, len(rows_), sum(x["kb"] for x in rows_) / 1048576.0))
        for x in sorted(rows_, key=lambda y: -y["kb"]):
            extra = (" local-branch-no-PR: " + ",".join(x["no_pr_branches"])) if x["no_pr_branches"] else ""
            print("  %-28s %9.1f MB  idle %5.1f h  %-19s unt %-4d mod %-4d %s%s" % (
                x["lane"], x["kb"] / 1024.0, x["idle_h"], x["newest"], x["untracked"], x["modified"], ",".join(x["prs"]), extra))

    print("WS25-d CLEANUP LIST (dry run; nothing deleted). lanes read: %d" % len(rows))
    dump("LIST 1 merged + clean + idle >=6h (eligible)", tier_a)
    dump("LIST 2 merged + idle but NOT clean - HELD by the .hygiene-keep rule", tier_b)
    dump("EXCLUDED - written today", today)
    dump("NOT ELIGIBLE - a PR open, or a local branch with no PR record", open_or_nopr)
    print("\nELIGIBLE IF TREVOR SAYS GO: %.2f GB over %d lanes" % (sum(x["kb"] for x in tier_a) / 1048576.0, len(tier_a)))
    print("HELD: %.2f GB over %d lanes" % (sum(x["kb"] for x in tier_b) / 1048576.0, len(tier_b)))
    print("Deleting is Part D line 22. Nothing was deleted by this script.")


if __name__ == "__main__":
    main()
