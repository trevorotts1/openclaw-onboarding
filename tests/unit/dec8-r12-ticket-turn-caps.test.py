#!/usr/bin/env python3
"""tests/unit/dec8-r12-ticket-turn-caps.test.py — the control suite for
scripts/check-ticket-turn-caps.py (dec8 order R12, audit P7#5).

The gate must DISCRIMINATE: one clean fleet passes, and each violation shape
fails on its own line. A gate that cannot fail is not a gate.

  c1 self-test (the four real over-cap PASS tickets are built into it)
  c2 a fleet where every PASS ticket is inside its cap                -> exit 0
  c3 the four real dec6 tickets, verbatim turns and verdicts          -> exit 1, all four named
  c4 a PASS ticket with no turns field                                -> exit 1
  c5 a non-PASS verdict at the cap (the word the order requires)      -> exit 0
  c6 a builder ticket at 30 turns is inside its own 60-turn cap       -> exit 0
  c7 an empty fleet is a PASS, not a vacuous green: it prints the judged count

Run:  python3 tests/unit/dec8-r12-ticket-turn-caps.test.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "scripts" / "check-ticket-turn-caps.py"

PASS = 0
FAIL = 0


def ok(label):
    global PASS
    PASS += 1
    print("PASS %s" % label)


def bad(label, detail=""):
    global FAIL
    FAIL += 1
    print("FAIL %s%s" % (label, (" -- " + detail) if detail else ""))


def run(args):
    return subprocess.run([sys.executable, "-I", str(GATE)] + args,
                          capture_output=True, text=True)


def fleet(cases):
    """cases: list of (filename, dict). Returns a temp dir path."""
    d = tempfile.mkdtemp(prefix="turncaps-")
    for name, doc in cases:
        (Path(d) / name).write_text(json.dumps(doc), encoding="utf-8")
    return d


def main():
    if not GATE.is_file():
        bad("c1 gate exists", "%s missing" % GATE)
        print("\nRESULT: %d PASS / %d FAIL" % (PASS, FAIL))
        return 1

    r = run(["--self-test"])
    if r.returncode == 0:
        ok("c1 self-test")
    else:
        bad("c1 self-test", r.stderr.strip())

    clean = fleet([
        ("RR-E15a.json", {"unit": "RR-E15a", "verdict": "PASS", "turns": 16}),
        ("RR-E15b.json", {"unit": "RR-E15b", "verdict": "PASS", "turns": 4}),
    ])
    r = run(["--tickets", clean])
    if r.returncode == 0 and "PASS" in r.stdout:
        ok("c2 a fleet inside its caps passes")
    else:
        bad("c2 a fleet inside its caps passes", "rc=%d %s" % (r.returncode, r.stderr.strip()))

    real = fleet([
        ("PAIRED-MAIN-4151.json", {"unit": "PAIRED-MAIN", "verdict": "PASS", "turns": 189}),
        ("F8-999-ds.json", {"unit": "F8-999", "verdict": "PASS", "turns": 70}),
        ("CORE-20-937.json", {"unit": "CORE-20", "verdict": "PASS", "turns": 56}),
        ("DONE-D-g3.json", {"unit": "DONE-D", "verdict": "PASS", "turns": 30}),
    ])
    r = run(["--tickets", real])
    named = all(w in r.stderr for w in ("PAIRED-MAIN", "F8-999", "CORE-20", "DONE-D"))
    if r.returncode == 1 and named:
        ok("c3 the four real over-cap PASS tickets each fail")
    else:
        bad("c3 the four real over-cap PASS tickets each fail",
            "rc=%d stderr=%s" % (r.returncode, r.stderr.strip()[:300]))

    no_turns = fleet([("X1.json", {"unit": "X1", "verdict": "PASS"})])
    r = run(["--tickets", no_turns])
    if r.returncode == 1 and "no numeric turns" in r.stderr:
        ok("c4 PASS with no turns is a violation")
    else:
        bad("c4 PASS with no turns is a violation", "rc=%d" % r.returncode)

    at_cap = fleet([("X2.json", {"unit": "X2", "verdict": "INCOMPLETE", "turns": 25})])
    r = run(["--tickets", at_cap])
    if r.returncode == 0:
        ok("c5 INCOMPLETE at the cap passes (the word the order requires)")
    else:
        bad("c5 INCOMPLETE at the cap passes", "rc=%d %s" % (r.returncode, r.stderr.strip()))

    builder = fleet([("build:U1.json", {"unit": "build:U1", "verdict": "PASS", "turns": 30})])
    r = run(["--tickets", builder])
    if r.returncode == 0 and "cap=60" in r.stdout:
        ok("c6 a builder ticket at 30 turns is inside its own 60-turn cap")
    else:
        bad("c6 builder cap", "rc=%d out=%s" % (r.returncode, r.stdout.strip()[:200]))

    empty = fleet([])
    r = run(["--tickets", empty])
    if r.returncode == 0 and "0 tickets judged" in r.stdout:
        ok("c7 an empty fleet prints its judged count")
    else:
        bad("c7 an empty fleet prints its judged count", "rc=%d out=%s" % (r.returncode, r.stdout.strip()))

    print("\nRESULT: %d PASS / %d FAIL" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
