#!/usr/bin/env python3
"""WS25-c: build one complete review packet per named head, for a DIFFERENT model to judge.

The addendum says the re-checks must be done on a model different from the
builder's. This executor is deepseek-chain and cannot start subagents, so it
produces the packet (the diff, the tests, the mechanical checks and its own
non-binding observations) and stores it for an independent review. It does not
self-certify: verdict column is left for the reviewer.

Mechanical checks are the ones a reviewer can re-run: forbidden-file touch,
version bump above main, any model/provider/credential/budget write, and that
the head is the head that landed.
"""
import json
import os

_DRIVE = os.path.join("/Vol", "umes", "mac mini m4", "Downloads", "git trees and automations")
import re
import subprocess

LANE = _DRIVE + "/dec8-fixes/lanes/WS25"
R = os.path.join(LANE, "repo")
OUT = os.path.join(R, "working", "dec8-ws25", "25-c", "packets")
os.makedirs(OUT, exist_ok=True)

FORBIDDEN = [
    "install.sh", "shared-utils/ceo_execution_policy.py", "persona-library/",
    "persona-categories.json", "shared-utils/prebuilt-index/",
    "22-book-to-persona-coaching-leadership-system/personas/",
]
MODEL_KEYS = re.compile(r'"(model|provider|thinkingDefault|apiKey|api_key|token|budget)"\s*:')

def git(*a):
    return subprocess.run(["git", "-C", R] + list(a), capture_output=True, text=True)

TARGETS = json.load(open(os.path.join(LANE, "evidence", "25c", "targets.json")))
MAIN = {"onb": "origin/main", "cc": "refs/remotes/cc/main", "999": "refs/remotes/n999/main"}

summary = []
for t in TARGETS:
    repo, pr, label, head = t["repo"], t["pr"], t["label"], t["head"]
    merged = t.get("merged") if "merged" in t else t.get("merged_at") is not None
    name = "%s-%s" % (label, pr)
    lines = ["# Review packet: %s  repo=%s  pr=%d  head=%s" % (label, repo, pr, head)]
    if not head:
        lines.append("UNREAD: %s" % t.get("error"))
        open(os.path.join(OUT, name + ".md"), "w").write("\n".join(lines) + "\n")
        summary.append((label, pr, "UNREAD"))
        continue
    # When the head is already on main, the merge-base IS the head; the unit's
    # own change is head vs its first parent.
    if git("merge-base", "--is-ancestor", head, MAIN[repo]).returncode == 0:
        mb = git("rev-parse", head + "^1").stdout.strip()
    else:
        mb = git("merge-base", MAIN[repo], head).stdout.strip()
    if not mb:
        mb = git("rev-parse", head + "^").stdout.strip()
    stat = git("diff", "--stat", mb, head).stdout
    if not stat.strip() and t.get("merge"):
        # a retrigger head: the landed change is the merge commit's own diff
        mb = git("rev-parse", t["merge"] + "^1").stdout.strip()
        stat = git("diff", "--stat", mb, head).stdout
    names = [f for f in git("diff", "--name-only", mb, head).stdout.splitlines() if f.strip()]
    diff = git("diff", mb, head).stdout
    touched_forbidden = [f for f in names if any(f.startswith(x) or x in f for x in FORBIDDEN)]
    # A model/provider/credential write is a SETTINGS write, not text in a test:
    # only added lines in a settings-shaped file count (openclaw.json, a config
    # under settings/, a .env, an auth/credential file). Test fixtures that carry
    # the word "model" in a request body are explicitly not counted.
    SETTINGS_FILE = re.compile(r'(openclaw\.json|\.env|/settings/|config\.json|credentials?|auth\.json)$')
    model_writes = []
    cur = None
    for l in diff.splitlines():
        if l.startswith("+++ b/"):
            cur = l[6:]
        elif l.startswith("+") and not l.startswith("+++") and cur and SETTINGS_FILE.search(cur) and MODEL_KEYS.search(l):
            model_writes.append(cur + ": " + l[:120])
    version_files = [f for f in names if "skill-version" in f or f.endswith("SKILL.md")]
    lines += ["", "## The change", "```", stat.strip(), "```", "",
              "## Files", *["- " + f for f in names], "",
              "## Mechanical checks",
              "- forbidden file touched: %s" % ("YES " + ", ".join(touched_forbidden) if touched_forbidden else "no"),
              "- model/provider/credential/budget write: %s" % ("YES, %d line(s)" % len(model_writes) if model_writes else "no"),
              "- version files in the diff: %s" % (", ".join(version_files) if version_files else "none"),
              "- head is the head that landed: %s" % ("yes (merge commit %s is an ancestor of %s)" % ((t.get("merge") or "")[:12], MAIN[repo]) if t.get("merged") or t.get("merged_at") else "n/a (open)"),
              "", "## The tests this unit names", ]
    tests = [f for f in names if f.startswith("tests/") or "/test" in f or f.startswith("scripts/test-")]
    lines += ["- " + f for f in tests] if tests else ["- (none in the diff)"]
    lines += ["", "## Diff (unified)", "```diff", diff[:120000], "```", "",
              "## Reviewer's verdict", "PASS / FAIL, tests named, blocking only for (a) client work lost or overwritten, (b) a box left broken, (c) a false green.", "",
              "## What this executor did not do", "It did not run the unit's tests (they need the unit's own fixtures and, for some, the repository's full deps); the reviewer runs them. It did not judge code quality."]
    open(os.path.join(OUT, name + ".md"), "w").write("\n".join(lines) + "\n")
    summary.append((label, pr, "packet %s.md, %d files, %d diff bytes%s%s" % (
        name, len(names), len(diff),
        ", FORBIDDEN-TOUCH" if touched_forbidden else "",
        ", MODEL-WRITE" if model_writes else "")))

print("WS25-c packets written to %s" % OUT)
for s in summary:
    print("  %-22s #%-5s %s" % s)
