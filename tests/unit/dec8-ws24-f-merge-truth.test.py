#!/usr/bin/env python3
"""WS24-f: the merge-truth report reads the right repositories, and status.py survives an
unknown ledger state. Hermetic: no GitHub, no network, no live file written.

Status rows R5 and R6 / Addendum Part C WS24-f. The live defects this test is written against:

  reports/merge-20261208-1830.txt  six lines `<owner>/onb#list - cannot list open pull requests of
                                   <owner>/onb: ... Could not resolve to a Repository ...` -- the room
                                   handed requests whose `repo` was the short name `onb`/`cc`/`999`
  reports/build-20261208-1900.txt  one line, `ledger error: unit E10 has unknown state 'blocked'`;
                                   the last build report with bars is December 7, 11:33 AM

This test runs the candidate at working/dec8-ws24/24-f/merge-truth.py and control-status.py against
fixtures under $TMPDIR. The live GitHub read is the acceptance run in the ticket, not this test:
`--pr-json` feeds the offline pull request lists and `--bm` points at nothing, so the truth half
prints that it was not run and nothing leaves the Mac.

Fails on main: neither candidate file exists there.
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MERGED = os.path.join(ROOT, "working", "dec8-ws24", "24-f", "merge-truth.py")
STATUS = os.path.join(ROOT, "working", "dec8-ws24", "24-f", "control-status.py")

failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + detail) if detail and not cond else ""))
    if not cond:
        failures.append(name)


def run(*args, env=None):
    return subprocess.run([sys.executable, "-I"] + list(args), capture_output=True, text=True,
                          env=env, timeout=300)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        json.dump(obj, fh)


def ledger(path, units, denominator=2):
    write_json(path, {"denominator": denominator, "core_denominator": 0, "units": units,
                      "denominator_note": "fixture"})


def main():
    if not (os.path.exists(MERGED) and os.path.exists(STATUS)):
        check("candidates exist", False, f"{MERGED} / {STATUS} missing")
        print("SELFTEST FAIL")
        return 1
    tmp_root = os.environ.get("TMPDIR")
    if not tmp_root:
        check("TMPDIR is set (Part 0A: never $HOME, /tmp or the repo)", False, "export TMPDIR=<lane>/tmp")
        print("SELFTEST FAIL")
        return 1
    tmp = os.path.join(tmp_root, "ws24f-test")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    env = dict(os.environ, TMPDIR=tmp)

    # t1 -- the short names map to the full repository names --------------------------------
    prof = os.path.join(tmp, "profiles.json")
    write_json(prof, {"default": {}, "aliases": {"onb": "o/one", "zz": "o/zee"}})
    r = run(MERGED, "map", "--profiles", prof, "onb", "cc", "999", "o/one", env=env)
    check("map: profiles.json alias wins for onb", "onb -> o/one" in r.stdout, r.stdout)
    check("map: floor fills cc", "cc -> trevorotts1/blackceo-command-center" in r.stdout, r.stdout)
    check("map: floor fills 999", "999 -> trevorotts1/999-setup" in r.stdout, r.stdout)
    check("map: a full name is left alone", "o/one -> o/one" in r.stdout, r.stdout)

    # t2 -- a mailbox holding both spellings comes out with full names only -----------------
    sys.path.insert(0, os.path.dirname(MERGED))
    import importlib.util
    spec = importlib.util.spec_from_file_location("mt", MERGED)
    mt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mt)
    fx = os.path.join(tmp, "mb")
    write_json(os.path.join(fx, "index.json"), {"requests": {
        "a": {"room": "r", "repo": "onb", "prs": ["1@abc"], "units": ["U1"]},
        "b": {"room": "r", "repo": "trevorotts1/onb", "prs": ["2@def"], "units": ["U2"]},
    }})
    write_json(os.path.join(fx, "inbox", "done", "r-1796600000.json"),
               {"room": "r", "repo": "cc", "prs": ["3@g"], "units": ["U3"]})
    write_json(os.path.join(fx, "outbox", "r", "x.result.json"),
               {"room": "r", "repo": "999", "prs": ["4@h"], "units": ["U4"]})
    n, mapped = mt.normalize_tree(fx, mt.repo_map(prof))
    left = []
    for base, _d, files in os.walk(fx):
        for f in files:
            if f.endswith(".json"):
                txt = open(os.path.join(base, f)).read()
                for short in ('"repo": "onb"', '"repo": "cc"', '"repo": "999"',
                              '"repo": "trevorotts1/onb"'):
                    if short in txt:
                        left.append(f"{f}: {short}")
    check("normalize: zero short names left", not left, "; ".join(left))
    check("normalize: both spellings of onb became the same full name",
          '"repo": "o/one"' in open(os.path.join(fx, "index.json")).read())

    # t3 -- status half: an unknown state is named and the bars still print -------------------
    led = os.path.join(tmp, "ledger.json")
    ledger(led, {"A": {"state": "merged", "track": None, "repo": "onb"},
                 "E10": {"state": "blocked", "track": None, "repo": "onb"},
                 "U3": {"state": "handed", "track": None},
                 "core1": {"state": "handed", "track": "core"}})
    r = run(STATUS, led, env=env)
    check("status: bars printed", "BUILD    [" in r.stdout and "MERGED   [" in r.stdout, r.stdout[:300])
    check("status: E10 named by name", "unit E10 is 'blocked'" in r.stdout, r.stdout)
    check("status: exit 1 with an unknown unit", r.returncode == 1, f"rc={r.returncode}")
    check("status: a known unit is still counted", "1 of 2 units proven on main" in r.stdout, r.stdout)
    led2 = os.path.join(tmp, "ledger-known.json")
    ledger(led2, {"A": {"state": "merged", "track": None}, "B": {"state": "handed", "track": None}})
    r = run(STATUS, led2, env=env)
    check("status control: every state known -> exit 0", r.returncode == 0, f"rc={r.returncode}")
    check("status control: 'UNKNOWN STATE: none'", "UNKNOWN STATE: none" in r.stdout, r.stdout)

    # t4 -- the report half, offline: scope-lock probes read the given pull request lists ------
    # a separate mailbox whose names are already full (t2's fixture was rewritten in place)
    fx2 = os.path.join(tmp, "mb2")
    write_json(os.path.join(fx2, "index.json"), {"requests": {
        "c": {"room": "r", "repo": "o/one", "prs": ["1@abc"], "units": ["U1", "U2"]},
    }})
    prs = os.path.join(tmp, "prjson")
    write_json(os.path.join(prs, "o__one.json"), [
        {"number": 10, "state": "MERGED", "headRefName": "dec6/U1"},
        {"number": 11, "state": "OPEN", "headRefName": "dec6/U2"},
    ])
    lock = os.path.join(tmp, "lock.json")
    write_json(lock, ["U1", "U2", "U3"])
    out = os.path.join(tmp, "report.out")
    r = run(MERGED, "report", "--ledger", led, "--scope-lock", lock, "--mailbox", fx2,
            "--pr-json", prs, "--bm", os.path.join(tmp, "no-bm.py"),
            "--work", os.path.join(tmp, "work"), "--out", out, env=env)
    check("report: bars printed before the truth half", "BUILD    [" in r.stdout, r.stdout[:300])
    check("report: U1 counted merged by its own pull request",
          "SCOPE LOCK: 3 units; merged by their own pull request: 1" in r.stdout, r.stdout)
    check("report: U2 open, U3 unknown (the ledger names no repository for it)",
          "LOCKED-OPEN U2: open" in r.stdout and "LOCKED-OPEN U3: unknown" in r.stdout, r.stdout)
    check("report: the truth half says it was not run (no bm.py)",
          "no bm.py at" in r.stdout, r.stdout)
    check("report: exit 1 while anything is open", r.returncode == 1, f"rc={r.returncode}")
    check("report: wrote its out file", os.path.exists(out) and "BUILD    [" in open(out).read())
    check("report: the lane mailbox copy is where the work happened, not the mailbox",
          os.path.isdir(os.path.join(tmp, "work", "mailbox")))

    # t5 -- never a merge claim without a read: an unreadable list stays unknown --------------
    r = run(MERGED, "report", "--ledger", led, "--scope-lock", lock, "--mailbox", fx2,
            "--no-github", "--bm", os.path.join(tmp, "no-bm.py"),
            "--work", os.path.join(tmp, "work2"), env=env)
    check("report --no-github: nothing counted merged",
          "merged by their own pull request: 0" in r.stdout, r.stdout)
    check("report --no-github: every locked unit reads unknown",
          r.stdout.count("LOCKED-OPEN") == 3 and "unknown" in r.stdout, r.stdout)

    print("SELFTEST", "PASS" if not failures else "FAIL")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
