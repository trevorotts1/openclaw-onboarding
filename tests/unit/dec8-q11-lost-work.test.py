#!/usr/bin/env python3
"""Q11 test: the three things the December 7 home-folder wipe left lost or reverted are rebuilt
as CANDIDATES that provably do their job, and each fails on main because the candidate is absent.

Order row Q11 (ALL-TREVOR-ORDERS-STATUS.md Q11, BUILT-BUT-BROKEN):
  "Two scheduled jobs still fail (their scripts were lost); one watchdog setting is still
   reverted; the restore question to Trevor is still open."   Sources P7#34, P10#63.
The three items:
  1. ~/.claude/tools/auto-handin.py        -> working/dec8-q11/auto-handin.py       (LOST-WORK-AUDIT L1)
  2. ~/.claude/tools/bm-docker-watch.py    -> working/dec8-q11/bm-docker-watch.py   (LOST-WORK-AUDIT L2)
  3. ~/.local/bin/9router-watchdog.sh      -> working/dec8-q11/9router-watchdog-patch.sh (LOST-WORK-AUDIT R1)

Nothing live is touched: every fixture is built under $TMPDIR; gh and osascript are fixtures on
PATH; launchctl is never called (the watchdog tool's --dry-run is the only watchdog entry point
used). On main the three candidates do not exist, so every behavioural case fails there.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
Q11 = os.path.join(ROOT, "working", "dec8-q11")
AUTO_HANDIN = os.path.join(Q11, "auto-handin.py")
BM_WATCH = os.path.join(Q11, "bm-docker-watch.py")
WD_PATCH = os.path.join(Q11, "9router-watchdog-patch.sh")

failures = []


def check(name, cond, detail=""):
    if cond:
        print("PASS " + name)
    else:
        failures.append(name)
        print("FAIL " + name + ((" :: " + detail) if detail else ""))


def write(path, text, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    if mode is not None:
        os.chmod(path, mode)


def write_json(path, obj):
    write(path, json.dumps(obj, indent=1))


def run_script(script, env, *args, timeout=120):
    e = dict(os.environ)
    e.update(env)
    e["TMPDIR"] = env.get("TMPDIR", os.environ.get("TMPDIR", tempfile.gettempdir()))
    p = subprocess.run([sys.executable, "-I", script] + list(args), capture_output=True, text=True, env=e,
                       timeout=timeout)
    return p.stdout, p.stderr, p.returncode


def fake_gh(bindir, mapping):
    """A gh fixture: `gh pr view <pr> --repo <repo> --json state,headRefOid` answers from `mapping`
    {(repo, pr): (state, head)}; a pr absent from the map exits 1 (a call that could not run)."""
    p = os.path.join(bindir, "gh")
    body = """#!/bin/sh
# fixture gh: pr view <pr> --repo <repo> --json state,headRefOid
pr="$3"; repo="$5"
key="$repo $pr"
while IFS='=' read -r k v; do
  if [ "$k" = "$key" ]; then
    printf '%s' "$v"; exit 0
  fi
done < "@MAP@"
echo "no such pull request" >&2; exit 1
""".replace("@MAP@", os.path.join(bindir, "gh-map"))
    lines = []
    for (repo, pr), (state, head) in mapping.items():
        lines.append("%s %s=%s" % (repo, pr, json.dumps({"state": state, "headRefOid": head})))
    write(os.path.join(bindir, "gh-map"), "\n".join(lines) + ("\n" if lines else ""))
    write(p, body, 0o755)
    return p


def fake_osascript(bindir):
    p = os.path.join(bindir, "osascript")
    write(p, "#!/bin/sh\necho \"$@\" >> \"%s/notified\"\n" % bindir, 0o755)
    return p


# ---------------------------------------------------------------- unit 1: auto-handin.py
def test_auto_handin(tmp):
    print("--- unit 1: auto-handin.py ---")
    check("a1 candidate exists", os.path.isfile(AUTO_HANDIN))
    if not os.path.isfile(AUTO_HANDIN):
        return
    state = os.path.join(tmp, "ah-state")
    mailbox = os.path.join(tmp, "ah-mailbox")
    os.makedirs(os.path.join(mailbox, "inbox"), exist_ok=True)
    os.makedirs(os.path.join(mailbox, "inbox", "done"), exist_ok=True)
    os.makedirs(mailbox, exist_ok=True)
    bindir = os.path.join(tmp, "ah-bin")
    os.makedirs(bindir, exist_ok=True)
    job = os.path.join(tmp, "ah-job")
    os.makedirs(os.path.join(job, "control"), exist_ok=True)
    os.makedirs(os.path.join(job, "tickets"), exist_ok=True)
    sha_ok = "a" * 40
    sha_fail = "b" * 40
    sha_moved = "c" * 40
    sha_inbox = "d" * 40
    sha_head_moved = "e" * 40
    units = {
        "GOOD": {"state": "passed", "pr": 101, "commit": sha_ok, "repo": "onb",
                 "ticket": "tickets/GOOD.json"},
        "FAILT": {"state": "passed", "pr": 102, "commit": sha_fail, "repo": "onb",
                  "ticket": "tickets/FAILT.json"},
        "MOVED": {"state": "passed", "pr": 103, "commit": sha_moved, "repo": "onb",
                  "ticket": "tickets/MOVED.json"},
        "INBOX": {"state": "passed", "pr": 104, "commit": sha_inbox, "repo": "cc",
                  "ticket": "tickets/INBOX.json"},
        "NOTPASSED": {"state": "built", "pr": 105, "commit": "f" * 40, "repo": "onb",
                      "ticket": "tickets/NOTPASSED.json"},
    }
    write_json(os.path.join(job, "control", "ledger.json"), {"units": units})
    write_json(os.path.join(job, "tickets", "GOOD.json"), {"verdict": "PASS", "sha": sha_ok})
    write_json(os.path.join(job, "tickets", "FAILT.json"), {"verdict": "PASS", "sha": sha_fail})
    write_json(os.path.join(job, "tickets", "MOVED.json"), {"verdict": "PASS", "sha": sha_moved})
    write_json(os.path.join(job, "tickets", "INBOX.json"), {"verdict": "PASS", "sha": sha_inbox})
    # a FAIL ticket for the FAILT unit's head, in the same folder (the Dec 7 2:16 AM rule)
    write_json(os.path.join(job, "tickets", "FAILT-qc.json"), {"verdict": "FAIL", "sha": sha_fail})
    write_json(os.path.join(mailbox, "inbox", "done", "old.json"),
               {"prs": ["104@%s" % sha_inbox], "room": "r"})
    write_json(os.path.join(state, "active-jobs.json"),
               [{"room": "q11room", "job": job, "ledger": "control/ledger.json",
                 "branch_prefixes": ["dec8/"]}])
    fake_gh(bindir, {
        ("trevorotts1/openclaw-onboarding", "101"): ("OPEN", sha_ok),
        ("trevorotts1/openclaw-onboarding", "102"): ("OPEN", sha_fail),
        ("trevorotts1/openclaw-onboarding", "103"): ("OPEN", sha_head_moved),
        ("trevorotts1/blackceo-command-center", "104"): ("OPEN", sha_inbox),
    })
    env = {"AUTO_HANDIN_STATE": state, "BM_MAILBOX": mailbox, "PATH": bindir + ":" + os.environ.get("PATH", ""),
           "AUTO_HANDIN_GH": os.path.join(bindir, "gh"), "TMPDIR": os.path.join(tmp, "ah-tmp")}
    os.makedirs(env["TMPDIR"], exist_ok=True)
    out, err, rc = run_script(AUTO_HANDIN, env, "--dry-run")
    check("a2 dry run exits 0", rc == 0, "rc=%d err=%s" % (rc, err[-300:]))
    check("a3 the PASS unit is handed in (dry)", "HAND  GOOD onb#101" in out, out[-400:])
    check("a4 a FAIL ticket for the head is skipped by name (Dec 7 rule)",
          "SKIP FAIL ticket" in out and "FAILT" in out, out[-400:])
    check("a5 a head that moved on GitHub is skipped",
          "SKIP  MOVED onb#103" in out and "GitHub says" in out, out[-400:])
    check("a6 a pr@sha already in inbox/done is skipped", "SKIP  INBOX cc#104" in out, out[-400:])
    check("a7 a unit not in state passed is never read", "NOTPASSED" not in out, out[-400:])
    check("a8 dry run writes no request and no log",
          os.listdir(os.path.join(mailbox, "inbox")) == ["done"] and
          not os.path.exists(os.path.join(state, "auto-handin.log")),
          str(os.listdir(os.path.join(mailbox, "inbox"))))
    out, err, rc = run_script(AUTO_HANDIN, env)
    check("a9 real run exits 0", rc == 0, "rc=%d err=%s" % (rc, err[-300:]))
    req = [n for n in os.listdir(os.path.join(mailbox, "inbox")) if n.endswith(".json")]
    check("a10 exactly one request file, named q11room-auto-onb-<epoch>.json",
          len(req) == 1 and req[0].startswith("q11room-auto-onb-"), str(req))
    if req:
        body = json.load(open(os.path.join(mailbox, "inbox", req[0])))
        check("a11 request holds the pr@sha, the unit, the qc sha+ticket and no pregreen",
              body.get("prs") == ["101@%s" % sha_ok] and body.get("units") == ["GOOD"] and
              body.get("qc", {}).get("101", {}).get("sha") == sha_ok and "pregreen" not in body,
              json.dumps(body)[:400])
        check("a12 request names its room and the handin by-line",
              body.get("room") == "q11room" and "auto-handin.py" in body.get("handin", {}).get("by", ""),
              json.dumps(body)[:400])
    log = os.path.join(state, "auto-handin.log")
    check("a13 one log line written", os.path.isfile(log) and len(open(log).read().splitlines()) == 1,
          open(log).read() if os.path.isfile(log) else "no log")
    out2, _, rc2 = run_script(AUTO_HANDIN, env)
    req2 = [n for n in os.listdir(os.path.join(mailbox, "inbox")) if n.endswith(".json")]
    check("a14 second run hands nothing in (idempotent: already in the mailbox)",
          rc2 == 0 and len(req2) == 1 and "handed=0" in out2, out2[-300:])
    # failure path: a gh that cannot run makes the unit UNDETERMINED, never handed
    for f in [n for n in os.listdir(os.path.join(mailbox, "inbox")) if n.endswith(".json")]:
        os.remove(os.path.join(mailbox, "inbox", f))
    write(os.path.join(bindir, "gh-broken"), "#!/bin/sh\nexit 1\n", 0o755)
    env_broken = dict(env, AUTO_HANDIN_GH=os.path.join(bindir, "gh-broken"))
    out3, _, rc3 = run_script(AUTO_HANDIN, env_broken)
    check("a15 a gh failure is UNDETERMINED per unit, nothing handed in",
          rc3 == 0 and "UNDETERMINED" in out3 and "handed=0" in out3, out3[-300:])
    # tooling: no active-jobs.json
    env_none = dict(env, AUTO_HANDIN_STATE=os.path.join(tmp, "ah-empty"))
    out4, _, rc4 = run_script(AUTO_HANDIN, env_none)
    check("a16 a missing active-jobs.json is TOOLING FAILURE rc=2", rc4 == 2 and "TOOLING FAILURE" in out4,
          "rc=%d %s" % (rc4, out4[-200:]))


# ---------------------------------------------------------------- unit 2: bm-docker-watch.py
def test_bm_watch(tmp):
    print("--- unit 2: bm-docker-watch.py ---")
    check("b1 candidate exists", os.path.isfile(BM_WATCH))
    if not os.path.isfile(BM_WATCH):
        return
    root = os.path.join(tmp, "bmw")
    state = os.path.join(root, "state")
    store = os.path.join(root, "store")
    mailbox = os.path.join(root, "mailbox")
    os.makedirs(os.path.join(store, "runs", "run-bad"), exist_ok=True)
    os.makedirs(os.path.join(store, "runs", "run-good"), exist_ok=True)
    os.makedirs(os.path.join(store, "runs", "run-old"), exist_ok=True)
    os.makedirs(os.path.join(mailbox, "inbox"), exist_ok=True)
    os.makedirs(state, exist_ok=True)
    profiles = os.path.join(root, "profiles.json")
    write_json(profiles, {
        "trevorotts1/openclaw-onboarding": {"pregreen_docker": True, "pregreen_required": True},
        "trevorotts1/blackceo-command-center": {"pregreen_docker": True, "pregreen_required": True},
        "trevorotts1/999-setup": {"pregreen_docker": False, "pregreen_required": None},
        "trevorotts1/blackceo-fleet-ops": {"pregreen_docker": False, "pregreen_required": False},
    })
    gate = os.path.join(state, "bm-docker-gate.json")
    since = int(time.time()) - 3600
    write_json(gate, {"required_since": since})
    # run-bad: MERGED with no PASS before it. run-good: PASS then MERGED. run-old: before the gate.
    write_json(os.path.join(store, "runs", "run-bad", "ledger.json"),
               {"run": "run-bad", "started": since + 10,
                "events": ["11:00 AM Eastern MERGED #7 via batch #9 -> abc1234"]})
    write_json(os.path.join(store, "runs", "run-good", "ledger.json"),
               {"run": "run-good", "started": since + 10,
                "events": ["11:00 AM Eastern PREGREEN_PASS: batch #8 headdead",
                           "11:10 AM Eastern MERGED #8 via batch #8 -> headdead"]})
    write_json(os.path.join(store, "runs", "run-old", "ledger.json"),
               {"run": "run-old", "started": since - 7200,
                "events": ["09:00 AM Eastern MERGED #1 via batch #2 -> 1111111"]})
    # check C: one stale passed unit in no inbox
    job = os.path.join(root, "job")
    os.makedirs(os.path.join(job, "control"), exist_ok=True)
    write_json(os.path.join(job, "control", "ledger.json"),
               {"units": {"STALE": {"state": "passed", "pr": 201, "commit": "9" * 40, "repo": "onb",
                                    "ticket": "tickets/STALE.json"}}})
    write_json(os.path.join(job, "tickets", "STALE.json"), {"verdict": "PASS", "sha": "9" * 40})
    old = time.time() - 3600
    os.utime(os.path.join(job, "tickets", "STALE.json"), (old, old))
    write_json(os.path.join(state, "active-jobs.json"),
               [{"room": "q11room", "job": job, "ledger": "control/ledger.json"}])
    bindir = os.path.join(root, "bin")
    fake_osascript(bindir)
    env = {"BMW_STATE": state, "BMW_JOBS": os.path.join(state, "active-jobs.json"),
           "BMW_GATE": gate, "BMW_LOG": os.path.join(state, "bm-violations.log"),
           "BMW_PROFILES": profiles, "BMW_STORE": store, "BMW_MAILBOX": mailbox,
           "PATH": bindir + ":" + os.environ.get("PATH", ""), "TMPDIR": os.path.join(tmp, "bmw-tmp")}
    os.makedirs(env["TMPDIR"], exist_ok=True)
    out, err, rc = run_script(BM_WATCH, env, "--no-notify")
    check("b2 exits 0 when the checks ran", rc == 0, "rc=%d err=%s" % (rc, err[-300:]))
    check("b3 check A names the profiles that do not require the gate",
          "trevorotts1/999-setup: pregreen_docker is false" in out and
          "trevorotts1/999-setup: pregreen_required is null" in out and
          "trevorotts1/blackceo-fleet-ops: pregreen_docker is false" in out, out[-500:])
    check("b4 check B names the bad run only", "run-bad" in out and "run-good" not in out and
          "run-old" not in out, out[-500:])
    check("b5 check C names the stale passed unit", "STALE" in out and "no inbox folder" in out, out[-500:])
    vlog = os.path.join(state, "bm-violations.log")
    n1 = len(open(vlog).read().splitlines()) if os.path.isfile(vlog) else 0
    check("b6 every finding reached the violations log", n1 >= 4, "lines=%d" % n1)
    out2, _, rc2 = run_script(BM_WATCH, env, "--no-notify")
    check("b7 second run writes nothing new (dedupe by the log)", rc2 == 0 and "clean: 0 findings" not in out2
          and len(open(vlog).read().splitlines()) == n1, out2[-300:])
    # a clean fixture: everything true, no stale unit
    clean = os.path.join(tmp, "bmw-clean")
    shutil.copytree(root, clean, dirs_exist_ok=True)
    profiles2 = os.path.join(clean, "profiles.json")
    write_json(profiles2, {k: {"pregreen_docker": True, "pregreen_required": True} for k in
                           ("trevorotts1/openclaw-onboarding", "trevorotts1/blackceo-command-center",
                            "trevorotts1/999-setup", "trevorotts1/blackceo-fleet-ops")})
    shutil.rmtree(os.path.join(clean, "store", "runs", "run-bad"))
    os.remove(os.path.join(clean, "job", "tickets", "STALE.json"))
    write_json(os.path.join(clean, "state", "active-jobs.json"),
               [{"room": "q11room", "job": os.path.join(clean, "job"), "ledger": "control/ledger.json"}])
    env2 = dict(env, BMW_PROFILES=profiles2, BMW_STORE=os.path.join(clean, "store"),
                BMW_JOBS=os.path.join(clean, "state", "active-jobs.json"),
                BMW_LOG=os.path.join(clean, "state", "clean-violations.log"))
    out3, _, rc3 = run_script(BM_WATCH, env2, "--no-notify")
    check("b8 a clean fixture prints clean and exits 0", rc3 == 0 and "clean: 0 findings" in out3, out3[-300:])
    # unreadable gate is a TOOLING FAILURE when check B needs it -> the fact is reported, never a pass
    env3 = dict(env, BMW_LOG=os.path.join(clean, "state", "g-violations.log"),
                BMW_PROFILES=profiles2, BMW_STORE=os.path.join(clean, "store"),
                BMW_JOBS=os.path.join(clean, "state", "active-jobs.json"),
                BMW_GATE=os.path.join(clean, "state", "absent-gate.json"))
    out4, _, rc4 = run_script(BM_WATCH, env3, "--no-notify")
    check("b9 a missing gate file is reported, never read as clean", rc4 == 0 and "required_since" in out4,
          out4[-300:])


# ---------------------------------------------------------------- unit 3: 9router-watchdog-patch.sh
def test_watchdog_patch(tmp):
    print("--- unit 3: 9router-watchdog-patch.sh ---")
    check("c1 candidate exists", os.path.isfile(WD_PATCH))
    if not os.path.isfile(WD_PATCH):
        return
    # Hermetic fixture: a minimal October-6-shaped watchdog under $TMPDIR. The
    # patched tool runs anywhere (CI is Ubuntu: no live watchdog, no drive).
    # ponytail: the fixture carries only the lines the two patches touch; the
    # patch tool proves its writes with bash -n + a --dry-run that must exit <=1.
    fixture = os.path.join(tmp, "wd-fixture", "9router-watchdog.sh")
    os.makedirs(os.path.dirname(fixture), exist_ok=True)
    write(fixture, "\n".join([
        "#!/bin/bash",
        'LOG_DIR="${R9W_LOGDIR:-$HOME/.9router/logs}"',
        'LOG="$LOG_DIR/watchdog.log"',
        'STATE="$LOG_DIR/watchdog.state"',
        "",
        "COOLDOWN=600        # seconds between repair attempts (was 180; 23:09+23:14 double-kickstart fit inside 180s)",
        "MAX_RESTARTS=5      # per WINDOW, then stop and alert instead of looping",
        "WINDOW=1800         # 30 minutes",
        "BOOT_WAIT=90        # seconds to wait for the listener after a repair",
        'PROBE_TIMEOUT="${R9W_PROBE_TIMEOUT:-10}"  # per-probe curl -m; overridable only for tests',
        "# BUSY_GRACE: a router that ACCEPTS connections but does not answer (curl 28) is",
        "# busy, not dead -- a kickstart would kill every in-flight stream (21:18 2026-10-06",
        "# outage). Only if it stays busy continuously this long is it treated as a hang.",
        'BUSY_GRACE="${R9W_BUSY_GRACE:-300}"',
        '[ "${1:-}" = "--dry-run" ] && exit 0',
        "exit 0",
        "",
    ]), 0o755)
    before = open(fixture).read()
    check("c2 the fixture is the October 6 shape (PROBE_TIMEOUT default 10, no lock)",
          'PROBE_TIMEOUT="${R9W_PROBE_TIMEOUT:-10}"' in before and "RUNLOCK" not in before)
    env = dict(os.environ)
    env["TMPDIR"] = os.path.join(tmp, "wd-tmp")
    os.makedirs(env["TMPDIR"], exist_ok=True)
    env["Q11_WATCHDOG"] = fixture
    p = subprocess.run(["bash", WD_PATCH, "--dry-run"], capture_output=True, text=True, env=env, timeout=120)
    check("c3 dry run: patches forward-apply, reports the two settings it would set, exits 0",
          p.returncode == 0 and "PROBE_TIMEOUT default=60" in p.stdout and "lock=present" in p.stdout,
          ("rc=%d " % p.returncode) + (p.stdout + p.stderr)[-400:])
    check("c4 dry run did not write the fixture", open(fixture).read() == before)
    check("c5 no kept copy was made by a dry run",
          not [n for n in os.listdir(os.path.dirname(fixture)) if n.startswith(".9router-watchdog.sh.q11-before-")])
    # apply against the fixture in its own temp dir, never a live file
    copy = fixture
    env2 = dict(env)
    p2 = subprocess.run(["bash", WD_PATCH, "--apply"], capture_output=True, text=True, env=env2, timeout=120)
    check("c6 apply to a copy exits 0 and prints APPLIED",
          p2.returncode == 0 and "APPLIED PROBE_TIMEOUT default=60 lock=present" in p2.stdout,
          ("rc=%d " % p2.returncode) + (p2.stdout + p2.stderr)[-400:])
    body = open(copy).read() if os.path.isfile(copy) else ""
    check("c7 applied copy: default is 60", 'PROBE_TIMEOUT="${R9W_PROBE_TIMEOUT:-60}"' in body)
    check("c8 applied copy: the single-run lock is present", 'RUNLOCK=' in body and "mkdir \"$RUNLOCK\"" in body)
    p3 = subprocess.run(["bash", "-n", copy], capture_output=True, text=True, env=env2)
    check("c9 applied copy parses (bash -n)", p3.returncode == 0, p3.stderr[-300:])
    kept = [n for n in os.listdir(os.path.dirname(copy)) if n.startswith(".9router-watchdog.sh.q11-before-")]
    check("c10 apply kept one timestamped copy of the file it replaced", len(kept) == 1, str(kept))
    if kept:
        p4 = subprocess.run(["bash", WD_PATCH, "--rollback"], capture_output=True, text=True, env=env2, timeout=120)
        check("c11 rollback exits 0 and restores the kept copy byte for byte",
              p4.returncode == 0 and open(copy).read() == before,
              ("rc=%d " % p4.returncode) + (p4.stdout + p4.stderr)[-300:])


def main():
    if not os.path.isdir(Q11):
        print("FAIL q11-candidates-present :: %s does not exist (on main this is the whole failure)" % Q11)
        print("RESULT: FAIL (0 checks run)")
        return 1
    tmp = tempfile.mkdtemp(prefix="q11-", dir=os.environ.get("TMPDIR"))
    try:
        for fn in (test_auto_handin, test_bm_watch, test_watchdog_patch):
            try:
                fn(tmp)
            except Exception:
                failures.append(fn.__name__ + " raised")
                traceback.print_exc()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if failures:
        print("RESULT: FAIL (%d)" % len(failures))
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
