"""meter.py - the memory meter: as much work at once as this computer can safely hold.

Every part of the engine that starts work on this computer asks first, each beat:

    ready = [every item it could start now]
    for item in ready[:METER.room(run, "writer", len(ready))]:
        run.move(item["id"], "writing")
        METER.start(run, "writer", write_it, run, item["id"])      # on a thread of its own

No number of workers is written anywhere. The first PROBE workers of a kind run, what they cost
is measured, and then as many run as fit above the reserve. A direct call lives inside the
engine, so its cost is what the engine's own memory grew. A small program (FFmpeg, a download, a
frame pull) is started with program=True and tells its process id with METER.program(pid), so
its own memory is read. One worker of each kind may always run: a small computer is slow, never
stuck. Nothing that runs is ever stopped from here.

Each reading is a "meter" line in the run's ledger. When work is held back its `say` is the one
plain line for the progress block, and say(run_dir) gives it back.

Tests hand in a pretend computer: meter.METER = Meter(memory=..., used_by=...).
"""
from __future__ import annotations

import ctypes
import json
import os
import resource
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

from load_governor import free_pct

from .ledger import LEDGER

PROBE = 5            # this many of a kind are measured before more of them start
LOOK_S = 2           # a reading at least this often while work is running
JOIN = "join"        # the kind that runs one at a time: a join uses every processor core

GB = 1024 ** 3
#: The engine's one settings file. "reserve_gb" in it changes the reserve; without it, 2.
SETTINGS = Path(__file__).resolve().parents[3] / "references" / "engine-settings.json"
CGROUP = Path("/sys/fs/cgroup")

BUSY = "Your computer is busy, so the work is going slower. Nothing is lost."
LOW_SPACE = ("Your computer is low on space, so some files are waiting to come down. Free up some "
             "space and they carry on by themselves.")


# ── what this computer has ──────────────────────────────────────────────────

def read_memory():
    """(all the memory, what is free of it now) in bytes. In a container with a limit of its own
    that limit is all the memory there is. A reading nobody can take counts as nothing free."""
    total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    for limit, used in (("memory.max", "memory.current"),
                        ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes")):
        try:
            most = int((CGROUP / limit).read_text())       # "max" means no limit: ValueError
            now = int((CGROUP / used).read_text())
        except (OSError, ValueError):
            continue
        if most < total:
            return most, max(0, most - now + _file_cache((CGROUP / used).with_name("memory.stat")))
    return total, total * (free_pct() or 0) / 100


def _file_cache(stat):
    """Files the system keeps in spare memory and gives back when asked. They sit in a container's
    "use" and are not work: without this, one big download would look like a full computer."""
    try:
        told = dict(line.split() for line in stat.read_text().splitlines())
        return int(told.get("total_inactive_file") or told["inactive_file"])
    except (OSError, ValueError, KeyError):
        return 0


def reserve(total):
    """The memory the engine never uses: 2 GB or one quarter, whichever is larger."""
    try:
        gb = float(json.loads(SETTINGS.read_text(encoding="utf-8"))["reserve_gb"])
    except (OSError, ValueError, KeyError, TypeError):
        gb = 2
    return max(gb * GB, total / 4)


def memory_of(pid):
    """The memory one process has now, in bytes, or None when it is gone."""
    try:
        if sys.platform == "darwin":
            told = (ctypes.c_uint64 * 12)()                # struct proc_taskinfo; [1] is resident
            size = ctypes.CDLL(None).proc_pidinfo(         # 4 is PROC_PIDTASKINFO
                pid, 4, ctypes.c_uint64(0), told, ctypes.sizeof(told))
            return told[1] if size > 0 else None
        return int(Path("/proc/%d/statm" % pid).read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return None


def open_files():
    """How many files this program may have open (`ulimit -n`)."""
    limit = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    return float("inf") if limit == resource.RLIM_INFINITY else limit


def free_disk(folder):
    return shutil.disk_usage(folder).free


# ── the meter ───────────────────────────────────────────────────────────────

class Meter:
    """One for the whole engine: every kind of work shares the same memory."""

    def __init__(self, memory=read_memory, used_by=memory_of, files=open_files, disk=free_disk):
        self.memory, self.used_by, self.files, self.disk = memory, used_by, files, disk
        self.open = {}                             # thread -> the work it does
        self.cost = {}                             # kind -> bytes, the most one was seen to take
        self.held = {}                             # run folder -> {kind: why its work waits}
        self.widths = {}                           # (run, kind) -> the width last written
        self.at, self.total, self.free = None, 0, 0            # the last reading
        self.empty, self.most_calls = None, 0      # the engine's memory with no call open
        self.lock = threading.RLock()

    def room(self, run, kind, ready, size=0):
        """How many more workers of this kind may start now, when `ready` want to. For a download
        ask one file at a time and give its `size` in bytes. Nothing starts on an old reading."""
        with self.lock:
            self._measure()
            look = bool(ready) and (self._due(run) or self._fit(run, kind, ready, size) > 0)
            if look:
                self._read(run)
            more = self._fit(run, kind, ready, size) if look else 0
            waits = self.held.setdefault(run.folder, {})
            waits.pop(kind, None)
            if more < ready:
                if size and not self._disk_has(run, size):
                    waits[kind] = LOW_SPACE
                elif self.free < reserve(self.total):
                    waits[kind] = BUSY
            if look:
                self._log(run, kind=kind, width=self._count(kind) + more,
                          cost=round(self.cost[kind]) if kind in self.cost else None)
            return more

    def start(self, run, kind, do, *args, size=0, program=False):
        """Run do(*args) on a thread of its own and count it until it ends. Ask room() first.
        `do` looks after its own failures: what it raises goes to the error log and no further."""
        thread = threading.Thread(target=self._run, args=(do, args), name=kind, daemon=True)
        with self.lock:
            self.open[thread] = SimpleNamespace(run=run, since=run.clock(), kind=kind, size=size,
                                                program=program, pid=None)
        try:
            thread.start()
        except RuntimeError:                       # this computer has no thread left to give
            del self.open[thread]
            raise

    def program(self, pid):
        """A worker started with program=True says which process it started."""
        self.open[threading.current_thread()].pid = pid

    def work(self, run):
        """The engine's beat: a reading every LOOK_S while work of this run is going."""
        going = any(w.run.folder == run.folder for w in list(self.open.values()))
        if going and self._due(run):
            with self.lock:
                self._measure()
                self._read(run)
                self._log(run)
        return going

    # ── inside ──────────────────────────────────────────────────────────────
    def _run(self, do, args):
        try:
            do(*args)
        finally:
            with self.lock:
                self._measure(self.open[threading.current_thread()])
                del self.open[threading.current_thread()]

    def _count(self, kind):
        return sum(w.kind == kind for w in self.open.values())

    def _due(self, run):
        return self.at is None or abs(run.clock() - self.at) >= LOOK_S

    def _read(self, run):
        (self.total, self.free), self.at = self.memory(), run.clock()

    def _log(self, run, **more):
        if "width" in more:                        # a width change says what it was before
            key = (run.folder, more["kind"])
            last = self.widths.get(key)
            if last is not None and last != more["width"]:
                more["was"] = last
            self.widths[key] = more["width"]
        open_now = {w.kind: self._count(w.kind) for w in self.open.values()}
        run.log("meter", free=round(self.free), reserve=round(reserve(self.total)), open=open_now,
                say=next(iter(self.held.get(run.folder, {}).values()), None), **more)

    def _disk_has(self, run, size):
        """Twice the file's size, after what the downloads already going will still write."""
        coming = sum(w.size for w in self.open.values())
        return self.disk(run.folder) - coming >= 2 * size

    def _fit(self, run, kind, ready, size):
        """How many more fit, by the last reading."""
        mine = self._count(kind)
        spare = self.free - reserve(self.total) - self._still_to_come()
        if size and not self._disk_has(run, size):
            return 0
        if kind == JOIN or spare <= 0:
            more = 0
        elif kind not in self.cost:
            more = PROBE - mine
        else:
            more = spare // max(1, self.cost[kind])
        more = max(more, 1 - mine)                 # the floor: one of each kind may always run
        return max(0, int(min(ready, more, self.files() / 2 - len(self.open))))

    def _calls(self):
        """The direct calls open now, and what the engine's own memory grew since it had none."""
        calls = [w for w in self.open.values() if not w.program]
        own = self.used_by(os.getpid())
        if own is not None and (self.empty is None or not calls):
            self.empty = own if self.empty is None else min(self.empty, own)
        return calls, None if own is None else max(0, own - self.empty)

    def _measure(self, ended=None):
        """Note what a worker costs: once it has run LOOK_S, or is a call that just ended. The most
        ever seen counts. A price that is too low is what fills a computer up."""
        calls, grown = self._calls()
        self.most_calls = max(self.most_calls, len(calls))
        for w in self.open.values():
            if (w.program or w is not ended) and abs(w.run.clock() - w.since) < LOOK_S:
                continue
            if w.program:
                now = None if w.pid is None else self.used_by(w.pid)
            else:
                now = None if grown is None else grown / self.most_calls
            if now is not None:
                self.cost[w.kind] = max(now, self.cost.get(w.kind, 0))

    def _still_to_come(self):
        """Memory the open workers will take and no reading shows yet, because they just began."""
        calls, grown = self._calls()
        coming = max(0, sum(self.cost.get(w.kind, 0) for w in calls) - (grown or 0))
        for w in self.open.values():
            if w.program:
                now = 0 if w.pid is None else self.used_by(w.pid)
                coming += 0 if now is None else max(0, self.cost.get(w.kind, 0) - now)
        return coming


METER = Meter()


def work(run):
    """The engine calls this every beat (ledger.py)."""
    return METER.work(run)


def say(run_dir):
    """The one plain line for the progress block while this computer holds work back, or None."""
    said = None
    with open(Path(run_dir) / LEDGER, encoding="utf-8") as told:
        for raw in told:
            try:
                line = json.loads(raw)
            except ValueError:                     # a line still being written
                continue
            if line["event"] == "meter":
                said = line.get("say")
    return said
