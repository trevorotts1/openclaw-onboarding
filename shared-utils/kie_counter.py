#!/usr/bin/env python3
"""The one KIE counter on this computer. Every program that starts a KIE job asks it first.

KIE takes 20 new jobs in any 10 seconds for a whole account. Programs that do not know about
each other can only stay under that together if they count in one place, and this is that place.
It was lifted out of Skill 75's load_governor.py, which now imports it. Never add a second one.

    from kie_counter import kie_acquire
    kie_acquire(key=api_key)      # waits until this program may start ONE new KIE job
    ... send createTask ...

Asking KIE "is it done yet?" is not a start. Never call this for a status check.

Files, in <folder>/kie-rate/<first 12 letters of a hash of the key>/ (the key is never written):
    stamps.json    the time of each start, a plain list of numbers. Its shape must not change:
                   an older copy of Skill 75 may be reading the same file.
    tickets.json   who is waiting for a turn (and when the front of the line opened)
    bucket.lock    held (flock) while either file is read and written
<folder> is ~/.cache/drama-song-ad-factory. DSAF_GOVERNOR_DIR moves it: for tests, and for
Docker, where it must be on a volume that every program using the key can see.

Turns. Programs are served in the order they asked, one start each time round, so a program with
100 jobs waiting cannot shut out a program with one. Programs that pass the same `line` name
share one place in that order; inside a line the lowest `rank` goes first, then the oldest.
A job KIE answered 429 with asks with front=True: it is first in line and waits for the window
to roll (the oldest start in it is a window old), then goes at the start of the new window.

Two computers on one key count apart. Nothing here can see that; KIE's 429 is the only sign.
Standard library only.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

KIE_MAX, KIE_WINDOW_S = 20, 10.0    # KIE's limit per account. Written here and nowhere else.
DIR_ENV = "DSAF_GOVERNOR_DIR"

_GUARD_S = 0.25     # a start is stamped before it leaves: a slow send then a quick one must not share KIE's 10 s
_TURN_S = 0.05      # a slot is free but it is someone else's turn: look again this soon
_REST_S = 1.0       # longest rest while waiting, so a live ticket always looks fresh
_GONE_S = 5.0       # a ticket not refreshed for this long belongs to a program that died


def shared_dir():
    d = os.environ.get(DIR_ENV)
    p = Path(d) if d else Path.home() / ".cache" / "drama-song-ad-factory"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _box_key():
    """The key Skill 74 would use when KIE_API_KEY is not set, so both land in one folder."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    try:
        from key_resolver import resolve_key
        return resolve_key("kie")
    except Exception:  # noqa: BLE001 -- no resolver here: the shared "nokey" folder still counts
        return None


def key_tag(key=None):
    """Folder name for a KIE key (a hash; the key itself is never written)."""
    k = (key or os.environ.get("KIE_API_KEY") or _box_key() or "").strip().strip("'\"")
    return hashlib.sha256(k.encode()).hexdigest()[:12] if k else "nokey"


@contextlib.contextmanager
def _locked(tag):
    d = shared_dir() / "kie-rate" / tag
    d.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(d / "bucket.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield d
    finally:
        os.close(fd)        # lets go of the lock


def _write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    os.replace(tmp, path)   # a program killed half way never leaves a torn count


def _stamps(d, now, hold_s):
    """Starts still inside the window. A stamp from a clock that was set back does not block for hours."""
    try:
        rows = json.loads((d / "stamps.json").read_text())
        return sorted(t for t in rows if abs(now - t) < hold_s)
    except (OSError, ValueError, TypeError):
        return []


def _waiting(d, now):
    """(live tickets, when each line was last served, when the front line opened)"""
    try:
        q = json.loads((d / "tickets.json").read_text())
        return ([t for t in q["tickets"] if abs(now - t["seen"]) < _GONE_S],
                {k: v for k, v in q["served"].items() if abs(now - v) < KIE_WINDOW_S},
                float(q.get("front") or 0))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return [], {}, 0.0


def _next(tickets, served):
    """Whose turn it is: a front ticket first; else the line that has waited longest
    since it asked or was last served; inside a line the lowest rank, then the oldest."""
    lines = {}
    for t in tickets:
        lines.setdefault(t["line"], []).append(t)
    line = min(lines, key=lambda n: (max(min(t["asked"] for t in lines[n]), served.get(n, 0)), n))
    return min(lines[line], key=lambda t: (0 if t.get("front") else 1, t["rank"], t["asked"], t["id"]))


def kie_acquire(max_req=KIE_MAX, window_s=KIE_WINDOW_S, sleep=None, clock=None,
                *, key=None, line=None, rank=0, front=False, timeout_s=None):
    """Wait until this program may send ONE new generation request, and count it.

    key        the KIE key the job will use (default: KIE_API_KEY, then the box's own key)
    line, rank see "Turns" above (default: this process is its own line)
    front      this job just got a 429: first in line, at the start of the next window
    sleep      called while waiting; pass your own to do useful work in the wait
    timeout_s  raise TimeoutError after this long without a turn (default: wait as long as it takes)
    """
    sleep = sleep or time.sleep
    clock = clock or time.time
    sleep = sleep or time.sleep
    clock = clock or time.time
    hold_s = window_s + _GUARD_S
    tag = key_tag(key)
    asked = clock()
    me = {"id": uuid.uuid4().hex, "line": line or "program-%d" % os.getpid(),
          "rank": rank, "asked": asked, "front": bool(front)}
    try:
        while True:
            with _locked(tag) as d:
                now = clock()
                stamps = _stamps(d, now, hold_s)
                tickets, served, front_open = _waiting(d, now)
                tickets = [t for t in tickets if t["id"] != me["id"]] + [dict(me, seen=now)]
                active = [t for t in stamps if now - t < window_s]
                room = len(stamps) < max_req
                # The front line goes once the old window has rolled, and shares the
                # new window with the tickets that were already waiting for the roll.
                front_ok = (not active) or (front_open > 0 and now - front_open < window_s
                                            and stamps and min(stamps) >= front_open)
                rolling = max([t + window_s for t in stamps if now - t < window_s] or [now])
                turn = _next(tickets, served)
                turn_ok = room and (not turn["front"]
                                    or (front_ok and (not active or front_open == 0
                                                      or turn["asked"] <= front_open)))
                mine = turn_ok and turn["id"] == me["id"]
                if mine:
                    _write(d / "stamps.json", stamps + [now])
                    served[me["line"]] = now
                    if me["front"] and not active:
                        front_open = now
                    tickets.pop()
                _write(d / "tickets.json", {"tickets": tickets, "served": served, "front": front_open})
            if mine:
                me = None
                return
            if turn["front"] and not turn_ok:
                wait = rolling - now                 # wait for the front of the line to open
            elif not room:
                wait = stamps[0] + hold_s - now      # window full
            else:
                wait = _TURN_S                       # someone ahead of me goes now
            if timeout_s is not None:
                left = asked + timeout_s - clock()
                if left <= 0:
                    raise TimeoutError("no KIE turn came up in %s seconds" % timeout_s)
                wait = min(wait, left)
            sleep(min(max(_TURN_S, wait), _REST_S))
    finally:
        if me:              # left without a turn: do not keep the place
            with _locked(tag) as d:
                tickets, served, front_open = _waiting(d, clock())
                _write(d / "tickets.json",
                       {"tickets": [t for t in tickets if t["id"] != me["id"]],
                        "served": served, "front": front_open})


def kie_room(key=None, clock=None):
    """How many starts the counter would allow right now."""
    clock = clock or time.time
    with _locked(key_tag(key)) as d:
        return max(0, KIE_MAX - len(_stamps(d, clock(), KIE_WINDOW_S + _GUARD_S)))
