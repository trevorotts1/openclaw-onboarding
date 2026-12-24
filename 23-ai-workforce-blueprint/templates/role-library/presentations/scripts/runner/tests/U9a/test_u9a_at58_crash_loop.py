"""U9a-AT58: three crashes with no progress open crash_loop once, back off to 10 minutes, and progress closes it."""
import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from helpers import HERE, child_env, make_run, state, wait_until
from runner import ledger as ledger_module
from runner import watchdog
from runner.decisions import Decisions

CRASH_RUNNER = HERE / "crash_runner.py"


def decision_lines(run_dir):
    path = Path(run_dir) / "decisions.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_at58_three_crashes_open_crash_loop_once_then_backoff_and_progress_closes_it(tmp_path):
    run_dir = make_run(tmp_path, {})
    counter = tmp_path / "attempts.txt"
    argv = [sys.executable, str(CRASH_RUNNER), "--run-dir", str(run_dir), "--counter", str(counter),
            "--progress-on", "5"]
    initial = subprocess.run(argv, env=child_env(tmp_path), capture_output=True, timeout=20)
    assert initial.returncode == 1 and counter.read_text() == "1"
    now = [datetime(2026, 12, 23, 9, 0).astimezone()]
    supervisor = watchdog.Supervisor(run_dir, runner_argv=argv, clock=lambda: now[0])

    def next_attempt(result, number):
        assert supervisor.tick() == result
        if result == "started":
            wait_until(lambda: counter.exists() and counter.read_text() == str(number), 20,
                       "the next attempt did not start")
            assert supervisor._proc.wait(timeout=20) == 1
        else:
            assert counter.read_text() == str(number)

    next_attempt("started", 2)   # first crash -> restart 1 (crashes at start)
    next_attempt("started", 3)   # second crash -> restart 2 (crashes at start)
    next_attempt("crash_loop", 3)  # third crash -> decision opens and restart waits 10 minutes

    book = Decisions(run_dir)
    opened = book.get("crash_loop", "run")
    assert opened["state"] == "open"
    assert opened["question"] == "I keep having to restart and I am not getting further."
    assert opened["recommended"] == "keep_trying"
    assert [choice["key"] for choice in opened["choices"]] == ["keep_trying", "send_report", "stop"]
    assert [choice["label"] for choice in opened["choices"]] == [
        "Keep trying", "Send the report to support", "Stop"]
    assert opened["blocks"] == []
    opened_lines = [line for line in decision_lines(run_dir)
                    if line["id"] == "crash_loop" and line["state"] == "open"]
    assert len(opened_lines) == 1
    assert supervisor.state["slow"] is True
    due = datetime.fromisoformat(supervisor.state["next_restart_at"])
    assert due == now[0] + timedelta(seconds=watchdog.BACKOFF_SECONDS)

    now[0] += timedelta(seconds=599)
    assert supervisor.tick() == "waiting" and counter.read_text() == "3"

    now[0] += timedelta(seconds=1)
    next_attempt("started", 4)     # restart 3, exactly 10 minutes later, crashes again
    next_attempt("crash_loop", 4)  # still one decision, another 10 minute wait
    rec = book.get("crash_loop", "run")
    assert rec["state"] == "open" and rec["opened_at"] == opened["opened_at"]
    assert len([line for line in decision_lines(run_dir)
                if line["id"] == "crash_loop" and line["state"] == "open"]) == 1

    now[0] += timedelta(seconds=599)
    assert supervisor.tick() == "waiting" and counter.read_text() == "4"

    now[0] += timedelta(seconds=1)
    assert supervisor.tick() == "started"
    wait_until(lambda: counter.exists() and counter.read_text() == "5", 20, "the progress attempt did not start")
    assert supervisor._proc.wait(timeout=20) == 0
    assert state(run_dir) == "done"

    assert supervisor.tick() == "done"
    closed = book.get("crash_loop", "run")
    assert closed["state"] == "answered"
    assert closed["answer"] == "keep_trying" and closed["answered_by"] == "watchdog"
    lines = [line for line in decision_lines(run_dir) if line["id"] == "crash_loop"]
    assert len([line for line in lines if line["state"] == "open"]) == 1
    assert len([line for line in lines if line["state"] == "answered"]) == 1
    assert supervisor.state["crashes"] == 0 and supervisor.state["restarts"] == 0
    assert supervisor.state["slow"] is False
    done = [line for line in ledger_module.read_lines(run_dir / "ledger.jsonl")
            if line.get("unit") == "copy/slide-001" and line["event"] == "done"]
    assert len(done) == 1


def test_progress_closes_an_open_crash_loop_without_waiting_for_the_timer(tmp_path):
    run_dir = make_run(tmp_path, {})
    counter = tmp_path / "attempts.txt"
    argv = [sys.executable, str(CRASH_RUNNER), "--run-dir", str(run_dir), "--counter", str(counter),
            "--progress-on", "2"]
    first = subprocess.run(argv, env=child_env(tmp_path), capture_output=True, timeout=20)
    assert first.returncode == 1
    now = [datetime(2026, 12, 23, 10, 0).astimezone()]
    supervisor = watchdog.Supervisor(run_dir, runner_argv=argv, clock=lambda: now[0],
                                     crashes_for_decision=1)
    assert supervisor.tick() == "crash_loop"
    assert Decisions(run_dir).get("crash_loop", "run")["state"] == "open"
    assert supervisor.tick() == "waiting"
    now[0] += timedelta(seconds=watchdog.BACKOFF_SECONDS)
    assert supervisor.tick() == "started"
    wait_until(lambda: counter.exists() and counter.read_text() == "2", 20, "the progress attempt did not start")
    assert supervisor._proc.wait(timeout=20) == 0
    assert supervisor.tick() == "done"
    closed = Decisions(run_dir).get("crash_loop", "run")
    assert closed["state"] == "answered" and closed["answer"] == "keep_trying"
