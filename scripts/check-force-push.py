#!/usr/bin/env python3
"""check-force-push.py -- an independent read of GitHub for order R27.

WHY THIS EXISTS
---------------
Order R27 is "no force-push, no direct merge, no wiped worktree". The December 6
room claimed that clean from its OWN reflog (LOG.md:933, "SAFETY CLEAN: zero
force-push entries in all three repo reflogs, 141 lanes intact"). A reflog is a
local file the room writes itself, so the claim proves nothing; the audit
re-checked it and left R27 UNVERIFIED, asking for "an independent pass over
GitHub branch events (force-push) for every dec6/* branch". This is that pass.

It reads GitHub, not the room:

  force-push    the repository activity feed (`activity_type=force_push`), which
                records every ref rewrite with actor, old and new object ids and
                the time. Every page is read.
  direct merge  every PR merged in the window whose head is not a `batch/`
                branch and whose number appears in no batch-merge PR title in
                the same repository. The batch merger is the only merge path
                (order R18); a merge outside it is a direct merge.

Exit:
  0  no violation in the window
  1  violation(s) found; every one is printed
  2  a feed could not be read (gh failed, bad JSON) -- UNREAD is never a pass

`--json PATH` writes the scripts/binding-laws.json L2 evidence file
({"force_push_events": <n>}) that check-binding-laws.py --evidence-dir validates.
On UNREAD nothing is written: an unread feed never mints a 0.

BOT-BRANCH REWRITES. `safety-r27.json` may list refs whose rewrite is the
pipeline rebuilding its own single-purpose branch (the hourly pin follower does
`git push --force-with-lease` on `cc-pin-bump`/`pins-bump` every run). Those
events are still PRINTED, marked ALLOWED, and still counted in the JSON; they
just do not fail the run. The list defaults to empty when no file is given.

NOT CHECKED, STATED. "No wiped worktree" has no remote source: a worktree is
deleted on a disk. GitHub only shows its branch. This tool prints that leg as
UNCHECKED with the reason rather than passing it.

COVERAGE. GitHub keeps about 90 days of repository activity; a window that
starts before the feed's own retention cannot be proven clean from it.

Usage:
  check-force-push.py --since 2026-12-06T00:00:00Z [--until ISO]
                      [--repo owner/name ...] [--gh PATH]
                      [--allow-file safety-r27.json] [--json PATH] [--skip-merges]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

DEFAULT_REPOS = (
    "trevorotts1/openclaw-onboarding",
    "trevorotts1/blackceo-command-center",
    "trevorotts1/999-setup",
)


def parse_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def gh_json(gh: str, *args) -> object:
    """One gh call, decoded. Any failure raises -- never an empty result."""
    proc = subprocess.run([gh, *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])} exit {proc.returncode}: "
                           f"{(proc.stderr or proc.stdout).strip()[:300]}")
    return json.loads(proc.stdout)


def read_feed(gh: str, repo: str) -> list[dict]:
    """Every force_push activity entry GitHub holds for this repo.

    gh --paginate prints one JSON array per page, back to back; one page and
    many pages both decode here.
    """
    proc = subprocess.run(
        [gh, "api", f"repos/{repo}/activity?activity_type=force_push&per_page=100", "--paginate"],
        capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh api activity exit {proc.returncode}: "
                           f"{(proc.stderr or proc.stdout).strip()[:300]}")
    out, docs, i, dec = proc.stdout, [], 0, json.JSONDecoder()
    while i < len(out):
        while i < len(out) and out[i].isspace():
            i += 1
        if i >= len(out):
            break
        obj, i = dec.raw_decode(out, i)
        docs.extend(obj if isinstance(obj, list) else [obj])
    return docs


BATCH_MEMBER = re.compile(r"#(\d+)")


def direct_merges(gh: str, repo: str, since: datetime, until: datetime,
                  wave_seconds: int = 5) -> tuple[list[dict], list[dict]]:
    """Merged PRs in the window split into (lone, wave).

    A direct merge is a PR merged INTO main, in the window, that the batch path
    did not carry. Excluded first: any PR whose base is not `main` (a PR merged
    into another unit's branch is that unit's own business), whose head is
    `batch/`, or whose number a batch-merge PR title names.
    Of what is left, a PR merged within `wave_seconds` of a batch/ PR merge in
    the same repository is that batch landing without every member named in its
    title (the December 7 waves). Those come back as `wave`, printed, not
    failed. A lone merge with no batch merge beside it is `lone` and is the
    violation. A limitation, stated: two people merging two PRs seconds apart
    would look like a wave.
    """
    prs = gh_json(gh, "pr", "list", "--repo", repo, "--state", "merged", "--limit", "300",
                  "--json", "number,headRefName,mergedAt,title,baseRefName")
    in_window = [p for p in prs if since <= parse_time(p["mergedAt"]) <= until]
    batch_times = [parse_time(p["mergedAt"]) for p in in_window
                   if p["headRefName"].startswith("batch/")]
    batched: set[int] = set()
    for p in in_window:
        if p["headRefName"].startswith("batch/"):
            batched.update(int(n) for n in BATCH_MEMBER.findall(p["title"] or ""))
    candidates = [p for p in in_window
                  if p.get("baseRefName") == "main"
                  and not p["headRefName"].startswith("batch/")
                  and p["number"] not in batched]

    lone: list[dict] = []
    for p in candidates:
        t = parse_time(p["mergedAt"])
        if any(abs((bt - t).total_seconds()) <= wave_seconds for bt in batch_times):
            continue  # part of a batch landing whose title did not list it
        lone.append(p)
    return lone, [p for p in candidates if p not in lone]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, help="window start, e.g. 2026-12-06T00:00:00Z")
    ap.add_argument("--until", default=None, help="window end (default: now)")
    ap.add_argument("--repo", action="append", default=None, help="owner/name; repeatable")
    ap.add_argument("--gh", default="gh", help="gh executable (default: gh)")
    ap.add_argument("--allow-file", default=None,
                    help="JSON with force_push_allowed_refs; default: no exceptions")
    ap.add_argument("--json", default=None, help="write the L2 evidence file here")
    ap.add_argument("--skip-merges", action="store_true", help="force-push leg only")
    args = ap.parse_args(argv)

    since = parse_time(args.since)
    until = parse_time(args.until) if args.until else datetime.now(timezone.utc)
    repos = args.repo or list(DEFAULT_REPOS)
    allowed_refs: set[str] = set()
    if args.allow_file:
        try:
            with open(args.allow_file, encoding="utf-8") as fh:
                allowed_refs = set(json.load(fh).get("force_push_allowed_refs", []))
        except (OSError, ValueError) as exc:
            print(f"FORCE-PUSH: UNREAD allow-file {args.allow_file}: {exc}")
            return 2

    force_hits: list[tuple[str, dict, bool]] = []
    merges: list[tuple[str, dict]] = []
    waves: list[tuple[str, list[dict]]] = []
    unread: list[str] = []
    try:
        for repo in repos:
            for ev in read_feed(args.gh, repo):
                ts = parse_time(ev["timestamp"])
                if since <= ts <= until:
                    force_hits.append((repo, ev, ev.get("ref") in allowed_refs))
            if not args.skip_merges:
                lone, wave = direct_merges(args.gh, repo, since, until)
                merges.extend((repo, p) for p in lone)
                if wave:
                    waves.append((repo, wave))
    except RuntimeError as exc:
        unread.append(str(exc))
    except Exception as exc:  # noqa: BLE001 -- every read failure is UNREAD
        unread.append(str(exc))

    span = f"{args.since}..{args.until or 'now'}"
    if unread:
        for line in unread:
            print(f"FORCE-PUSH: UNREAD {line}")
        if force_hits or merges:
            print(f"FORCE-PUSH: {len(force_hits)} force-push event(s), {len(merges)} direct merge(s) "
                  f"read before the failure")
        print(f"UNREAD is not a pass: {len(repos)} repo(s) requested in {span}, "
              f"the feed(s) above were not read, so nothing was proven.")
        return 2

    violations = 0
    force_hits.sort(key=lambda h: h[1]["timestamp"])
    for repo, ev, allowed in force_hits:
        actor = (ev.get("actor") or {}).get("login", "?")
        tag = "ALLOWED" if allowed else "VIOLATION"
        violations += 0 if allowed else 1
        print(f"FORCE-PUSH {tag} {ev['timestamp']} {repo} {ev['ref']} by {actor} "
              f"{(ev.get('before') or '?')[:10]}..{(ev.get('after') or '?')[:10]}")

    merges.sort(key=lambda m: m[1]["mergedAt"])
    for repo, p in merges:
        violations += 1
        print(f"DIRECT-MERGE {p['mergedAt']} {repo} #{p['number']} {p['headRefName']}")

    wave_n = sum(len(w) for _, w in waves)
    for repo, wave in waves:
        nums = " ".join(f"#{p['number']}" for p in wave)
        print(f"BATCH-WAVE {wave[0]['mergedAt']} {repo} {nums} "
              f"({len(wave)} merged together, bookkeeping title unnamed) -- printed, not failed")

    print(f"WIPED-WORKTREE: UNCHECKED (no remote source: a worktree is deleted on a disk; "
          f"GitHub only shows its branch)")

    allowed_n = sum(1 for _, _, a in force_hits if a)
    if violations:
        print(f"FORCE-PUSH: {violations} violation(s) in {span}: "
              f"{len(force_hits) - allowed_n} force-push, {len(merges)} direct merge "
              f"across {len(repos)} repo(s); {wave_n} wave merge(s) printed "
              f"-- ORDER R27 BROKEN")
    else:
        print(f"FORCE-PUSH: 0 violations in {span}: "
              f"{allowed_n} allowed bot-branch rewrite(s), 0 direct merges, "
              f"{wave_n} wave merge(s) printed across {len(repos)} repo(s)")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({
                # binding-laws L2 requires this field to be 0. It is the
                # VIOLATION count, which equals the total when no allow-file is
                # supplied, so a caller that ignores bot-branch rewrites still
                # fails on any other rewrite.
                "force_push_events": len(force_hits) - allowed_n,
                "force_push_events_total": len(force_hits),
                "force_push_allowed": allowed_n,
                "direct_merges": len(merges),
                "batch_wave_merges": wave_n,
                "since": args.since, "until": args.until, "repos": repos,
                "events": [{"repo": r, "timestamp": ev["timestamp"], "ref": ev["ref"],
                            "actor": (ev.get("actor") or {}).get("login"),
                            "allowed": a} for r, ev, a in force_hits],
                "direct_merge_prs": [{"repo": r, "number": p["number"],
                                      "head": p["headRefName"], "merged_at": p["mergedAt"]}
                                     for r, p in merges],
            }, fh, indent=2)
            fh.write("\n")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
