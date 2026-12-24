"""U39, memory-smart width: rows AT47 (a to d) and AT67 (a to e), plus the rules they rest on.

The runner (U7) is not built yet, so a small pretend run loop and a pretend computer stand in for
it. Nothing here calls a provider. The heavy jobs, the open-file limits and the last memory
reading are real ones, made on the machine the test runs on.
"""

import ast
import json
import os
import re
import signal
import subprocess
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
RUNNER = SCRIPTS / "runner"
sys.path[:0] = [str(SCRIPTS), str(HERE)]
from runner import safe_width  # noqa: E402
from runner.safe_width import BUSY_LINE, GB, MB, SafeWidth, hardware_budget  # noqa: E402

UNIT = 30 * MB


class Box:
    """A pretend computer. Its usable memory really goes down as units start."""

    def __init__(self, total, others, unit=UNIT, files=100_000):
        self.total, self.others, self.unit, self.files = total, others, unit, files
        self.now, self.in_flight, self.own, self.heavy = 0.0, 0, 50 * MB, {}

    @property
    def usable(self):
        return self.total - self.others - self.own - self.in_flight * self.unit - sum(self.heavy.values())

    def read(self):
        return {"ram_available_bytes": max(0, self.usable), "ram_total_bytes": self.total,
                "cores": 8, "fd_headroom": self.files}

    def memory(self, heavy=()):
        return self.own + self.in_flight * self.unit, {p: self.heavy[p] for p in heavy if p in self.heavy}

    def guard(self, saved, say=lambda event, line: None):
        return SafeWidth(say, read=self.read, memory=self.memory, clock=lambda: self.now, saved=saved)


def box_with_room_for(units, total=16 * GB):
    box = Box(total, 0)
    cushion = max(2 * GB, total // 4)
    box.others = total - box.own - cushion - units * UNIT
    return box


class OutOfMemoryKill(Exception):
    pass


def run(box, guard, units, provider_limit, unit_seconds=20, at=None, limit_seconds=20_000):
    """A pretend run loop: start what is ready, finish it later, and write down everything."""
    ready, flying = list(range(units)), {}
    log = types.SimpleNamespace(state={}, starts=[], calls=0, most=0, least_usable=box.usable)
    while ready or flying:
        assert box.now < limit_seconds, "the run got stuck"
        if at:
            at(box)
        for unit in [u for u, ends in flying.items() if ends <= box.now]:
            del flying[unit]
            log.state[unit] = "done"
        box.in_flight = len(flying)
        room = guard.room(len(flying)) if guard else provider_limit
        for _ in range(min(len(ready), provider_limit - len(flying), room)):
            flying[ready.pop(0)] = box.now + unit_seconds
            log.calls += 1
            log.starts.append((box.now, len(flying)))
        box.in_flight = len(flying)
        log.most = max(log.most, len(flying))
        log.least_usable = min(log.least_usable, box.usable)
        if box.usable <= 0:
            raise OutOfMemoryKill(f"{len(flying)} in flight")
        box.now += 0.5
    return log


# ---- AT47 -----------------------------------------------------------------------------


def test_at47_a_never_more_in_flight_than_the_computer_has_room_for(tmp_path):
    box = box_with_room_for(100)
    log = run(box, box.guard(tmp_path / "w.json"), units=500, provider_limit=2500)
    assert log.most == 100  # all of the room is used, and not one unit more
    assert list(log.state.values()) == ["done"] * 500


def test_at47_b_no_new_units_while_memory_is_low_and_nothing_is_lost(tmp_path):
    box, said = box_with_room_for(100), []
    guard = box.guard(tmp_path / "w.json", lambda event, line: said.append((event, line)))
    normal, dip = box.others, (42, 58)

    def another_program_opens(b):
        b.others = normal + 3 * GB if dip[0] <= b.now < dip[1] else normal

    log = run(box, guard, units=500, provider_limit=2500, at=another_program_opens)
    # The computer is looked at every 5 seconds, so the brake is on from the first look in the
    # dip until the first look after it.
    starts = [t for t, _ in log.starts]
    assert [t for t in starts if dip[0] + 5 <= t < dip[1]] == []
    assert [t for t in starts if t < dip[0]] and [t for t in starts if t > dip[1]]
    assert log.calls == 500  # each paid call was made once: none was killed and made again
    assert list(log.state.values()) == ["done"] * 500
    assert said == [("computer_busy", BUSY_LINE)]
    # It comes back at half the width, not all at once.
    first_back = min(t for t in starts if t > dip[1])
    assert max(n for t, n in log.starts if t == first_back) <= 50


def test_at47_c_a_4_gb_computer_finishes_100_slides(tmp_path):
    def small_box():
        return Box(total=4 * GB, others=1 * GB, unit=60 * MB)

    with pytest.raises(OutOfMemoryKill):  # the same run with no guard is killed
        run(small_box(), None, units=100, provider_limit=2500)

    box = small_box()
    guard = box.guard(tmp_path / "w.json")
    log = run(box, guard, units=100, provider_limit=2500)
    assert list(log.state.values()) == ["done"] * 100
    results = tmp_path / "results.json"
    results.write_text(json.dumps(guard.report()))
    saved = json.loads(results.read_text())
    print("AT47 (c), pretend 4 GB computer:", json.dumps(saved))
    assert 0 < saved["peak_memory_bytes"] <= 4 * GB - 1 * GB
    assert saved["peak_memory_bytes"] == box.own + log.most * box.unit
    assert saved["total_memory_bytes"] == 4 * GB
    assert saved["cushion_bytes"] == 2 * GB  # the larger of 2 GB and one quarter of 4 GB
    assert saved["highest_safe_width"] == 16  # what fits above that cushion at 60 MB a unit
    assert log.least_usable > 1 * GB  # it leaned on the cushion a little and never used it up


def fixed_hold_backs(source):
    """Lines that name a hold-back, or take a typed number off a width or a limit."""
    tree, found = ast.parse(source), []
    numbers = {t.id for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
               and type(n.value.value) in (int, float) for t in n.targets if isinstance(t, ast.Name)}

    def words(node):
        return " ".join(getattr(n, "id", "") + getattr(n, "attr", "") + str(getattr(n, "value", ""))
                        for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute, ast.Constant)))

    for node in ast.walk(tree):
        name = getattr(node, "id", None) or getattr(node, "attr", None) or getattr(node, "arg", None)
        if isinstance(name, str) and re.search(r"h[eo]ld_?back", name, re.I):
            found.append(node.lineno)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
            typed = (isinstance(node.right, ast.Constant) and node.right.value not in (0, 1)) or \
                    (isinstance(node.right, ast.Name) and node.right.id in numbers)
            if typed and re.search(r"width|limit|slots|in_?flight|room|fits", words(node.left), re.I):
                found.append(node.lineno)
    return found


@pytest.mark.parametrize("bad", ["n = provider_limit - 500", "KEEP = 500\nn = limits['ds'] - KEEP",
                                 "HOLD_BACK = 500", "n = self.width - 20", "fits = fits - 500"])
def test_at47_d_the_search_catches_a_fixed_hold_back(bad):
    assert fixed_hold_backs(bad)


def test_at47_d_no_fixed_hold_back_in_the_runner():
    files = [f for f in RUNNER.rglob("*.py") if "tests" not in f.relative_to(RUNNER).parts]
    assert RUNNER / "safe_width.py" in files
    assert {f.name: hits for f in files if (hits := fixed_hold_backs(f.read_text()))} == {}


# ---- AT67 -----------------------------------------------------------------------------

# Taken from vm_stat on a 24 GB Mac. Only the inactive count is changed, so that usable is 10 GB.
VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     6780.
Pages active:                                 435691.
Pages inactive:                               647549.
Pages speculative:                              1031.
Pages throttled:                                   0.
Pages wired down:                             255407.
Pages purgeable:                               10382.
"Translation faults":                    26420556911.
"""


def test_at67_a_a_mac_with_little_free_memory_is_not_full(tmp_path, monkeypatch):
    answers = {"vm_stat": VM_STAT, "sysctl -n hw.memsize": "25769803776\n",
               "sysctl -n kern.maxfilesperproc": "92160\n"}

    def fake_run(argv, **_):
        return subprocess.CompletedProcess(argv, 0, answers[" ".join(argv)], "")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setitem(sys.modules, "psutil", None)  # so the reader reads vm_stat
    monkeypatch.setattr(hardware_budget.subprocess, "run", fake_run)
    assert hardware_budget.snapshot()["ram_available_bytes"] == 10 * GB
    assert 6780 * 16384 < 1 * GB
    guard = SafeWidth(memory=lambda heavy: (None, {}), saved=tmp_path / "w.json")
    assert guard.width == 4 * GB // UNIT  # 10 GB usable less a 6 GB cushion: 136 units
    assert not guard.braked
    assert guard.room(0) == 136


@pytest.mark.parametrize("usable", [0, 2 * GB])  # nothing at all; and the cushion, to the byte
def test_at67_b_no_room_at_all_is_one_at_a_time_and_one_plain_line(tmp_path, usable):
    box, said = Box(8 * GB, 0), []
    box.others = box.total - box.own - usable
    guard = box.guard(tmp_path / "w.json", lambda event, line: said.append(line))
    assert guard.width == 1
    assert guard.room(0) == 1 and guard.room(1) == 0
    log = run(box, guard, units=3, provider_limit=2500, unit_seconds=7) if usable else None
    assert said == ["Your computer is getting full, so I slowed down a little. Nothing is lost."]
    assert log is None or (log.most == 1 and len(log.state) == 3)


def test_at67_c_units_in_flight_are_added_back(tmp_path):
    box = box_with_room_for(100)
    guard = box.guard(tmp_path / "w.json")
    box.in_flight = 40  # so the reading shows room for 60 more
    guard.look(40)
    assert guard.width == 100
    assert guard.room(40) == 60


def test_at67_d_the_open_file_allowance_is_raised_at_start(tmp_path):
    code = ("import json, resource, sys; sys.path.insert(0, sys.argv[1]);"
            "resource.setrlimit(resource.RLIMIT_NOFILE, (256, 10240));"
            "from runner import safe_width; g = safe_width.SafeWidth(saved=sys.argv[2]);"
            "print(json.dumps([g.report()['open_files_before'], g.report()['open_files_after'],"
            " resource.getrlimit(resource.RLIMIT_NOFILE)[0], g.width]))")
    out = subprocess.run([sys.executable, "-c", code, str(SCRIPTS), str(tmp_path / "w.json")],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    before, after, really, width = json.loads(out.stdout)
    assert (before, after, really) == (256, 10240, 10240)
    assert width <= 5120  # never more than half of it


@pytest.fixture
def clips():
    started = []

    def start():
        started.append(subprocess.Popen(["sleep", "120"], start_new_session=True))
        return started[-1].pid

    yield start
    for child in started:
        child.kill()
        child.wait()


def change_of(pid):
    """What the computer itself says just happened to this child: 'paused', 'running' or None."""
    seen, status = os.waitpid(pid, os.WNOHANG | os.WUNTRACED | os.WCONTINUED)
    if not seen:
        return None
    return "paused" if os.WIFSTOPPED(status) else "running" if os.WIFCONTINUED(status) else "ended"


def look_at(guard, box, seconds, usable):
    box.now, box.others = seconds, 0
    box.others = box.usable - usable
    guard.look(box.in_flight)


def test_at67_e_a_clip_is_paused_and_no_paid_call_is_touched(tmp_path, clips, monkeypatch):
    box, signals = Box(16 * GB, 2 * GB), []
    for name in ("kill", "killpg"):
        monkeypatch.setattr(os, name, lambda pid, sig, send=getattr(os, name): (
            signals.append((pid, sig)), send(pid, sig)))
    guard = box.guard(tmp_path / "w.json")
    assert guard.heavy_fits("clip", 0)
    clip = clips()
    guard.heavy_started("clip", clip)
    box.heavy[clip], box.in_flight = 1 * GB, 10

    look_at(guard, box, 10, 3 * GB)  # into the 4 GB cushion: the brake goes on
    assert guard.braked and guard.room(10) == 0 and change_of(clip) is None
    look_at(guard, box, 15, 2 * GB)  # still falling, but only for 5 seconds
    assert change_of(clip) is None
    look_at(guard, box, 20, 1 * GB)  # still falling after 10 seconds
    assert os.waitpid(clip, os.WUNTRACED)[0] == clip  # waits for the pause to be real
    assert signals == [(clip, signal.SIGSTOP)]  # the clip, and nothing else
    look_at(guard, box, 25, 6 * GB)  # healthy again
    assert not guard.braked
    assert signals == [(clip, signal.SIGSTOP), (clip, signal.SIGCONT)]


# ---- the rules those rows rest on --------------------------------------------------------


def test_a_clip_is_not_paused_when_memory_is_low_but_steady(tmp_path, clips):
    box = Box(16 * GB, 2 * GB)
    guard = box.guard(tmp_path / "w.json")
    clip = clips()
    guard.heavy_started("clip", clip)
    box.heavy[clip], box.in_flight = 1 * GB, 10
    for second in (10, 15, 20, 25):
        look_at(guard, box, second, 3 * GB)
    assert guard.braked and change_of(clip) is None


def test_paused_clips_still_finish_when_memory_never_comes_back(tmp_path, clips):
    box = Box(16 * GB, 2 * GB)
    guard = box.guard(tmp_path / "w.json")
    pids = [clips(), clips()]
    for pid in pids:
        guard.heavy_started("clip", pid)
        box.heavy[pid] = 1 * GB
    box.in_flight = 5
    for second, usable in ((10, 3 * GB), (20, 2 * GB)):
        look_at(guard, box, second, usable)
    assert [job.paused for job in guard._jobs.values()] == [True, True]
    box.in_flight = 0
    for second, usable in ((25, 2 * GB), (30, 1 * GB), (45, 1 * GB)):  # one goes on, and stays on
        look_at(guard, box, second, usable)
        assert [job.paused for job in guard._jobs.values()] == [False, True]
        assert guard.room(0) == 0
    guard.heavy_finished(pids[0])
    look_at(guard, box, 50, 1 * GB)
    assert [job.paused for job in guard._jobs.values()] == [False]
    guard.heavy_finished(pids[1])
    look_at(guard, box, 55, 1 * GB)
    assert guard.room(0) == 1


def test_a_run_finishes_one_at_a_time_when_memory_never_comes_back(tmp_path):
    box = box_with_room_for(100)

    def another_program_opens(b):
        if b.now >= 42:
            b.others = b.total - b.own - 3 * GB

    log = run(box, box.guard(tmp_path / "w.json"), units=400, provider_limit=2500, at=another_program_opens)
    assert list(log.state.values()) == ["done"] * 400
    late = [n for t, n in log.starts if t >= 47]  # the first look after the drop is at 47 or sooner
    assert late and set(late) == {1}


def test_the_first_20_are_measured_before_the_rest_start(tmp_path):
    box = box_with_room_for(100)
    box.unit = 60 * MB  # twice the starting guess, so there is room for 50 and not 100
    log = run(box, box.guard(tmp_path / "w.json"), units=300, provider_limit=2500)
    assert sum(1 for t, _ in log.starts if t < 1) == 20
    assert log.most == 50


def test_one_early_unit_does_not_stand_in_for_the_first_20(tmp_path):
    box = box_with_room_for(400)
    guard = box.guard(tmp_path / "w.json")
    box.in_flight, box.now = 1, 6.0
    assert guard.room(1) == 19


def test_a_run_loop_that_only_asks_when_a_unit_ends_is_not_held_at_20(tmp_path):
    box = box_with_room_for(100)
    guard = box.guard(tmp_path / "w.json")
    assert guard.room(0) == 20
    box.in_flight, box.now = 19, 2.0
    assert guard.room(19) == 1
    box.now = 3.0
    assert guard.room(19) == 81


def test_memory_python_keeps_does_not_make_the_last_units_look_huge(tmp_path):
    box = box_with_room_for(400)
    guard = box.guard(tmp_path / "w.json")
    box.in_flight = 100
    guard.look(100)
    box.in_flight, box.own = 2, box.own + 98 * UNIT  # 98 finished; their memory was not given back
    guard.look(2)
    assert guard.unit_cost == UNIT
    assert guard.room(2) == 300


def test_the_cost_is_the_largest_of_the_last_three_readings(tmp_path):
    box = box_with_room_for(400)
    guard = box.guard(tmp_path / "w.json")
    box.in_flight = 20
    for cost, expected in ((40, 40), (70, 70), (50, 70), (45, 70), (45, 50)):
        box.unit = cost * MB
        guard.look(20)
        assert guard.unit_cost == expected * MB


def test_after_the_brake_the_width_is_halved_and_grows_10_percent_a_look(tmp_path):
    box = box_with_room_for(100)
    guard = box.guard(tmp_path / "w.json")
    normal = box.others
    box.others += 4 * GB
    guard.look(0)
    box.others = normal
    widths = []
    for _ in range(9):
        guard.look(0)
        widths.append(guard.width)
    assert widths == [50, 55, 60, 66, 72, 79, 86, 94, 100]


def test_a_reading_that_cannot_be_taken_never_lowers_the_width(tmp_path):
    guard = SafeWidth(read=dict, memory=lambda heavy: (None, {}), saved=tmp_path / "w.json")
    assert guard.width >= min(2500, guard.files_after // 2) and not guard.braked
    box = box_with_room_for(100)
    guard = box.guard(tmp_path / "w2.json")
    box.read = dict
    guard._read = box.read
    guard.look(0)
    assert guard.width == 100 and not guard.braked


def test_the_width_is_never_more_than_half_the_open_files(tmp_path):
    box = box_with_room_for(400)
    box.files = 300
    guard = box.guard(tmp_path / "w.json")
    assert guard.width == 150
    box.files = 200  # files that units in flight hold open must not shrink it further
    guard.look(0)
    assert guard.width == 150


def test_heavy_jobs_count_at_their_own_cost(tmp_path, clips):
    box = box_with_room_for(100)  # 16 GB, 4 GB cushion, 3,000 MB of room
    guard = box.guard(tmp_path / "w.json")
    usable = box.usable
    pid = clips()
    guard.heavy_started("clip", pid)
    # Not measured yet, so it is taken to need one quarter of usable memory.
    assert guard.width == int((usable - 4 * GB - usable * 0.25) // UNIT)
    assert not guard.heavy_fits("clip", 1)
    box.heavy[pid] = 900 * MB
    guard.look(0)
    box.heavy.clear()
    guard.heavy_finished(pid)
    guard.look(0)
    assert guard.report()["heavy_cost_bytes"] == {"clip": 900 * MB}
    guard.heavy_started("clip", clips())
    assert guard.width == (100 * UNIT - 900 * MB) // UNIT  # now at its real cost
    assert guard.heavy_fits("clip", 1)


def test_the_runner_itself_can_never_be_paused(tmp_path):
    guard = box_with_room_for(100).guard(tmp_path / "w.json")
    for pid in (os.getpid(), 0, 1, -1):
        with pytest.raises(ValueError):
            guard.heavy_started("deck", pid)


def test_the_width_that_stayed_safe_is_remembered(tmp_path):
    saved = tmp_path / "box" / "w.json"
    box = box_with_room_for(100)
    run(box, box.guard(saved), units=300, provider_limit=2500)
    assert json.loads(saved.read_text()) == {"safe_width": 100}
    assert box_with_room_for(400).guard(saved).room(0) == 100  # the next run starts there, not at 20

    box = box_with_room_for(100)
    guard = box.guard(saved)
    box.others += 4 * GB
    guard.look(0)  # it did not stay safe this time, so half of it is remembered
    assert json.loads(saved.read_text()) == {"safe_width": 50}


@pytest.mark.parametrize("junk", ["", "[]", '{"safe_width": "lots"}', '{"safe_width": -5}', "{"])
def test_a_broken_saved_file_is_ignored(tmp_path, junk):
    (tmp_path / "w.json").write_text(junk)
    assert box_with_room_for(100).guard(tmp_path / "w.json").room(0) == 20


def test_linux_program_memory_is_read_from_proc(tmp_path, monkeypatch):
    page, me = os.sysconf("SC_PAGE_SIZE"), os.getpid()
    for pid, parent, pages, name in ((me, 1, 10, "python3"), (me + 1, me, 7, "a (b) c"),
                                     (me + 2, me + 1, 5, "ffmpeg"), (me + 3, 1, 900, "other")):
        (tmp_path / str(pid)).mkdir()
        rest = ["S", str(parent)] + ["0"] * 19 + [str(pages), "0"]
        (tmp_path / str(pid) / "stat").write_text(f"{pid} ({name}) {' '.join(rest)}")
    (tmp_path / "meminfo").write_text("")
    real = safe_width._linux_programs
    monkeypatch.setattr(safe_width.sys, "platform", "linux")
    monkeypatch.setattr(safe_width, "_linux_programs", lambda: real(tmp_path))
    assert safe_width.memory_in_use() == (22 * page, {})
    assert safe_width.memory_in_use((me + 1,)) == (10 * page, {me + 1: 12 * page})


def test_this_computer_can_really_be_read(tmp_path):
    big = subprocess.Popen([sys.executable, "-c", "x = b'1' * (150 << 20); print(1, flush=True); input()"],
                           stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
    try:
        big.stdout.readline()
        held, heavy = safe_width.memory_in_use((big.pid,))
        assert 150 * MB <= heavy[big.pid] < 400 * MB
        assert safe_width.memory_in_use()[0] >= held + 150 * MB
    finally:
        big.kill()
        big.communicate()
    report = SafeWidth(saved=tmp_path / "w.json").report()
    print("THIS COMPUTER:", sys.platform, json.dumps(report))
    assert report["peak_memory_bytes"] > 0 and report["total_memory_bytes"] > 1 * GB
    assert report["lowest_usable_bytes"] > 0 and report["cores"] >= 1
    assert report["open_files_after"] >= report["open_files_before"] > 0


def test_the_line_people_see_is_plain():
    assert not re.search(r"[_/\\{}\[\]:]|\d", BUSY_LINE)
    assert not BUSY_LINE.rstrip().endswith("down a little.")  # it does not end on the problem
