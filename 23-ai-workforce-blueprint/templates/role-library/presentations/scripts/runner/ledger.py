"""The run's ledger: ledger.jsonl, one writer, one whole line per event.

It is the one record the runner trusts. units.json and RESUME.md (run_folder.py) are views made from it.

    main loop:      ledger.drain(wait_s=1)
    worker thread:  ledger.send("submitting", lane, unit, tag=tag).result()          # on disk before we pay
                    task_id = provider.start(tag)
                    ledger.send("submitted", lane, unit, tag=tag, task_id=task_id).result()

Any thread may send(). The event waits in a queue until the main loop drains it, so lines never mix.
"""
from __future__ import annotations

import errno
import json
import os
import queue
import threading
from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

LEDGER_FILE = "ledger.jsonl"

EVENTS = (
    "ready", "submitting", "started", "submitted", "found_by_tag", "possible_double_pay", "resent", "done",
    "failed", "lost", "rung_up", "thinking_used_all_room", "width_changed", "computer_busy", "provider_slow_down",
    "decision_opened", "decision_answered", "picked_for_you", "reminder_sent", "runner_restarted", "skipped_done",
)
UNIT_STATES = ("waiting", "ready", "started", "done", "asking")

# The state each event leaves its unit in. An event that is not here leaves the state alone: the unit is still being
# worked on, so nobody else may start it. To put a held unit back in line the runner writes `ready`.
STATE_AFTER = {
    "ready": "ready", "submitting": "started", "started": "started", "submitted": "started",
    "found_by_tag": "started", "resent": "started", "done": "done", "skipped_done": "done", "failed": "ready",
    "lost": "ready", "rung_up": "ready", "decision_opened": "asking", "decision_answered": "ready",
    "picked_for_you": "ready",
}


def state_after(current: str, event: str) -> str:
    """The one rule for a unit's state after one ledger line, shared by every reader."""
    if current == "done" and event in ("decision_opened", "decision_answered", "picked_for_you"):
        return current  # a question about finished work (a check waiting on it) must not move it
    if current == "started" and event in ("decision_answered", "picked_for_you"):
        return current  # a late answer line must not rewind work already started again
    return STATE_AFTER.get(event, current)


_NEW_TASK = ("submitted", "found_by_tag", "resent")
# A saved task id is paid for. It stays on the unit, to be asked about, until one of these ends the try.
_TRY_OVER = ("done", "skipped_done", "failed", "rung_up")
_MOST_TASKS = 2  # the first one, and the one more a silent picture may have
# What a line cannot do without.
_NEEDS = {"submitting": "tag", "submitted": "task_id", "found_by_tag": "task_id", "resent": "task_id", "done": "file"}


class AlreadyPaid(RuntimeError):
    """This unit is finished, or both of its paid tasks are still open. Do not pay for another one."""


def now() -> datetime:
    return datetime.now().astimezone()


def read_lines(path: Path) -> List[Dict[str, Any]]:
    """Every whole ledger line, oldest first. A line torn by a power cut is skipped."""
    lines = []
    for raw in Path(path).read_bytes().splitlines():
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if isinstance(line, dict) and line.get("event") in EVENTS:
            lines.append(line)
    return lines


class Ledger:
    """Open it only while holding the run's lock: `with RunFolder(path) as folder: folder.ledger`."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = Path(run_dir).resolve()
        self.units: Dict[str, Dict[str, Any]] = {}
        self.changes = 0
        self._main = threading.get_ident()
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        self._unwritten: list = []
        self._gate = threading.Lock()
        self._closed = False
        path = self.run_dir / LEDGER_FILE
        self._fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        size = os.fstat(self._fd).st_size
        if size and os.pread(self._fd, 1, size - 1) != b"\n":
            os.write(self._fd, b"\n")  # a power cut tore the last line: end it so the next one starts clean
        lines = read_lines(path)
        for line in lines:
            self._apply(line)
        self._restarted = bool(lines)

    # --- writing -------------------------------------------------------------------------------------------------

    def send(self, event: str, lane: Optional[str] = None, unit: Optional[str] = None, **fields: Any) -> Future:
        """Hand over one event. The future is finished once the line is on disk."""
        written = self._post(event, lane, unit, **fields)
        if threading.get_ident() == self._main:
            self.drain()
        return written

    def post(self, event: str, lane: Optional[str] = None, unit: Optional[str] = None, **fields: Any) -> Future:
        """Hand over one event without writing it now: the main loop's next drain() writes it with the rest."""
        return self._post(event, lane, unit, **fields)

    def drain(self, wait_s: float = 0.0) -> int:
        """Write every waiting event, waiting up to wait_s for the first one. Main loop only.

        If the disk refuses, this raises OSError and keeps the events for the next call: nothing is lost, and a
        paid call whose intent is not on disk yet does not start.
        """
        if threading.get_ident() != self._main:
            raise RuntimeError("only the main loop writes the ledger; use send()")
        try:
            if wait_s and not self._unwritten:
                self._unwritten.append(self._queue.get(timeout=wait_s))
            while True:
                self._unwritten.append(self._queue.get_nowait())
        except queue.Empty:
            pass
        if self._unwritten:
            self._write(b"".join(raw for _, raw, _ in self._unwritten))
        batch, self._unwritten = self._unwritten, []
        for line, _, written in batch:
            self._apply(line)
            written.set_result(None)
        return len(batch)

    def close(self) -> None:
        with self._gate:
            self._closed = True
        try:
            self.drain()
        finally:
            for _, _, written in self._unwritten:
                written.set_exception(OSError("the ledger closed before this line was written"))
            os.close(self._fd)

    def _post(self, event: str, lane: Optional[str], unit: Optional[str], **fields: Any) -> Future:
        if event not in EVENTS:
            raise ValueError(f"not a ledger event: {event}")
        if unit and not lane:
            raise ValueError(f"{event}: a unit needs its lane")
        needed = _NEEDS.get(event)
        if needed and not (unit and fields.get(needed)):
            raise ValueError(f"{event} needs a unit and a {needed}")
        if event == "submitting" and unit in self.units:
            if self.is_done(unit) or len(self.units[unit]["task_ids"]) >= _MOST_TASKS:
                raise AlreadyPaid(unit)
        if event == "done" and not self.on_disk(fields["file"]):
            raise ValueError(f"{unit} is not done: {fields['file']} is not in the run folder, or it is empty")
        line: Dict[str, Any] = {"t": now().isoformat(timespec="seconds")}
        if lane:
            line["lane"] = lane
        if unit:
            line["unit"] = unit
        line.update(event=event, **fields)
        raw = json.dumps(line).encode() + b"\n"
        written: Future = Future()
        with self._gate:
            if self._closed:
                raise RuntimeError("the ledger is closed")
            self._queue.put((line, raw, written))
        return written

    def _write(self, data: bytes) -> None:
        start = os.fstat(self._fd).st_size
        try:
            if os.write(self._fd, data) != len(data):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            os.fsync(self._fd)
        except OSError:
            os.ftruncate(self._fd, start)  # whole lines or none
            raise

    # --- the state of every unit ---------------------------------------------------------------------------------

    def declare(self, lane: str, unit: str) -> None:
        """Name a unit whose inputs are not ready yet, so it counts as `waiting`. Main loop only."""
        if self._record(lane, unit)["lane"] != lane:
            raise ValueError(f"two lanes both named a unit {unit}")

    def on_disk(self, file: str) -> bool:
        path = (self.run_dir / file).resolve()
        try:
            return self.run_dir in path.parents and path.is_file() and path.stat().st_size > 0
        except OSError:
            return False

    def is_done(self, unit: str) -> bool:
        """Files are the truth: the last line says done AND the file is there."""
        rec = self.units.get(unit)
        return bool(rec and rec["state"] == "done" and rec["file"] and self.on_disk(rec["file"]))

    def _record(self, lane: Optional[str], unit: str) -> Dict[str, Any]:
        if unit not in self.units:
            self.units[unit] = {"lane": lane, "state": "waiting", "rung": 1, "file": None, "task_ids": [], "tag": None,
                                "event": None, "t": None}
            self.changes += 1
        return self.units[unit]

    def _apply(self, line: Dict[str, Any]) -> None:
        self.changes += 1
        unit, event = line.get("unit"), line["event"]
        if not unit:
            return
        rec = self._record(line.get("lane"), unit)
        rec.update({key: line[key] for key in ("t", "event", "rung", "file") if key in line})
        rec["state"] = state_after(rec["state"], event)
        if rec["state"] != "done":
            rec["file"] = None
        if event in _NEW_TASK:
            rec["task_ids"] = rec["task_ids"] + [line.get("task_id")]
        elif event in _TRY_OVER:
            rec["task_ids"] = []
        # A start stays open until a later line carries its tag. An open tag after a crash may have been paid for.
        if event == "submitting":
            rec["tag"] = line.get("tag")
        elif rec["state"] == "done" or line.get("tag") == rec["tag"]:
            rec["tag"] = None

    def recover(self) -> None:
        """Call once after a start. Sorts out what the last runner left behind; pays for nothing.

        Finished units are skipped. Units that were being worked on go back in line with their saved `task_ids` and
        open `tag`, so the next try asks about those before it pays for anything.
        """
        if self._restarted:
            self._post("runner_restarted", None, None, pid=os.getpid())
        for unit, rec in self.units.items():
            if self.is_done(unit):
                self._post("skipped_done", rec["lane"], unit, file=rec["file"])
            elif rec["state"] == "done":
                self._post("ready", rec["lane"], unit, reason="its file is gone")
            elif rec["state"] == "started":
                self._post("ready", rec["lane"], unit, reason="the runner stopped")
        self.drain()
