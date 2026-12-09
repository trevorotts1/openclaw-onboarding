#!/usr/bin/env python3
"""WS25-a: the December 6 ledger tells the truth, rebuilt from GitHub reads.

Fails on main: working/dec8-ws25/25-a/ does not exist there.

The rebuilt ledger (working/dec8-ws25/25-a/ledger.json) is produced by
rebuild-ledger.py from the gh JSON dumps of every dec6/ pull request in the
three repositories (also in that folder). This test re-derives the checks a
reviewer cares about WITHOUT trusting the script:

  w1  every dec6/ branch that carried a unit has a MERGED pull request, or the
      unit is in the one allowed exception set (F3: cc half open; F5: both PRs
      open but its content is proven on main and by 999 #538)
  w2  every unit in the ledger has a valid state from status.py's STAGES
  w3  E10 is merged and its Command Center pull request #932 reads MERGED in
      the gh dump
  w4  versioncount is not a unit any more; it is a watch row
  w5  PIN-A and PIN-B are entered with the evidence read on December 8
  w6  status.py on the rebuilt ledger exits 0 and its ALL line prints
      "merged 74 of 75", and the not-built list is empty
  w7  the one open unit is F3 and its Command Center pull request (905) is
      OPEN in the gh dump and named in the ledger
  w8  the ledger before the rebuild (ledger.before.json) gave status.py a
      non-zero exit (unknown state 'blocked') and the after one gives 0
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
D = os.path.join(ROOT, "working", "dec8-ws25", "25-a")
sys.path.insert(0, D)

STAGES = ["ready", "building", "built", "checking", "fixing", "passed",
          "joined", "handed", "merged"]
failures = []


def check(name, ok, why=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  <- " + why))
    if not ok:
        failures.append(name)


def gh_dumps():
    out = {}
    for repo in ("openclaw-onboarding", "blackceo-command-center", "999-setup"):
        p = os.path.join(D, repo + ".jsonl")
        rows = [json.loads(l) for l in open(p) if l.strip()]
        out[repo] = rows
    return out


dumps = gh_dumps()
L = json.load(open(os.path.join(D, "ledger.json")))
units = L["units"]

# w1: every dec6/ PR is MERGED unless it is a named leftover
leftover = set()
for repo, rows in dumps.items():
    for r in rows:
        if r["state"] != "MERGED":
            leftover.add((repo, r["number"]))
allowed = {("openclaw-onboarding", 4129), ("openclaw-onboarding", 4105),
           ("blackceo-command-center", 905), ("blackceo-command-center", 902),
           ("999-setup", 526)}
extra = leftover - allowed
missing = allowed - leftover
check("w1 every open dec6/ pull request is a named leftover",
      not extra and not missing, "unexpected open %r; named but merged %r" % (sorted(extra), sorted(missing)))

# w2: valid states, 75 units
bad = [k for k, v in units.items() if v["state"] not in STAGES]
check("w2 all 75 unit states are valid", not bad and len(units) == 75,
      "bad=%r count=%d" % (bad, len(units)))

# w3: E10 merged and cc#932 MERGED in the dump
e10_state = units.get("E10", {}).get("state")
cc932 = [r for r in dumps["blackceo-command-center"] if r["number"] == 932]
check("w3 E10 is merged and cc#932 reads MERGED",
      e10_state == "merged" and cc932 and cc932[0]["state"] == "MERGED",
      "E10=%r cc932=%r" % (e10_state, [r["state"] for r in cc932]))

# w4: versioncount is a watch row, not a unit
check("w4 versioncount is a watch row, not a unit",
      "versioncount" not in units and "versioncount" in L.get("watch", {}),
      "units has it" if "versioncount" in units else "watch lacks it")

# w5: PIN-A / PIN-B entered with December 8 evidence
pa = L.get("pins_pending", {}).get("PIN-A", {})
pb = L.get("pins_pending", {}).get("PIN-B", {})
check("w5 PIN-A and PIN-B carry their December 8 evidence",
      bool(pa.get("evidence_read_20261208")) and bool(pb.get("evidence_read_20261208")),
      "PIN-A=%r PIN-B=%r" % (list(pa), list(pb)))

# w6: status.py exits 0 and prints 74 of 75
r = subprocess.run([sys.executable, "-I", os.path.join(D, "status.py"), os.path.join(D, "ledger.json")],
                   capture_output=True, text=True,
                   env=dict(os.environ, TMPDIR=os.path.join(ROOT, "..", "..", "tmp")))
ok6 = r.returncode == 0 and "merged 74 of 75" in r.stdout and "none (list is empty)" in r.stdout
check("w6 status.py exits 0 and the ALL line says merged 74 of 75", ok6,
      "exit=%d stdout=%r stderr=%r" % (r.returncode, r.stdout[-300:], r.stderr[-200:]))

# w7: the one open unit is F3 and cc#905 is OPEN in the dump
f3 = units.get("F3", {})
opened = [k for k, v in units.items() if v["state"] != "merged"]
cc905 = [r for r in dumps["blackceo-command-center"] if r["number"] == 905]
check("w7 the one open unit is F3's Command Center half (cc#905 OPEN)",
      opened == ["F3"] and cc905 and cc905[0]["state"] == "OPEN" and "905" in json.dumps(f3),
      "open=%r cc905=%r" % (opened, [r["state"] for r in cc905]))

# w8: before the rebuild status.py failed; after it exits 0
rb = subprocess.run([sys.executable, "-I", os.path.join(D, "status.py"),
                     os.path.join(D, "ledger.before.json")], capture_output=True, text=True,
                    env=dict(os.environ, TMPDIR=os.path.join(ROOT, "..", "..", "tmp")))
check("w8 before the rebuild status.py failed; after the rebuild it exits 0",
      rb.returncode != 0 and r.returncode == 0,
      "before exit=%d after exit=%d" % (rb.returncode, r.returncode))

print()
if failures:
    print("RESULT FAIL %d" % len(failures))
    sys.exit(1)
print("RESULT PASS 8 of 8")
