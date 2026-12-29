#!/usr/bin/env python3
"""The old-engine switch: which engine makes a presentation.

One setting, PRESENTATION_ENGINE, read in engine() below and nowhere else:

    old    nothing new is started: the old engine is removed, so every door refuses and says so
    new    the runner in this folder, runner.py (the default)

Any other value counts as old and is named in the log, so a typing mistake can never start the
new runner. The poller, the interview bridge, canonical entry and the chat door all start runs
through here. It imports nothing from presentation_job.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

SETTING = "PRESENTATION_ENGINE"
SCRIPTS = Path(__file__).resolve().parents[1]
PID_FILE = ".engine.pid"  # the launcher, the mini app bridge and the poller already look here
OLD_DECK_WORDS = ("This deck was started by the older slide maker, which is no longer installed, "
                  "so it must be started again as a new deck.")
SWITCH_OLD_WORDS = "The box switch is set to old, so the new slide maker does not start on a new deck."


def engine() -> str:
    """The engine to use: "old" or "new"."""
    value = os.environ.get(SETTING, "").strip()
    if value == "old":
        return "old"
    if value not in ("", "new"):
        print(f"{SETTING} is set to {value!r}. The only choices are old and new, so it counts "
              f"as old and starts nothing.", file=sys.stderr, flush=True)
        return "old"
    return "new"


def may_start(run_dir) -> Optional[str]:
    """The plain reason the new slide maker must not start on this folder, or None when it may.

    One guard for every door and the direct runner start. A folder with RUN.json is a run the new
    maker already has, and it resumes whatever the switch says. With no RUN.json, a folder the
    older slide maker started (state.json) is refused, and so is any new deck while the switch is old.
    """
    root = Path(run_dir).expanduser().resolve()
    if (root / "RUN.json").is_file():
        return None
    if (root / "state.json").is_file():
        return OLD_DECK_WORDS
    if engine() != "new":
        return SWITCH_OLD_WORDS
    return None


def old_deck_words(run_dir) -> str:
    """OLD_DECK_WORDS when the older slide maker started this folder, else "" (asks may_start)."""
    return OLD_DECK_WORDS if may_start(run_dir) == OLD_DECK_WORDS else ""


def running(run_dir) -> bool:
    """True when the runner started on this folder is still alive.

    The pid file holds the first spawn only, so after the watchdog twin has
    restarted the runner it is stale. The runner's own live pid (its run lock,
    watchdog.runner_alive) also counts. The old engine's pid file still counts
    exactly as before.
    """
    try:
        os.kill(int((Path(run_dir) / PID_FILE).read_text()), 0)
        return True
    except (OSError, ValueError):
        pass
    try:
        from .watchdog import runner_alive

        return bool(runner_alive(Path(run_dir)))
    except Exception:  # noqa: BLE001 -- no watchdog copy beside this switch: the pid file is all there is
        return False


def start_new_runner(run_dir, python, background=True, mode=None) -> int:
    """Start the new runner on one run folder, as a program of its own.

    The folder is all it is told: what was asked for is written there, for a first start and for
    a restart. `mode` is the one thing a door may say beside it, handed on as PRESENTATION_MODE.
    Gives back the process id, or the exit code when `background` is False. -1 means nothing was
    started; the log says why.
    """
    refused = may_start(run_dir)
    if refused is not None:
        print(f"{refused} Nothing was started.", file=sys.stderr, flush=True)
        return -1
    if not (SCRIPTS / "runner" / "runner.py").is_file():
        print("The new runner is not on this computer yet, so nothing was started. Update the "
              "Presentations department.", file=sys.stderr, flush=True)
        return -1
    # A finished interview folder is not a run yet: make the run here, the one place every
    # start passes through. Imported here, not at the top, because a copy of this file can
    # stand beside a stand-in runner with no run_folder.py next to it; such a copy hands the
    # folder on as it is, exactly as before.
    try:
        from .run_folder import ensure_run_from_interview
    except ImportError as exc:
        print(f"The part that turns a finished interview into a run is not on this computer "
              f"yet ({exc}), so the folder is handed to the runner as it is.",
              file=sys.stderr, flush=True)
    else:
        try:
            ensure_run_from_interview(run_dir)
        except (FileNotFoundError, ValueError) as exc:
            words = str(exc).strip()
            print(f"{words if words.endswith('.') else words + '.'} Nothing was started.",
                  file=sys.stderr, flush=True)
            return -1
    argv = [python, "-m", "runner.runner", "--run-dir", str(run_dir)]
    env = dict(os.environ, PRESENTATION_MODE=mode) if mode else None
    try:
        if not background:
            return subprocess.run(argv, cwd=SCRIPTS, env=env, check=False).returncode
        # The two log files the old engine uses, so whatever reads them today still can.
        logs = Path(run_dir) / "working" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        with (logs / "engine-stdout.log").open("a") as out, \
                (logs / "engine-stderr.log").open("a") as err:
            pid = subprocess.Popen(argv, cwd=SCRIPTS, env=env, stdout=out, stderr=err,
                                   start_new_session=True).pid
    except OSError as exc:
        print(f"The new runner could not be started: {exc}. Nothing is running. Fix that and "
              f"start again.", file=sys.stderr, flush=True)
        return -1
    try:
        (Path(run_dir) / PID_FILE).write_text(f"{pid}\n")
    except OSError as exc:
        print(f"The new runner is running as {pid}, but that number could not be saved: {exc}.",
              file=sys.stderr, flush=True)
    return pid
