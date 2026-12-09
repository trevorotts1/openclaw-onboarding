#!/usr/bin/env python3
"""dec8-completion.py — is the December 8 job actually finished?

Order O5: "Complete only when everything is merged and pinned."

Before this file there was no single answer to that. Three repositories held
open December 6/8 pull requests, and the Command Center pin in this repository
named a tag that may or may not contain the December 8 Command Center units.
A human had to open three PR lists and one JSON file and reason about tags.

WHAT THIS CHECKS (read-only; it changes nothing and messages nobody)
--------------------------------------------------------------------
  merged   every leftover pull request O5 lists is MERGED on GitHub. A PR that
           is open because its content landed by another route is still OPEN:
           closing it is Trevor's call (addendum Part D line 13), so this gate
           reports it and exits non-zero rather than deciding for him.
  pinned   cc-compat.json commandCenter.pinnedTag names a tag that really
           exists in the Command Center repo, release-cohort.json cc_version
           agrees with it, and that tag contains the merge commit of every
           Command Center unit named with --cc-pr.

Exit codes: 0 complete | 1 not complete (every blocker printed) | 2 cannot read.

A check that cannot read its source is UNREAD and can never produce 0. That is
the whole point: a gate that says "done" while blind is the false green this
order exists to kill.

Usage:
  scripts/dec8-completion.py --repo-root . --cc-repo ../blackceo-command-center
  scripts/dec8-completion.py --repo-root . --json
  scripts/dec8-completion.py --repo-root . --only merged
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

# The leftovers O5 names, in the order the order names them.
LEFTOVERS = [
    ("trevorotts1/openclaw-onboarding", 4129),
    ("trevorotts1/openclaw-onboarding", 4105),
    ("trevorotts1/openclaw-onboarding", 4151),
    ("trevorotts1/blackceo-command-center", 905),
    ("trevorotts1/blackceo-command-center", 902),
    ("trevorotts1/blackceo-command-center", 929),
    ("trevorotts1/999-setup", 526),
    ("trevorotts1/999-setup", 534),
]


def _run(cmd: list[str], cwd: str | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:  # noqa: BLE001
        return 2, f"{type(exc).__name__}: {exc}"
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def collect_pr_rows(gh=("gh",)) -> list[dict]:
    """One row per leftover PR. state is UNREAD when gh could not answer."""
    rows: list[dict] = []
    for repo, number in LEFTOVERS:
        rc, out = _run([*gh, "pr", "view", str(number), "--repo", repo,
                        "--json", "number,state,mergedAt,headRefName"])
        if rc != 0:
            rows.append({"repo": repo, "number": number, "state": "UNREAD",
                         "detail": out.strip().splitlines()[-1] if out.strip() else f"gh exit {rc}"})
            continue
        try:
            d = json.loads(out)
        except json.JSONDecodeError:
            rows.append({"repo": repo, "number": number, "state": "UNREAD",
                         "detail": "gh returned non-JSON"})
            continue
        rows.append({"repo": repo, "number": d.get("number", number),
                     "state": d.get("state") or "UNREAD",
                     "mergedAt": d.get("mergedAt"),
                     "head": d.get("headRefName")})
    return rows


def merged_verdict(rows: list[dict]) -> dict:
    """Pure: which leftovers still block. UNREAD blocks, always."""
    blockers = [r for r in rows if r.get("state") != "MERGED"]
    unread = [r for r in blockers if r.get("state") == "UNREAD"]
    return {
        "check": "merged",
        "ok": not blockers,
        "total": len(rows),
        "merged": len(rows) - len(blockers),
        "blockers": [
            {"repo": r["repo"], "number": r["number"], "state": r.get("state") or "UNREAD",
             **({"head": r["head"]} if r.get("head") else {}),
             **({"detail": r["detail"]} if r.get("detail") else {})}
            for r in blockers
        ],
        "unread": len(unread),
    }


def pr_merge_commit(repo: str, number: int, gh=("gh",)) -> tuple[str, str]:
    """(state, merge commit sha or "") for one Command Center PR.

    Resolved through `gh`, not by grepping `git log --merges`: the Command Center
    lands most units as squashed batch commits, so there is no
    "Merge pull request #N" message to find. gh's mergeCommit is the real answer.
    """
    rc, out = _run([*gh, "pr", "view", str(number), "--repo", repo,
                    "--json", "state,mergeCommit"])
    if rc != 0:
        return "UNREAD", ""
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return "UNREAD", ""
    mc = (d.get("mergeCommit") or {}).get("oid") or ""
    return (d.get("state") or "UNREAD"), mc


def pin_report(repo_root: Path, cc_repo: Path | None, cc_prs: list[int],
               git=_run, cc_repo_slug: str = "trevorotts1/blackceo-command-center",
               merge_of=pr_merge_commit) -> dict:
    """Pure-ish: pin value, tag existence, tag-vs-unit ancestry, pair agreement."""
    report: dict = {"check": "pinned", "ok": False, "unread": 0, "blockers": [], "unit": []}
    try:
        compat = json.loads((repo_root / "cc-compat.json").read_text(encoding="utf-8"))
        pinned = compat["commandCenter"]["pinnedTag"]
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        report["unread"] = 1
        report["blockers"].append({"what": "cc-compat.json", "detail": f"{type(exc).__name__}: {exc}"})
        return report
    report["pinnedTag"] = pinned

    cohort = repo_root / "release-cohort.json"
    if cohort.exists():
        try:
            cc_version = json.loads(cohort.read_text(encoding="utf-8")).get("cc_version")
        except json.JSONDecodeError as exc:
            report["unread"] += 1
            report["blockers"].append({"what": "release-cohort.json", "detail": str(exc)})
            cc_version = None
        if cc_version is not None:
            report["cc_version"] = cc_version
            if cc_version != pinned:
                report["blockers"].append(
                    {"what": "the pin pair disagrees", "detail": f"cc-compat={pinned} release-cohort={cc_version}"})

    if cc_repo is None:
        report["unread"] += 1
        report["blockers"].append({"what": "the Command Center repo", "detail": "no --cc-repo given; the tag cannot be read"})
        return report

    rc, out = git(["git", "-C", str(cc_repo), "rev-parse", "--verify", "--quiet", f"{pinned}^{{commit}}"])
    if rc != 0:
        report["unread"] += 1
        report["blockers"].append({"what": f"tag {pinned}", "detail": out.strip() or "does not resolve"})
        return report
    pin_sha = out.strip().splitlines()[0]

    for number in cc_prs:
        state, sha = merge_of(cc_repo_slug, number)
        if state == "UNREAD":
            report["unit"].append({"pr": number, "state": "UNREAD", "detail": "gh could not read it"})
            report["unread"] += 1
            continue
        if not sha:
            # A unit that is still OPEN (or CLOSED unmerged) has not landed at all:
            # that is a blocker, not a blind spot. Name it as such.
            report["unit"].append({"pr": number, "state": state})
            report["blockers"].append(
                {"what": f"Command Center #{number}", "detail": f"not merged ({state.lower()})"})
            continue
        rc, _ = git(["git", "-C", str(cc_repo), "merge-base", "--is-ancestor", sha, pin_sha])
        state_word = {0: "IN", 1: "MISSING"}.get(rc, "UNREAD")
        report["unit"].append({"pr": number, "sha": sha, "state": state_word})
        if state_word == "UNREAD":
            report["unread"] += 1
        elif state_word == "MISSING":
            report["blockers"].append(
                {"what": f"Command Center #{number}", "detail": f"{sha[:9]} is not in {pinned}"})

    report["ok"] = not report["blockers"] and report["unread"] == 0
    return report


def overall(checks: list[dict]) -> dict:
    ok = bool(checks) and all(c.get("ok") for c in checks)
    unread = sum(c.get("unread", 0) for c in checks)
    return {"complete": ok, "unread": unread,
            "blockers": sum(len(c.get("blockers", [])) for c in checks)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--cc-repo")
    ap.add_argument("--cc-pr", default="")
    ap.add_argument("--only", choices=("merged", "pin"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    root = Path(a.repo_root)
    if not root.is_dir():
        print(f"INSTRUMENT_ERROR: --repo-root is not a directory: {root}", file=sys.stderr)
        return 2
    cc_prs = [int(x) for x in a.cc_pr.replace(" ", "").split(",") if x]

    checks = []
    if a.only != "pin":
        checks.append(merged_verdict(collect_pr_rows()))
    if a.only != "merged":
        checks.append(pin_report(root, Path(a.cc_repo) if a.cc_repo else None, cc_prs))

    total = overall(checks)
    if a.json:
        print(json.dumps({"checks": checks, **total}, indent=2))
    else:
        for c in checks:
            if c["check"] == "merged":
                print(f"merged: {c['merged']} of {c['total']} leftovers merged"
                      f" | blockers {len(c['blockers'])} | unread {c['unread']}")
                for b in c["blockers"]:
                    print(f"  OPEN {b['repo']} #{b['number']} {b.get('state','')}"
                          + (f" ({b['detail']})" if b.get("detail") else ""))
            else:
                print(f"pinned: {c.get('pinnedTag','-')} | units {len(c.get('unit',[]))}"
                      f" | blockers {len(c['blockers'])} | unread {c['unread']}")
                for u in c.get("unit", []):
                    print(f"  CC #{u['pr']} {u['state']}" + (f" {u['sha'][:9]}" if u.get("sha") else ""))
                for b in c["blockers"]:
                    print(f"  BLOCKER {b['what']}: {b['detail']}")
        print("COMPLETE" if total["complete"] else "NOT COMPLETE")

    return 0 if total["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
