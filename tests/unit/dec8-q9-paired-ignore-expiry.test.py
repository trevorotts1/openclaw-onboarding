#!/usr/bin/env python3
"""Q9: the 'known red' pairing ignore retires itself the moment the check is green on main.

Trevor's order (Dec 8, row Q9): "The 'known red' pairing check is ignored only
until pull request 4151 lands." The audit found 4151 still open and the ignore
still on after 30 hours. Neither fact is in a repository: the ignore is the
batch-merger profiles.json on the operator Mac, and 4151's content landed on
onboarding main as 421b76d55.

This test drives working/dec8-q9/paired-ignore-expiry.py hermetically: fixture
profiles and fixture run histories, no `gh`, no live file, nothing written.

Fails on main: the tool and its declaration do not exist there.
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(ROOT, "working", "dec8-q9", "paired-ignore-expiry.py")
DECL = os.path.join(ROOT, "working", "dec8-q9", "temporary-ignores.json")
PAIRED = "Real paired onboarding invitation acceptance (no skips, no ticket)"
CC = "trevorotts1/blackceo-command-center"
ONB = "trevorotts1/openclaw-onboarding"

failures = []


def check(name, cond, detail=""):
    if cond:
        print("PASS " + name)
    else:
        failures.append(name)
        print("FAIL " + name + ((" :: " + detail) if detail else ""))


def profiles(cc_ignore=(PAIRED,), onb_ignore=("compact core + pointer stamping contracts",)):
    return {"default": {}, CC: {"expect_checks": True, "ignore_checks": list(cc_ignore)},
            ONB: {"expect_checks": True, "ignore_checks": list(onb_ignore)}}


def history(conclusion, run=48262625922, sha="e79589514556f9ce41a64e1440b2409c1b0a4d03"):
    return {"repo": CC, "runs": [{"databaseId": run, "headSha": sha,
            "jobs": [{"name": PAIRED, "conclusion": conclusion},
                     {"name": "QC Command Center", "conclusion": "success"}]}]}


def run(tmp, prof, hist=None, extra=()):
    pp = os.path.join(tmp, "profiles.json")
    json.dump(prof, open(pp, "w"))
    argv = [sys.executable, "-I", TOOL, "--profiles", pp, "--declared", DECL, "--json"] + list(extra)
    if hist is not None:
        hp = os.path.join(tmp, "history-%s.json" % abs(hash(json.dumps(hist))))
        json.dump(hist, open(hp, "w"))
        argv += ["--history", hp]
    env = dict(os.environ, TMPDIR=os.path.join(tmp, "t"))
    os.makedirs(env["TMPDIR"], exist_ok=True)
    p = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=60)
    out = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {"results": []}
    return p.returncode, {r["check"]: r["verdict"] for r in out.get("results", [])}, p.stdout + p.stderr


def main():
    for path in (TOOL, DECL):
        if not os.path.isfile(path):
            print("FAIL the Q9 tool/declaration does not exist on this branch: " + path)
            print("TESTS FAIL 1")
            return 1

    tmp = tempfile.mkdtemp(prefix="q9-")
    try:
        print("== 1. the check is green on main -> the ignore is EXPIRED (Trevor's stated trigger)")
        rc, v, log = run(tmp, profiles(), history("success"))
        check("green paired check marks the ignore EXPIRED", v.get(PAIRED) == "EXPIRED", log[-500:])
        check("an EXPIRED ignore exits 1", rc == 1, "rc=%d" % rc)
        check("the permanent onboarding ignore stays PERMANENT", v.get("compact core + pointer stamping contracts") == "PERMANENT", str(v))

        print("== 2. the check is red on main -> the ignore is JUSTIFIED (it is doing real work)")
        rc, v, log = run(tmp, profiles(), history("failure"))
        check("red paired check keeps the ignore (JUSTIFIED)", v.get(PAIRED) == "JUSTIFIED", log[-500:])
        check("nothing expired -> exit 0", rc == 0, "rc=%d" % rc)

        print("== 3. unread is never green: absent, skipped, cancelled, no history")
        for concl, label in (("__absent__", "absent"), ("skipped", "skipped"), ("cancelled", "cancelled"), (None, "no history")):
            rc, v, log = run(tmp, profiles(), None if concl is None else history(concl))
            check("%s reads UNREAD, never EXPIRED" % label, v.get(PAIRED) == "UNREAD", log[-400:])
            check("%s exits 2" % label, rc == 2, "rc=%d" % rc)

        print("== 4. after the Mac removes the entry the same tool reads RETIRED")
        rc, v, log = run(tmp, profiles(cc_ignore=()), history("success"))
        check("removed entry reads RETIRED", v.get(PAIRED) == "RETIRED", log[-400:])
        check("nothing left to do -> exit 0", rc == 0, "rc=%d" % rc)

        print("== 5. a live ignore no declaration covers is UNCLASSIFIED, never a pass")
        rc, v, log = run(tmp, profiles(cc_ignore=(PAIRED, "some future ignore")), history("failure"))
        check("undeclared live ignore reads UNCLASSIFIED", v.get("some future ignore") == "UNCLASSIFIED", log[-400:])
        check("UNCLASSIFIED exits 2", rc == 2, "rc=%d" % rc)

        print("== 6. an unreadable profiles file is UNREAD, exit 2")
        bp = os.path.join(tmp, "broken.json")
        open(bp, "w").write("{not json")
        p = subprocess.run([sys.executable, "-I", TOOL, "--profiles", bp, "--declared", DECL],
                           capture_output=True, text=True, timeout=60)
        check("unreadable profiles reads UNREAD", "UNREAD profiles.json" in p.stdout, p.stdout[-300:])
        check("unreadable profiles exits 2", p.returncode == 2, "rc=%d" % p.returncode)

        print("== 7. nothing is ever written: the tool has no write-mode open")
        src = open(TOOL, encoding="utf-8").read()
        check("no write-mode open", '"w"' not in src and "'w'" not in src, "a write-mode open is present")
        check("no .write( call in the tool body", ".write(" not in src.split('if __name__', 1)[0], "a .write( call is present")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if failures:
        print("TESTS FAIL %d" % len(failures))
        return 1
    print("RESULT PASS 17 of 17")
    return 0


if __name__ == "__main__":
    sys.exit(main())
