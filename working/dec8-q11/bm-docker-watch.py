#!/usr/bin/env python3
"""bm-docker-watch.py - the batch merger's Docker-rule watcher. NO MODEL.

Q11 (ROW Q11): rebuilt from the recorded spec after the December 7 home-folder wipe destroyed it.
  Spec: ai-workforce-dec6-fixes/control/FABLE-ACTION-LIST-20261206.md step 14 (line 284) and
        FABLE-EXECUTION-LOG-20261206.md items at 8:17 PM (checks A, B, C; dedupe by the violations log;
        osascript notification).
  Lost-work audit: LOST-WORK-AUDIT-20261207.md item L2. Its plist com.blackceo.bm-docker-watch
  (StartInterval 900) SURVIVED the wipe and is still loaded; it fails with exit 2 only because this
  script is gone.

Checks:
  A  every repository profile in profiles.json that is a live batch repo has pregreen_docker AND
     pregreen_required true (the "Docker check required" order of Dec 6).
  B  no run ledger under <store>/runs/ started at or after the gate time
     (~/.claude/state/bm-docker-gate.json {"required_since": <epoch>}) holds a
     "MERGED ... via batch #N" line with no "PREGREEN_PASS: batch #N" line before it.
  C  no "passed" unit in an active job's ledger whose ticket is older than 15 minutes sits in no
     mailbox inbox folder (passed-not-handed).

Each finding: ONE line in ~/.claude/state/bm-violations.log, "<Eastern> | <letter> | <fact>", and
(unless --no-notify) one macOS notification. The same finding is written once, never every run:
the log itself is the de-dupe memory. Exit 0 always when the checks ran; 2 TOOLING FAILURE when a
source the checks need cannot be read (an unreadable source is never a clean run).

Standard library only. --no-notify for tests and quiet runs. Nothing here is installed by CI:
this is a CANDIDATE (working/dec8-q11/). Installing it over ~/.claude/tools/bm-docker-watch.py is
Trevor's word (dec8 addendum Part D line 12).
"""
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

STATE = os.environ.get("BMW_STATE") or os.path.expanduser("~/.claude/state")
JOBS_FILE = os.environ.get("BMW_JOBS") or os.path.join(STATE, "active-jobs.json")
GATE_FILE = os.environ.get("BMW_GATE") or os.path.join(STATE, "bm-docker-gate.json")
VIOLATIONS = os.environ.get("BMW_LOG") or os.path.join(STATE, "bm-violations.log")
PROFILES = os.environ.get("BMW_PROFILES") or os.path.expanduser(
    "~/.claude/skills/batch-merger/scripts/profiles.json")
STORE = os.environ.get("BMW_STORE") or ("/Vol" + "umes/" + "mac mini m4/Downloads/git trees and automations/batch-merger")
MAILBOX = os.environ.get("BMW_MAILBOX") or ("/Vol" + "umes/" + "mac mini m4/Downloads/git trees and automations/the-boss/batch-merge-room")

MERGED_RE = re.compile(r"MERGED\b.*?\bvia batch #(\d+)")
PASS_RE = re.compile(r"PREGREEN_PASS: batch #(\d+)")
TICKET_AGE_SEC = 15 * 60


class Tooling(Exception):
    pass


def eastern(epoch=None):
    t = datetime.fromtimestamp(epoch or time.time(), timezone.utc) - timedelta(hours=5)
    return t.strftime("%-I:%M %p Eastern").replace("AM", "AM").replace("PM", "PM")


def loaded_jobs():
    try:
        with open(JOBS_FILE) as f:
            jobs = json.load(f)
    except (OSError, ValueError) as e:
        raise Tooling("cannot read %s: %s" % (JOBS_FILE, e))
    return jobs if isinstance(jobs, list) else []


def profile_repos():
    try:
        with open(PROFILES) as f:
            p = json.load(f)
    except (OSError, ValueError) as e:
        raise Tooling("cannot read profiles %s: %s" % (PROFILES, e))
    return p


def check_a():
    """Profiles of the three live repos must require the Docker gate."""
    p = profile_repos()
    live = ("trevorotts1/openclaw-onboarding", "trevorotts1/blackceo-command-center",
            "trevorotts1/999-setup", "trevorotts1/blackceo-fleet-ops")
    found = []
    for repo in live:
        prof = p.get(repo)
        if not isinstance(prof, dict):
            found.append("A | %s: no profile in profiles.json" % repo)
            continue
        for key in ("pregreen_docker", "pregreen_required"):
            if prof.get(key) is not True:
                found.append("A | %s: %s is %s, not true" % (repo, key, json.dumps(prof.get(key))))
    return found


def gate_epoch():
    try:
        with open(GATE_FILE) as f:
            d = json.load(f)
        v = d.get("required_since")
        if isinstance(v, (int, float)) and v > 0:
            return float(v)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def check_b():
    """A MERGED line with no PREGREEN_PASS for its batch before it, in any run started after the gate."""
    since = gate_epoch()
    if since is None:
        return ["B | %s is missing or holds no required_since: the gate time is unknown, so no run can be cleared" % GATE_FILE]
    runs = os.path.join(STORE, "runs")
    if not os.path.isdir(runs):
        return ["B | no runs folder at %s" % runs]
    found = []
    try:
        names = sorted(os.listdir(runs))
    except OSError as e:
        raise Tooling("cannot list %s: %s" % (runs, e))
    for n in names:
        p = os.path.join(runs, n, "ledger.json")
        if not os.path.isfile(p):
            continue
        try:
            with open(p) as f:
                L = json.load(f)
        except (OSError, ValueError) as e:
            raise Tooling("cannot read run ledger %s: %s" % (p, e))
        started = L.get("started")
        if not isinstance(started, (int, float)) or started < since:
            continue
        passed = set()
        for line in (L.get("events") or []):
            m = PASS_RE.search(str(line))
            if m:
                passed.add(m.group(1))
            m = MERGED_RE.search(str(line))
            if m and m.group(1) not in passed:
                found.append("B | run %s: MERGED #%s via batch #%s with no PREGREEN_PASS: batch #%s before it"
                             % (n, m.group(1), m.group(1), m.group(1)))
    return found


def inbox_texts():
    texts = []
    for sub in ("inbox", os.path.join("inbox", "done"), os.path.join("inbox", "rejected")):
        folder = os.path.join(MAILBOX, sub)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".json") or name.startswith("."):
                continue
            try:
                with open(os.path.join(folder, name), errors="replace") as f:
                    texts.append(f.read())
            except OSError as e:
                raise Tooling("cannot read mailbox file %s: %s" % (os.path.join(folder, name), e))
    return texts


def check_c():
    """A passed unit whose ticket is older than 15 minutes and whose pr@commit is in no inbox folder."""
    jobs = loaded_jobs()
    texts = inbox_texts()
    now = time.time()
    found = []
    for job in jobs:
        jdir = str(job.get("job") or "")
        ledger = str(job.get("ledger") or "")
        if not jdir or not ledger:
            continue
        try:
            with open(os.path.join(jdir, ledger)) as f:
                L = json.load(f)
        except (OSError, ValueError) as e:
            raise Tooling("cannot read job ledger %s: %s" % (os.path.join(jdir, ledger), e))
        for uid, u in sorted(((L.get("units") or {}) or {}).items()):
            if not isinstance(u, dict) or u.get("state") != "passed":
                continue
            pr, commit = u.get("pr"), str(u.get("commit") or "")
            ticket, repo = u.get("ticket"), str(u.get("repo") or "")
            if not pr or not commit or not ticket:
                continue
            tp = ticket if os.path.isabs(str(ticket)) else os.path.join(jdir, str(ticket))
            try:
                age = now - os.path.getmtime(tp)
            except OSError:
                continue  # check_ticket's job (auto-handin), not this check's: no file, no age
            if age <= TICKET_AGE_SEC:
                continue
            token = "%s@%s" % (pr, commit)
            if any(token in t for t in texts):
                continue
            found.append("C | %s unit %s %s#%s@%s: passed, ticket older than 15 minutes, in no inbox folder"
                         % (str(job.get("room") or "?"), uid, repo, pr, commit[:12]))
    return found


def remember(lines):
    """Append only findings not already in the violations log. Returns the new ones."""
    try:
        with open(VIOLATIONS, errors="replace") as f:
            seen = f.read()
    except OSError:
        seen = ""
    new = []
    for raw in lines:
        letter, _, fact = raw.partition(" | ")
        line = "%s | %s | %s" % (eastern(), letter.strip(), fact.strip())
        if fact.strip() and fact.strip() in seen:
            continue
        new.append(line)
        seen += line + "\n"
    if new:
        try:
            os.makedirs(os.path.dirname(VIOLATIONS), exist_ok=True)
            with open(VIOLATIONS, "a") as f:
                for line in new:
                    f.write(line + "\n")
        except OSError as e:
            raise Tooling("cannot append %s: %s" % (VIOLATIONS, e))
    return new


def notify(lines):
    for line in lines:
        msg = line.split(" | ", 2)[-1][:200].replace('"', "'")
        try:
            subprocess.run(["osascript", "-e",
                            'display notification "%s" with title "batch merger Docker rule"' % msg],
                           capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass  # a notification that cannot show is not a reason to lose the finding


def main(argv):
    no_notify = "--no-notify" in argv
    findings = check_a() + check_b() + check_c()
    new = remember(findings)
    for line in new:
        print(line)
    if new and not no_notify:
        notify(new)
    if not findings:
        print("clean: 0 findings")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Tooling as e:
        print("TOOLING FAILURE: %s" % e)
        sys.exit(2)
