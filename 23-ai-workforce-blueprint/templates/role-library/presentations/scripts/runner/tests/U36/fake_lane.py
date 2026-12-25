"""A fake lane for the kill test. Fake providers only: no network, no key, no paid call.

The run has one silent unit, copy/slide-001, and every other unit needs it. On its first try the
silent unit says nothing past the runner's silence limit, so the runner marks it lost; its next
try writes the file and is done. Then the other units start: copy units use the fake writer,
picture units use a fake picture service kept in the run folder so a hard kill cannot lose a
saved task id or a tag.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from pathlib import Path

from runner.ledger import read_lines
from runner.unit_api import Unit

AFTER = ()
SILENT_UNIT = "copy/slide-001"


def plan_for(run_dir):
    return json.loads((Path(run_dir) / "plan" / "outline.json").read_text(encoding="utf-8"))


def _read_lines(path):
    """Whole lines only: ignore just a last line with no line end (writer killed mid-write); a broken line earlier fails."""
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if raw and not raw.endswith(b"\n"):
        raw = raw[: raw.rfind(b"\n") + 1]
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _append_line(path, data):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            os.ftruncate(fd, os.pread(fd, size, 0).rfind(b"\n") + 1)  # drop the torn tail before appending
        if os.write(fd, data) != len(data):
            raise OSError("short write on the fake calls log")
    finally:
        os.close(fd)


class FakeKie:
    """Fake picture service. Every start is added to a file in the run folder, so it outlives a kill."""

    def __init__(self, root):
        self.root = Path(root)
        self.calls_path = self.root / "calls.jsonl"

    def calls(self):
        out = []
        for item in _read_lines(self.calls_path):
            if not isinstance(item, dict):
                raise ValueError(f"a line in the fake calls log is not a call: {item!r}")
            out.append(item)
        return out

    def _note(self, **call):
        self.root.mkdir(parents=True, exist_ok=True)
        _append_line(self.calls_path, (json.dumps(call) + "\n").encode("utf-8"))

    def start(self, unit, tag):
        task_id = uuid.uuid4().hex
        self._note(op="start", unit=unit, tag=tag, task_id=task_id, at=time.time())
        return task_id

    def find(self, tag):
        for call in self.calls():
            if call.get("op") == "start" and call.get("tag") == tag:
                return call.get("task_id")
        return None

    def look(self, task_id, render_s):
        for call in self.calls():
            if call.get("op") == "start" and call.get("task_id") == task_id:
                if time.time() - float(call.get("at", 0.0)) >= float(render_s):
                    return f"picture {task_id}".encode("utf-8")
                return None
        return None


def _lost_before(given):
    return any(line.get("event") == "lost" and line.get("unit") == given.unit.name
               for line in read_lines(given.run_dir / "ledger.jsonl"))


def _silent_unit(given):
    if not _lost_before(given):
        time.sleep(float(plan_for(given.run_dir)["silent_sleep_s"]))
    return given.save("the words")


def _write_copy(given):
    answer = given.writer.write("You write one slide.", given.unit.name)
    return given.save(answer.text)


def _make_picture(given):
    plan = plan_for(given.run_dir)
    kie = FakeKie(given.run_dir / plan["kie_dir"])
    ids = list(given.task_ids)
    if not ids:
        if given.open_tag:
            found = kie.find(given.open_tag)
            if found:
                given.send("found_by_tag", tag=given.open_tag, task_id=found)
                ids.append(found)
            else:
                given.send("possible_double_pay", tag=given.open_tag)
        if not ids:
            tag = given.new_tag()
            given.send("submitting", tag=tag)
            task_id = kie.start(given.unit.name, tag)
            given.send("submitted", tag=tag, task_id=task_id)
            ids.append(task_id)
    while True:
        for task_id in ids:
            picture = kie.look(task_id, plan["render_s"])
            if picture:
                return given.save(picture)
        time.sleep(0.01)


def units(run_dir, asked):
    if "deck" not in asked:
        return []
    plan = plan_for(run_dir)
    out = [Unit(SILENT_UNIT, "deck", "bulk", "copy/slide-001.json", _silent_unit)]
    for number in range(2, int(plan["copies"]) + 1):
        makes = f"copy/slide-{number:03d}.json"
        out.append(Unit(f"copy/slide-{number:03d}", "deck", "bulk", makes, _write_copy,
                        needs=(SILENT_UNIT,)))
    for number in range(1, int(plan["pictures"]) + 1):
        makes = f"renders/slide-{number:03d}.png"
        out.append(Unit(f"picture/slide-{number:03d}", "deck", "picture", makes, _make_picture,
                        needs=(SILENT_UNIT,)))
    return out
