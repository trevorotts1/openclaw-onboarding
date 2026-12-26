"""The watchdog: a twin program beside the runner, the reboot net, and the restart-loop guard (R4, R56).

The runner calls::

    from runner import watchdog
    watchdog.write_runner_pid(run_dir)                  # after it holds the run lock
    keeper = watchdog.TwinKeeper(run_dir, runner_argv)  # runner_argv: how to start this runner again
    keeper.check()                                      # each turn of the runner; starts the twin when gone

The twin is ``python -m runner.watchdog twin --run-dir <folder>``. Every second it checks that the
runner holds ``runner.lock``; when the runner is gone it starts it again. The runner checks the twin
every 60 seconds and starts it again when gone. The launchd / systemd / crontab net calls
``python -m runner.watchdog ensure --run-dir <folder>``, which starts the twin if it is gone.

When the runner dies three times in a row with no new ``done`` line, the twin opens the ``crash_loop``
decision once and waits 10 minutes between restarts. The first new ``done`` line closes that decision.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence
from xml.sax.saxutils import escape as _xml_escape

from . import ledger as _ledger
from .decisions import AlreadyAnswered, Decisions, others_question
from .run_folder import save as _save_file

CHECK_SECONDS = 60          # the twin checks the runner at least this often (it watches liveness every second)
BACKOFF_SECONDS = 600       # one restart every 10 minutes once the runner is in a loop
CRASHES_FOR_DECISION = 3    # restarts without a new done line before crash_loop opens
START_GRACE_SECONDS = 10    # a freshly started runner gets this long to take the run lock

STATE_FILE = "watchdog.json"
TWIN_PID_FILE = "watchdog.pid"
RUNNER_PID_FILE = "runner.pid"
TWIN_LOCK_FILE = "watchdog.lock"
RUN_LOCK_FILE = "runner.lock"

DECISION_ID = "crash_loop"
DECISION_UNIT = "run"
DECISION_QUESTION = "I keep having to restart and I am not getting further."
DECISION_CHOICES = (
    {"key": "keep_trying", "label": "Keep trying"},
    {"key": "send_report", "label": "Send the report to support"},
    {"key": "stop", "label": "Stop"},
)
RECOMMENDED = "keep_trying"

SCRIPTS = Path(__file__).resolve().parents[1]
TEMPLATE_FILE = SCRIPTS / "presentation-runner-watchdog.plist.template"
DEFAULT_PATH = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

_DEFAULTS: Dict[str, Any] = {
    "done_count": None,
    "crashes": 0,
    "restarts": 0,
    "slow": False,
    "phase": "idle",
    "spawned_pid": None,
    "started_at": None,
    "next_restart_at": None,
    "crash_loop_opened": False,
}


# ---- small names and helpers -------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now().astimezone()


def _stamp(when: datetime) -> str:
    return when.isoformat(timespec="seconds")


def _parse(stamp: str) -> datetime:
    when = datetime.fromisoformat(stamp)
    return when if when.tzinfo is not None else when.astimezone()


def _pid_alive(pid: int) -> bool:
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


def _read_pid(path: Path) -> Optional[int]:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _lock_held(path: Path) -> bool:
    """True when another process holds an exclusive flock on this path."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return False
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _lock_file(path: Path) -> Optional[int]:
    """Take and keep an exclusive flock. None when another process has it."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(fd, 0)
        os.write(fd, f"{os.getpid()}\n".encode())
        return fd
    except OSError:
        os.close(fd)
        return None


def _is_terminal(run_dir: Path) -> bool:
    """A finished or stopped run is never started again. A missing or unreadable run folder counts as gone."""
    try:
        data = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return data.get("state") in ("done", "stopped_by_you")


def _terminal_on_disk(run_dir: Path) -> bool:
    """True only when RUN.json on disk says done or stopped_by_you. A missing file is not terminal
    here, so starting a twin for a folder still being made keeps working; _is_terminal (the twin
    and the reboot net) stays stricter."""
    try:
        data = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return data.get("state") in ("done", "stopped_by_you")


def _done_count(run_dir: Path) -> int:
    try:
        lines = _ledger.read_lines(Path(run_dir) / _ledger.LEDGER_FILE)
    except OSError:
        return 0
    return sum(1 for line in lines if line.get("event") == "done")


def _decision(run_dir: Path) -> Optional[Dict[str, Any]]:
    try:
        return Decisions(Path(run_dir)).get(DECISION_ID, DECISION_UNIT)
    except (OSError, ValueError):
        return None


def _stop_decided(run_dir: Path) -> bool:
    rec = _decision(run_dir)
    return bool(rec and rec.get("state") == "answered" and str(rec.get("answer", "")).strip().lower() == "stop")


def write_runner_pid(run_dir: Path, pid: Optional[int] = None) -> int:
    """Write the runner's process number where the twin can see it. The runner calls this after taking the lock."""
    value = os.getpid() if pid is None else int(pid)
    _save_file(Path(run_dir).resolve(), RUNNER_PID_FILE, f"{value}\n")
    return value


def runner_alive(run_dir: Path) -> bool:
    """True while a runner holds the run lock. The lock is freed by the system when its owner dies."""
    return _lock_held(Path(run_dir) / RUN_LOCK_FILE)


def twin_alive(run_dir: Path) -> bool:
    """True while a twin holds its own lock for this run."""
    return _lock_held(Path(run_dir) / TWIN_LOCK_FILE)


# ---- starting the twin and the runner -----------------------------------------------------------------


def start_twin(run_dir: Path, runner_argv: Optional[Sequence[str]] = None, python: Optional[str] = None,
               check_seconds: Optional[float] = None) -> Optional[subprocess.Popen]:
    """Start a twin for this run if none is alive. Returns the new process, or None when a twin is already there."""
    run_dir = Path(run_dir).resolve()
    if _terminal_on_disk(run_dir):
        return None  # a finished or stopped run is never given a twin that could restart it
    if twin_alive(run_dir):
        return None
    argv = [str(python or sys.executable), "-m", "runner.watchdog", "twin", "--run-dir", str(run_dir)]
    if runner_argv is not None:
        argv += ["--runner-json", json.dumps([str(part) for part in runner_argv])]
    if check_seconds is not None:
        argv += ["--check-seconds", str(check_seconds)]
    with open(run_dir / "watchdog.log", "ab") as log:
        return subprocess.Popen(argv, cwd=str(SCRIPTS), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                start_new_session=True)


class TwinKeeper:
    """The runner's half of the twin: every 60 seconds it checks the twin and starts it again when gone."""

    def __init__(self, run_dir: Path, runner_argv: Optional[Sequence[str]] = None,
                 check_seconds: float = CHECK_SECONDS, python: Optional[str] = None) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.runner_argv = list(runner_argv) if runner_argv is not None else None
        self.check_seconds = float(check_seconds)
        self.python = python
        self._checked: Optional[float] = None

    def check(self, force: bool = False, now: Optional[float] = None) -> bool:
        """True when a new twin was started."""
        moment = time.monotonic() if now is None else float(now)
        if not force and self._checked is not None and moment - self._checked < self.check_seconds:
            return False
        self._checked = moment
        if _terminal_on_disk(self.run_dir):
            return False
        if twin_alive(self.run_dir):
            return False
        return start_twin(self.run_dir, self.runner_argv, python=self.python) is not None


def ensure_once(run_dir: Path, runner_argv: Optional[Sequence[str]] = None, python: Optional[str] = None,
                check_seconds: Optional[float] = None) -> Dict[str, str]:
    """One turn of the reboot net: start the twin when the run still needs one."""
    run_dir = Path(run_dir).resolve()
    if _is_terminal(run_dir) or _stop_decided(run_dir):
        return {"action": "done"}
    if twin_alive(run_dir):
        return {"action": "alive"}
    proc = start_twin(run_dir, runner_argv, python=python, check_seconds=check_seconds)
    return {"action": "started" if proc is not None else "alive"}


# ---- the twin's one job: watch the runner; slow a restart loop; open and close crash_loop ------------


class Supervisor:
    """The decisions the twin makes on each tick. The clock and runner starter can be swapped in tests."""

    def __init__(self, run_dir: Path, runner_argv: Optional[Sequence[str]] = None,
                 python: Optional[str] = None, clock: Optional[Callable[[], datetime]] = None,
                 backoff_seconds: float = BACKOFF_SECONDS,
                 crashes_for_decision: int = CRASHES_FOR_DECISION) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.runner_argv = list(runner_argv) if runner_argv is not None else None
        self.python = str(python or sys.executable)
        self.clock = clock or _now
        self.backoff_seconds = backoff_seconds
        self.crashes_for_decision = crashes_for_decision
        self._proc: Optional[subprocess.Popen] = None
        self.state: Dict[str, Any] = dict(_DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            saved = json.loads((self.run_dir / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(saved, dict):
            self.state.update({key: saved.get(key, value) for key, value in _DEFAULTS.items()})

    def _save(self) -> None:
        _save_file(self.run_dir, STATE_FILE, json.dumps(self.state, indent=1))

    def _open_crash_loop(self, now: datetime) -> None:
        rec = _decision(self.run_dir)
        if rec and rec.get("state") == "open":
            self.state["crash_loop_opened"] = True
            return
        if self.state.get("crash_loop_opened"):
            return
        Decisions(self.run_dir).open(
            DECISION_ID, DECISION_UNIT, DECISION_QUESTION,
            [dict(choice) for choice in DECISION_CHOICES], recommended=RECOMMENDED,
            blocks=(), now=now)
        self.state["crash_loop_opened"] = True

    def _close_crash_loop(self, now: datetime) -> None:
        try:
            Decisions(self.run_dir).answer(DECISION_ID, DECISION_UNIT, RECOMMENDED,
                                           answered_from="terminal", answered_by="watchdog", now=now)
        except AlreadyAnswered:
            pass

    def _observe_progress(self, now: datetime) -> bool:
        """A new done line clears the guard and closes an open crash_loop decision."""
        count, previous = _done_count(self.run_dir), self.state.get("done_count")
        if previous is None or count < previous:
            self.state["done_count"] = count
            rec = _decision(self.run_dir)
            if rec and rec.get("state") == "open":
                self.state["crash_loop_opened"] = True
                self.state["slow"] = True
                self.state["crashes"] = max(int(self.state.get("crashes") or 0), self.crashes_for_decision)
            self._save()
            return False
        if count <= previous:
            return False
        self.state["done_count"] = count
        self.state["crashes"] = 0
        self.state["restarts"] = 0
        self.state["slow"] = False
        self.state["next_restart_at"] = None
        rec = _decision(self.run_dir)
        if rec and rec.get("state") == "open":
            self._close_crash_loop(now)
        self.state["crash_loop_opened"] = False
        self._save()
        return True

    def _spawn(self) -> subprocess.Popen:
        argv = self.runner_argv or [self.python, "-m", "runner.runner", "--run-dir", str(self.run_dir)]
        with open(self.run_dir / "runner.log", "ab") as log:
            return subprocess.Popen(argv, cwd=str(SCRIPTS), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True)

    def _runner_running(self, now: datetime) -> bool:
        if self._proc is not None:
            if self._proc.poll() is not None:
                self._proc = None  # reaped; its old pid must not look alive
                return runner_alive(self.run_dir)
            return True
        if runner_alive(self.run_dir):
            return True
        pid = self.state.get("spawned_pid")
        started = self.state.get("started_at")
        if pid and _pid_alive(int(pid)) and started:
            return (now - _parse(started)).total_seconds() <= START_GRACE_SECONDS
        return False

    def _start(self, now: datetime) -> str:
        self.state["restarts"] = int(self.state.get("restarts") or 0) + 1
        self.state["phase"] = "starting"
        self.state["started_at"] = _stamp(now)
        self.state["spawned_pid"] = None
        try:
            self._proc = self._spawn()
            self.state["spawned_pid"] = self._proc.pid
        except OSError:
            self._proc = None
        self._save()
        return "started" if self._proc is not None else "start_failed"

    def _on_crash(self, now: datetime) -> str:
        self._proc = None
        self.state["crashes"] = int(self.state.get("crashes") or 0) + 1
        self.state["phase"] = "idle"
        self.state["spawned_pid"] = None
        if self.state["crashes"] >= self.crashes_for_decision:
            self._open_crash_loop(now)
            self.state["slow"] = True
            self.state["next_restart_at"] = _stamp(now + timedelta(seconds=self.backoff_seconds))
            self.state["phase"] = "waiting"
            self._save()
            return "crash_loop"
        self._save()
        return self._start(now)

    def tick(self, now: Optional[datetime] = None) -> str:
        """One turn. Returns alive, starting, started, waiting, crash_loop, stopped or done."""
        moment = now if now is not None else self.clock()
        self._observe_progress(moment)
        try:  # questions nobody ticks while no runner is alive still get their 15 minute pick;
            # crash_loop itself is closed above by progress, and lane-waited questions keep their own timer
            Decisions(self.run_dir).tick(moment, leave_alone=others_question)
        except Exception:  # noqa: BLE001 -- the timer must never stop the watch itself
            pass
        if _is_terminal(self.run_dir):
            if self._proc is not None:
                self._proc.poll()
            return "done"
        if _stop_decided(self.run_dir):
            if self.state.get("phase") != "stopped":
                self.state["phase"] = "stopped"
                self._save()
            return "stopped"
        if self._runner_running(moment):
            if self.state.get("phase") != "running":
                self.state["phase"] = "running"
                self.state["started_at"] = _stamp(moment)
                self._save()
            return "alive"
        if self.state.get("phase") == "waiting":
            due = self.state.get("next_restart_at")
            if due and moment < _parse(due):
                return "waiting"
            return self._start(moment)
        if self.state.get("phase") == "stopped":
            return "stopped"
        return self._on_crash(moment)


def twin_main(run_dir: Path, runner_argv: Optional[Sequence[str]] = None,
              check_seconds: float = CHECK_SECONDS) -> int:
    run_dir = Path(run_dir).resolve()
    lock = _lock_file(run_dir / TWIN_LOCK_FILE)
    if lock is None:
        return 0  # another twin is already watching this run
    stop = {"yes": False}

    def finish(signum: int, frame: Any) -> None:
        stop["yes"] = True

    old_term = signal.signal(signal.SIGTERM, finish)
    old_int = signal.signal(signal.SIGINT, finish)
    try:
        _save_file(run_dir, TWIN_PID_FILE, f"{os.getpid()}\n")
        sup = Supervisor(run_dir, runner_argv=runner_argv)
        sleep_for = max(0.01, min(float(check_seconds), 1.0))
        while not stop["yes"]:
            if sup.tick() in ("done", "stopped"):
                break
            time.sleep(sleep_for)
        return 0
    finally:
        try:
            if _read_pid(run_dir / TWIN_PID_FILE) == os.getpid():
                (run_dir / TWIN_PID_FILE).unlink(missing_ok=True)
        except OSError:
            pass
        signal.signal(signal.SIGTERM, old_term)
        signal.signal(signal.SIGINT, old_int)
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)


# ---- the second net after a reboot: launchd, systemd user timer, or crontab --------------------------


def _run_id(run_dir: Path) -> str:
    try:
        raw = json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8")).get("run")
    except (OSError, ValueError):
        raw = None
    clean = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(raw or "run")).strip(".-")
    folder = hashlib.sha256(str(Path(run_dir).resolve()).encode("utf-8")).hexdigest()[:8]
    return f"{clean or 'run'}-{folder}"


def _json_list(raw: Optional[str]) -> Optional[List[str]]:
    if raw is None:
        return None
    value = json.loads(raw)
    if not isinstance(value, list) or not value or not all(isinstance(part, str) and part for part in value):
        raise ValueError("runner-json must be a non-empty list of strings")
    return value


def render_launchd(run_dir: Path, *, python: Optional[str] = None, scripts_dir: Optional[Path] = None,
                   log_path: Optional[Path] = None, path_value: Optional[str] = None,
                   template: Optional[Path] = None) -> str:
    """Fill presentation-runner-watchdog.plist.template for one run. StartInterval is 60 seconds."""
    run_dir = Path(run_dir).resolve()
    text = Path(template or TEMPLATE_FILE).read_text(encoding="utf-8")
    values = {
        "&lt;PYTHON_PATH&gt;": python or sys.executable,
        "&lt;SCRIPTS_DIR&gt;": str(Path(scripts_dir) if scripts_dir else SCRIPTS),
        "&lt;RUN_DIR&gt;": str(run_dir),
        "&lt;RUN_ID&gt;": _run_id(run_dir),
        "&lt;LOG_PATH&gt;": str(Path(log_path) if log_path else run_dir / "watchdog.launchd.log"),
        "&lt;PATH_VALUE&gt;": path_value or os.environ.get("PATH") or DEFAULT_PATH,
    }
    for token, value in values.items():
        text = text.replace(token, _xml_escape(value))
    return text


def render_systemd(run_dir: Path, *, python: Optional[str] = None, scripts_dir: Optional[Path] = None,
                   check_seconds: Optional[float] = None) -> Dict[str, str]:
    run_dir = Path(run_dir).resolve()

    def quoted(value: Any) -> str:
        return shlex.quote(str(value).replace("%", "%%"))

    extra = f" --check-seconds {quoted(check_seconds)}" if check_seconds is not None else ""
    args = f"{quoted(python or sys.executable)} -m runner.watchdog ensure --run-dir {quoted(run_dir)}{extra}"
    service = (
        "[Unit]\nDescription=Presentation runner watchdog\n\n"
        "[Service]\nType=oneshot\n"
        f"WorkingDirectory={quoted(scripts_dir or SCRIPTS)}\n"
        f"ExecStart={args}\n"
    )
    timer = (
        "[Unit]\nDescription=Presentation runner watchdog timer\n\n"
        "[Timer]\nOnBootSec=1min\nOnUnitActiveSec=60s\nAccuracySec=1s\nPersistent=true\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    return {"presentation-runner-watchdog.service": service, "presentation-runner-watchdog.timer": timer}


def render_crontab(run_dir: Path, *, python: Optional[str] = None, scripts_dir: Optional[Path] = None,
                   log_path: Optional[Path] = None) -> str:
    run_dir = Path(run_dir).resolve()
    log = Path(log_path) if log_path else run_dir / "watchdog.log"
    parts = [shlex.quote(str(python or sys.executable)), "-m", "runner.watchdog", "ensure",
             "--run-dir", shlex.quote(str(run_dir)), ">>", shlex.quote(str(log)), "2>&1"]
    line = f"cd {shlex.quote(str(scripts_dir or SCRIPTS))} && " + " ".join(parts)
    return "* * * * * " + line.replace("%", "\\%") + "\n"


def reboot_net(run_dir: Path, system: str = "mac", **options: Any) -> Dict[str, str]:
    """The files for the second net: mac -> launchd plist; systemd -> service+timer; cron -> crontab line."""
    if system == "mac":
        return {f"com.blackceo.presentation-runner-watchdog.{_run_id(Path(run_dir))}.plist":
                render_launchd(run_dir, **options)}
    if system == "systemd":
        return render_systemd(run_dir, **options)
    if system == "cron":
        return {"crontab": render_crontab(run_dir, **options)}
    raise ValueError(f"no reboot net named {system!r}")


# ---- command line ------------------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Presentation runner watchdog")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("twin", "ensure"):
        one = sub.add_parser(command)
        one.add_argument("--run-dir", required=True)
        one.add_argument("--runner-json", default=None)
        if command == "twin":
            one.add_argument("--check-seconds", type=float, default=CHECK_SECONDS)
        else:
            one.add_argument("--check-seconds", type=float, default=None)
    args = parser.parse_args(argv)
    try:
        runner_argv = _json_list(args.runner_json)
    except ValueError:
        print("The runner watchdog was given a start command it could not read. Start it again.", file=sys.stderr)
        return 2
    try:
        if args.command == "twin":
            return twin_main(Path(args.run_dir), runner_argv, args.check_seconds)
        ensure_once(Path(args.run_dir), runner_argv, check_seconds=args.check_seconds)
        return 0
    except OSError as exc:
        reason = exc.strerror or "the drive or folder could not be reached"
        print(f"The runner watchdog could not work just now: {reason}. Check that the run folder still exists, "
              f"then start again.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
