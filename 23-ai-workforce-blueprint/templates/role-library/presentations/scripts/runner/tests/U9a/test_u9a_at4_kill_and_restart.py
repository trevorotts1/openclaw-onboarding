"""U9a-AT4: hard-kill the runner 20 times in one run; the twin brings it back and the run finishes."""
import os
import random
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from helpers import (HERE, SCRIPTS, alive, child_env, make_run, read_pid, state, stop_run_processes,
                     wait_until)
from runner import ledger as ledger_module
from runner import watchdog

FAKE_RUNNER = HERE / "fake_runner.py"


def runner_pid(run_dir):
    return read_pid(Path(run_dir) / watchdog.RUNNER_PID_FILE)


def wait_new_runner(run_dir, old, timeout):
    return wait_until(lambda: (lambda pid: pid if pid and pid != old and alive(pid) else None)(runner_pid(run_dir)),
                      timeout, "the twin did not start a new runner in time")


@pytest.fixture
def cleanup():
    runs, procs = [], []
    yield runs, procs
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
    for run_dir in runs:
        stop_run_processes(run_dir)


def test_at4_twenty_hard_kills_restart_within_60_seconds_and_once_only_done(tmp_path, cleanup):
    runs, procs = cleanup
    rng = random.Random(20261223)
    kie = tmp_path / "kie"
    kie.mkdir()
    outline = {
        "slides": 120, "width": 1, "render_s": 0.02, "kie": str(kie),
        "silent_unit": "copy/slide-001", "silence_s": 0.15, "watchdog_check_s": 0.02,
    }
    run_dir = make_run(tmp_path, outline)
    runs.append(run_dir)
    env = child_env(tmp_path)
    initial = subprocess.Popen([sys.executable, str(FAKE_RUNNER), "--run-dir", str(run_dir)],
                               cwd="/", env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    procs.append(initial)
    wait_until(lambda: runner_pid(run_dir) and alive(runner_pid(run_dir)), 20, "the first runner did not start")
    wait_until(lambda: alive(read_pid(run_dir / watchdog.TWIN_PID_FILE)), 20, "the twin did not start")

    latencies = []
    done_count = lambda: sum(1 for line in ledger_module.read_lines(run_dir / "ledger.jsonl")
                             if line["event"] == "done")
    wait_until(lambda: done_count() >= 1, 20, "the first runner did not finish one piece")
    for number in range(20):
        assert state(run_dir) not in ("done", "stopped_by_you"), f"the run finished before kill {number + 1}"
        time.sleep(rng.uniform(0.02, 0.08))
        old = runner_pid(run_dir)
        assert old and alive(old) and state(run_dir) not in ("done", "stopped_by_you")
        began = time.monotonic()
        os.kill(old, signal.SIGKILL)
        if initial.pid == old:
            initial.wait(timeout=10)
        new = wait_new_runner(run_dir, old, watchdog.CHECK_SECONDS)
        latencies.append(time.monotonic() - began)
        assert new != old
        after = done_count()
        wait_until(lambda: done_count() > after, 60, "the new runner did not make progress")

    assert len(latencies) == 20 and max(latencies) <= 60
    wait_until(lambda: state(run_dir) == "done", 60, "the run did not reach done after 20 kills")

    lines = ledger_module.read_lines(run_dir / "ledger.jsonl")
    done = [line for line in lines if line["event"] == "done"]
    names = [line["unit"] for line in done]
    assert len(names) == len(set(names)) == 121  # 120 pictures and the silent copy unit
    for line in done:
        path = run_dir / line["file"]
        assert path.is_file() and path.stat().st_size > 0
    silent = [line["event"] for line in lines if line.get("unit") == "copy/slide-001"]
    assert silent.count("done") == 1 and silent.count("lost") == 1
    assert silent.index("lost") < silent.index("done")
    wait_until(lambda: not alive(read_pid(run_dir / watchdog.TWIN_PID_FILE)), 10, "the twin did not stop")


def test_the_production_check_interval_is_sixty_seconds():
    assert watchdog.CHECK_SECONDS == 60
    assert watchdog.BACKOFF_SECONDS == 600
    assert watchdog.CRASHES_FOR_DECISION == 3
