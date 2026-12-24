"""U4 — the one shared KIE counter (spec 02 R17, 02 R56; rows U4-AT17, U4-AT59 part).

The counter lives in shared-utils/kie_counter.py. Skill 75's load_governor imports it;
this department's governor imports it. Every test here uses a fake clock or a tiny
real workload and its own DSAF_GOVERNOR_DIR: no KIE call, no key, no real home.
"""
import json
import math
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]                                  # .../presentations/scripts
REPO = HERE.parents[7]
SHARED = REPO / "shared-utils"
S75_CORE = REPO / "75-drama-song-ad-factory" / "scripts" / "core"

for _p in (str(SHARED), str(SCRIPTS), str(S75_CORE), str(S75_CORE / "load_governor")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import kie_counter  # noqa: E402
from presentation_job import governor  # noqa: E402


class FakeClock:
    """A clock that only moves when someone sleeps, and records every sleep."""

    def __init__(self, start=1_000_000.0):
        self.t = start
        self.sleeps = []
        self._l = threading.Lock()

    def now(self):
        with self._l:
            return self.t

    def sleep(self, s):
        with self._l:
            self.sleeps.append(s)
            self.t += s


def _wait_for_tickets(governor_dir, key, count, timeout_s=5.0):
    """Wait until all the waiting programs have written their ticket, so the window
    roll is the only thing between them and their turns."""
    # main's counter keeps tickets as dict rows inside stamps.json (the one file), not tickets.json
    path = Path(governor_dir) / "kie-rate" / kie_counter.key_tag(key) / "stamps.json"
    end = time.time() + timeout_s
    while time.time() < end:
        try:
            rows = json.loads(path.read_text())
            if sum(1 for r in rows if isinstance(r, dict) and "asked" in r) >= count:
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        time.sleep(0.02)
    raise AssertionError(f"only {count} tickets expected, never all written: {path}")


def _isolate(tmp_path, monkeypatch):
    """Private counter folder + clean governor state and log, as the other tests do."""
    d = tmp_path / "counter"
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(d))
    monkeypatch.delenv("KIE_API_KEY", raising=False)
    monkeypatch.setenv("PRESENTATION_RESOURCE_PROFILE_DIR", str(tmp_path / "state"))
    (tmp_path / "state").mkdir(exist_ok=True)
    governor.set_log_path(str(tmp_path / "governor_log.jsonl"))
    with governor._lock:
        governor._state.clear()
        governor._kie_said.clear()
    monkeypatch.setattr(governor, "_kie_hook", None)
    return d


# ---------------------------------------------------------------------------
# The counter itself
# ---------------------------------------------------------------------------
def test_counter_allows_twenty_in_ten_seconds_and_then_makes_the_21st_wait(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    clk = FakeClock()
    for _ in range(kie_counter.KIE_MAX):
        kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key="k")
    assert clk.sleeps == [], "first 20 starts must go straight out"
    kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key="k")
    assert sum(clk.sleeps) >= 10.0, (clk.sleeps, "the 21st start waited less than one window")
    assert clk.now() - 1_000_000.0 < 10.0 + 0.5, clk.sleeps


def test_counter_writes_skill75s_own_file_and_never_the_key(tmp_path, monkeypatch):
    """Same folder, same file name, same shape as Skill 75 always used."""
    d = _isolate(tmp_path, monkeypatch)
    secret = "fake-key-for-test-only-123"
    clk = FakeClock()
    kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key=secret)
    bucket = d / "kie-rate" / kie_counter.key_tag(secret)
    stamps = json.loads((bucket / "stamps.json").read_text())
    assert isinstance(stamps, list) and len(stamps) == 1 and isinstance(stamps[0], float)
    assert (bucket / "bucket.lock").is_file()
    for f in bucket.iterdir():
        assert secret not in f.read_text(), f"the key text must never be written ({f.name})"
    # An older Skill 75 that only knows stamps.json can still read and add to it.
    stamps.append(clk.now() + 1.0)
    (bucket / "stamps.json").write_text(json.dumps(stamps))
    assert kie_counter.kie_room(key=secret, clock=clk.now) == kie_counter.KIE_MAX - 2


def test_one_function_answers_both_names():
    """Skill 75's load_governor re-exports the shared function; there is no second counter."""
    import load_governor as LG
    assert LG.kie_acquire is kie_counter.kie_acquire
    assert (LG.KIE_MAX, LG.KIE_WINDOW_S) == (kie_counter.KIE_MAX, kie_counter.KIE_WINDOW_S)
    assert (kie_counter.KIE_MAX, kie_counter.KIE_WINDOW_S) == (20, 10.0)
    assert LG.key_tag is kie_counter.key_tag and LG.shared_dir is kie_counter.shared_dir
    assert not hasattr(LG, "_kie_acquire_old")


def test_two_programs_waiting_are_served_in_turn_one_start_each(tmp_path, monkeypatch):
    """Fair turns: program B asks once, program A asks for 30 at once. B does not
    wait behind all 30 of A's: it gets the very next slot after the window frees."""
    _isolate(tmp_path, monkeypatch)
    clk = FakeClock()
    key = "k"
    for _ in range(20):
        kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key=key)
    got = []
    lock = threading.Lock()

    def run(name, times):
        for _ in range(times):
            kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key=key, line=name)
            with lock:
                got.append((clk.now(), name))

    b = threading.Thread(target=run, args=("B", 1))
    a = threading.Thread(target=run, args=("A", 30))
    a.start()
    b.start()
    a.join(5)
    b.join(5)
    assert len(got) >= 3, got
    names = [n for _, n in got]
    assert "B" in names[:3], f"B was starved behind A: first turns {names[:3]}"
    assert "A" in names[:3]
    # B's turn and A's first turn came at the same roll of the window, not one window apart
    first_by = {}
    for t, n in got:
        first_by.setdefault(n, t)
    assert abs(first_by["A"] - first_by["B"]) < 1.0, (first_by, "both should go in the same new window")


def test_a_ticket_from_a_dead_program_does_not_block_others(tmp_path, monkeypatch):
    d = _isolate(tmp_path, monkeypatch)
    clk = FakeClock()
    bucket = d / "kie-rate" / kie_counter.key_tag("k")
    clk.now()  # ensure created below by a real acquire
    kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key="k")
    # main's one counter file: a dead program's ticket is a dict row in stamps.json
    stamps = json.loads((bucket / "stamps.json").read_text())
    stamps.append({"program": "dead", "asked": clk.now() - 600, "seen": clk.now() - 600})
    (bucket / "stamps.json").write_text(json.dumps(stamps))
    before = clk.t
    kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key="k")
    assert clk.t == before, "a dead program's old ticket held up a live one"


# ---------------------------------------------------------------------------
# AT17 — 100 submits in 40 to 55 seconds; no 10 s window holds more than 20
# ---------------------------------------------------------------------------
def test_at17_100_submits_take_40_to_55_seconds_and_never_pass_20_in_a_window(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    clk = FakeClock()
    sent = []
    for _ in range(100):
        kie_counter.kie_acquire(sleep=clk.sleep, clock=clk.now, key="k", line="presentations")
        sent.append(clk.now() - 1_000_000.0)
    span = sent[-1] - sent[0]
    assert 40.0 <= span <= 55.0, span
    worst = max(sum(1 for u in sent if t <= u < t + 10.0) for t in sent)
    assert worst <= 20, worst


def test_at17_two_programs_one_from_each_department_share_the_twenty(tmp_path, monkeypatch):
    """Real threads, real files, real lock: the department's line (4 starts each)
    and Skill 75's line (1 start each) run at the same time on one key."""
    _isolate(tmp_path, monkeypatch)
    key = "k"
    out = []
    lock = threading.Lock()

    def dept():
        for i in range(4):
            governor.acquire("kie", n=1, timeout_s=60, kind="slide", key=key)
            with lock:
                out.append((time.time(), "dept"))

    def s75():
        import load_governor as LG
        for i in range(1):
            LG.kie_acquire(key=key)
            with lock:
                out.append((time.time(), "s75"))

    # Fill the first window from the counter alone, so both programs must wait together.
    for _ in range(kie_counter.KIE_MAX):
        kie_counter.kie_acquire(key=key)
    threads = [threading.Thread(target=dept), threading.Thread(target=s75)]
    t0 = time.time()
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert len(out) == 5, out
    ts = sorted(t for t, _ in out)
    assert ts[-1] - t0 <= 10.0 + 2.0, f"a 5-start batch took {ts[-1] - t0:.1f}s after a full window"
    stamps = [t0] * 0 + [time.time()] * 0
    raw = json.loads((Path(os.environ["DSAF_GOVERNOR_DIR"]) / "kie-rate" / kie_counter.key_tag(key)
                      / "stamps.json").read_text())
    assert max(sum(1 for u in raw if t <= u < t + 10.0) for t in raw) <= 20
    names = {n for _, n in out}
    assert names == {"dept", "s75"}


# ---------------------------------------------------------------------------
# AT68 (a) — inside this department, the five kinds go out in the listed order
# ---------------------------------------------------------------------------
def test_at68a_five_kinds_waiting_go_out_in_the_listed_order(tmp_path, monkeypatch):
    """Real threads, real clock: one full window, then all five kinds wait together;
    the new window admits them in the listed order, whatever order they asked in."""
    _isolate(tmp_path, monkeypatch)
    key = "k"
    for _ in range(20):
        kie_counter.kie_acquire(key=key)        # a full window: everyone must wait
    order = []
    lock = threading.Lock()
    gate = threading.Barrier(len(governor.KIE_KINDS))

    def ask(kind):
        gate.wait(10)
        lease = governor.acquire("kie", n=1, timeout_s=60, kind=kind, key=key)
        with lock:
            order.append(kind)
        governor.release(lease)

    threads = [threading.Thread(target=ask, args=(k,)) for k in reversed(governor.KIE_KINDS)]
    for t in threads:
        t.start()
    _wait_for_tickets(os.environ["DSAF_GOVERNOR_DIR"], key, 5)
    for t in threads:
        t.join(40)
    assert order == list(governor.KIE_KINDS), order
    assert governor.KIE_KINDS == ("look_sample", "rerender", "slide", "page_design", "workbook")


def test_at68a_a_rerender_or_look_goes_before_a_slide_even_if_the_slide_asked_first(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    key = "k"
    for _ in range(20):
        kie_counter.kie_acquire(key=key)
    order = []
    lock = threading.Lock()

    def go(kind, wait):
        time.sleep(wait)
        governor.acquire("kie", n=1, timeout_s=60, kind=kind, key=key)
        with lock:
            order.append(kind)

    ts = [threading.Thread(target=go, args=("workbook", 0.0)),
          threading.Thread(target=go, args=("slide", 0.15)),
          threading.Thread(target=go, args=("look_sample", 0.30))]
    for t in ts:
        t.start()
    _wait_for_tickets(os.environ["DSAF_GOVERNOR_DIR"], key, 3)
    for t in ts:
        t.join(40)
    assert order == ["look_sample", "slide", "workbook"], order


# ---------------------------------------------------------------------------
# Status checks are free; the 10-second window counts only real starts
# ---------------------------------------------------------------------------
def test_status_checks_use_no_counter_turn_and_are_not_slowed_by_a_full_window(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    key = "k"
    for _ in range(20):
        kie_counter.kie_acquire(key=key)
    room_before = kie_counter.kie_room(key=key)
    t0 = time.time()
    for _ in range(50):
        lease = governor.acquire("kie", n=1, timeout_s=1, poll=True, key=key)
        governor.release(lease)
    assert time.time() - t0 < 2.0, "status checks waited on the start counter"
    assert kie_counter.kie_room(key=key) == room_before


def test_kie_has_no_inflight_or_daily_ceiling_and_two_per_second_twenty_per_window():
    cfg = governor.provider_config("kie")
    assert cfg["rps"] == 2.0 and cfg["burst"] == 20
    assert cfg["max_inflight"] is None and cfg["daily_cap"] == 0
    assert cfg["poll_counts_toward_rps"] is False
    model = governor.provider_config("deepseek-direct")
    assert model["max_inflight"] >= 2500 and model["burst"] >= 2500   # U8 AT72b sets 2500 (was 400)


def test_selftest_for_kie_uses_a_private_counter_and_passes(tmp_path):
    """The governor proof runs on the shared counter without spending live turns."""
    env = dict(os.environ, DSAF_GOVERNOR_DIR=str(tmp_path / "real"))
    p = subprocess.run([sys.executable, "-m", "presentation_job.governor", "--selftest",
                        "--provider", "kie", "--submits", "25"],
                       cwd=str(SCRIPTS), capture_output=True, text=True, timeout=120, env=env)
    assert p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
    out = json.loads(p.stdout)
    assert out["ok"] and out["phase1"]["window_10s_max"] <= 20 and out["phase1"]["acquired"] == 25
    assert not (tmp_path / "real" / "kie-rate").exists(), "selftest spent the real counter"
