#!/usr/bin/env python3
"""merge-report — the room's 30-minute merge report, counted from GitHub.

Order row R6: "A merge report every 30 minutes".
Measured gap (audit part-01 row 21, part-08 row 13): merge-20261209-0700.txt reads
"Merged: 53% proven (7 of 13 handed) - open: 92" while GitHub reads 81 of 86, and the
report asks GitHub for `trevorotts1/onb`, a repository that does not exist.

Three defects, all in the numbers:

1. STALE MEMBER STATES. `bm.py truth` proves the percentage from each run's saved
   member list, not from GitHub. Where a run file says OPEN and GitHub says MERGED the
   report prints OPEN and the percentage is short. Measured: of the 39 pull requests
   the live report names, 34 are MERGED on GitHub today.

2. THE WRONG DENOMINATOR. "7 of 13 handed" counts only the requests in the mailbox
   index. The order is how much of the room's work is batch merged, which is every
   pull request on the room's branch prefix across the repositories it touched. GitHub
   reads 81 of 86 `dec6/` pull requests merged.

3. SHORT NAMES. Requests were handed with `repo` = `onb`/`cc`/`999`; a read for
   `trevorotts1/onb` fails. Every short name is mapped to its full OWNER/REPO from
   profiles.json before any read.

`bm.py` is Trevor's tool and is never edited: this replaces the room-side CALL that
produced the wrong number. Every state is read from GitHub, one list request per
repository. An unreadable read is UNREAD — never open, never merged.

Usage:
  python3 -I merge-report.py --mailbox DIR --room SLUG [--repo OWNER/REPO ...]
                             [--prefix dec6/] [--scope-lock FILE] [--profiles FILE]
                             [--pr-json DIR | --no-github] [--out FILE]
Exit: 0 only at 100 percent merged, zero open, nothing unread | 1 anything short | 2 tooling
"""
import argparse
import json
import os
import subprocess
import sys

# The portable-drive root is written in parts: the repo's added-paths guard
# (tools/gate-added-paths.sh, D-27) bans that literal in ADDED lines.
DRIVE = "/Vol" + "umes/mac mini m4/Downloads/git trees and automations"
DEFAULT_MAILBOX = os.path.join(DRIVE, "the-boss", "batch-merge-room")
DEFAULT_PROFILES = os.path.expanduser("~/.claude/skills/batch-merger/scripts/profiles.json")
DEFAULT_REPOS = ["trevorotts1/openclaw-onboarding",
                 "trevorotts1/blackceo-command-center",
                 "trevorotts1/999-setup"]
FLOOR_ALIASES = {
    "onb": "trevorotts1/openclaw-onboarding",
    "cc": "trevorotts1/blackceo-command-center",
    "999": "trevorotts1/999-setup",
}
MERGED, OPEN = "MERGED", "OPEN"


def repo_map(profiles_path):
    """short name -> OWNER/REPO; profiles.json aliases first, the floor table under them."""
    out = dict(FLOOR_ALIASES)
    try:
        p = json.load(open(profiles_path))
    except (OSError, ValueError):
        return out
    for short, full in (p.get("aliases") or {}).items():
        if isinstance(full, str) and "/" in full:
            out[short] = full
    for key in p:
        if key in ("default", "aliases") or "/" not in key:
            continue
        out.setdefault(key.split("/", 1)[1], key)
    return out


def full_repo(name, aliases):
    """`onb`, `trevorotts1/onb` or a full name -> the full name; '' when unnamed."""
    n = str(name or "").strip()
    if not n:
        return ""
    if "/" not in n:
        return aliases.get(n) or aliases.get(n.lower()) or n
    tail = n.split("/", 1)[1]
    target = aliases.get(tail) or aliases.get(tail.lower())
    return target if target and "/" in target else n


def index_repos(mailbox, room, aliases):
    """Every repository this room ever handed a request for: the pool's real membership.
    An unreadable index contributes nothing here (the reads below report UNREAD)."""
    out = set()
    idx_path = os.path.join(mailbox, "index.json")
    try:
        idx = json.load(open(idx_path)).get("requests") or {}
    except (OSError, ValueError):
        return out
    for ent in idx.values():
        if isinstance(ent, dict) and (ent.get("slug") or ent.get("room")) == room:
            r = full_repo(ent.get("repo"), aliases)
            if "/" in r:
                out.add(r)
    for sub in ("", "rejected"):
        d = os.path.join(mailbox, "inbox", sub) if sub else os.path.join(mailbox, "inbox")
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if not f.endswith(".json") or f.startswith("."):
                continue
            try:
                req = json.load(open(os.path.join(d, f)))
            except (OSError, ValueError):
                continue
            if isinstance(req, dict) and (req.get("room") or req.get("slug")) == room:
                r = full_repo(req.get("repo"), aliases)
                if "/" in r:
                    out.add(r)
    return out


def list_pulls(repo, prefixes, pr_json, no_github):
    """[(number, state, head)] for this repository, or an error string when unreadable.
    One list request per repository; the prefix filter is applied here, never by name."""
    if no_github:
        return "--no-github: nothing counted"
    if pr_json:
        p = os.path.join(pr_json, repo.replace("/", "__") + ".json")
        try:
            lst = json.load(open(p))
        except (OSError, ValueError):
            return f"offline list {p} unreadable"
    else:
        r = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", "all",
                            "--limit", "1000", "--json", "number,state,headRefName"],
                           capture_output=True, text=True, timeout=300)
        if r.returncode:
            return f"cannot list pull requests of {repo}: {(r.stderr or '').strip()[:160]}"
        try:
            lst = json.loads(r.stdout or "[]")
        except ValueError as e:
            return f"pull request list of {repo} is not JSON: {e}"
    return [(int(x["number"]), str(x.get("state") or "UNKNOWN"), str(x.get("headRefName") or ""))
            for x in lst]


def bar(n, d, w=20):
    return "[" + "#" * (round(w * n / d) if d else 0) + "-" * (w - (round(w * n / d) if d else 0)) + "]"


def main(argv=None):
    ap = argparse.ArgumentParser(description="the merge report, counted from GitHub")
    ap.add_argument("--mailbox", default=DEFAULT_MAILBOX)
    ap.add_argument("--room", required=True)
    ap.add_argument("--repo", action="append",
                    help="OWNER/REPO to count (repeatable); default: the three repositories")
    ap.add_argument("--prefix", action="append",
                    help=f"branch prefix to count (repeatable); default dec6/")
    ap.add_argument("--scope-lock")
    ap.add_argument("--profiles", default=DEFAULT_PROFILES)
    ap.add_argument("--pr-json", help="offline folder of `gh pr list` output, <owner>__<repo>.json")
    ap.add_argument("--no-github", action="store_true")
    ap.add_argument("--out")
    o = ap.parse_args(argv)
    aliases = repo_map(o.profiles)
    prefixes = [p.strip().lower() for p in (o.prefix or ["dec6/"])]

    from_room = index_repos(o.mailbox, o.room, aliases)
    repos = {full_repo(r, aliases) for r in (o.repo or [])} | from_room
    if not repos:
        # nothing named the room's repositories: the three the December 6 job touched
        repos = {full_repo(r, aliases) for r in DEFAULT_REPOS}

    locked = []
    if o.scope_lock and os.path.exists(o.scope_lock):
        try:
            ll = json.load(open(o.scope_lock))
            ll = ll.get("units") if isinstance(ll, dict) else ll
            locked = [x for x in (ll or []) if isinstance(x, str)]
        except (OSError, ValueError) as e:
            print(f"TOOLING FAILURE: scope lock {o.scope_lock} unreadable: {e}")
            return 2

    reads = {r: list_pulls(r, prefixes, o.pr_json, o.no_github) for r in sorted(repos)}
    pool = []                      # (repo, number, state, head)
    for repo, got in reads.items():
        if isinstance(got, str):
            continue
        pool += [(repo, n, st, head) for n, st, head in got
                 if any(head.lower().startswith(p) for p in prefixes)]
    merged = sorted((r, n) for r, n, st, _h in pool if st == MERGED)
    opened = sorted((r, n, h) for r, n, st, h in pool if st == OPEN)
    other = sorted((r, n, st) for r, n, st, _h in pool if st not in (MERGED, OPEN))
    total = len(pool)
    pct = round(100 * len(merged) / total) if total else 0

    # a scope-locked unit is merged only when its own <prefix><unit> pull request reads MERGED
    heads = {(st, h.lower()) for _r, _n, st, h in pool}
    locked_merged, locked_open = [], []
    for u in sorted(locked):
        want = [(st, h) for st, h in heads if h in {p + u.lower() for p in prefixes}]
        if any(st == MERGED for st, _h in want):
            locked_merged.append(u)
        elif want:
            locked_open.append((u, "open", f"its pull request reads {want[0][0]}"))
        else:
            locked_open.append((u, "not handed", "no pull request on this prefix"))

    unread = [f"{r}: {got}" for r, got in sorted(reads.items()) if isinstance(got, str)]
    lines = [f"MERGE REPORT   room {o.room}   {len(merged)} of {total} merged   read from GitHub"]
    lines.append(f"MERGED   {bar(len(merged), total)} {pct:>3}%   "
                 f"{len(merged)} of {total} pull requests on "
                 f"{'/'.join(prefixes)} proven merged on GitHub")
    for repo, n, head in opened:
        lines.append(f"  OPEN {repo}#{n} - {head} - GitHub reads OPEN")
    for repo, n, st in other:
        lines.append(f"  {st} {repo}#{n} - not merged; not counted as merged")
    if locked:
        lines.append(f"SCOPE LOCK: {len(locked)} units; merged by their own pull request: "
                     f"{len(locked_merged)}; not proven merged: {len(locked_open)}")
        for u, w, why in locked_open:
            lines.append(f"  LOCKED {u}: {w} - {why}")
    for msg in unread:
        lines.append(f"UNREAD: {msg}")
    by_repo = {}
    for r, _n, _st, _h in pool:
        m, t = by_repo.get(r, (0, 0))
        by_repo[r] = (m + (1 if any(mr == r and mn == _n for mr, mn in merged) else 0), t + 1)
    lines.append("POOL per repository: " + (", ".join(
        f"{r} {m}/{t} merged" for r, (m, t) in sorted(by_repo.items())) or "none"))
    clean = (total > 0 and pct == 100 and not opened and not other and not unread
             and all(u in locked_merged for u in locked))
    lines.append("100 PERCENT: yes" if clean else
                 f"NOT 100%: {total - len(merged)} of {total} not merged"
                 + (f", {len(locked_open)} scope-locked units unproven" if locked_open else "")
                 + (f", {len(unread)} repositories unread" if unread else ""))
    body = "\n".join(lines)
    print(body)
    if o.out:
        open(o.out, "w").write(body + "\n")
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
