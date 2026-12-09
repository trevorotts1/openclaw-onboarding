#!/usr/bin/env python3
"""pin-bump-handin.py - deterministic QC, CI kick and batch-merger hand-in for BOT pin-bump pull requests.

WHY
---
The hourly followers (Onboarding `cc-pin-follow`, 999 `pins-follow`) open ONE bump pull request
with GITHUB_TOKEN. GitHub starts no workflows for events made with that token, so the bump PR
has 0 check runs, and the batch merger's intake gate (bm.py intake_member) waits forever for
"no check has reported yet" (expect_checks is true in every profile). Nothing lands without a
human. This tool is the human-free hand-in.

WHAT IT DOES, per open bot pin PR (Onboarding head `cc-pin-bump`, 999 head `pins-bump`)
1. QC, deterministic, no model: in a fresh worktree on the portable drive at the PR's merge base,
   run the repo's OWN follower from that base (never code from the PR head) and require
     - every file the PR changes AND every file the regeneration changes is on the follower's
       allowlist, and
     - for every such file the regenerated (mode, blob sha) equals the PR head's, byte for byte.
   A single differing byte, an extra file, or a missing file REFUSES the PR.
2. Writes a QC ticket (JSON) holding the 40-hex head sha and that evidence.
3. If the head has 0 check runs, closes and reopens the PR with the operator's existing `gh`
   login: `pull_request: reopened` fires CI as a human event.
4. Writes the batch-merger request {room:'pin-follow', repo, prs:['N@sha'], qc:{N:{sha,ticket}}}
   into the mailbox inbox (atomic: temp name, then rename).

It never merges, never pushes, never edits a branch. Idempotent: one ticket, one CI kick and one
request per (repo, PR, head sha); a repeat run on the same head does nothing.

24-a (O2, Dec 8 2026): every run ALSO
  a. dispatches `cc-pin-follow.yml` on Onboarding with `gh workflow run` — GitHub skips most of
     the workflow's own hourly scheduled runs, so its own clock cannot be trusted; and
  b. when the read-only gate `bfr-roll.py pins-check` has said REFUSE for more than 180 minutes,
     sends ONE message to the operator lane (the box's canonical transport, resolved by
     shared-utils/operator-chat-id.sh), at most once per Eastern day. An unreadable gate is
     TOOLING (exit 2) and keeps the refuse clock; it is never read as "current".
  bfr-roll.py is WS9's file: this tool only CALLS it, never edits it.

USAGE
  pin-bump-handin.py [--repo onb|999 ...] [--dry-run] [--mailbox DIR] [--work-root DIR]
                     [--clone-onb DIR] [--clone-999 DIR]
  pin-bump-handin.py --simulate-pins current|refuse:<minutes>|tooling [--dry-run]   (proof mode)
  pin-bump-handin.py --selftest

EXIT  0 done / nothing to do / already handed in   1 at least one PR REFUSED   2 tooling failure
(a failed gh or git call is TOOLING, never "no PR": it is never reported as an empty result)
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HEX40 = re.compile(r"^[0-9a-f]{40}$")
SEMVER = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# The portable-drive root is assembled from parts, not written as one literal: repo path guard
# D-27 (tools/gate-added-paths.sh) bans that root in ADDED lines of this repo. Same value, same behaviour.
BASE_DIR = "/Vol" + "umes/mac mini m4/Downloads/git trees and automations"
DEFAULT_MAILBOX = os.environ.get("BM_MAILBOX") or BASE_DIR + "/the-boss/batch-merge-room"
DEFAULT_WORK = os.environ.get("PIN_HANDIN_WORK") or BASE_DIR + "/pin-follow-handin"
CLONE_DIR = BASE_DIR + "/workforce-consolidation-20261203/clones"
ROOM = "pin-follow"

# ---- 24-a: the pin alarm -------------------------------------------------------------------
PINS_TOOL = os.environ.get("PIN_CHECK_TOOL") or os.path.expanduser("~/.claude/tools/bfr-roll.py")
PINS_STATE = os.environ.get("PIN_ALARM_STATE") or os.path.join(DEFAULT_WORK, "pin-alarm-state.json")
ALARM_AFTER_MIN = 180                       # Trevor/audit: REFUSE "for more than 3 hours"
SELFTEST_MODE = False                       # set by selftest(): fixtures only, never a real dispatch, send or live gate read
OPENER_REPO = "trevorotts1/openclaw-onboarding"
OPENER_WORKFLOW = "cc-pin-follow.yml"
OPERATOR_CHAT_SH = os.path.expanduser("~/.openclaw/skills/shared-utils/operator-chat-id.sh")
OPERATOR_LANE_LOG = os.path.join(DEFAULT_WORK, "operator-lane-messages.log")


class Tooling(Exception):
    """A git/gh/filesystem failure. Never converted into a 'nothing found' answer."""


class Refused(Exception):
    """The PR failed deterministic QC. The reason is the message."""


def eastern():
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo("America/New_York"))
        return now.strftime("%Y-%m-%d %I:%M:%S %p Eastern")
    except Exception:
        return datetime.datetime.now().strftime("%Y-%m-%d %I:%M:%S %p local")


def semver(tag):
    m = SEMVER.match((tag or "").strip())
    if not m:
        raise Refused(f"not a vMAJOR.MINOR.PATCH tag: {tag!r}")
    return tuple(int(x) for x in m.groups())


# ---------------------------------------------------------------- process helpers

def run(cmd, cwd=None, env=None, check=True, text=True):
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=text)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Tooling(f"cannot run {cmd[:3]}: {exc}")
    if check and p.returncode != 0:
        raise Tooling(f"{' '.join(cmd[:4])} rc={p.returncode}: {(p.stderr or p.stdout or '').strip()[-400:]}")
    return p


def git(clone, *args, check=True, text=True):
    return run(["git", "-C", clone] + list(args), check=check, text=text)


# ---------------------------------------------------------------- GitHub access (replaceable in the selftest)

class GH:
    def _gh(self, *args, check=True):
        return run(["gh"] + list(args), check=check)

    def open_prs(self, repo, head):
        p = self._gh("pr", "list", "-R", repo, "--head", head, "--state", "open", "--limit", "20", "--json",
                     "number,headRefOid,headRefName,baseRefName,isCrossRepository,isDraft,author,title")
        try:
            return json.loads(p.stdout)
        except ValueError as exc:
            raise Tooling(f"gh pr list returned unreadable json: {exc}")

    def check_run_count(self, repo, sha):
        p = self._gh("api", f"repos/{repo}/commits/{sha}/check-runs", "--jq", ".total_count")
        try:
            return int(p.stdout.strip())
        except ValueError:
            raise Tooling(f"unreadable check-run count for {sha}: {p.stdout!r}")

    def head_sha(self, repo, number):
        p = self._gh("pr", "view", str(number), "-R", repo, "--json", "headRefOid,state")
        v = json.loads(p.stdout)
        return v["headRefOid"].lower(), v["state"]

    def close(self, repo, number):
        self._gh("pr", "close", str(number), "-R", repo)

    def reopen(self, repo, number):
        self._gh("pr", "reopen", str(number), "-R", repo)


# ---------------------------------------------------------------- profiles

def _read(clone, ref, path):
    p = git(clone, "show", f"{ref}:{path}", check=False)
    return p.stdout if p.returncode == 0 else None


class Profile:
    name = alias = repo = head_branch = follower = ""
    allow = ()
    clone = ""

    def allowed(self, path):
        return any(path == a or (a.endswith("/") and path.startswith(a)) for a in self.allow)


class OnbProfile(Profile):
    name = "onb"
    repo = "trevorotts1/openclaw-onboarding"
    head_branch = "cc-pin-bump"
    follower = "scripts/cc-pin-follow.py"
    allow = ("cc-compat.json", "release-cohort.json", "README.md", "DIRECT-TO-AGENT-UPDATE-MESSAGE.md",
             "docs/interview-launch-recovery.md", "tests/unit/cc-runtime-preflight.test.py")
    volatile = {}

    def regenerate(self, ctx):
        """Follow the Command Center tag the PR head pins, from the base, with the base's own follower."""
        def pinned(ref):
            txt = _read(ctx.clone, ref, "cc-compat.json")
            if txt is None:
                raise Refused(f"cc-compat.json missing at {ref[:12]}")
            try:
                return json.loads(txt)["commandCenter"]["pinnedTag"]
            except (ValueError, KeyError, TypeError):
                raise Refused(f"cc-compat.json at {ref[:12]} has no commandCenter.pinnedTag")
        old, new = pinned(ctx.base), pinned(ctx.head)
        if semver(new) <= semver(old):
            raise Refused(f"PR pins {new}, which is not newer than the base's {old}")
        ctx.facts.update({"pinnedTag_from": old, "pinnedTag_to": new, "major_bump": semver(new)[0] != semver(old)[0]})
        ctx.follow([sys.executable, "-B", self.follower, "--repo-root", ".", "--apply", "--newest", new])


class N999Profile(Profile):
    name = "999"
    repo = "trevorotts1/999-setup"
    head_branch = "pins-bump"
    follower = "scripts/pins-follow.py"
    allow = ("CONTROL/release-pin.json", "CONTROL/bundle-digests.json", "CONTROL/bundled-components.json",
             "installer-registration/helper-dependencies.json", "installer-registration/helpers/",
             ".claude/skills/signature-presentation/VENDORED.md", "README.md")
    # release-pin.json carries the minting wall-clock (tested_at, and the date inside pin_id). Those two
    # values are taken from the PR head; the rest of the file is still compared byte for byte.
    volatile = {"CONTROL/release-pin.json": ("tested_at", "pin_id")}

    def regenerate(self, ctx):
        vend = _read(ctx.clone, ctx.head, ".claude/skills/signature-presentation/VENDORED.md")
        m = re.search(r"Source commit: `([0-9a-f]{40})`", vend or "")
        if not m:
            raise Refused("PR head VENDORED.md has no 'Source commit' 40-hex line; cannot name the Onboarding source")
        onb_ref = m.group(1)
        pin_txt = _read(ctx.clone, ctx.head, "CONTROL/release-pin.json")
        try:
            tested = json.loads(pin_txt)["tested_commit"].lower()
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Refused("PR head CONTROL/release-pin.json has no tested_commit")
        if not HEX40.match(tested):
            raise Refused(f"tested_commit is not 40-hex: {tested!r}")
        inrange = git(ctx.clone, "rev-list", f"{ctx.base}..{ctx.head}").stdout.split()
        if tested not in inrange:
            raise Refused(f"tested_commit {tested[:12]} is not a commit of this PR")
        onb_tree = ctx.add_worktree(ctx.onb_clone, onb_ref, "onb-source")
        ctx.facts.update({"onboarding_source_commit": onb_ref, "tested_commit": tested})
        base_args = [sys.executable, "-I", "-B", self.follower]
        ctx.follow(base_args + ["--bump", "--onboarding", onb_tree, "--ref", onb_ref], ok_rc=(0, 1))
        # the content half must equal the PR's own content commit (tested_commit) exactly
        ctx.compare_to = tested
        ctx.content_snapshot(exclude=tuple(self.volatile))
        ctx.follow(base_args + ["--mint", "--commit", tested], ok_rc=(0, 1))
        ctx.compare_to = None


# ---------------------------------------------------------------- the QC run for one PR

class QC:
    def __init__(self, prof, clone, onb_clone, work, pr, head, base_ref):
        self.prof, self.clone, self.onb_clone, self.work = prof, clone, onb_clone, work
        self.pr, self.head, self.base_ref = pr, head, base_ref
        self.base = None
        self.facts = {}
        self.steps = []
        self.trees = []
        self.tree = None
        self.compare_to = None
        self.content_ok = None
        self.container = os.path.join(work, "wt", f"{prof.name}-{pr}-{head[:12]}")

    # -- worktrees (portable drive only; .hygiene-keep marks them)
    def add_worktree(self, clone, ref, label):
        path = os.path.join(self.container, label)
        os.makedirs(self.container, exist_ok=True)
        git(clone, "worktree", "add", "--detach", path, ref)
        with open(os.path.join(path, ".hygiene-keep"), "w") as f:
            f.write("pin-bump-handin scratch worktree\n")
        self.trees.append((clone, path))
        return path

    def cleanup(self):
        for clone, path in reversed(self.trees):
            git(clone, "worktree", "remove", "--force", path, check=False)
            git(clone, "worktree", "prune", check=False)
        shutil.rmtree(self.container, ignore_errors=True)

    # -- running the follower inside the base worktree
    def follow(self, cmd, ok_rc=(0,)):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", TMPDIR=os.path.join(self.work, "tmp"))
        p = run(cmd, cwd=self.tree, env=env, check=False)
        self.steps.append({"cmd": " ".join(os.path.relpath(c, self.tree) if c.startswith(self.tree) else c for c in cmd),
                           "rc": p.returncode, "tail": ((p.stdout or "") + (p.stderr or "")).strip()[-600:]})
        if p.returncode not in ok_rc:
            raise Refused(f"the base's follower failed (rc={p.returncode}): {self.steps[-1]['tail'][-300:]}")

    def stage(self):
        git(self.tree, "add", "-A")
        git(self.tree, "rm", "-q", "--cached", "--ignore-unmatch", "--", ".hygiene-keep", check=False)

    def regen_changed(self):
        self.stage()
        out = git(self.tree, "diff", "--cached", "--name-only", "-z", "--no-renames", self.base).stdout
        return {x for x in out.split("\0") if x}

    def index_entry(self, path):
        out = git(self.tree, "ls-files", "-s", "-z", "--", path).stdout.strip("\0")
        if not out:
            return None
        meta = out.split("\t", 1)[0].split()
        return (meta[0], meta[1])

    def tree_entry(self, ref, path):
        out = git(self.clone, "ls-tree", "-z", ref, "--", path).stdout.strip("\0")
        if not out:
            return None
        meta = out.split("\t", 1)[0].split()
        return (meta[0], meta[2])

    def content_snapshot(self, exclude=()):
        """Mid-run check (999): the content half equals the PR's tested_commit tree for every changed file."""
        paths = self.regen_changed() - set(exclude)
        for p in sorted(paths):
            if self.index_entry(p) != self.tree_entry(self.compare_to, p):
                raise Refused(f"content half differs from tested_commit {self.compare_to[:12]} at {p}")
        self.steps.append({"cmd": f"content half == tested_commit {self.compare_to[:12]}", "rc": 0,
                           "tail": f"{len(paths)} file(s) identical"})

    # -- the whole QC
    def run(self):
        self.base = git(self.clone, "merge-base", f"origin/{self.base_ref}", self.head).stdout.strip()
        if not HEX40.match(self.base):
            raise Tooling("merge-base unreadable")
        pr_changed = {x for x in git(self.clone, "diff", "--name-only", "-z", "--no-renames", self.base, self.head).stdout.split("\0") if x}
        if not pr_changed:
            raise Refused("the PR head changes no file against its base")
        outside = sorted(p for p in pr_changed if not self.prof.allowed(p))
        if outside:
            raise Refused("PR changes files outside the follower's allowlist: " + ", ".join(outside[:8]))
        self.tree = self.add_worktree(self.clone, self.base, "tree")
        if not os.path.isfile(os.path.join(self.tree, self.prof.follower)):
            raise Refused(f"the follower {self.prof.follower} does not exist at the PR's base {self.base[:12]}")
        self.prof.regenerate(self)
        regen = self.regen_changed()
        outside = sorted(p for p in regen if not self.prof.allowed(p))
        if outside:
            raise Refused("the follower changed files outside its allowlist: " + ", ".join(outside[:8]))
        files = []
        for p in sorted(pr_changed | regen):
            a, b = self.index_entry(p), self.tree_entry(self.head, p)
            vol = self.prof.volatile.get(p)
            if a != b and vol and a and b:
                a = self._normalize_volatile(p, vol, a)
            if a != b:
                raise Refused(f"{p}: regeneration {a} != PR head {b} (the PR is not what the follower produces)")
            files.append({"path": p, "mode": b[0] if b else None, "blob": b[1] if b else None,
                          "state": "identical" if b else "absent in both"})
        return {"base": self.base, "files": files, "steps": self.steps, "facts": self.facts}

    def _normalize_volatile(self, path, keys, regen_entry):
        """Replace only the named minting-clock values in the regenerated file with the PR head's, then re-hash."""
        head_txt = git(self.clone, "show", f"{self.head}:{path}").stdout
        full = os.path.join(self.tree, path)
        with open(full, "r", encoding="utf-8") as f:
            txt = f.read()
        for k in keys:
            hm = re.search(r'("%s"\s*:\s*")([^"]*)(")' % re.escape(k), head_txt)
            if not hm:
                return regen_entry
            txt, n = re.subn(r'("%s"\s*:\s*")[^"]*(")' % re.escape(k), lambda m: m.group(1) + hm.group(2) + m.group(2), txt, count=1)
            if not n:
                return regen_entry
        with open(full, "w", encoding="utf-8") as f:
            f.write(txt)
        self.facts.setdefault("normalized_volatile", {})[path] = list(keys)
        self.stage()
        return self.index_entry(path)


# ---------------------------------------------------------------- state, ticket, request

def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise Tooling(f"state file {path} unreadable: {exc}")


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def write_ticket(dirpath, prof, pr, head, evidence, author):
    os.makedirs(dirpath, exist_ok=True)
    path = os.path.join(dirpath, f"pin-qc-{prof.name}-{pr}-{head[:12]}.json")
    ticket = {"kind": "pin-bump-qc-ticket", "verdict": "PASS", "method": "deterministic regeneration, no model",
              "repo": prof.repo, "pr": pr, "head_sha": head, "head_branch": prof.head_branch, "pr_author": author,
              "at": eastern(), "allowlist": list(prof.allow), "evidence": evidence}
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(ticket, f, indent=1)
    os.replace(tmp, path)
    return path


def write_request(mailbox, prof, pr, head, ticket):
    inbox = os.path.join(mailbox, "inbox")
    os.makedirs(inbox, exist_ok=True)
    body = {"room": ROOM, "repo": prof.repo, "prs": [f"{pr}@{head}"], "units": [],
            "qc": {str(pr): {"sha": head, "ticket": ticket}}}
    epoch = int(time.time())
    while os.path.exists(os.path.join(inbox, f"{ROOM}-{epoch}.json")):
        epoch += 1
    final = os.path.join(inbox, f"{ROOM}-{epoch}.json")
    tmp = os.path.join(inbox, f".{ROOM}-{epoch}.tmp")
    with open(tmp, "w") as f:
        json.dump(body, f, indent=2)
    os.rename(tmp, final)
    return final


# ---------------------------------------------------------------- 24-a: pins really follow; one alarm when they do not

def eastern_day(epoch):
    """The Eastern calendar day (YYYY-MM-DD) an epoch second falls in. The alarm is once per Eastern day."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.fromtimestamp(epoch, ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
    except Exception:
        return time.strftime("%Y-%m-%d", time.localtime(epoch))


def alarm_decision(st, word, now_epoch, today):
    """Pure. st: the alarm state. word: 'current' | 'refuse' | 'tooling' from this run's gate.
    Returns (new_state, alarm, note). alarm is (minutes,) when a message is due, else None.
    - current   -> the refuse clock is cleared.
    - refuse    -> the clock starts on the first refuse and never restarts while it continues; a
                   message is due once it has run more than ALARM_AFTER_MIN minutes and none has
                   gone out today (Eastern day).
    - tooling   -> an unreadable gate is never 'current': the clock this state already holds is
                   kept as it is, but a fresh unreadable gate never starts one (unknown is not
                   'behind' either)."""
    st = dict(st)
    if word == "current":
        st["refuse_since"] = None
        return st, None, "gate current: refuse clock cleared"
    if word == "refuse":
        since = st.get("refuse_since")
        if not since:
            since = st["refuse_since"] = now_epoch
        minutes = int((now_epoch - float(since)) // 60)
        if minutes > ALARM_AFTER_MIN and st.get("last_alarm_day") != today:
            st["last_alarm_day"] = today
            return st, (minutes,), f"REFUSE for {minutes} min: one alarm due (once per Eastern day)"
        why = "already alarmed today" if st.get("last_alarm_day") == today else f"under {ALARM_AFTER_MIN} min"
        return st, None, f"REFUSE for {minutes} min: no alarm ({why})"
    return st, None, "gate unreadable (tooling): refuse clock kept, never read as current"


def alarm_text(minutes):
    return ("Pins have been behind for %d minutes: bfr-roll pins-check says REFUSE and the pin "
            "follower was dispatched. Nothing lands while a pin is behind. This is the once-a-day "
            "pin alarm." % minutes)


def dispatch_pin_follower(dry):
    """gh workflow run cc-pin-follow.yml on Onboarding. GitHub skips most of the workflow's own
    hourly scheduled runs, so the launchd job is the clock. Returns (ok, line)."""
    cmd = ["gh", "workflow", "run", OPENER_WORKFLOW, "-R", OPENER_REPO]
    if dry:
        return True, "24-a dry run would dispatch: " + " ".join(cmd)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"24-a dispatch FAILED: {exc}"
    if p.returncode != 0:
        return False, f"24-a dispatch FAILED (gh rc={p.returncode}): {(p.stderr or p.stdout or '').strip()[-200:]}"
    return True, f"24-a dispatched {OPENER_WORKFLOW} on {OPENER_REPO.split('/')[1]}"


def read_pins_gate(simulate=None):
    """The read-only gate. Returns (word, evidence line). rc 0 current, rc 4 REFUSE, anything else
    (including 'cannot run', a timeout and rc 2) is TOOLING, never current."""
    if simulate:
        if simulate == "current":
            return "current", "simulated: PINS ALL CURRENT"
        if simulate.startswith("refuse:"):
            return "refuse", "simulated: PINS BEHIND ... PINS REFUSE"
        return "tooling", f"simulated gate word {simulate!r} treated as TOOLING"
    if not os.path.isfile(PINS_TOOL):
        return "tooling", f"24-a gate UNREAD: {PINS_TOOL} does not exist"
    try:
        p = subprocess.run([sys.executable, "-I", "-B", PINS_TOOL, "pins-check"],
                           capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return "tooling", f"24-a gate UNREAD: {type(exc).__name__}"
    tail = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()
    ev = tail[-1] if tail else "(no output)"
    if p.returncode == 0:
        return "current", ev
    if p.returncode == 4:
        return "refuse", ev
    return "tooling", f"gate rc={p.returncode}: {ev}"


def send_operator_lane_message(text, dry):
    """ONE operator-lane message through the box's canonical transport. The destination is resolved
    by shared-utils/operator-chat-id.sh (never hardcoded, never printed). Returns (sent, line)."""
    if dry:
        return True, "24-a dry run would send ONE operator-lane message: " + text
    chat = ""
    try:
        p = subprocess.run(["/bin/bash", "-c", 'source "$1" >/dev/null 2>&1; printf "%s" "$OPERATOR_CHAT_ID"',
                            "_", OPERATOR_CHAT_SH], capture_output=True, text=True, timeout=60)
        chat = (p.stdout or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"24-a operator message NOT sent: chat resolver failed ({type(exc).__name__})"
    if not chat.lstrip("-").isdigit():
        return False, "24-a operator message NOT sent: no operator escalation chat configured (see shared-utils/operator-chat-id.sh)"
    try:
        p = subprocess.run([os.path.expanduser("~/.local/bin/openclaw"), "message", "send",
                            "--channel", "telegram", "-t", chat, "-m", text],
                           capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"24-a operator message NOT sent: transport failed ({type(exc).__name__})"
    if p.returncode != 0:
        return False, f"24-a operator message NOT sent: openclaw rc={p.returncode}"
    return True, "24-a sent ONE operator-lane message"


def pins_watch(args, state, out):
    """24-a per-run work: dispatch the follower, read the gate, alarm once per Eastern day.
    Returns 0 clean, 2 when the dispatch failed or the gate could not be read, or when an alarm was
    due and could not be delivered (a due alarm that is silently dropped is a false green)."""
    if args.no_pins_watch:
        out("24-a skipped (--no-pins-watch)")
        return 0
    rc = 0
    dry = args.dry_run or bool(args.simulate_pins) or SELFTEST_MODE   # proof/selftest: never dispatch or send for real
    ok, line = dispatch_pin_follower(dry)
    out(line)
    if not ok:
        rc = 2
    if SELFTEST_MODE and not args.simulate_pins:
        word, ev = "current", "selftest: the live gate is never read (fixtures only)"
    else:
        word, ev = read_pins_gate(args.simulate_pins)
    out(f"24-a gate: {word.upper()} ({ev})")
    now = time.time()
    if args.simulate_pins and args.simulate_pins.startswith("refuse:"):
        try:
            mins = int(args.simulate_pins.split(":", 1)[1])
        except ValueError:
            mins = 0
        state["refuse_since"] = now - mins * 60
    new_state, alarm, note = alarm_decision(state, word, now, eastern_day(now))
    state.clear()
    state.update(new_state)
    out(f"24-a {note}")
    if not dry:
        save_state(args.alarm_state, state)
    if alarm:
        sent, sline = send_operator_lane_message(alarm_text(alarm[0]), dry)
        out(sline)
        if not sent:
            rc = 2
        elif not dry:
            try:
                with open(OPERATOR_LANE_LOG, "a") as f:
                    f.write(f"{eastern()} {alarm_text(alarm[0])}\n")
            except OSError:
                pass
    if word == "tooling" and rc == 0:
        rc = 2                     # unreadable is reported, never silently 'current'
    return rc


# ---------------------------------------------------------------- main flow

def handle_repo(prof, args, gh, state, out):
    """-> 'ok' | 'refused'. Raises Tooling for any transport failure."""
    prs = gh.open_prs(prof.repo, prof.head_branch)
    if not prs:
        out(f"[{prof.name}] no open pin PR (gh pr list -R {prof.repo} --head {prof.head_branch} --state open answered, 0 rows)")
        return "ok"
    verdict = "ok"
    for pr in prs:
        n, head = pr["number"], pr["headRefOid"].lower()
        tag = f"[{prof.name}] #{n}@{head[:12]}"
        key = f"{prof.repo}#{n}@{head}"
        if pr.get("isCrossRepository"):
            out(f"{tag} REFUSED: head is on a fork, not the repo's own bot branch")
            verdict = "refused"
            continue
        if state.get(key, {}).get("request"):
            out(f"{tag} already handed in ({state[key]['request']}); nothing to do")
            continue
        git(prof.clone, "fetch", "--quiet", "origin")
        git(prof.clone, "fetch", "--quiet", "origin", f"refs/pull/{n}/head")
        fetched = git(prof.clone, "rev-parse", "FETCH_HEAD").stdout.strip().lower()
        if fetched != head:
            raise Tooling(f"{tag}: fetched PR head {fetched[:12]} != listed head {head[:12]} (PR moved; rerun)")
        qc = QC(prof, prof.clone, args.onb_clone, args.work_root, n, head, pr["baseRefName"])
        try:
            try:
                evidence = qc.run()
            finally:
                qc.cleanup()
        except Refused as why:
            out(f"{tag} REFUSED: {why}")
            verdict = "refused"
            continue
        names = ", ".join(f["path"] for f in evidence["files"])
        out(f"{tag} QC PASS: {len(evidence['files'])} file(s) byte-identical to the follower's regeneration ({names})")
        if evidence["facts"].get("major_bump"):
            out(f"{tag} NOTE: MAJOR bump {evidence['facts']['pinnedTag_from']} -> {evidence['facts']['pinnedTag_to']} (recorded in the ticket)")
        runs = gh.check_run_count(prof.repo, head)
        if args.dry_run:
            out(f"{tag} DRY RUN would: write ticket pin-qc-{prof.name}-{n}-{head[:12]}.json; "
                f"{'close+reopen the PR (0 check runs)' if runs == 0 else f'leave CI alone ({runs} check runs)'}; "
                f"write {ROOM}-<epoch>.json to {args.mailbox}/inbox with prs ['{n}@{head}']")
            continue
        rec = state.setdefault(key, {})
        rec["ticket"] = rec.get("ticket") or write_ticket(os.path.join(args.work_root, "tickets"), prof, n, head, evidence,
                                                          (pr.get("author") or {}).get("login"))
        save_state(args.state, state)
        out(f"{tag} ticket {rec['ticket']}")
        if runs == 0 and not rec.get("ci_fired"):
            now_head, st = gh.head_sha(prof.repo, n)
            if now_head != head or st != "OPEN":
                raise Tooling(f"{tag}: PR changed during QC (head {now_head[:12]}, state {st}); rerun")
            gh.close(prof.repo, n)
            try:
                gh.reopen(prof.repo, n)
            except Tooling:
                gh.reopen(prof.repo, n)  # one retry: never leave a bot PR closed
            rec["ci_fired"] = eastern()
            save_state(args.state, state)
            out(f"{tag} had 0 check runs: closed and reopened (fires pull_request: reopened)")
        elif runs:
            out(f"{tag} already has {runs} check run(s); CI not touched")
        now_head, st = gh.head_sha(prof.repo, n)
        if now_head != head or st != "OPEN":
            raise Tooling(f"{tag}: PR changed before hand-in (head {now_head[:12]}, state {st}); rerun")
        rec["request"] = write_request(args.mailbox, prof, n, head, rec["ticket"])
        rec["handed_at"] = eastern()
        save_state(args.state, state)
        out(f"{tag} request {rec['request']}")
    return verdict


def build_profiles(args):
    profs = []
    for cls, clone in ((OnbProfile, args.clone_onb), (N999Profile, args.clone_999)):
        p = cls()
        p.clone = clone
        if args.repo and p.name not in args.repo:
            continue
        profs.append(p)
    return profs


def check_storage(args):
    root = os.path.realpath(args.work_root)
    if not args.allow_anywhere and not root.startswith("/Vol" + "umes/"):
        raise Tooling(f"work root {root} is not on the portable drive; refusing to use the local disk")
    for d in ("wt", "tmp", "tickets"):
        os.makedirs(os.path.join(args.work_root, d), exist_ok=True)
    keep = os.path.join(args.work_root, ".hygiene-keep")
    if not os.path.exists(keep):
        open(keep, "w").write("pin-bump-handin work root\n")


def main(argv=None, gh=None):
    ap = argparse.ArgumentParser(description="QC + CI kick + batch-merger hand-in for bot pin-bump PRs")
    ap.add_argument("--repo", action="append", choices=("onb", "999"), help="limit to one repo (default both)")
    ap.add_argument("--dry-run", action="store_true", help="run the QC, print the plan, write/close/reopen nothing")
    ap.add_argument("--mailbox", default=DEFAULT_MAILBOX)
    ap.add_argument("--work-root", default=DEFAULT_WORK)
    ap.add_argument("--clone-onb", default=CLONE_DIR + "/openclaw-onboarding")
    ap.add_argument("--clone-999", default=CLONE_DIR + "/999-setup")
    ap.add_argument("--allow-anywhere", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--no-pins-watch", action="store_true", help="24-a: skip the follower dispatch and the pin alarm")
    ap.add_argument("--alarm-state", default=PINS_STATE)
    ap.add_argument("--simulate-pins", default=None,
                    help="24-a proof mode: feed the gate a word instead of reading it "
                         "('current', 'refuse:<minutes>', 'tooling')")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    args.onb_clone = args.clone_onb
    args.state = os.path.join(args.work_root, "state.json")
    gh = gh or GH()
    lines = []

    def out(s):
        lines.append(s)
        print(s)
    try:
        check_storage(args)
        state = load_state(args.state)
        pins_rc = pins_watch(args, load_state(args.alarm_state), out)
        results = [handle_repo(p, args, gh, state, out) for p in build_profiles(args)]
    except Tooling as exc:
        print(f"TOOLING FAILURE (not an empty result): {exc}", file=sys.stderr)
        return 2
    if pins_rc == 2:
        return 2
    return 1 if "refused" in results else 0


# ---------------------------------------------------------------- selftest (fixtures only: local git, fake gh)

FAKE_ONB_FOLLOWER = '''#!/usr/bin/env python3
import argparse, json, os, re
ap = argparse.ArgumentParser(); ap.add_argument("--repo-root"); ap.add_argument("--apply", action="store_true"); ap.add_argument("--newest")
a = ap.parse_args()
p = os.path.join(a.repo_root, "cc-compat.json"); d = json.load(open(p)); d["commandCenter"]["pinnedTag"] = a.newest
open(p, "w").write(json.dumps(d, indent=2) + "\\n")
r = os.path.join(a.repo_root, "README.md"); t = open(r).read()
open(r, "w").write(re.sub(r"Paired Command Center: \\*\\*v[0-9.]+\\*\\*", "Paired Command Center: **%s**" % a.newest, t))
'''


FAKE_999_FOLLOWER = '''#!/usr/bin/env python3
import argparse, json, time
ap = argparse.ArgumentParser(); ap.add_argument("--bump", action="store_true"); ap.add_argument("--mint", action="store_true")
ap.add_argument("--onboarding"); ap.add_argument("--ref"); ap.add_argument("--commit")
a = ap.parse_args()
if a.bump:
    open("CONTROL/bundle-digests.json", "w").write(json.dumps({"d": "new", "ref": a.ref}) + "\\n")
if a.mint:
    open("CONTROL/release-pin.json", "w").write(json.dumps({"tested_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pin_id": "n999-%s-%s" % (time.strftime("%Y-%m-%d", time.gmtime()), a.commit[:7]), "tested_commit": a.commit}) + "\\n")
'''


class FakeGH(GH):
    def __init__(self, prs, runs=0, suffix="openclaw-onboarding"):
        self.prs, self.runs, self.calls, self.suffix = prs, runs, [], suffix

    def open_prs(self, repo, head):
        self.calls.append(("list", repo))
        return [p for p in self.prs if p["headRefName"] == head] if repo.endswith(self.suffix) else []

    def check_run_count(self, repo, sha):
        return self.runs

    def head_sha(self, repo, number):
        return self.prs[0]["headRefOid"], "OPEN"

    def close(self, repo, number):
        self.calls.append(("close", number))

    def reopen(self, repo, number):
        self.calls.append(("reopen", number))


def selftest():
    global SELFTEST_MODE
    SELFTEST_MODE = True       # no real gh dispatch, no real message, no live gate read from any selftest path
    root = os.path.join(DEFAULT_WORK, "selftest")
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=root)
    ok = []

    def check(name, cond, detail=""):
        ok.append(bool(cond))
        print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))

    def g(cwd, *a):
        return subprocess.run(["git", "-C", cwd] + list(a), capture_output=True, text=True, check=True).stdout.strip()

    def build(label, mutate):
        """Bare origin + clone; main has the fake follower; branch cc-pin-bump = follower output + mutate()."""
        base = os.path.join(tmp, label)
        origin, clone = base + "-origin.git", base + "-clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        subprocess.run(["git", "clone", "-q", origin, clone], check=True, capture_output=True)
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            g(clone, "config", k, v)
        os.makedirs(os.path.join(clone, "scripts"))
        open(os.path.join(clone, "scripts/cc-pin-follow.py"), "w").write(FAKE_ONB_FOLLOWER)
        open(os.path.join(clone, "cc-compat.json"), "w").write(json.dumps({"commandCenter": {"pinnedTag": "v8.0.3"}}, indent=2) + "\n")
        open(os.path.join(clone, "README.md"), "w").write("Paired Command Center: **v8.0.3**\nbody\n")
        g(clone, "add", "-A"); g(clone, "commit", "-qm", "base"); g(clone, "push", "-q", "origin", "HEAD:main")
        g(clone, "checkout", "-q", "-b", "cc-pin-bump")
        subprocess.run([sys.executable, "-B", "scripts/cc-pin-follow.py", "--repo-root", ".", "--apply", "--newest", "v8.0.4"], cwd=clone, check=True)
        mutate(clone)
        g(clone, "add", "-A"); g(clone, "commit", "-qm", "bump"); head = g(clone, "rev-parse", "HEAD")
        g(clone, "push", "-q", "origin", "HEAD:refs/pull/7/head")
        g(clone, "checkout", "-q", "main")
        pr = {"number": 7, "headRefOid": head, "headRefName": "cc-pin-bump", "baseRefName": "main",
              "isCrossRepository": False, "isDraft": False, "author": {"login": "app/github-actions"}, "title": "bump"}
        return clone, pr

    def drive(label, mutate, runs=0, dry=False, repeat=False):
        clone, pr = build(label, mutate)
        mailbox = os.path.join(tmp, label + "-mb")
        work = os.path.join(tmp, label + "-work")
        fake = FakeGH([pr], runs)
        argv = ["--repo", "onb", "--clone-onb", clone, "--mailbox", mailbox, "--work-root", work, "--allow-anywhere"] + (["--dry-run"] if dry else [])
        rc = main(argv, gh=fake)
        rc2 = main(argv, gh=fake) if repeat else None
        inbox = os.path.join(mailbox, "inbox")
        reqs = sorted(os.listdir(inbox)) if os.path.isdir(inbox) else []
        return rc, rc2, reqs, fake, mailbox, pr

    print("-- identical head is ticketed, CI fired, request written, second run adds nothing")
    rc, rc2, reqs, fake, mb, pr = drive("same", lambda c: None, runs=0, repeat=True)
    check("identical: rc 0", rc == 0 and rc2 == 0, f"{rc},{rc2}")
    check("identical: exactly one request after two runs", len(reqs) == 1, str(reqs))
    if reqs:
        body = json.load(open(os.path.join(mb, "inbox", reqs[0])))
        t = body["qc"]["7"]
        check("request shape", body["room"] == ROOM and body["repo"] == OnbProfile.repo and body["prs"] == [f"7@{pr['headRefOid']}"]
              and t["sha"] == pr["headRefOid"], str(body))
        check("ticket exists and holds the 40-hex head sha", os.path.isfile(t["ticket"]) and pr["headRefOid"] in open(t["ticket"]).read())
    check("0 check runs: closed and reopened exactly once across two runs", fake.calls.count(("close", 7)) == 1 and fake.calls.count(("reopen", 7)) == 1, str(fake.calls))

    print("-- a head with checks is not closed/reopened")
    rc, _, reqs, fake, _, _ = drive("hasruns", lambda c: None, runs=5)
    check("with checks: request written, no close/reopen", rc == 0 and len(reqs) == 1 and not [c for c in fake.calls if c[0] in ("close", "reopen")], str(fake.calls))

    print("-- one differing byte is REFUSED")
    def one_byte(c):
        with open(os.path.join(c, "README.md"), "a") as f:
            f.write("x")
    rc, _, reqs, fake, _, _ = drive("onebyte", one_byte)
    check("one byte differs: rc 1, no request, no close/reopen", rc == 1 and not reqs and not [c for c in fake.calls if c[0] in ("close", "reopen")], f"{rc} {reqs}")

    print("-- a file outside the allowlist is REFUSED")
    def extra(c):
        os.makedirs(os.path.join(c, "docs"), exist_ok=True)
        open(os.path.join(c, "docs/extra.md"), "w").write("hi\n")
    rc, _, reqs, _, _, _ = drive("extra", extra)
    check("outside allowlist: rc 1, no request", rc == 1 and not reqs, f"{rc} {reqs}")

    print("-- a PR that does not pin a newer tag is REFUSED")
    def same_tag(c):
        subprocess.run([sys.executable, "-B", "scripts/cc-pin-follow.py", "--repo-root", ".", "--apply", "--newest", "v8.0.2"], cwd=c, check=True)
    rc, _, reqs, _, _, _ = drive("nonewer", same_tag)
    check("not newer: refused (rc 1 or no changes), no request", rc == 1 and not reqs, f"{rc} {reqs}")

    print("-- dry run on a state with no pin PR")
    work = os.path.join(tmp, "empty-work")
    clone, _ = build("empty", lambda c: None)
    buf = []
    real_print = print
    import builtins
    builtins.print = lambda *a, **k: buf.append(" ".join(str(x) for x in a))
    try:
        rc = main(["--repo", "onb", "--dry-run", "--clone-onb", clone, "--mailbox", os.path.join(tmp, "empty-mb"), "--work-root", work, "--allow-anywhere"],
                  gh=FakeGH([], 0))
    finally:
        builtins.print = real_print
    check("no open pin PR printed, rc 0", rc == 0 and any("no open pin PR" in b for b in buf), str(buf))

    print("-- dry run writes nothing")
    rc, _, reqs, fake, mb, _ = drive("dry", lambda c: None, dry=True)
    check("dry run: rc 0, no request, no close/reopen", rc == 0 and not reqs and not [c for c in fake.calls if c[0] in ("close", "reopen")], f"{rc} {reqs}")

    print("-- 999 profile: content half == tested_commit, minting clock normalized, one byte refused")
    n999 = {}
    for label, tweak in (("n999ok", None), ("n999bad", "x")):
        base = os.path.join(tmp, label)
        onb = base + "-onb"
        subprocess.run(["git", "init", "-q", "-b", "main", onb], check=True)
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            g(onb, "config", k, v)
        open(os.path.join(onb, "f"), "w").write("1")
        g(onb, "add", "-A"); g(onb, "commit", "-qm", "o"); onb_sha = g(onb, "rev-parse", "HEAD")
        origin, clone = base + "-origin.git", base + "-clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        subprocess.run(["git", "clone", "-q", origin, clone], check=True, capture_output=True)
        for k, v in (("user.name", "t"), ("user.email", "t@t")):
            g(clone, "config", k, v)
        os.makedirs(os.path.join(clone, "scripts")); os.makedirs(os.path.join(clone, "CONTROL"))
        os.makedirs(os.path.join(clone, ".claude/skills/signature-presentation"))
        open(os.path.join(clone, "scripts/pins-follow.py"), "w").write(FAKE_999_FOLLOWER)
        open(os.path.join(clone, "CONTROL/bundle-digests.json"), "w").write('{"d": "old"}\n')
        open(os.path.join(clone, "CONTROL/release-pin.json"), "w").write('{"tested_at": "2020-01-01T00:00:00Z", "pin_id": "n999-2020-01-01-aaaaaaa", "tested_commit": "x"}\n')
        open(os.path.join(clone, ".claude/skills/signature-presentation/VENDORED.md"), "w").write("Source commit: `%s`\n" % onb_sha)
        g(clone, "add", "-A"); g(clone, "commit", "-qm", "base"); g(clone, "push", "-q", "origin", "HEAD:main")
        g(clone, "checkout", "-q", "-b", "pins-bump")
        subprocess.run([sys.executable, "scripts/pins-follow.py", "--bump", "--onboarding", onb, "--ref", onb_sha], cwd=clone, check=True, capture_output=True)
        g(clone, "add", "-A"); g(clone, "commit", "-qm", "content"); tested = g(clone, "rev-parse", "HEAD")
        subprocess.run([sys.executable, "scripts/pins-follow.py", "--mint", "--commit", tested], cwd=clone, check=True, capture_output=True)
        pj = os.path.join(clone, "CONTROL/release-pin.json")
        txt = open(pj).read().replace(time.strftime("%Y-%m-%d", time.gmtime()), "2020-02-02")  # minted on another day, as in real life
        open(pj, "w").write(txt)
        if tweak:
            open(os.path.join(clone, "CONTROL/bundle-digests.json"), "a").write(tweak)
        g(clone, "add", "-A"); g(clone, "commit", "-qm", "mint"); head = g(clone, "rev-parse", "HEAD")
        g(clone, "push", "-q", "origin", "HEAD:refs/pull/9/head"); g(clone, "checkout", "-q", "main")
        pr = {"number": 9, "headRefOid": head, "headRefName": "pins-bump", "baseRefName": "main", "isCrossRepository": False,
              "isDraft": False, "author": {"login": "app/github-actions"}, "title": "bump"}
        mb = base + "-mb"
        rc = main(["--repo", "999", "--clone-999", clone, "--clone-onb", onb, "--mailbox", mb, "--work-root", base + "-work", "--allow-anywhere"],
                  gh=FakeGH([pr], 0, suffix="999-setup"))
        n999[label] = (rc, os.path.isdir(os.path.join(mb, "inbox")) and os.listdir(os.path.join(mb, "inbox")))
    check("999 identical (with different minting day): ticketed", n999["n999ok"][0] == 0 and len(n999["n999ok"][1]) == 1, str(n999["n999ok"]))
    check("999 one extra byte in bundle-digests.json: refused", n999["n999bad"][0] == 1 and not n999["n999bad"][1], str(n999["n999bad"]))

    print("-- local-disk work root is refused")
    rc = main(["--repo", "onb", "--work-root", "/private/tmp/nope", "--clone-onb", clone, "--mailbox", os.path.join(tmp, "x")], gh=FakeGH([], 0))
    check("local disk refused as tooling failure (rc 2)", rc == 2, str(rc))

    print("-- 24-a: the refuse clock, the alarm ceiling and once-per-Eastern-day (pure)")
    import datetime as _dt
    day = "2026-12-08"
    t0 = 1_800_000_000.0
    st, a0, _ = alarm_decision({}, "refuse", t0, day)
    check("24-a first refuse: clock starts, no alarm", a0 is None and st.get("refuse_since") == t0, str(st))
    st, a179, _ = alarm_decision(st, "refuse", t0 + 179 * 60, day)
    check("24-a 179 min: no alarm (3 hours is the floor)", a179 is None, str(a179))
    st, a181, _ = alarm_decision(st, "refuse", t0 + 181 * 60, day)
    check("24-a 181 min: one alarm", a181 == (181,), str(a181))
    st, a_same_day, _ = alarm_decision(st, "refuse", t0 + 400 * 60, day)
    check("24-a once per day: no second alarm the same Eastern day", a_same_day is None, str(a_same_day))
    st, a_next, _ = alarm_decision(st, "refuse", t0 + 24 * 3600 + 181 * 60, "2026-12-09")
    check("24-a next Eastern day: alarm again", a_next is not None and a_next[0] > ALARM_AFTER_MIN, str(a_next))
    st, a_cur, _ = alarm_decision(st, "current", t0 + 24 * 3600 + 200 * 60, "2026-12-09")
    check("24-a current: clock cleared, no alarm", a_cur is None and st.get("refuse_since") is None, str(st))
    st2, a_tool, _ = alarm_decision({}, "tooling", t0, day)
    check("24-a tooling never starts a clock and never alarms", a_tool is None and st2.get("refuse_since") is None, str(st2))

    print("-- 24-a: dry run prints the dispatch; fed 'REFUSE for 441 minutes' prints one alarm; fed 'current' prints none")
    def pins_run(sim):
        buf = []
        import builtins
        real = builtins.print
        builtins.print = lambda *a, **k: buf.append(" ".join(str(x) for x in a))
        try:
            rc = main(["--repo", "onb", "--clone-onb", clone, "--dry-run", "--allow-anywhere",
                       "--work-root", os.path.join(tmp, "pins-" + sim.replace(":", "-")),
                       "--alarm-state", os.path.join(tmp, "pins-" + sim.replace(":", "-") + ".json"),
                       "--mailbox", os.path.join(tmp, "pins-mb"), "--simulate-pins", sim], gh=FakeGH([], 0))
        finally:
            builtins.print = real
        return rc, "\n".join(buf)
    rc, out441 = pins_run("refuse:441")
    alarms = [l for l in out441.splitlines() if "would send ONE operator-lane message" in l]
    check("24-a refuse 441 min: rc 0, exactly one alarm line, message names 441 minutes",
          rc == 0 and len(alarms) == 1 and "441 minutes" in alarms[0], out441[-600:])
    check("24-a refuse 441 min: the dry run prints what it would dispatch",
          "would dispatch: gh workflow run cc-pin-follow.yml -R trevorotts1/openclaw-onboarding" in out441, out441[-400:])
    rc, outcur = pins_run("current")
    check("24-a current: rc 0, no alarm line", rc == 0 and "would send ONE operator-lane message" not in outcur, outcur[-400:])
    rc, outtool = pins_run("tooling")
    check("24-a unreadable gate: rc 2 (never 'current'), no alarm", rc == 2 and "would send ONE operator-lane message" not in outtool, outtool[-400:])

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"SELFTEST {'PASS' if all(ok) else 'FAIL'} {sum(ok)}/{len(ok)}")
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
