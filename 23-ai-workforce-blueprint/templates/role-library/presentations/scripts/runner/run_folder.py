"""The run folder: everything one run knows, so a brand-new session can finish it from the folder alone.

    RunFolder.create(path, run="run-1", title="...", asked=["deck"], pin={"rules.json": source})

    with RunFolder(path) as folder:                 # RunBusy if a live runner has it
        folder.resume(units)                        # units: (lane, unit) pairs
        while work_is_left:
            folder.tick(wait_s=1)                   # ledger lines, units.json, RESUME.md
        folder.update(state="done")
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from . import ledger as _ledger

RUN_STATES = ("asking", "working", "working_and_waiting_on_you", "done", "stopped_by_you")
FOLDERS = ("plan", "copy", "prompts", "renders", "checks", "speech", "audio", "clips", "pages", "extras", "delivery")
RESUME_EVERY_S = 240  # the promise is 5 minutes; this leaves room for a slow turn of the main loop

_RIGHT_NOW = {
    "asking": "I am still asking you questions.",
    "working": "I am building it.",
    "working_and_waiting_on_you": "I am building it, and I need one answer from you.",
    "done": "It is finished.",
    "stopped_by_you": "You asked me to stop.",
}
_NEXT_STEP = {
    "asking": "Finish the questions. Then tap Build it.",
    "working": "Start the runner on this folder, or leave it alone if it is running. It needs nothing else. "
               "It picks up at the same spot, and finished work is not done again.",
    "working_and_waiting_on_you": "Answer the open question. Everything else keeps going. If the runner is not "
                                  "running, start it on this folder. It needs nothing else.",
    "done": "Nothing. Your files are in the delivery folder.",
    "stopped_by_you": "Everything made so far is kept. To go on, start the runner on this folder again.",
}


class RunBusy(RuntimeError):
    """A live runner already has this run. Leave it to that one."""


def save(root: Path, file: str, data: Union[str, bytes]) -> Path:
    """Write one file inside a run folder by rename, so nobody ever reads half a file."""
    root = Path(root).resolve(strict=True)  # a run folder someone deleted stays deleted: its runner stops here
    target = (root / file).resolve()
    if root not in target.parents:
        raise ValueError(f"{file} is outside the run folder")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, part = tempfile.mkstemp(dir=target.parent, prefix=".", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(part, target)
    except BaseException:
        Path(part).unlink(missing_ok=True)
        raise
    return target


def start_detached(argv: List[str], run_dir: Path) -> subprocess.Popen:
    """Start the runner so it outlives the session that started it. Its output goes to runner.log."""
    with open(Path(run_dir) / "runner.log", "ab") as log:
        return subprocess.Popen(argv, cwd=run_dir, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                start_new_session=True)


class RunFolder:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()
        self.run: Dict[str, Any] = self._read_run()
        self.ledger: Optional[_ledger.Ledger] = None
        self._seen: Any = None
        self._lanes: Any = None
        self._resume_at: Any = None

    @classmethod
    def create(cls, path: Path, *, run: str, title: str = "", asked: Iterable[str] = (), mode: Optional[str] = None,
               models: Optional[Mapping[str, Any]] = None, pin: Optional[Mapping[str, Path]] = None) -> "RunFolder":
        """Make a new run. `asked` names the lanes the person chose.

        `pin` copies the rule files into plan/. The run reads only that copy, so a repo update never changes it.
        """
        path = Path(path).resolve()
        if (path / "RUN.json").exists():
            raise FileExistsError(f"there is already a run in {path}")
        for name in FOLDERS:
            (path / name).mkdir(parents=True, exist_ok=True)
        for name, source in (pin or {}).items():
            save(path, f"plan/{name}", Path(source).read_bytes())
        # RUN.json goes last: a half-made folder is not a run, and create() can be called on it again.
        save(path, "RUN.json", json.dumps({
            "run": run, "title": title, "created": _ledger.now().isoformat(timespec="seconds"), "state": "asking",
            "asked": list(asked), "mode": mode, "models": dict(models or {})}, indent=1))
        folder = cls(path)
        with folder:
            pass  # closing it writes units.json and RESUME.md
        return folder

    # --- one runner at a time ------------------------------------------------------------------------------------

    def __enter__(self) -> "RunFolder":
        # flock, not presentation_job/lease.py: the system frees it the moment its owner dies, even when a container
        # restart hands the old process number to someone else, and it never takes a run from a live owner that slept.
        # shortcut: no Windows (no fcntl there, same as the shared picture counter); add msvcrt.locking if that is built.
        self._lock = os.open(self.path / "runner.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(self._lock, 0)
            os.write(self._lock, f"{os.getpid()}\n".encode())
            self.run = self._read_run()
            self.ledger = _ledger.Ledger(self.path)
        except BlockingIOError:
            os.close(self._lock)
            raise RunBusy("This run already has a runner working on it.") from None
        except BaseException:
            os.close(self._lock)
            raise
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.ledger.close()
            self._refresh(force=True)
        finally:
            self.ledger = None
            os.close(self._lock)

    # --- what the runner's main loop calls -----------------------------------------------------------------------

    def resume(self, units: Iterable[Tuple[str, str]]) -> None:
        """Call once at every start, first or not. Finished work is skipped; paid tasks are kept to be asked about."""
        for lane, unit in units:
            self.ledger.declare(lane, unit)
        self.ledger.recover()
        self._refresh(force=True)

    def tick(self, wait_s: float = 0.0) -> None:
        """One turn of the main loop: write the waiting events, then bring units.json and RESUME.md up to date."""
        self.ledger.drain(wait_s)
        self._refresh()

    def write(self, file: str, data: Union[str, bytes]) -> Path:
        return save(self.path, file, data)

    def update(self, **changes: Any) -> None:
        """Change RUN.json. `done` is refused until every unit's last line says done and its file is there."""
        if self.ledger is None:
            raise RuntimeError("open the run first: with RunFolder(path) as folder")
        state = changes.get("state", self.run["state"])
        if state not in RUN_STATES:
            raise ValueError(f"not a run state: {state}")
        units = self.ledger.units
        if changes.get("state") == "done" and not (units and all(self.ledger.is_done(unit) for unit in units)):
            raise ValueError("the run is not done: a unit is unfinished or its file is gone")
        self.run.update(changes)
        save(self.path, "RUN.json", json.dumps(self.run, indent=1))
        self._refresh(force=True)

    # --- the two views -------------------------------------------------------------------------------------------

    def _read_run(self) -> Dict[str, Any]:
        return json.loads((self.path / "RUN.json").read_text(encoding="utf-8"))

    def _refresh(self, force: bool = False) -> None:
        units, now = self.ledger.units, _ledger.now()
        if force or self._seen != self.ledger.changes or not (self.path / "units.json").exists():
            save(self.path, "units.json",
                 json.dumps({"run": self.run["run"], "t": now.isoformat(timespec="seconds"), "units": units}, indent=1))
            self._seen = self.ledger.changes
        states: Dict[str, List[str]] = {}
        for rec in units.values():
            states.setdefault(rec["lane"], []).append(rec["state"])
        lanes = {lane: (set(s) != {"waiting"}, set(s) == {"done"}, "asking" in s) for lane, s in states.items()}
        due = self._resume_at is None or not 0 <= (now - self._resume_at).total_seconds() < RESUME_EVERY_S
        if force or due or lanes != self._lanes or not (self.path / "RESUME.md").exists():
            save(self.path, "RESUME.md", self._resume_text(states, now))
            self._lanes, self._resume_at = lanes, now

    def _resume_text(self, states: Dict[str, List[str]], now: Any) -> str:
        """Plain words: a person may read this. No codes, no file paths, no model names."""
        units = self.ledger.units
        named = {state: [_plain(unit) for unit, rec in units.items() if rec["state"] == state]
                 for state in _ledger.UNIT_STATES}
        state = self.run["state"]
        text = [f"# {self.run['title'] or 'Your presentation'}: where it stands", "",
                f"Last updated: {now:%B} {now.day} {now.year}, {now:%I:%M %p}.".replace(", 0", ", "),
                f"Right now: {_RIGHT_NOW[state]}", "",
                "This folder holds one presentation job. Everything needed to finish it is in here."]
        if self.run["asked"]:
            text.append(f"You asked for: {', '.join(map(_plain, self.run['asked']))}.")
        text += ["", "## What is done", ""]
        text += [f"- {_plain(lane).capitalize()}: {s.count('done')} of {len(s)} pieces." for lane, s in states.items()]
        text += [] if states else ["Nothing yet."]
        if named["asking"]:
            text += ["", "## Waiting for your answer", ""] + [f"- {name}" for name in named["asking"]]
        text += ["", "## The next step", "", _NEXT_STEP[state]]
        if state.startswith("working"):
            if named["started"]:
                text.append(f"Being made now: {len(named['started'])}, starting with {named['started'][0]}.")
            if named["ready"]:
                text.append(f"Next in line: {named['ready'][0]}.")
        return "\n".join(text) + "\n"


def _plain(name: str) -> str:
    """picture/slide-014 becomes "picture for slide 14"."""
    words = name.replace("/", " for ").replace("-", " ").replace("_", " ")
    return re.sub(r"\b0+(?=\d)", "", words)
