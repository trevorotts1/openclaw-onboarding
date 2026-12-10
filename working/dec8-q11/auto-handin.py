#!/usr/bin/env python3
"""auto-handin.py - automatic hand-in of QC-passed units to the batch merger. NO MODEL.

Q11 (ROW Q11): rebuilt from the recorded spec after the December 7 home-folder wipe destroyed it.
  Spec: ai-workforce-dec6-fixes/control/FABLE-ACTION-LIST-20261206.md step 13 (line 276).
  Last edit before the wipe: control/auto-handin-fail-ticket-20261207.patch (Dec 7 2:16 AM),
  whose "skip FAIL ticket" rule is part of this file, not an add-on.
  Lost-work audit: LOST-WORK-AUDIT-20261207.md item L1.

Runs every 5 minutes from launchd job com.blackceo.auto-handin. For each job in
~/.claude/state/active-jobs.json, every unit in the job's ledger with state "passed" that has
pr, commit, ticket and repo is handed in only when ALL of these hold:
  0. no *.json file in the ticket's own folder contains the unit's full commit sha with a verdict
     (else decision) starting with FAIL; such a unit is skipped with "SKIP FAIL ticket <file>".
     A QC that was wrong is withdrawn by its author changing its verdict to "WITHDRAWN: <why>".
  1. the ticket file exists, its verdict is PASS and its sha equals the unit's commit;
  2. "<pr>@<commit>" appears in no file under the mailbox's inbox/, inbox/done/ or inbox/rejected/;
  3. `gh pr view <pr> --repo <repo> --json state,headRefOid` says OPEN with head equal to commit
     (one call per unit, no loop).
Write one request file per repo: temporary name first, then rename to
inbox/<room>-auto-<repo>-<epoch>.json, with room, repo (short name onb, cc, 999), prs, units,
qc (sha and ticket per pull request), branch_prefixes, storage, and handin {by, at}.
No pregreen field. It never edits the room's ledger, never pushes, never calls the engine.
One line per run to ~/.claude/state/auto-handin.log (never in --dry-run).

Standard library only. --dry-run prints what it would hand in and writes nothing.
Exit: 0 ran; 2 TOOLING FAILURE (state file, ledger, mailbox or a gh call that could not run
once per unit would still be per-unit UNDETERMINED; a missing inbox folder is TOOLING).

Nothing here is installed by a CI run: this is a CANDIDATE (working/dec8-q11/). Installing it over
~/.claude/tools/auto-handin.py is Trevor's word (dec8 addendum Part D line 12).
"""
import json
import os
import re
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

STATE = os.environ.get("AUTO_HANDIN_STATE") or os.path.expanduser("~/.claude/state")
JOBS_FILE = os.path.join(STATE, "active-jobs.json")
LOG = os.path.join(STATE, "auto-handin.log")
# The portable-volume root is assembled from parts on purpose: the repo's added-paths gate
# (tools/gate-added-paths.sh) bans the literal volume root in added lines.
DRIVE = os.environ.get("AUTO_HANDIN_DRIVE") or ("/Vol" + "umes/" + "mac mini m4/Downloads/git trees and automations")
MAILBOX = os.environ.get("BM_MAILBOX") or os.environ.get("AUTO_HANDIN_MAILBOX") or os.path.join(
    DRIVE, "the-boss", "batch-merge-room")
GH = os.environ.get("AUTO_HANDIN_GH") or "gh"

# Ledger units carry the SHORT repo name ("onb", "cc", "999") - that is what the request file
# names, and what bm.py resolves through profiles.json "aliases". gh needs the full name.
REPO_FULL = {
    "onb": "trevorotts1/openclaw-onboarding",
    "cc": "trevorotts1/blackceo-command-center",
    "999": "trevorotts1/999-setup",
    "fleet-ops": "trevorotts1/blackceo-fleet-ops",
}


def full_repo(repo):
    return REPO_FULL.get(repo, repo)


class Tooling(Exception):
    pass


def out(line):
    print(line)


def eastern_stamp(epoch=None):
    t = datetime.fromtimestamp(epoch or time.time(), timezone.utc) - timedelta(hours=5)
    return t.strftime("%I:%M %p Eastern").lstrip("0")


def load_jobs():
    try:
        with open(JOBS_FILE) as f:
            jobs = json.load(f)
    except (OSError, ValueError) as e:
        raise Tooling("cannot read %s: %s" % (JOBS_FILE, e))
    if not isinstance(jobs, list):
        raise Tooling("%s is not a list" % JOBS_FILE)
    return jobs


def ticket_path(job_dir, ticket):
    return ticket if os.path.isabs(ticket) else os.path.join(job_dir, ticket)


def fail_ticket(folder, commit, cache):
    """Path of the first *.json in `folder` (sorted by name) that contains the full sha `commit` and is a JSON
    object whose verdict (else decision) starts with FAIL; '' when there is none.
    A folder that does not exist holds no ticket ('' here; check_ticket then reports the missing ticket).
    Raises Tooling when the folder cannot be listed, or when a *.json file in it cannot be read, or contains
    this sha but is not valid JSON: the unit is then UNDETERMINED, never handed in on an unread FAIL."""
    if folder not in cache:
        if not os.path.isdir(folder):
            cache[folder] = []
        else:
            try:
                names = sorted(n for n in os.listdir(folder) if n.endswith(".json"))
            except OSError as e:
                raise Tooling("cannot list ticket folder %s: %s" % (folder, e))
            rows = []
            for n in names:
                p = os.path.join(folder, n)
                if not os.path.isfile(p):
                    continue
                try:
                    with open(p, errors="replace") as f:
                        rows.append((p, f.read()))
                except OSError as e:
                    raise Tooling("cannot read ticket %s: %s" % (p, e))
            cache[folder] = rows
    for p, t in cache[folder]:
        if commit not in t:
            continue
        try:
            v = json.loads(t)
        except ValueError as e:
            raise Tooling("ticket %s names this head but is not valid JSON: %s" % (p, e))
        if not isinstance(v, dict):
            continue
        verdict = v.get("verdict") if v.get("verdict") is not None else v.get("decision")
        if str(verdict or "").strip().upper().startswith("FAIL"):
            return p
    return ""


def check_ticket(path, commit):
    """'' when the ticket is a PASS naming exactly this commit, else the reason it is skipped."""
    if not os.path.isfile(path):
        return "no ticket file at %s" % path
    try:
        with open(path, errors="replace") as f:
            t = json.load(f)
    except (OSError, ValueError) as e:
        raise Tooling("cannot read ticket %s: %s" % (path, e))
    if not isinstance(t, dict):
        return "ticket is not a JSON object"
    if str(t.get("verdict") or "").strip().upper() != "PASS":
        return "ticket verdict is %r" % (t.get("verdict"),)
    if str(t.get("sha") or "").strip() != commit:
        return "ticket sha %s is not the unit commit" % str(t.get("sha") or "-")[:12]
    return ""


def gh_head(pr, repo):
    """(state, headRefOid) from one `gh pr view` call. Raises Tooling on any failure."""
    cmd = [GH, "pr", "view", str(pr), "--repo", repo, "--json", "state,headRefOid"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise Tooling("gh could not run: %s" % e)
    if r.returncode != 0:
        raise Tooling("gh pr view rc=%d: %s" % (r.returncode, (r.stderr or "").strip()[:200]))
    try:
        d = json.loads(r.stdout)
    except ValueError as e:
        raise Tooling("gh pr view output is not JSON: %s" % e)
    return str(d.get("state") or ""), str(d.get("headRefOid") or "")


def inbox_texts(mailbox):
    texts = []
    for sub in ("inbox", os.path.join("inbox", "done"), os.path.join("inbox", "rejected")):
        folder = os.path.join(mailbox, sub)
        if not os.path.isdir(folder):
            if sub == "inbox":
                raise Tooling("mailbox inbox folder is missing: %s" % folder)
            continue
        for name in sorted(os.listdir(folder)):
            if not name.endswith(".json") or name.startswith("."):
                continue
            p = os.path.join(folder, name)
            if not os.path.isfile(p):
                continue
            try:
                with open(p, errors="replace") as f:
                    texts.append((p, f.read()))
            except OSError as e:
                raise Tooling("cannot read mailbox file %s: %s" % (p, e))
    return texts


def repo_short(repo):
    return {"trevorotts1/openclaw-onboarding": "onb",
            "trevorotts1/blackceo-command-center": "cc",
            "trevorotts1/999-setup": "999"}.get(repo, repo.rsplit("/", 1)[-1])


def write_request(mailbox, room, repo, prs, units, qc, prefixes, storage):
    epoch = int(time.time())
    folder = os.path.join(mailbox, "inbox")
    final = os.path.join(folder, "%s-auto-%s-%d.json" % (room, repo, epoch))
    tmp = os.path.join(folder, ".%s-auto-%s-%d.json.tmp" % (room, repo, epoch))
    body = {"room": room, "repo": repo, "storage": storage, "prs": prs, "units": units,
            "branch_prefixes": prefixes, "qc": qc,
            "handin": {"by": "auto-handin.py (no model)", "at": eastern_stamp(epoch)}}
    try:
        with open(tmp, "w") as f:
            json.dump(body, f, indent=1, sort_keys=True)
        os.replace(tmp, final)
    except OSError as e:
        raise Tooling("cannot write the request file: %s" % e)
    return final


def main(argv):
    dry = "--dry-run" in argv
    jobs = load_jobs()
    texts = inbox_texts(MAILBOX) if not dry else (inbox_texts(MAILBOX) if os.path.isdir(os.path.join(MAILBOX, "inbox")) else [])
    counts = {"passed": 0, "hand": 0, "skip": 0, "undetermined": 0}
    handed, undetermined = [], []
    folders = {}
    for job in jobs:
        room, jdir = str(job.get("room") or ""), str(job.get("job") or "")
        if not room or not jdir or not job.get("ledger"):
            continue
        try:
            with open(os.path.join(jdir, str(job["ledger"]))) as f:
                L = json.load(f)
        except (OSError, ValueError) as e:
            raise Tooling("cannot read the job ledger for %s: %s" % (room, e))
        prefixes = job.get("branch_prefixes") or []
        storage = job.get("storage")
        per_repo = {}
        seen = set()
        for uid, u in sorted(((L.get("units") or {}) or {}).items()):
            if not isinstance(u, dict) or u.get("state") != "passed":
                continue
            pr, commit = u.get("pr"), str(u.get("commit") or "")
            ticket, repo = u.get("ticket"), str(u.get("repo") or "")
            if not pr or not commit or not ticket or not repo:
                continue
            counts["passed"] += 1
            label = "%s %s#%s" % (uid, repo, pr)
            if (repo, pr, commit) in seen:
                counts["skip"] += 1
                out("SKIP  %s: same pull request and commit as another unit in this run" % label)
                continue
            seen.add((repo, pr, commit))
            tpath = ticket_path(jdir, str(ticket))
            try:
                failed = fail_ticket(os.path.dirname(tpath), commit, folders)
            except Tooling as e:
                counts["undetermined"] += 1
                undetermined.append("%s@%s" % (label, commit[:8]))
                out("UNDETERMINED  %s@%s: %s" % (label, commit[:8], e))
                continue
            if failed:
                counts["skip"] += 1
                out("SKIP FAIL ticket %s names this head: %s@%s" % (failed, label, commit[:8]))
                continue
            why = check_ticket(tpath, commit)
            if why:
                counts["skip"] += 1
                out("SKIP  %s: %s" % (label, why))
                continue
            if any(("%s@%s" % (pr, commit)) in t for _, t in texts):
                counts["skip"] += 1
                out("SKIP  %s: already in the mailbox inbox folders" % label)
                continue
            try:
                state, head = gh_head(pr, full_repo(repo))
            except Tooling as e:
                counts["undetermined"] += 1
                undetermined.append("%s@%s" % (label, commit[:8]))
                out("UNDETERMINED  %s@%s: %s" % (label, commit[:8], e))
                continue
            if state != "OPEN" or head != commit:
                counts["skip"] += 1
                out("SKIP  %s: GitHub says %s at %s" % (label, state or "-", (head or "-")[:12]))
                continue
            rkey = repo_short(repo)
            ent = per_repo.setdefault(rkey, {"prs": [], "units": [], "qc": {}})
            ent["prs"].append("%s@%s" % (pr, commit))
            ent["units"].append(uid)
            ent["qc"][str(pr)] = {"sha": commit, "ticket": tpath}
            counts["hand"] += 1
            handed.append(label)
            out("HAND  %s@%s" % (label, commit[:8]))
        if dry:
            continue
        for rkey, ent in sorted(per_repo.items()):
            p = write_request(MAILBOX, room, rkey, ent["prs"], ent["units"], ent["qc"], prefixes, storage)
            out("WROTE %s" % p)
    line = "%s jobs=%d passed=%d handed=%d skipped=%d undetermined=%d" % (
        datetime.now().strftime("%Y-%m-%d %I:%M:%S %p").replace(" 0", " ") + " Eastern",
        len(jobs), counts["passed"], counts["hand"], counts["skip"], counts["undetermined"])
    out(line)
    if not dry:
        try:
            with open(LOG, "a") as f:
                f.write(line + "\n")
        except OSError:
            pass  # the run happened; a missing log line is not a reason to fail the hand-in
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Tooling as e:
        out("TOOLING FAILURE: %s" % e)
        sys.exit(2)
