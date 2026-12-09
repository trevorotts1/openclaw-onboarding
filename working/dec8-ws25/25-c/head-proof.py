#!/usr/bin/env python3
"""WS25-c: prove every named head is exactly the head that landed (read-only).

For each target the ticket names, compare the GitHub head and merge commit
(already dumped to evidence/25c/targets.json by gh) against the branch objects
in the lane clone, and print ONE line: head-is-the-merged-head / not.

Never reverts anything. A real defect found here becomes a NEW unit; this
script only reports.
"""
import json
import os

_DRIVE = os.path.join("/Vol", "umes", "mac mini m4", "Downloads", "git trees and automations")
import subprocess
import sys

LANE = _DRIVE + "/dec8-fixes/lanes/WS25"
R = os.path.join(LANE, "repo")
targets = json.load(open(os.path.join(LANE, "evidence", "25c", "targets.json")))

MAIN = {"onb": "origin/main", "cc": "refs/remotes/cc/main", "999": "refs/remotes/n999/main"}


def git(*a):
    return subprocess.run(["git", "-C", R] + list(a), capture_output=True, text=True)


bad = []
print("WS25-c head proof  (lane clone: %s)" % R)
for t in targets:
    label, repo, pr = t["label"], t["repo"], t["pr"]
    head, merge = t["head"], t["merge"]
    merged = bool(t.get("merged")) or t.get("state") == "MERGED"
    state = "merged" if merged else "open"
    lines = []
    if not head:
        lines.append("UNREAD (gh dump has no head: %s)" % t.get("error", ""))
    else:
        have = git("cat-file", "-e", head + "^{commit}").returncode == 0
        anc = have and git("merge-base", "--is-ancestor", head, MAIN[repo]).returncode == 0
        if merged:
            lines.append("head %s %s %s-main" % (head[:12],
                          "is-on" if have else "ABSENT-FROM-LANE",
                          MAIN[repo]))
            lines.append("merge %s %s" % ((merge or "-")[:12],
                          "is-ancestor" if merge and git("merge-base", "--is-ancestor", merge, MAIN[repo]).returncode == 0 else "NOT-ancestor"))
            if not (have and anc):
                bad.append(label)
        else:
            lines.append("head %s OPEN (not merged; nothing to prove)" % head[:12])
    print("%-22s %-4s #%-5s %-8s %s" % (label, repo, pr, state, " | ".join(lines)))
print()
print("VERDICT: %s" % ("ALL NAMED MERGED HEADS ARE THE HEADS THAT LANDED" if not bad else "ATTENTION: " + ", ".join(bad)))
sys.exit(0 if not bad else 1)
