"""engine_switch.running() after a watchdog twin restart (walk W1 follow-up).

The first spawn writes .engine.pid. When the twin restarts the runner, runner.pid /
runner.lock move to the new process and .engine.pid is stale. running() must still
say True while the restarted runner lives, and a second door start must not spawn
a second runner.
"""
import fcntl
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner import engine_switch  # noqa: E402


def _dead_pid():
    proc = subprocess.Popen([sys.executable, "-c", ""])
    proc.wait()
    return proc.pid


def _hold_run_lock(run_dir):
    fd = os.open(Path(run_dir) / "runner.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def test_running_true_for_twin_restarted_runner_with_stale_engine_pid(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    dead = _dead_pid()
    (run_dir / engine_switch.PID_FILE).write_text(f"{dead}\n")
    assert engine_switch.running(run_dir) is False  # nothing alive yet
    fd = _hold_run_lock(run_dir)  # the watchdog-restarted runner holds the run lock
    try:
        assert engine_switch.running(run_dir) is True
    finally:
        os.close(fd)


def test_running_stays_right_for_the_old_engine_pid(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / engine_switch.PID_FILE).write_text(f"{os.getpid()}\n")
    assert engine_switch.running(run_dir) is True
    (run_dir / engine_switch.PID_FILE).write_text(f"{_dead_pid()}\n")
    assert engine_switch.running(run_dir) is False


def test_second_door_start_makes_no_second_runner(tmp_path):
    from runner.doors import openclaw

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "RUN.json").write_text('{"run": "run-1", "state": "working"}\n')
    dead = _dead_pid()
    (run_dir / engine_switch.PID_FILE).write_text(f"{dead}\n")
    fd = _hold_run_lock(run_dir)
    try:
        answer = openclaw.start(run_dir)
    finally:
        os.close(fd)
    assert answer == dead  # the already-running answer, nothing new spawned
    assert (run_dir / engine_switch.PID_FILE).read_text() == f"{dead}\n"
