#!/usr/bin/env python3
"""The one KIE pace counter for the whole account. stdlib only.

KIE limits NEW jobs per account, so every program on this computer that starts a KIE
job calls kie_acquire() first. No skill keeps its own count.

* The pace is one number in one file: references/speed-limits.json of Skill 75.
* The count is one file per KIE key (a hash of the key; the key itself is never written):
  ~/.cache/drama-song-ad-factory/kie-rate/<key tag>/stamps.json
  DSAF_GOVERNOR_DIR moves the folder for tests.
* Fair turns: each waiting program writes one ticket (time asked, program id) into that
  file, and a slot goes to the oldest ticket.
* No pace file, no slot: the caller gets a refusal, never an unpaced send.

stamps.json is a list. A number is one send. {"program", "asked", "seen"} is a ticket.
{"program", "slot"} is a slot a program took for the KIE program it is starting.

shortcut: it counts one computer. A second computer on the same key cannot see this file;
its extra sends come back as 429 and must be waited out and sent again.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path

try:
    import fcntl
except ImportError:      # Windows
    fcntl = None
    import msvcrt

DIR_ENV = "DSAF_GOVERNOR_DIR"
TICKET_DEAD_S = 60.0   # a ticket nobody has refreshed for this long belongs to a program that died
LEAVE_S = 0.40         # a job leaves a moment after its slot is taken; the extra allowance covers that send delay, so two jobs stay a full window apart at the receiver too
LINE_UP_S = 0.01       # lets a program blocked at the lock write its ticket before the slot is given


class KieCounterError(RuntimeError):
    """No slot was given, so no KIE job may be sent."""


_TURN = threading.Lock()
_LINE_UP = threading.Event()   # the first-pass pause is real synchronisation, never simulated time


def pace():
    """(new jobs, seconds), read from the one pace file."""
    skills = os.environ.get("OPENCLAW_SKILLS_DIR")
    roots = [Path(__file__).resolve().parent.parent] + ([Path(skills)] if skills else []) + [
        Path.home() / ".openclaw" / "skills", Path("/data/.openclaw/skills")]
    for root in roots:
        for skill in ("75-drama-song-ad-factory", "drama-song-ad-factory"):
            f = root / skill / "references" / "speed-limits.json"
            if not f.is_file():
                continue
            try:
                p = json.loads(f.read_text(encoding="utf-8"))["pacing"]
                jobs, seconds = int(p["requests_per_window"]), float(p["window_seconds"])
            except (OSError, ValueError, KeyError, TypeError) as e:
                raise KieCounterError("the KIE pace file %s cannot be read (%s). No KIE job was sent."
                                      % (f, e)) from e
            if not (jobs >= 1 and seconds > 0):
                raise KieCounterError("the KIE pace file %s holds no usable pace. No KIE job was sent." % f)
            return jobs, seconds
    raise KieCounterError("the KIE pace file references/speed-limits.json (Skill 75) was not found. No KIE "
                          "job was sent. Install or update the onboarding skills, then send it again.")


def key_tag(env=None, key=None):
    """Counter folder name for one KIE key (hash only; the key itself is never written).

    env may be a mapping holding KIE_API_KEY, or the key text itself; key= names the key directly."""
    if key is not None:
        k = key
    elif isinstance(env, str):
        k = env
    elif env is None:
        k = os.environ.get("KIE_API_KEY", "")
    else:
        k = env.get("KIE_API_KEY", "")
    k = str(k or "").strip().strip("'\"")
    return hashlib.sha256(k.encode()).hexdigest()[:12] if k else "nokey"


def counter_file(env=None, key=None):
    if key is not None:
        e = dict(os.environ if env is None else env)
        e["KIE_API_KEY"] = key
    elif isinstance(env, str):
        e = {"KIE_API_KEY": env}
    else:
        e = os.environ if env is None else env
    base = e.get(DIR_ENV) or os.path.join(e.get("HOME") or os.path.expanduser("~"),
                                          ".cache", "drama-song-ad-factory")
    return Path(base) / "kie-rate" / key_tag(e) / "stamps.json"


def _lock(fd):
    """Wait until this program alone holds the lock file."""
    if fcntl:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return
    while True:      # not LK_LOCK: it tries once a second and gives up after ten
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except PermissionError:      # another program holds it
            time.sleep(LINE_UP_S / 10)


def _unlock(fd):
    if fcntl:
        fcntl.flock(fd, fcntl.LOCK_UN)
    else:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def _locked(path):
    """The rows of the counter file, under the lock every program shares; written back whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path.with_name("bucket.lock")), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _lock(fd)
        try:
            try:
                rows = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                rows = []
            rows = rows if isinstance(rows, list) else []
            yield rows
            new = path.with_name("stamps.json.new")
            new.write_text(json.dumps(rows), encoding="utf-8")
            os.replace(new, path)          # a program killed here never leaves half a file
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


def kie_acquire(env=None, sleep=None, clock=None, *, key=None, line=None,
                rank=0, front=False, timeout_s=None, max_req=None, window_s=None):
    """Wait for this program's turn, take the slot for ONE new KIE job, return the slot's time.

    env: the environment that holds the KIE key and HOME, when it is not this process's own.
    key: the KIE key the job will use, when the caller holds it outside the environment.
    line, rank, front: callers that queue inside one program (the presentation governor's
    five kinds) pass a shared line name; their tickets then order by front first, then
    rank, then time asked, and threads of one line do not serialise behind _TURN.
    timeout_s: raise TimeoutError once the wait passes it, leaving no ticket behind.
    max_req, window_s: explicit pace overrides; the pace file is the default."""
    sleep = time.sleep if sleep is None else sleep    # resolved at call time, so a patched clock still drives waits
    clock = time.time if clock is None else clock
    jobs, seconds = pace()
    if max_req is not None:
        jobs = int(max_req)
    if window_s is not None:
        seconds = float(window_s)
    keep = seconds + LEAVE_S
    path = counter_file(env, key=key)
    deadline = None if timeout_s is None else clock() + timeout_s
    lined = line is not None
    me = ("%s:%s" % (line, uuid.uuid4().hex)) if lined else os.getpid()

    def _order(r):
        return (0 if r.get("front") else 1, r.get("rank") or 0, r["asked"], str(r["program"]))

    _turn = contextlib.nullcontext() if lined else _TURN
    with _turn:                  # one ticket per program: its next job lines up behind the other programs
        asked = None
        while True:
            timed_out = False
            with _locked(path) as rows:
                now = clock()
                sent = sorted(r for r in rows if isinstance(r, (int, float)) and abs(now - r) < keep)
                handed = [r for r in rows if isinstance(r, dict) and r.get("slot") in sent]
                tickets = [r for r in rows if isinstance(r, dict) and "asked" in r and r["program"] != me
                           and abs(now - r["seen"]) <= TICKET_DEAD_S]
                mine = next((r for r in handed if r["program"] == os.getppid()), None)
                lined_up = asked is not None
                asked = asked if lined_up else now
                my_ticket = {"program": me, "asked": asked, "seen": now}
                if lined:
                    my_ticket.update({"line": line, "rank": rank, "front": bool(front)})
                elif front:
                    my_ticket["front"] = True
                ahead = sum(_order(r) < _order(my_ticket) for r in tickets)
                if mine:                   # the program that started this one already took the slot:
                    handed.remove(mine)    # same slot, moved to the moment the job really leaves
                    sent.remove(mine["slot"])
                fits = mine or (lined_up and not ahead and len(sent) < jobs)
                if front and not mine:
                    # a job KIE just turned away goes again only once the window it filled has
                    # rolled: one front start per window, at its roll (the department governor's rule)
                    fits = fits and not any(now - t < seconds for t in sent)
                if deadline is not None and lined_up and now >= deadline and not fits:
                    rows[:] = sent + handed + tickets
                    timed_out = True
                elif fits:
                    rows[:] = sent + [now] + handed + tickets
                    return now
                else:
                    rows[:] = sent + handed + tickets + [my_ticket]
                    over = len(sent) - jobs + ahead    # how many sends must age out before the one that frees my slot
                    wait = sent[min(over, len(sent) - 1)] + keep - now if sent and over >= 0 else 0.0
            if timed_out:
                raise TimeoutError("no KIE turn came up in %s seconds" % timeout_s)
            if lined_up:
                sleep(max(0.05, wait))
            else:
                _LINE_UP.wait(LINE_UP_S)   # real time on purpose: other programs need it to reach the lock


@contextlib.contextmanager
def handed_over(slot, env=None):
    """While open, one KIE program this process starts may use `slot` instead of taking a second one.
    Without it a job sent through Skill 74's command counts twice and the account runs at half pace.
    Open it only around starting such a program, never around a job this process sends itself."""
    path, note = counter_file(env), {"program": os.getpid(), "slot": slot}
    with _locked(path) as rows:
        rows.append(note)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):     # the job is already out; an unused note ages out with its slot
            with _locked(path) as rows:
                if note in rows:
                    rows.remove(note)


def kie_room(key=None, clock=None, env=None):
    """How many starts the counter would allow for this key right now."""
    if isinstance(key, dict) and env is None:
        env, key = key, None
    jobs, seconds = pace()
    now = (clock or time.time)()
    with _locked(counter_file(env, key=key)) as rows:
        used = sum(1 for r in rows
                   if isinstance(r, (int, float)) and abs(now - r) < seconds + LEAVE_S)
    return max(0, jobs - used)


def __getattr__(name):
    """KIE_MAX / KIE_WINDOW_S / shared_dir for older callers, read from the one pace file
    and the one counter file -- never a second copy of the number or the folder rule."""
    if name == "KIE_MAX":
        value = pace()[0]
    elif name == "KIE_WINDOW_S":
        value = pace()[1]
    elif name == "shared_dir":
        def _shared_dir():
            return counter_file().parent.parent.parent
        value = _shared_dir
    else:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    globals()[name] = value
    return value
