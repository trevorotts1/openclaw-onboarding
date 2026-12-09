#!/usr/bin/env python3
"""WS25 c/d/e: the closing lists are real and prove what they claim.

Fails on main: working/dec8-ws25/25-c, 25-d, 25-e do not exist there.

  c1  every named merged head in the 25-c packet set is an ancestor of its
      repository's main (the head that landed is the head that was checked)
  c2  a packet exists per target and the model-write check names no settings
      file for any merged unit
  d1  the cleanup list is DRY: it names eligible lanes and the script contains
      no delete/unlink/rmtree call
  e1  the seven leftover pull requests each have one line and every line says
      where the content landed (LANDED / SUPERSEDED / PARTLY)
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
W = os.path.join(ROOT, "working", "dec8-ws25")
failures = []


def check(name, ok, why=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <- " + why))
    if not ok:
        failures.append(name)


def git(*a):
    return subprocess.run(["git", "-C", ROOT] + list(a), capture_output=True, text=True)


# c1/c2
targets = json.load(open(os.path.join(W, "25-c", "targets.json")))
MAIN = {"onb": "origin/main", "cc": "refs/remotes/cc/main", "999": "refs/remotes/n999/main"}
bad_anc, missing_packet, settings_writes = [], [], []
for t in targets:
    if not t.get("merged") and not t.get("merged_at"):
        continue
    head, merge, repo = t["head"], t["merge"], t["repo"]
    if git("merge-base", "--is-ancestor", head, MAIN[repo]).returncode != 0:
        bad_anc.append(t["label"])
    p = os.path.join(W, "25-c", "packets", "%s-%d.md" % (t["label"], t["pr"]))
    if not os.path.exists(p):
        missing_packet.append(t["label"])
    else:
        txt = open(p).read()
        m = re.search(r"model/provider/credential/budget write: (.+)", txt)
        if m and m.group(1).startswith("YES"):
            settings_writes.append(t["label"])
check("c1 every named merged head is the head on its repository's main", not bad_anc, "%r" % bad_anc)
check("c2 a packet exists per target and no settings write is flagged",
      not missing_packet and not settings_writes,
      "missing=%r writes=%r" % (missing_packet, settings_writes))

# d1
d = open(os.path.join(W, "25-d", "cleanup-list.py")).read()
out = open(os.path.join(W, "25-d", "cleanup-list.txt")).read()
dangerous = [x for x in ("rmtree", "os.remove", "os.unlink", "shutil.rmtree", "subprocess.run([\"rm") if x in d]
check("d1 the cleanup list is a dry run (no delete call) and it names eligible lanes",
      not dangerous and "ELIGIBLE:" in out and "lanes scanned:" in out,
      "dangerous=%r" % dangerous)

# e1
lines = [l for l in open(os.path.join(W, "25-e", "SEVEN-LINES.txt")).read().splitlines() if l.strip()]
verdict_words = ("LANDED", "SUPERSEDED", "PARTLY")
ok = len(lines) == 7 and all(any(w in l for w in verdict_words) for l in lines)
check("e1 all seven leftover pull requests have a landing line", ok,
      "lines=%d" % len(lines))

print()
if failures:
    print("RESULT FAIL %d" % len(failures))
    sys.exit(1)
print("RESULT PASS 4 of 4")
