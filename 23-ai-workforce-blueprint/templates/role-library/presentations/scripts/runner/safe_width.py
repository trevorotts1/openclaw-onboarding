#!/usr/bin/env python3
"""How many units this computer can safely hold at once, and the brake for when memory runs low.

The run loop makes one SafeWidth at the start, with nothing in flight, and asks it on every pass, at
least once a second:

    guard = SafeWidth(say)              # say(event, line): write the event down, show the line
    new = min(ready, provider_room, guard.room(in_flight))

A heavy job is a child program such as FFmpeg. Start it in its own process group
(start_new_session=True) so that pausing it can never pause the runner:

    if guard.heavy_fits("clip", in_flight):
        guard.heavy_started("clip", child.pid)
        ...                             # then, when it ends:
        guard.heavy_finished(child.pid)

If the runner crashes, a paused heavy job stays paused. The restarted runner must end the ones left over.

guard.report() goes in the results file. Memory, cores and open files are read by
presentation_job/hardware_budget.py. This file has no way to stop a paid call: it only says
"start no more", and pauses heavy jobs on this computer.
"""

from __future__ import annotations

import ctypes
import json
import os
import signal
import sys
import time
from collections import deque
from pathlib import Path

_SCRIPTS = str(Path(__file__).resolve().parents[1])
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)
from presentation_job import hardware_budget  # noqa: E402

MB, GB = 1 << 20, 1 << 30

# The settings. The memory cushion is set here and nowhere else.
SETTINGS = {
    "cushion_bytes": 2 * GB,      # always left for the person's other programs...
    "cushion_share": 0.25,        # ...or this share of all memory, whichever is larger
    "look_every_seconds": 5,
    "first_batch": 20,            # units that start together so the cost of one can be measured
    "settle_seconds": 1,          # how long they run before that first measurement
    "unit_cost_bytes": 30 * MB,   # used only while there is no measurement
    "open_file_share": 0.5,
    "still_falling_seconds": 10,  # low for this long and still dropping: pause heavy jobs
    "brake_cut": 0.5,
    "grow_back": 1.1,
}
SAVED_WIDTH = Path.home() / ".cache" / "presentation-dept" / "safe-width.json"
BUSY_EVENT = "computer_busy"
BUSY_LINE = "Your computer is getting full, so I slowed down a little. Nothing is lost."


def _mac_programs():
    lib = ctypes.CDLL("/usr/lib/libproc.dylib")
    table, waiting = {}, [(os.getpid(), 0)]
    while waiting:
        pid, parent = waiting.pop()
        usage = (ctypes.c_uint64 * 12)()  # struct rusage_info_v0
        if lib.proc_pid_rusage(pid, 0, ctypes.byref(usage)) == 0:
            table[pid] = (parent, usage[9])  # ri_phys_footprint: "Memory" in Activity Monitor
        kids = (ctypes.c_int * 4096)()
        count = lib.proc_listchildpids(pid, kids, ctypes.sizeof(kids))
        waiting += [(kid, pid) for kid in kids[:max(0, count)]]
    return table


def _linux_programs(proc="/proc"):
    page, table = os.sysconf("SC_PAGE_SIZE"), {}
    for name in os.listdir(proc):
        if name.isdigit():
            try:
                # The program's name is in brackets and may hold spaces, so split after it.
                fields = Path(proc, name, "stat").read_text().rsplit(")", 1)[1].split()
            except OSError:
                continue  # it ended while we were reading
            table[int(name)] = (int(fields[1]), int(fields[21]) * page)
    return table


def memory_in_use(heavy=()):
    """(bytes held by this program and its children, {heavy job's pid: bytes it holds}).

    Heavy jobs are left out of the first number, which is None when it cannot be read."""
    try:
        table = _mac_programs() if sys.platform == "darwin" else _linux_programs()
    except (OSError, ValueError, IndexError, AttributeError):
        table = {}
    if os.getpid() not in table:
        return None, {}
    kids = {}
    for pid, (parent, _) in table.items():
        kids.setdefault(parent, []).append(pid)

    def held(pid):
        return table[pid][1] + sum(held(kid) for kid in kids.get(pid, ()) if kid not in heavy)

    return held(os.getpid()), {pid: held(pid) for pid in heavy if pid in table}


def raise_open_files():
    """Raise this program's open-file allowance as high as the computer lets it.

    Returns (before, after). None means no limit could be read."""
    import resource
    before, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    # A Mac accepts any number here but really stops at kern.maxfilesperproc.
    most = (hardware_budget._sysctl_int("kern.maxfilesperproc") if sys.platform == "darwin"
            else hardware_budget._read_int_file("/proc/sys/fs/nr_open"))[0]

    def real(limit):
        known = [n for n in (limit, most) if n is not None and n != resource.RLIM_INFINITY]
        return min(known) if known else None

    if before != resource.RLIM_INFINITY and (real(hard) or 0) > before:
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (real(hard), hard))
        except (OSError, ValueError):
            pass  # keep the allowance we have; the report shows it did not move
    return real(before), real(resource.getrlimit(resource.RLIMIT_NOFILE)[0])


class _HeavyJob:
    def __init__(self, kind):
        self.kind, self.used, self.peak, self.paused = kind, 0, 0, False


class SafeWidth:
    def __init__(self, say=lambda event, line: None, *, read=hardware_budget.snapshot,
                 memory=memory_in_use, clock=time.monotonic, saved=SAVED_WIDTH):
        self._say, self._read, self._memory, self._clock = say, read, memory, clock
        self._saved = Path(saved)
        self._reading = None           # (usable memory, units in flight then, cushion)
        self._box = {}
        self._base = 0                 # our own memory with nothing in flight
        self._most = 0                 # the most units in flight at any look
        self._costs = deque(maxlen=3)  # the last measurements of what one unit costs
        self._heavy_costs = {}         # kind -> the most memory one such job has held
        self._jobs = {}                # pid -> _HeavyJob
        self._files = 0                # the most open files the reader has seen allowed
        self._cap = None               # the width while it grows back after a brake...
        self._grow_to = 0              # ...and the width it had before
        self._one_at_a_time = False
        self._lone_job = None          # the one paused job let through on a full computer
        self._batch_out = self._batch_measured = self._told = False
        self._peak, self._lowest = 0, None
        self.braked = False
        self.highest_safe = self._load()
        self._first = max(SETTINGS["first_batch"], self.highest_safe)
        self.files_before, self.files_after = raise_open_files()
        self.look(0)

    # ---- what the run loop asks -------------------------------------------------

    @property
    def width(self):
        """The safe width: units in flight plus the room left. Never below 1."""
        fits = self._fits()
        return max(1, fits if self._cap is None else min(fits, self._cap))

    def room(self, in_flight):
        """How many more units may start right now."""
        self._look_if_due(in_flight)
        if self.braked:
            alone = self._one_at_a_time and not self._running_jobs()
            return max(0, 1 - in_flight) if alone else 0
        width = self.width if self._batch_measured else min(self.width, self._first)
        return max(0, width - in_flight)

    def heavy_fits(self, kind, in_flight):
        """May one more heavy job of this kind start right now?"""
        self._look_if_due(in_flight)
        idle = in_flight == 0 and not self._jobs
        if self.braked:
            return self._one_at_a_time and idle
        if idle or self._reading is None:
            return True
        usable, seen, cushion = self._reading
        new_units = max(0, in_flight - seen) * self.unit_cost
        return usable - cushion - self._still_to_come() - new_units >= self._heavy_need(kind)

    def heavy_started(self, kind, pid):
        if pid <= 1 or pid == os.getpid():
            raise ValueError("a heavy job must be its own child program, or it cannot be paused")
        self._jobs[pid] = _HeavyJob(kind)

    def heavy_finished(self, pid):
        job = self._jobs.pop(pid, None)
        if job and job.peak:
            self._heavy_costs[job.kind] = max(job.peak, self._heavy_costs.get(job.kind, 0))

    def report(self):
        """The numbers for the results file. Peak memory is the highest seen at any look."""
        return {
            "peak_memory_bytes": self._peak or None,
            "lowest_usable_bytes": self._lowest,
            "total_memory_bytes": self._box.get("ram_total_bytes"),
            "cushion_bytes": self._reading and self._reading[2],
            "cores": self._box.get("cores"),
            "unit_cost_bytes": int(self.unit_cost),
            "unit_cost_measured": bool(self._costs),
            "heavy_cost_bytes": dict(self._heavy_costs),
            "highest_safe_width": self.highest_safe,
            "open_files_before": self.files_before,
            "open_files_after": self.files_after,
        }

    # ---- the sum ------------------------------------------------------------------

    @property
    def unit_cost(self):
        return max(self._costs) if self._costs else SETTINGS["unit_cost_bytes"]

    def _fits(self):
        """The sum, before the brake. A reading that could not be taken puts no limit on it."""
        fits = sys.maxsize
        if self._reading:
            usable, in_flight, cushion = self._reading
            fits = in_flight + int((usable - cushion - self._still_to_come()) // self.unit_cost)
        if self._files:
            fits = min(fits, int(self._files * SETTINGS["open_file_share"]))
        return fits

    def _heavy_need(self, kind):
        return self._heavy_costs.get(
            kind, self._reading[0] * hardware_budget.HEAVY_CLASS_RAM_FRACTION)

    def _still_to_come(self):
        """Memory the heavy jobs have been promised and have not taken yet."""
        return sum(max(0, self._heavy_need(job.kind) - job.used) for job in self._jobs.values())

    def _running_jobs(self):
        return [pid for pid, job in self._jobs.items() if not job.paused]

    # ---- looking at the computer, and the brake -------------------------------------

    def _look_if_due(self, in_flight):
        now, wait = self._clock(), SETTINGS["look_every_seconds"]
        if self._enough(in_flight) and not self._batch_out:
            self._batch_out, self._looked_at = True, now  # let them settle, then measure
        new_kind = any(job.kind not in self._heavy_costs for job in self._jobs.values())
        if self._cap is None and (new_kind or (self._batch_out and not self._batch_measured)):
            wait = SETTINGS["settle_seconds"]
        if now - self._looked_at >= wait:
            self.look(in_flight)

    def _enough(self, in_flight):
        """Is the first batch out? Half will do: a run loop that asks each time a unit ends
        never shows us all of it."""
        return in_flight * 2 >= self._first

    def look(self, in_flight):
        """Read the computer once, then put the brake on or let it off."""
        self._looked_at = self._clock()
        width_before = self.width if self._reading else None
        self._box = self._read()
        self._measure(in_flight)
        self._files = max(self._files, min(
            (n for n in (self._box.get("fd_headroom"), self.files_after) if n), default=0))
        usable, total = self._box.get("ram_available_bytes"), self._box.get("ram_total_bytes")
        if usable is not None:
            cushion = max(SETTINGS["cushion_bytes"],
                          int((total or 0) * SETTINGS["cushion_share"]))
            self._reading = (usable, in_flight, cushion)
            self._lowest = usable if self._lowest is None else min(usable, self._lowest)
            if usable < cushion:
                if not self.braked:
                    self._brake(usable, width_before)
            else:
                self._healthy(in_flight)
        if self.braked:
            self._while_braked(usable, in_flight)
        if self.braked or self._fits() < 1:
            if not self._told:
                self._told = True
                self._say(BUSY_EVENT, BUSY_LINE)
        elif self._cap is None and self._fits() >= SETTINGS["first_batch"]:
            self._told = False  # plenty of room again, so the next squeeze is worth a new line

    def _measure(self, in_flight):
        self._most = max(self._most, in_flight)
        held, heavy = self._memory(tuple(self._jobs))
        for pid, used in heavy.items():
            job = self._jobs[pid]
            job.used, job.peak = used, max(used, job.peak)
        if held is not None:
            self._peak = max(self._peak, held + sum(heavy.values()))
            if in_flight == 0:
                self._base = held
            elif held > self._base and in_flight * 2 >= self._most:
                # Python keeps memory that finished units used, so when only a few are left
                # each one would look far too big.
                self._costs.append((held - self._base) / in_flight)
        if held is None or self._batch_out or self._enough(in_flight):
            self._batch_measured = True

    def _brake(self, usable, width_before):
        self.braked = True
        self._fell_at, self._fell_to = self._looked_at, usable
        if width_before is None:
            return  # the first look: there is no width to cut yet
        if self._cap is None:
            self._grow_to = width_before
        self._cap = max(1, int(width_before * SETTINGS["brake_cut"]))
        if self._cap < self.highest_safe:
            self._save(self._cap)

    def _while_braked(self, usable, in_flight):
        running = self._running_jobs()
        if in_flight == 0 and not running:
            # Nothing of ours is running and it is still full, so waiting cannot help.
            # Go on one thing at a time. A paused job goes first: ending it frees the most.
            if self._jobs:
                self._lone_job = next(iter(self._jobs))
                self._signal(self._lone_job, signal.SIGCONT)
            else:
                self._one_at_a_time = True
        elif (usable is not None and usable < self._fell_to
              and self._looked_at - self._fell_at >= SETTINGS["still_falling_seconds"]):
            for pid in running:
                if pid != self._lone_job:
                    self._signal(pid, signal.SIGSTOP)

    def _healthy(self, in_flight):
        if self.braked:
            self.braked = self._one_at_a_time = False
            self._lone_job = None
            for pid, job in list(self._jobs.items()):
                if job.paused:
                    self._signal(pid, signal.SIGCONT)
        elif self._cap is not None:
            self._cap = max(self._cap + 1, int(self._cap * SETTINGS["grow_back"]))
            if self._cap >= self._grow_to:
                self._cap = None
        if in_flight > self.highest_safe:
            self._save(in_flight)

    def _signal(self, pid, sig):
        try:
            (os.killpg if os.getpgid(pid) == pid else os.kill)(pid, sig)
        except (ProcessLookupError, PermissionError):
            self.heavy_finished(pid)  # our own child refuses a signal only when it has ended
            return
        self._jobs[pid].paused = sig == signal.SIGSTOP

    # ---- the width this computer remembers -------------------------------------------

    def _load(self):
        try:
            width = json.loads(self._saved.read_text())["safe_width"]
        except (OSError, ValueError, KeyError, TypeError):
            return 0
        return width if type(width) is int and width > 0 else 0

    def _save(self, width):
        self.highest_safe = width
        part = self._saved.with_name(f"{self._saved.name}.{os.getpid()}")
        try:
            self._saved.parent.mkdir(parents=True, exist_ok=True)
            part.write_text(json.dumps({"safe_width": width}))
            os.replace(part, self._saved)
        except OSError:
            pass  # only the next run's head start is lost
