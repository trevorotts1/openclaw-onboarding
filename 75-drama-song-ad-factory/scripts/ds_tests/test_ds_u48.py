#!/usr/bin/env python3
"""U48: the memory meter. Rules R-MEM-1 to R-MEM-6 and R-ENG-5.

The computer is a pretend one: how much memory it has, what each worker takes and what other
programs take are set by the test. The engine, the ledger, the threads and the calls to the fake
writer are real. Nothing is spent and nothing leaves this computer.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u48.py

One test is the operator's own and is skipped everywhere else: the real 4 GB container of
R-MEM-4. The same command, run inside such a container, runs it.
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import decisions, ledger, meter                           # noqa: E402
from engine.testing.fake_kie import FakeClock                         # noqa: E402
from engine.testing.fake_writer import FakeWriter                     # noqa: E402

MB, GB = 1024 ** 2, 1024 ** 3


class Computer:
    """A pretend computer. Every open worker takes `each` bytes; other programs take `others`.
    With room_for=12 there is memory above the reserve for 12 workers and a half."""

    def __init__(self, monkeypatch, room_for=None, total=16 * GB, each=100 * MB, **more):
        self.total, self.each, self.own = total, each, 200 * MB
        self.others = 0
        if room_for is not None:
            self.others = int(total - meter.reserve(total) - self.own - (room_for + 0.5) * each)
        self.meter = meter.Meter(memory=self.memory, used_by=self.used_by, **more)
        monkeypatch.setattr(meter, "METER", self.meter)

    def used_by(self, pid):
        if pid != os.getpid():
            return self.each
        return self.own + self.each * sum(not w.program for w in list(self.meter.open.values()))

    def memory(self):
        used = self.others + self.own + self.each * len(self.meter.open)
        return self.total, max(0, self.total - used)


class Count:
    """How many are inside at once, seen by the workers themselves and not by the meter."""

    def __init__(self):
        self.now, self.most, self.lock = {}, {}, threading.Lock()

    def __call__(self, kind, step):
        with self.lock:
            self.now[kind] = self.now.get(kind, 0) + step
            self.most[kind] = max(self.most.get(kind, 0), self.now[kind])


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    return tmp_path / "openclaw" / "drama-runs"


def new_run(root, clock=time.time, **kinds):
    """A run with this many items of each kind, all of them free to start."""
    return ledger.start(root / "r1", {}, [
        {"id": "%s-%03d" % (kind, n), "kind": kind, "note": "", "waits_for": []}
        for kind, many in kinds.items() for n in range(1, many + 1)], clock)


def carry_out(run, do, monkeypatch, **more):
    """The real engine, with the meter's own beat and one part that starts all it may. Work that
    is stuck is given up after two minutes, so a broken meter fails the test and never hangs it."""
    until = time.monotonic() + 120

    def part(run):
        ready = {}
        for item in list(run.items.values()):
            if item["status"] == ("todo" if item["kind"] == "text" else "ready"):
                ready.setdefault(item["kind"], []).append(item["id"])
        for kind, names in ready.items():
            for name in names[:meter.METER.room(run, kind, len(names))]:
                run.move(name, "writing" if kind == "text" else "sending")
                meter.METER.start(run, kind, do, run, name, **more)
        return bool(ready) and time.monotonic() < until

    monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, part])
    ledger.engine(sleep=lambda s: time.sleep(0.01))
    return ledger.Ledger(run.folder)                # read again from the disk


def readings(run):
    lines = [json.loads(x) for x in run.path.read_text(encoding="utf-8").splitlines()]
    return [x for x in lines if x["event"] == "meter"]


def assert_all_done_once(run, many):
    lines = [json.loads(x) for x in run.path.read_text(encoding="utf-8").splitlines()]
    landed = [x["item"] for x in lines if x.get("to") == "landed"]
    assert len(run.items) == many and run.finished()
    assert sorted(landed) == sorted(run.items)      # none lost, none written twice




# ── R-MEM-1: plenty of room ─────────────────────────────────────────────────

def test_r_mem_1_a_hundred_ready_items_all_run_together(root, monkeypatch):
    Computer(monkeypatch, total=64 * GB)
    together = threading.Barrier(100)

    def do(run, name):
        together.wait(20)                           # opens only when all 100 are inside at once
        run.land(name)

    run = carry_out(new_run(root, text=100), do, monkeypatch)
    assert_all_done_once(run, 100)
    assert [r["width"] for r in readings(run) if "width" in r] == [5, 100]  # measured, then all

    # the cost of a writer is known now, so the next wave has nothing to wait for
    more = ledger.start(root / "r2", {}, [])
    assert meter.METER.room(more, "text", 100) == 100


# ── R-MEM-2: room for 12 ────────────────────────────────────────────────────

def test_r_mem_2_room_for_twelve_never_runs_thirteen(root, monkeypatch):
    Computer(monkeypatch, room_for=12)
    inside = Count()
    with FakeWriter(seconds=0.2) as writer:
        def do(run, name):
            inside("text", 1)
            body = json.dumps({"model": "fake-writer",
                               "messages": [{"role": "user", "content": name}]}).encode()
            with urllib.request.urlopen(writer.url + "/v1/chat/completions", body, 60) as got:
                assert name in json.loads(got.read())["choices"][0]["message"]["content"]
            inside("text", -1)
            run.land(name)

        run = carry_out(new_run(root, text=100), do, monkeypatch)
        asked = [call["body"]["messages"][0]["content"] for call in writer.calls]
    assert inside.most["text"] <= 12
    assert sorted(asked) == sorted(run.items)       # every item was asked for once
    assert_all_done_once(run, 100)
    assert max(r["width"] for r in readings(run) if "width" in r) == 12


def test_r_mem_2_work_that_just_began_is_counted_before_its_memory_shows(root, monkeypatch):
    clock, gate = FakeClock(), threading.Event()
    computer = Computer(monkeypatch, room_for=12)
    m, run = computer.meter, new_run(root, clock.time)
    shows = []                                      # the workers whose memory can be seen

    monkeypatch.setattr(m, "used_by", lambda pid: computer.own + computer.each * len(shows))
    monkeypatch.setattr(m, "memory", lambda: (computer.total, computer.total - computer.others
                                              - computer.own - computer.each * len(shows)))

    def start(many):
        for _ in range(many):
            m.start(run, "text", gate.wait, 60)

    try:
        assert m.room(run, "text", 100) == 5        # the first five are measured
        start(5)
        assert m.room(run, "text", 95) == 0         # and nobody joins them before that
        shows.extend(range(5))
        clock.sleep(2)
        assert m.room(run, "text", 95) == 7
        start(7)
        for _ in range(3):                          # the readings still show the memory of 5
            assert m.room(run, "text", 88) == 0
            clock.sleep(2)
    finally:
        gate.set()


# ── R-MEM-3: memory drops in the middle of a burst ──────────────────────────

def test_r_mem_3_under_the_reserve_nothing_starts_and_nothing_is_killed(root, monkeypatch):
    clock = FakeClock()
    computer = Computer(monkeypatch, room_for=40)
    m, run = computer.meter, new_run(root, clock.time)
    finished, gates = [], []

    def start(many):
        for _ in range(many):
            gates.append(threading.Event())
            m.start(run, "text", lambda g: (g.wait(60), finished.append(g)), gates[-1])

    def finish(many):
        left = len(m.open) - many
        for gate in [g for g in gates if not g.is_set()][:many]:
            gate.set()
        until = time.monotonic() + 30
        while len(m.open) > left and time.monotonic() < until:
            time.sleep(0.005)
        assert len(m.open) == left

    try:
        start(m.room(run, "text", 100))
        clock.sleep(2)
        start(m.room(run, "text", 95))
        assert len(m.open) == 40

        computer.others += 6 * GB                   # the person opens a big program
        clock.sleep(2)
        assert m.work(run) is True                  # the 2-second reading sees it
        assert readings(run)[-1]["free"] < readings(run)[-1]["reserve"]
        assert m.room(run, "text", 60) == 0
        assert len(m.open) == 40 and not finished   # all 40 still run
        finish(39)
        clock.sleep(2)
        assert m.room(run, "text", 60) == 0         # one runs, and that is the floor
        finish(1)
        assert m.room(run, "text", 60) == 1         # the floor: one may always run
        start(1)
        clock.sleep(2)
        assert m.room(run, "text", 59) == 0

        computer.others -= 6 * GB                   # the memory is back
        clock.sleep(2)
        assert m.room(run, "text", 59) == 39
        assert len(finished) == 40                  # every worker of the burst came to its end
    finally:
        for gate in gates:
            gate.set()

    told = readings(run)
    low = [r["free"] < r["reserve"] for r in told]
    assert (low[0], True in low, low[-1]) == (False, True, False)
    assert [r["width"] for r in told if "width" in r] == [5, 40, 1, 1, 1, 40]
    assert told[1]["open"] == {"text": 5}
    assert [r.get("was") for r in told if "width" in r] == [None, 5, 40, None, None, 1]


def test_r_mem_3_readings_come_every_two_seconds_while_work_runs(root, monkeypatch):
    clock, gate = FakeClock(), threading.Event()
    m, run = Computer(monkeypatch).meter, new_run(root, clock.time)
    assert m.work(run) is False and readings(run) == []         # nothing runs: no line at all
    try:
        m.start(run, "text", gate.wait, 60)
        for _ in range(50):                         # ten seconds of the engine's beats
            assert m.work(run) is True
            clock.sleep(0.2)
        assert m.room(run, "text", 100) == 100      # a fresh reading: eleven seconds were plenty
    finally:
        gate.set()
    at = [r["at"] for r in readings(run)]
    assert len(at) == 6                             # five beats and the one room() took first
    assert all(2 <= b - a <= 2.3 for a, b in zip(at[:5], at[1:5]))


# ── R-MEM-4: no fixed number, and a small container ─────────────────────────

WHO = re.compile(r"worker|thread|writer|agent|call|parallel|concurren|in_?flight", re.I)
CAP = re.compile(r"max|cap|limit|most|count|at_?once|width", re.I)
ALONE = re.compile(r"(workers|threads|writers|concurrency|at_once|(max_?)?width)$", re.I)
RATE = re.compile(r"per_|status|_s$|second|wait|tries", re.I)          # a pace, not a width
QUEUE = re.compile(r"ready|waiting|todo|worker|thread|writer|in_?flight|width", re.I)
MAKERS = {"ThreadPoolExecutor", "ProcessPoolExecutor", "ThreadPool", "Pool", "Semaphore",
          "BoundedSemaphore"}
OLD_LIMITS = {"MAX_THREADS", "DEFAULT_CAP", "slot_cap", "heavy_slot"}   # load_governor's


def fixed_worker_limits(folder):
    """Every place in the engine that writes down how many workers may run at once."""
    found = set()
    for path in sorted(Path(folder).rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        sizes = re.search("height|pixel", text, re.I)
        for statement in ast.parse(text).body:
            for node in ast.walk(statement):
                if _is_a_worker_limit(node, sizes):
                    found.add("%s: %s" % (path.name, ast.get_source_segment(text, statement)))
    return sorted(found)


def _words(node):
    return {getattr(n, "id", None) or getattr(n, "attr", None) or "" for n in ast.walk(node)}


def _number(node):
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value > 1


def _is_a_worker_limit(node, sizes):
    """`sizes`: the file measures pictures, so a plain "width" in it is not about workers."""
    named = []
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        named = [(word, node.value) for t in targets for word in _words(t)]
    elif isinstance(node, ast.keyword):
        named = [(node.arg or "", node.value)]
    elif isinstance(node, ast.arguments):
        plain = node.posonlyargs + node.args
        named = [(a.arg, d) for a, d in zip(plain[len(plain) - len(node.defaults):], node.defaults)]
        named += [(a.arg, d) for a, d in zip(node.kwonlyargs, node.kw_defaults) if d is not None]
    elif isinstance(node, ast.Dict):
        named = [(str(getattr(k, "value", "")), v) for k, v in zip(node.keys, node.values)]
    for name, value in named:
        about = (WHO.search(name) and CAP.search(name)) or ALONE.match(name)
        if (about and not RATE.search(name) and not (sizes and "width" in name.lower())
                and any(_number(n) for n in ast.walk(value))):
            return True
    if isinstance(node, ast.Call):
        does = getattr(node.func, "id", None) or getattr(node.func, "attr", "")
        given = node.args + [k.value for k in node.keywords]
        if does in MAKERS and any(_number(a) for a in given):
            return True
        if does == "min" and any(map(_number, given)):
            return any(QUEUE.search(w) for a in given for w in _words(a))
    if isinstance(node, ast.Compare):
        sides = [node.left] + node.comparators
        return any(map(_number, sides)) and any(QUEUE.search(w) for s in sides for w in _words(s))
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
        return _number(node.slice.upper) and any(QUEUE.search(w) for w in _words(node.value))
    return bool(OLD_LIMITS & (_words(node) if isinstance(node, (ast.Name, ast.Attribute)) else
                              {a.name for a in getattr(node, "names", ()) if hasattr(a, "name")}))


@pytest.mark.parametrize("planted", [
    "MAX_WORKERS = 500",
    "WIDTH = 500",
    "LIMITS = {'max_writers': 500}",
    "def work(run, max_calls=500): pass",
    "pool = ThreadPoolExecutor(500)",
    "pool = ThreadPoolExecutor(max_workers=500)",
    "gate = threading.BoundedSemaphore(500)",
    "def work(ready): return ready[:500]",
    "def work(ready): return min(len(ready), 500)",
    "def work(workers): return len(workers) < 500",
    "from load_governor import heavy_slot",
])
def test_r_mem_4_the_engine_holds_no_fixed_worker_limit(tmp_path, planted):
    assert fixed_worker_limits(CORE / "engine") == []
    copy = tmp_path / "engine"
    shutil.copytree(CORE / "engine", copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "writers_planted.py").write_text(planted + "\n", encoding="utf-8")
    assert fixed_worker_limits(copy) == ["writers_planted.py: " + planted]


def test_r_mem_4_the_scan_leaves_other_numbers_alone(tmp_path):
    (tmp_path / "fine.py").write_text(
        "STATUS_CALLS_PER_S = 5\nQUIET_S = 30\nWRITER_TRIES = 3\n"
        "FRAME_WIDTH, FRAME_HEIGHT = 512, 288\nMAX_WIDTH = 1920\n"
        "def f(code, text): return code >= 500 or text[:500] or min(code, 500)\n", encoding="utf-8")
    assert fixed_worker_limits(tmp_path) == []


def small_container(folder, monkeypatch, limit=4 * GB, used=lambda: 0, cache=0, v1=False):
    """The files a container reads its own limit and use from."""
    names = ("memory.limit_in_bytes", "memory.usage_in_bytes") if v1 else (
        "memory.max", "memory.current")
    where = folder / "memory" if v1 else folder
    where.mkdir(parents=True, exist_ok=True)
    (where / names[0]).write_text("%s\n" % limit)
    (where / names[1]).write_text("%d\n" % used())
    (where / "memory.stat").write_text("anon 1\n%sinactive_file %d\n" % ("total_" * v1, cache))
    monkeypatch.setattr(meter, "CGROUP", folder)
    return where / names[1]


def test_r_mem_4_two_hundred_items_in_a_small_container(root, tmp_path, monkeypatch):
    each, own, inside = 150 * MB, 500 * MB, Count()
    now = small_container(tmp_path / "cgroup", monkeypatch)

    def memory():
        new = now.with_name("new")
        new.write_text("%d\n" % (own + each * len(m.open)))
        os.replace(new, now)
        return meter.read_memory()                  # the real reading, from the container's files

    m = meter.Meter(memory=memory, used_by=lambda pid: own + each * len(m.open))
    monkeypatch.setattr(meter, "METER", m)

    def do(run, name):
        inside("text", 1)
        time.sleep(0.02)
        inside("text", -1)
        run.land(name)

    run = carry_out(new_run(root, text=200), do, monkeypatch)
    assert_all_done_once(run, 200)
    assert own + each * inside.most["text"] <= 4 * GB - 2 * GB       # not even near its limit
    told = readings(run)
    assert {r["reserve"] for r in told} == {2 * GB} and all(r["free"] <= 4 * GB for r in told)
    assert max(r["width"] for r in told if "width" in r) == 10       # and all the room was used


def _in_a_four_gb_container():
    try:
        return 3 * GB < int(Path("/sys/fs/cgroup/memory.max").read_text()) < 5 * GB
    except (OSError, ValueError):
        return False


@pytest.mark.skipif(not _in_a_four_gb_container(),
                    reason="the operator's own test: run this file inside a real 4 GB container")
def test_r_mem_4_owner_test_in_a_real_four_gb_container(root, monkeypatch):
    monkeypatch.setattr(meter, "METER", meter.Meter())               # everything real
    inside = Count()

    def do(run, name):
        inside("text", 1)
        taken = bytearray(os.urandom(1024)) * (40 * 1024)            # 40 MB each, 8 GB in all
        time.sleep(3)
        inside("text", -1)
        assert len(taken) == 40 * MB
        run.land(name)

    run = carry_out(new_run(root, text=200), do, monkeypatch)
    assert_all_done_once(run, 200)
    killed = dict(x.split() for x in
                  Path("/sys/fs/cgroup/memory.events").read_text().splitlines())["oom_kill"]
    assert killed == "0" and inside.most["text"] > 5


# ── R-MEM-5: under the reserve for the whole run ────────────────────────────

def test_r_mem_5_one_of_each_kind_and_every_item_still_finishes(root, monkeypatch):
    Computer(monkeypatch, room_for=-20)
    inside, said, both = Count(), [], threading.Barrier(2)

    def do(run, name):
        kind = run.items[name]["kind"]
        inside(kind, 1)
        if name.endswith("-001"):
            both.wait(20)                           # one of each kind, at the same time
        said.append(meter.say(run.folder))
        inside(kind, -1)
        run.land(name)

    run = carry_out(new_run(root, text=50, check=50), do, monkeypatch)
    assert_all_done_once(run, 100)
    assert inside.most == {"text": 1, "check": 1}
    busy = decisions.client_line("meter-busy")
    assert "Your computer is busy" in busy and "\n" not in busy
    assert said[:90] == [busy] * 90           # the one line, all the way through
    assert meter.say(run.folder) is None            # and gone when nothing waits any more
    assert all(r["free"] < r["reserve"] for r in readings(run))


# ── R-MEM-6: open files, disk space, joins ──────────────────────────────────

FILES_CHILD = r'''
import os, resource, sys, threading, time
resource.setrlimit(resource.RLIMIT_NOFILE, (64, resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
sys.path.insert(0, sys.argv[1])
from engine import ledger, meter

run = ledger.start(sys.argv[2], {}, [])
m = meter.Meter(memory=lambda: (64 << 30, 60 << 30))
left, now, most, lock, full = [100], [0], [0], threading.Lock(), threading.Event()


def call():
    held = os.open(os.devnull, os.O_RDONLY)         # a call holds a file open while it runs
    with lock:
        now[0] += 1
        most[0] = max(most[0], now[0])
        if now[0] >= 32:
            full.set()
    if not full.wait(6):                            # nobody leaves before 32 are inside
        full.set()                                  # too slow to get there: let go and say so
    time.sleep(0.05)
    with lock:
        now[0] -= 1
    os.close(held)


while left[0] or m.work(run):
    for _ in range(m.room(run, "text", left[0])):
        m.start(run, "text", call)
        left[0] -= 1
    time.sleep(0.01)
print(meter.open_files(), most[0], left[0])
'''


def test_r_mem_6_never_more_than_half_the_open_file_limit(root):
    ran = subprocess.run([sys.executable, "-c", FILES_CHILD, str(CORE), str(root / "r1")],
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), capture_output=True,
                         text=True, timeout=120)
    assert (ran.returncode, ran.stdout.split()) == (0, ["64", "32", "0"]), ran.stderr


def test_r_mem_6_the_open_file_limit_is_shared_by_every_kind(root, monkeypatch):
    m, run, gate = Computer(monkeypatch, files=lambda: 20).meter, new_run(root), threading.Event()
    try:
        for kind, may in (("text", 5), ("check", 5), ("cut", 0)):
            assert m.room(run, kind, 9) == may
            for _ in range(may):
                m.start(run, kind, gate.wait, 60)
    finally:
        gate.set()


def test_r_mem_6_no_download_starts_on_a_full_disk(root, monkeypatch):
    clock, gate, free = FakeClock(), threading.Event(), [19 * MB]
    m = Computer(monkeypatch, disk=lambda folder: free[0]).meter
    run = new_run(root, clock.time)
    try:
        assert m.room(run, "download", 1, size=10 * MB) == 0
        low_space = decisions.client_line("meter-low-space")
        assert meter.say(run.folder) == low_space
        assert "low on space" in low_space and "\n" not in low_space
        assert m.room(run, "text", 9) == 5          # only downloads wait
        clock.sleep(2)

        free[0] = 20 * MB                           # twice the file's size is enough
        assert m.room(run, "download", 1, size=10 * MB) == 1
        assert meter.say(run.folder) is None
        m.start(run, "download", gate.wait, 60, size=10 * MB, program=True)
        assert m.room(run, "download", 1, size=10 * MB) == 0    # the first one still needs its space
        free[0] = 30 * MB
        clock.sleep(2)
        assert m.room(run, "download", 1, size=10 * MB) == 1
    finally:
        gate.set()
    assert meter.free_disk(root) > 0


def test_r_mem_6_two_joins_run_one_after_the_other(root, monkeypatch):
    Computer(monkeypatch, total=64 * GB)
    inside, order = Count(), []

    def do(run, name):
        inside("join", 1)
        order.append("start")
        time.sleep(0.2)
        order.append("end")
        inside("join", -1)
        run.land(name)

    run = carry_out(new_run(root, join=2), do, monkeypatch, program=True)
    assert_all_done_once(run, 2)
    assert inside.most["join"] == 1 and order == ["start", "end"] * 2
    assert meter.say(run.folder) is None            # waiting for a turn is not a busy computer


# ── R-ENG-5: measured live, the reserve, the floor ──────────────────────────

def test_r_eng_5_the_reserve_is_two_gb_or_a_quarter_whichever_is_larger(tmp_path, monkeypatch):
    settings = tmp_path / "engine-settings.json"
    monkeypatch.setattr(meter, "SETTINGS", settings)
    want = {2: 2, 4: 2, 8: 2, 16: 4, 24: 6, 64: 16}
    assert {gb: meter.reserve(gb * GB) / GB for gb in want} == want    # no settings file yet
    settings.write_text('{"engine_enabled": false}')
    assert meter.reserve(4 * GB) == 2 * GB
    settings.write_text('{"reserve_gb": 3}')                           # the one number, tuned
    assert (meter.reserve(4 * GB), meter.reserve(64 * GB)) == (3 * GB, 16 * GB)
    settings.write_text('{"reserve_gb": "lots"}')
    assert meter.reserve(4 * GB) == 2 * GB


def test_r_eng_5_the_reading_on_a_mac_on_linux_and_in_a_container(tmp_path, monkeypatch):
    real = os.sysconf
    monkeypatch.setattr(os, "sysconf", lambda name: {
        "SC_PHYS_PAGES": 8 * GB // 4096, "SC_PAGE_SIZE": 4096}.get(name) or real(name))
    monkeypatch.setattr(meter, "CGROUP", tmp_path / "none")
    governor = sys.modules[meter.free_pct.__module__]

    def on(platform, program="", meminfo=""):
        with monkeypatch.context() as here:
            here.setattr(sys, "platform", platform)
            here.setattr(governor, "_sh", lambda argv: program)
            here.setattr(governor, "Path", lambda p: SimpleNamespace(read_text=lambda: meminfo))
            return meter.read_memory()

    assert on("darwin", "System-wide memory free percentage: 25%\n") == (8 * GB, 2 * GB)
    assert on("linux", meminfo="MemTotal: 8000 kB\nMemFree: 10 kB\nMemAvailable: 4000 kB\n") == (
        8 * GB, 4 * GB)
    assert on("linux", meminfo="") == (8 * GB, 0)                      # no reading: the floor only

    # in a container: its own limit minus its own use, whatever the big computer around it says
    host = "MemTotal: 8000 kB\nMemAvailable: 8000 kB\n"
    for v1 in (False, True):
        small_container(tmp_path / ("v1" if v1 else "v2"), monkeypatch, used=lambda: 3 * GB, v1=v1)
        assert on("linux", meminfo=host) == (4 * GB, 1 * GB)
    small_container(tmp_path / "v2", monkeypatch, used=lambda: 3 * GB, cache=2 * GB)
    assert on("linux", meminfo=host) == (4 * GB, 3 * GB)               # kept files are not work
    small_container(tmp_path / "v2", monkeypatch, limit="max", used=lambda: 3 * GB)
    assert on("linux", meminfo=host) == (8 * GB, 8 * GB)               # it has no limit of its own


def test_r_eng_5_a_small_program_is_measured_by_its_own_memory(root, monkeypatch):
    """Real memory of real processes, on whatever computer runs this test."""
    total, free = meter.read_memory()
    assert 0 <= free <= total and total > GB / 4
    clock, ready, gate = FakeClock(), threading.Event(), threading.Event()
    m = meter.Meter(memory=lambda: (64 * GB, 60 * GB))                 # used_by is the real one
    run = new_run(root, clock.time)
    held = []

    def frame_pull():
        with subprocess.Popen([sys.executable, "-c", "import time\nx = b'x' * (64 << 20)\n"
                               "print(len(x), flush=True)\ntime.sleep(60)"],
                              stdout=subprocess.PIPE) as program:
            m.program(program.pid)
            program.stdout.readline()
            ready.set()
            gate.wait(60)
            program.kill()

    def call():
        held.append(b"x" * (32 * MB))                                  # inside the engine itself
        ready.set()
        gate.wait(60)

    def measured(kind, do, **more):
        assert m.room(run, kind, 1) == 1
        m.start(run, kind, do, **more)
        assert ready.wait(60)
        ready.clear()
        clock.sleep(2)
        assert m.work(run) is True                                     # a reading measures it
        return m.cost[kind]

    try:
        assert 64 * MB <= measured("frame pull", frame_pull, program=True) < 200 * MB
        assert 32 * MB <= measured("text", call) < 64 * MB
    finally:
        gate.set()
    until = time.monotonic() + 30
    while m.open and time.monotonic() < until:
        time.sleep(0.01)
    assert not m.open and m.work(run) is False


def test_r_eng_5_programs_that_only_just_began_do_not_set_the_price(root, monkeypatch):
    clock, size, gates = FakeClock(), [5 * MB], [threading.Event() for _ in range(5)]
    m = meter.Meter(used_by=lambda pid: 200 * MB if pid == os.getpid() else size[0],
                    memory=lambda: (16 * GB, 4 * GB + 5250 * MB - size[0] * len(m.open)))
    run = new_run(root, clock.time)

    def film(n):
        m.program(1_000_000 + n)
        gates[n].wait(60)

    try:
        for n in range(m.room(run, "film", 40)):
            m.start(run, "film", film, n, program=True)
        gates[0].set()                              # one is over at once; four still read 5 MB
        until = time.monotonic() + 30
        while len(m.open) > 4 and time.monotonic() < until:
            time.sleep(0.005)
        assert m.room(run, "film", 40) == 1         # still five at a time, not forty
        size[0] = 500 * MB                          # what each one really takes
        clock.sleep(2)
        assert m.room(run, "film", 40) == 6         # room for ten and a half, four are open
    finally:
        for gate in gates:
            gate.set()


def test_r_eng_5_a_worker_that_breaks_gives_its_place_back(root, monkeypatch):
    monkeypatch.setattr(threading, "excepthook", lambda why: None)
    m, run = Computer(monkeypatch, room_for=-1).meter, new_run(root)
    for _ in range(3):
        assert m.room(run, "text", 1) == 1
        m.start(run, "text", lambda: 1 / 0)
        until = time.monotonic() + 10
        while m.open and time.monotonic() < until:
            time.sleep(0.005)
        assert not m.open                           # its place was given back


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
