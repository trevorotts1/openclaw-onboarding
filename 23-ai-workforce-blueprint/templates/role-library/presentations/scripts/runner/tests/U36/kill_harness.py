"""U36-AT4: hard-kill the real runner 20 times in one run, on fake providers only.

The run is started by tests/U36/kill_child.py: the real runner runner/runner.py, a fake lane with
fake writing and fake pictures, and the real twin watchdog runner/watchdog.py. The harness kills
the runner with SIGKILL 20 times at random moments. After each kill it checks that a new runner
is alive within 60 seconds and makes progress. At the end it checks that the run reached done,
that no unit has more than one done line, that every unit's file is on disk, and that the fake
silent unit has exactly one lost line before its done line.
"""
from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import ledger as ledger_module  # noqa: E402
from runner import watchdog  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

CHILD = HERE / "kill_child.py"
KILLS = 20
DEFAULT_SEED = 20261224
PLAN = {
    "copies": 60,            # copy/slide-001 is the silent unit; copy/slide-002..060 are writers
    "pictures": 60,          # picture/slide-001..060 use the fake picture service
    "width": 4,              # fake safe width for this test's pretend computer
    "bulk_s": 0.4,           # how long one fake writer call takes, in real seconds
    "render_s": 0.4,         # how long one fake picture takes, in real seconds
    "clock_scale": 60.0,     # test clock speed: the 180 s silence limit passes in 3 real seconds
    "silent_sleep_s": 5.5,   # the silent unit stays quiet past that limit on its first try
    "twin_check_s": 0.05,    # the twin checks liveness this often on the test host
    "kie_dir": "fake-kie",   # fake picture service folder inside the run folder
}


def leg_from(platform_name, dockerenv=False, containerenv=False):
    """Which host leg this is: mac, linux or docker."""
    if dockerenv or containerenv:
        return "docker"
    if platform_name == "darwin":
        return "mac"
    if platform_name.startswith("linux"):
        return "linux"
    return "unknown"


def host_leg():
    return leg_from(sys.platform, Path("/.dockerenv").exists(), Path("/run/.containerenv").exists())


def wait_until(check, seconds, message, every=0.02):
    end = time.monotonic() + float(seconds)
    while True:
        value = check()
        if value:
            return value
        assert time.monotonic() < end, message
        time.sleep(every)


def read_pid(path):
    try:
        return int(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def run_state(run_dir):
    try:
        return json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8")).get("state")
    except (OSError, ValueError):
        return None


def child_env(tmp_path):
    home, temp = Path(tmp_path) / "home", Path(tmp_path) / "tmp"
    home.mkdir(exist_ok=True)
    temp.mkdir(exist_ok=True)
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "TMPDIR": str(temp),
            "PYTHONDONTWRITEBYTECODE": "1"}


def ledger_lines(run_dir):
    return ledger_module.read_lines(Path(run_dir) / "ledger.jsonl")


def done_count(run_dir):
    return sum(1 for line in ledger_lines(run_dir) if line.get("event") == "done")


def silent_events(run_dir):
    return [line["event"] for line in ledger_lines(run_dir) if line.get("unit") == "copy/slide-001"]


def expected_units(plan):
    copies = {f"copy/slide-{n:03d}" for n in range(1, int(plan["copies"]) + 1)}
    pictures = {f"picture/slide-{n:03d}" for n in range(1, int(plan["pictures"]) + 1)}
    return copies | pictures


def make_run(root, plan):
    root = Path(root)
    source = root / "outline-source.json"
    source.write_text(json.dumps(plan), encoding="utf-8")
    run_dir = root / "run"
    RunFolder.create(run_dir, run="kill-run", title="Kill test run", asked=["deck"],
                     pin={"outline.json": source})
    with RunFolder(run_dir) as folder:
        folder.update(state="working")
    return run_dir


def stop_run_processes(run_dir):
    """Stop the twin first, so it cannot start the runner again, then stop the runner."""
    run_dir = Path(run_dir)
    twin = read_pid(run_dir / watchdog.TWIN_PID_FILE)
    if twin and alive(twin):
        try:
            os.kill(twin, signal.SIGTERM)
        except OSError:
            pass
        end = time.monotonic() + 3.0
        while alive(twin) and time.monotonic() < end:
            time.sleep(0.02)
        if alive(twin):
            try:
                os.kill(twin, signal.SIGKILL)
            except OSError:
                pass
    for name in (watchdog.TWIN_PID_FILE, watchdog.RUNNER_PID_FILE):
        pid = read_pid(run_dir / name)
        if pid and alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def new_runner_ready(run_dir, old):
    pid = read_pid(Path(run_dir) / watchdog.RUNNER_PID_FILE)
    if pid and pid != old and alive(pid) and watchdog.runner_alive(run_dir):
        return pid
    return None


def run_kill_scenario(tmp_path, leg, seed=DEFAULT_SEED):
    """Run the whole kill test in a fresh run folder and return the numbers it measured."""
    root = Path(tmp_path)
    plan = dict(PLAN)
    plan["seed"] = int(seed)
    run_dir = make_run(root, plan)
    env = child_env(root)
    rng = random.Random(int(seed))
    procs = []
    began_at = time.monotonic()
    try:
        log_path = root / "initial-runner.log"
        with open(log_path, "wb") as log:
            initial = subprocess.Popen(
                [sys.executable, str(CHILD), "--run-dir", str(run_dir)],
                cwd=str(SCRIPTS), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        procs.append(initial)
        wait_until(lambda: (lambda pid: pid if pid and alive(pid) and watchdog.runner_alive(run_dir) else None)(
            read_pid(run_dir / watchdog.RUNNER_PID_FILE)), 120, "the first runner did not start", every=0.01)
        wait_until(lambda: (lambda pid: pid if pid and alive(pid) else None)(
            read_pid(run_dir / watchdog.TWIN_PID_FILE)), 120, "the twin watchdog did not start", every=0.01)

        # The silent unit must go quiet past the runner's own silence limit, get one lost line,
        # and then be done. Every other unit needs it, so nothing else runs yet.
        wait_until(lambda: (lambda ev: ev.count("lost") >= 1 and ev.count("done") >= 1)(silent_events(run_dir)),
                   30, "the silent unit was not marked lost and then done")
        wait_until(lambda: done_count(run_dir) >= 2, 30, "the first unit after the silent one did not finish")

        latencies = []
        for number in range(1, KILLS + 1):
            assert run_state(run_dir) not in ("done", "stopped_by_you"), \
                f"the run finished before kill {number} could happen"
            time.sleep(rng.uniform(0.01, 0.12))
            old = read_pid(run_dir / watchdog.RUNNER_PID_FILE)
            assert old and alive(old) and watchdog.runner_alive(run_dir), \
                f"there was no live runner to kill at kill {number}"
            start = time.monotonic()
            os.kill(old, signal.SIGKILL)
            if initial.pid == old:
                initial.wait(timeout=10)
            time.sleep(0.01)  # let the dead runner's last write settle before reading the count
            after = done_count(run_dir)
            wait_until(lambda: new_runner_ready(run_dir, old), 60,
                       f"a new runner was not alive within 60 seconds after kill {number}", every=0.01)
            latencies.append(time.monotonic() - start)
            wait_until(lambda: done_count(run_dir) > after, 60,
                       f"the new runner made no progress after kill {number}")
        assert len(latencies) == KILLS and max(latencies) <= 60.0, \
            "the kill test did not restart the runner within 60 seconds each time"

        wait_until(lambda: run_state(run_dir) == "done", 120, "the run did not reach done after the 20 kills")
        wait_until(lambda: read_pid(run_dir / watchdog.TWIN_PID_FILE) is None, 15,
                   "the twin watchdog did not finish after the run was done")
        wait_until(lambda: not alive(read_pid(run_dir / watchdog.RUNNER_PID_FILE)), 15,
                   "the last runner did not exit after the run was done")

        lines = ledger_lines(run_dir)
        expected = expected_units(plan)
        done_by_unit = {}
        for line in lines:
            if line.get("event") == "done":
                done_by_unit[line.get("unit")] = done_by_unit.get(line.get("unit"), 0) + 1
        assert set(done_by_unit) == expected, "a unit is missing from the done lines, or a name is wrong"
        doubled = sorted(name for name, count in done_by_unit.items() if count > 1)
        assert not doubled, f"these units were done more than once: {doubled[:5]}"
        assert not any(count < 1 for count in done_by_unit.values())

        last_done = {}
        for index, line in enumerate(lines):
            if line.get("event") == "done":
                last_done[line.get("unit")] = index
        work_events = {"ready", "started", "submitting", "submitted", "found_by_tag", "resent",
                       "possible_double_pay", "failed", "lost", "rung_up", "done"}
        late = [line.get("unit") for index, line in enumerate(lines)
                if line.get("unit") in last_done and index > last_done[line["unit"]]
                and line.get("event") in work_events]
        assert not late, f"a finished unit was started again: {sorted(set(late))[:5]}"

        records = json.loads((run_dir / "units.json").read_text(encoding="utf-8"))["units"]
        assert set(records) == expected, "units.json does not list every unit"
        for name in sorted(expected):
            rec = records[name]
            assert rec.get("state") == "done" and rec.get("file"), f"{name} is not done in units.json"
            made = run_dir / rec["file"]
            assert made.is_file() and made.stat().st_size > 0, f"the file for {name} is missing or empty"

        events = silent_events(run_dir)
        lost_count, done_count_silent = events.count("lost"), events.count("done")
        assert lost_count == 1, f"the silent unit has {lost_count} lost lines, not one"
        assert done_count_silent == 1, f"the silent unit has {done_count_silent} done lines, not one"
        assert events.index("lost") < events.index("done"), "the silent unit was not marked lost before done"

        restarts = [line for line in lines if line.get("event") == "runner_restarted"]
        assert len(restarts) == KILLS, f"the ledger has {len(restarts)} runner_restarted lines, not {KILLS}"

        calls_path = run_dir / plan["kie_dir"] / "calls.jsonl"
        calls = []
        for raw in calls_path.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                calls.append(json.loads(raw))
        starts = {}
        for call in calls:
            if call.get("op") == "start":
                starts[call.get("unit")] = starts.get(call.get("unit"), 0) + 1
        picture_names = {f"picture/slide-{n:03d}" for n in range(1, int(plan["pictures"]) + 1)}
        assert set(starts) == picture_names, "a picture was not sent, or a name is wrong"
        resent = sorted(name for name, count in starts.items() if count != 1)
        assert not resent, f"a picture was sent more than once: {resent[:5]}"

        return {
            "leg": leg,
            "seed": int(seed),
            "kills": KILLS,
            "restart_seconds": [round(value, 3) for value in latencies],
            "max_restart_seconds": round(max(latencies), 3),
            "units": len(expected),
            "done_twice": len(doubled),
            "silent_lost": lost_count,
            "silent_done": done_count_silent,
            "restarts": len(restarts),
            "fake_picture_starts": len(starts),
            "elapsed_seconds": round(time.monotonic() - began_at, 3),
        }
    finally:
        stop_run_processes(run_dir)
        for proc in procs:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001 -- cleanup only
                pass
