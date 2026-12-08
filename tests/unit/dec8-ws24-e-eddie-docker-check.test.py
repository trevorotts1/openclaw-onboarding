#!/usr/bin/env python3
"""WS24-e: a background, non-blocking Docker check of a merged repository's main on Eddie's Mac mini.

Trevor's order (Dec 6, audit P10#53; status row Q7): "Run a background, non-blocking Docker check of
main on Eddie after each merge." The check must write its result to the batch-merge room's outbox and
must NEVER block a merge. Eddie has not been contacted: a live run needs Trevor's permission.

This test runs the candidate at working/dec8-ws24/24-e/eddie-docker-check.py against a phantom room
under $TMPDIR and a stand-in `ssh` (the real ssh is never reached). It touches nothing live.

Fails on main: the candidate file does not exist there.
"""
import json
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CANDIDATE = os.path.join(ROOT, "working", "dec8-ws24", "24-e", "eddie-docker-check.py")

failures = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ((" :: " + detail) if detail and not cond else ""))
    if not cond:
        failures.append(name)


def run(*args, env=None):
    return subprocess.run([sys.executable, "-I", CANDIDATE] + list(args), capture_output=True,
                          text=True, env=env, timeout=120)


def fake_ssh(directory):
    os.makedirs(directory, exist_ok=True)
    calls = os.path.join(directory, "ssh.calls")
    p = os.path.join(directory, "ssh")
    with open(p, "w") as fh:
        fh.write("#!/bin/sh\nprintf '%s\\n' \"$*\" >> '" + calls + "'\necho DOCKER_OK; echo EDDIE_IMAGE_OK\n")
    os.chmod(p, 0o755)
    return directory


def main():
    if not os.path.exists(CANDIDATE):
        check("candidate exists", False, CANDIDATE + " is missing")
        return 1
    tmp_root = os.environ.get("TMPDIR")
    if not tmp_root:
        check("TMPDIR is set (Part 0A: this test never writes to $HOME, /tmp or the repo)", False,
              "export TMPDIR=<lane>/tmp before running")
        return 1
    tmp = os.path.join(tmp_root, "ws24e-test")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    os.makedirs(tmp)
    env = dict(os.environ, TMPDIR=tmp)
    env.pop("EDDIE_DOCKER_CHECK_LIVE", None)

    # 1. dry mode: prints the command and the landing path, contacts nothing, needs no permission
    r = run(env=env)
    out = r.stdout
    check("dry mode exits 0", r.returncode == 0, r.stderr[-400:])
    check("dry mode prints the ssh command", "ssh command:    ssh -o BatchMode=yes" in out)
    check("dry mode names Eddie's host", "rescue-eddie-otts" in out)
    check("dry mode prints where the result lands", "/outbox/<room>/docker-check/<request>.json" in out)
    check("dry mode names the live gate (Trevor's permission)", "EDDIE_DOCKER_CHECK_LIVE=1" in out)
    check("dry mode contacts nothing", "DRY RUN, nothing is contacted" in out)

    # 2. the live gate: --live alone is a refusal and nothing is contacted
    room = os.path.join(tmp, "room")
    res = os.path.join(room, "outbox", "r1", "req.result.json")
    os.makedirs(os.path.dirname(res))
    json.dump({"kind": "batch-merge-result", "status": "MERGED", "repo": "trevorotts1/openclaw-onboarding",
               "main_sha": "a" * 40}, open(res, "w"))
    fbin = fake_ssh(os.path.join(tmp, "bin"))
    env_ssh = dict(env, PATH=fbin + os.pathsep + env.get("PATH", ""))
    r = run("--check-one", res, "--live", "--room-dir", room, "--state-dir", os.path.join(tmp, "s1"), env=env_ssh)
    check("--live without the env gate is refused (exit 2)", r.returncode == 2, "rc=%d" % r.returncode)
    check("the refusal names Trevor's permission", "Trevor's permission" in r.stdout + r.stderr)
    check("the refusal contacted nothing", not os.path.exists(os.path.join(fbin, "ssh.calls")))

    # 3. a live watch pass with the stand-in: one background check, result in the docker-check sub-folder
    env_live = dict(env_ssh, EDDIE_DOCKER_CHECK_LIVE="1")
    r = run("--watch", "--once", "--live", "--room-dir", room, "--state-dir", os.path.join(tmp, "s2"), env=env_live)
    check("live watch pass exits 0", r.returncode == 0, r.stderr[-400:])
    loose = sorted(os.listdir(os.path.dirname(res)))
    check("no loose .json added to the room folder (bm.py truth would read it as a bounce)",
          loose == ["req.result.json"], str(loose))
    target = os.path.join(room, "outbox", "r1", "docker-check", "req.json")
    for _ in range(200):
        if os.path.exists(target):
            break
        time.sleep(0.05)
    check("the result landed in outbox/<room>/docker-check/", os.path.exists(target))
    check("the ssh stand-in was called (nothing reached Eddie)", os.path.exists(os.path.join(fbin, "ssh.calls")))
    if os.path.exists(target):
        rec = json.load(open(target))
        check("status OK when both markers are seen", rec.get("status") == "OK", json.dumps(rec)[:300])
        check("the result names the repository and its main sha",
              rec.get("repo") == "trevorotts1/openclaw-onboarding" and rec.get("main_sha") == "a" * 40)
        check("the result holds the command it ran", "ssh -o BatchMode=yes" in (rec.get("command") or ""))
        check("the result says what it proves (Eddie's gate, not the suite)",
              rec.get("scope") == "eddie-docker-gate-only")

    # 4. a broken result reads UNREAD, never OK
    bad = os.path.join(room, "outbox", "r1", "no-repo.result.json")
    json.dump({"kind": "batch-merge-result", "status": "MERGED", "repo": ""}, open(bad, "w"))
    r = run("--check-one", bad, "--live", "--room-dir", room, "--state-dir", os.path.join(tmp, "s3"), env=env_live)
    check("a result with no repo reads UNREAD", "UNREAD" in r.stdout + r.stderr, r.stdout[-300:])

    # 5. an unreachable box is UNREAD, never "Docker not healthy": an ssh that fails prints no marker
    deadbin = os.path.join(tmp, "deadbin")
    os.makedirs(deadbin, exist_ok=True)
    dead = os.path.join(deadbin, "ssh")
    with open(dead, "w") as fh:
        fh.write("#!/bin/sh\necho 'ssh: connect to host: Operation timed out' >&2\nexit 255\n")
    os.chmod(dead, 0o755)
    env_dead = dict(env_live, PATH=deadbin + os.pathsep + env.get("PATH", ""))
    r = run("--check-one", res, "--live", "--room-dir", room, "--state-dir", os.path.join(tmp, "s4"), env=env_dead)
    check("an unreachable Eddie reads UNREAD (not NOT_OK, not OK)", "UNREAD" in r.stdout + r.stderr, r.stdout[-300:])

    print("\nRESULT " + ("PASS" if not failures else "FAIL (%d)" % len(failures)))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
