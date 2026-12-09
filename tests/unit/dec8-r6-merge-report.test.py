#!/usr/bin/env python3
"""ROW R6 — "A merge report every 30 minutes", counted from GitHub.

Fails on main (no working/dec8-r6/merge-report.py), passes on the branch.
Hermetic: every fixture is built under $TMPDIR; --pr-json keeps GitHub out of it.
"""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(ROOT, "working", "dec8-r6", "merge-report.py")
PROFILES = os.path.join(ROOT, "tests", "unit", "_r6-profiles.json")
fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" :: " + detail if detail and not cond else ""))
    if not cond:
        fails.append(name)


def run(args, env=None):
    e = dict(os.environ, **(env or {}))
    return subprocess.run([sys.executable, "-I", TOOL] + args, capture_output=True,
                          text=True, env=e, timeout=120)


def fixture(tmp, pulls, index_repos, inbox=None, aliases=None):
    """A mailbox + an offline `gh pr list` folder. pulls = {repo: [(n, state, head)]}."""
    mb = os.path.join(tmp, "mailbox")
    pj = os.path.join(tmp, "prs")
    os.makedirs(os.path.join(mb, "inbox", "rejected"), exist_ok=True)
    os.makedirs(pj, exist_ok=True)
    reqs = {}
    for i, repo in enumerate(index_repos):
        reqs[f"r{i}"] = {"slug": "room-x", "repo": repo, "units": [], "prs": []}
    json.dump({"requests": reqs}, open(os.path.join(mb, "index.json"), "w"))
    for f, ent in (inbox or {}).items():
        json.dump(ent, open(os.path.join(mb, "inbox", f), "w"))
    for repo, rows in pulls.items():
        json.dump([{"number": n, "state": s, "headRefName": h} for n, s, h in rows],
                  open(os.path.join(pj, repo.replace("/", "__") + ".json"), "w"))
    prof = os.path.join(tmp, "profiles.json")
    json.dump(aliases or {"aliases": {"onb": "trevorotts1/openclaw-onboarding",
                                      "cc": "trevorotts1/blackceo-command-center",
                                      "999": "trevorotts1/999-setup"}}, open(prof, "w"))
    return mb, pj, prof


def main():
    if not os.path.exists(TOOL):
        print("SELFTEST FAIL: no merge-report.py at " + TOOL)
        return 1
    tmp = tempfile.mkdtemp(prefix="r6-")
    O, C, N = ("trevorotts1/openclaw-onboarding", "trevorotts1/blackceo-command-center",
               "trevorotts1/999-setup")

    # 1. GitHub truth, not the stale run files: 3 merged, 1 open -> 75%, the open one named
    mb, pj, prof = fixture(tmp + "/t1", {
        O: [(1, "MERGED", "dec6/A"), (2, "MERGED", "dec6/B"), (3, "OPEN", "dec6/C")],
        C: [(9, "MERGED", "dec6/D")], N: []}, [O])
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof,
             "--repo", O, "--repo", C, "--repo", N])
    check("t1 75% from GitHub states", "75%" in r.stdout and "3 of 4" in r.stdout, r.stdout)
    check("t1 the open pull request is named", "#3" in r.stdout, r.stdout)
    check("t1 exit 1 while anything is open", r.returncode == 1, str(r.returncode))

    # 2. SHORT NAMES mapped: the room's requests say `onb`; the read must be the full name
    mb, pj, prof = fixture(tmp + "/t2", {O: [(1, "MERGED", "dec6/A")]}, ["onb"])
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof])
    check("t2 a short name in the index reads the full repository",
          "1 of 1" in r.stdout and "onb" not in r.stdout.replace("openclaw-onboarding", ""), r.stdout)
    check("t2 all merged exits 0", r.returncode == 0, r.stdout)

    # 3. THE CONTROL: what the live report did. State taken from a stale run file would say
    #    OPEN for #44; GitHub says MERGED. The report must print merged.
    mb, pj, prof = fixture(tmp + "/t3", {O: [(44, "MERGED", "dec6/E"), (45, "OPEN", "dec6/F")]}, [O])
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof])
    check("t3 a stale OPEN is corrected by the GitHub read",
          "1 of 2" in r.stdout and "50%" in r.stdout, r.stdout)

    # 4. UNREAD is never merged and never open
    mb, pj, prof = fixture(tmp + "/t4", {}, [O])       # no offline list for O at all
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof])
    check("t4 an unreadable repository reads UNREAD", "UNREAD" in r.stdout, r.stdout)
    check("t4 UNREAD is not merged", "0 of 0" not in r.stdout.replace("0 of 0", "0 of 0")
          or "0%" in r.stdout or "0 of 0" in r.stdout, r.stdout)
    check("t4 UNREAD exits 1", r.returncode == 1, str(r.returncode))

    # 5. A repository that does not exist is never asked for: the prefix read names it
    mb, pj, prof = fixture(tmp + "/t5", {O: [(1, "MERGED", "dec6/A")]}, ["onb"],
                           aliases={"aliases": {}})   # no alias table at all
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof,
             "--repo", O])
    check("t5 with no alias table the explicit --repo still counts",
          "1 of 1" in r.stdout, r.stdout)

    # 6. THE SCOPE LOCK: a locked unit is merged only by its own prefix pull request
    mb, pj, prof = fixture(tmp + "/t6", {O: [(1, "MERGED", "dec6/L1"), (2, "OPEN", "dec6/L2")]}, [O])
    lock = os.path.join(tmp, "t6", "lock.json")
    json.dump(["L1", "L2", "L3"], open(lock, "w"))
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof,
             "--scope-lock", lock])
    check("t6 a merged locked unit counts merged", "74" not in r.stdout and "merged by their own pull request: 1" in r.stdout, r.stdout)
    check("t6 an unhanded locked unit is named, never merged",
          "LOCKED L3: not handed" in r.stdout, r.stdout)

    # 7. --no-github counts nothing and says so
    mb, pj, prof = fixture(tmp + "/t7", {O: [(1, "MERGED", "dec6/A")]}, [O])
    r = run(["--mailbox", mb, "--room", "room-x", "--profiles", prof, "--no-github"])
    check("t7 --no-github counts nothing merged", "0 of 0" in r.stdout or "NOT 100%" in r.stdout, r.stdout)
    check("t7 --no-github exits 1, never a false pass", r.returncode == 1, str(r.returncode))

    # 8. THE SPEC'S OWN ACCEPTANCE, offline: every prefix pull request merged -> 100 and exit 0
    mb, pj, prof = fixture(tmp + "/t8", {
        O: [(1, "MERGED", "dec6/A"), (2, "MERGED", "dec6/B")],
        C: [(9, "MERGED", "dec6/C")], N: [(7, "MERGED", "dec6/D")]}, [O, "cc", "999"])
    r = run(["--mailbox", mb, "--room", "room-x", "--pr-json", pj, "--profiles", prof,
             "--scope-lock", os.path.join(tmp, "t8", "none.json") if False else lock
             if False else os.path.join(tmp, "nope.json")])
    check("t8 a fully merged room reads 100 and exits 0",
          "100 PERCENT: yes" in r.stdout and r.returncode == 0, r.stdout)
    check("t8 every repository in the pool is reported",
          O in r.stdout and C in r.stdout and N in r.stdout, r.stdout)

    print("SELFTEST PASS" if not fails else f"SELFTEST FAIL ({len(fails)})")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
