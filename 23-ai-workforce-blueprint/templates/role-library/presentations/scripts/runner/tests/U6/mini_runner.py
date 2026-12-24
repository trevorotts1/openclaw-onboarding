"""A very small runner and a fake picture service: just enough to prove the ledger and the run folder.

The run folder is its only argument. The real runner is another unit.
"""
import fcntl
import json
import os
import signal
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from runner.run_folder import RunFolder  # noqa: E402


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
    """Remembers every call in a file, so it outlives a killed runner. A trap file makes it kill the runner."""

    def __init__(self, root):
        self.root = Path(root)

    def calls(self, op, unit=None):
        lines = _read_lines(self.root / "calls.jsonl")
        return [line for line in lines if line["op"] == op and unit in (None, line["unit"])]

    def _note(self, **call):
        _append_line(self.root / "calls.jsonl", (json.dumps(call) + "\n").encode("utf-8"))

    def trap(self, name, unit):
        path = self.root / name
        if path.exists() and path.read_text() == unit:
            path.unlink()
            os.kill(os.getpid(), signal.SIGKILL)

    def start(self, unit, tag):
        task_id = uuid.uuid4().hex
        self._note(op="start", unit=unit, tag=tag, task_id=task_id, at=time.time())
        self.trap("die-before-id", unit)
        return task_id

    def look(self, unit, task_id, render_s):
        self._note(op="look", unit=unit, task_id=task_id)
        started = [call["at"] for call in self.calls("start") if call["task_id"] == task_id]
        return f"picture {task_id} " if started and time.time() - started[0] >= render_s else None

    def find(self, tag):
        return next((call["task_id"] for call in self.calls("start") if call["tag"] == tag), None)


def make_picture(folder, kie, plan, unit):
    rec = dict(folder.ledger.units[unit])

    def send(event, **fields):
        folder.ledger.send(event, "deck", unit, **fields).result()

    send("started")
    task_id = rec["task_ids"][0] if rec["task_ids"] else None
    if not task_id and rec["tag"]:
        task_id = kie.find(rec["tag"]) if plan["lookup"] else None
        if task_id:
            send("found_by_tag", tag=rec["tag"], task_id=task_id)
        else:
            send("possible_double_pay", tag=rec["tag"])
    if not task_id:
        tag = uuid.uuid4().hex
        send("submitting", tag=tag)
        task_id = kie.start(unit, tag)
        send("submitted", tag=tag, task_id=task_id)
        kie.trap("die-after-id", unit)
    picture = None
    while not picture:
        time.sleep(0.02)
        picture = kie.look(unit, task_id, plan["render_s"])
    file = f"renders/{unit.split('/')[1]}.png"
    folder.write(file, picture + (folder.path / "plan/rules.json").read_text())
    send("done", file=file)


def main(path):
    # The pool is outside: the folder closes first, so a worker waiting for its line gets an error and not a hang.
    with ThreadPoolExecutor(32) as pool, RunFolder(path) as folder:
        plan = json.loads((folder.path / "plan/outline.json").read_text())
        kie, ledger, running = FakeKie(plan["kie"]), folder.ledger, {}
        units = [f"picture/slide-{n:03d}" for n in range(1, plan["slides"] + 1)]
        folder.resume(("deck", unit) for unit in units)
        folder.update(state="working")
        while not all(ledger.is_done(unit) for unit in units):
            for unit in units:
                if ledger.units[unit]["state"] in ("waiting", "ready") and unit not in running:
                    if len(running) < plan["width"]:
                        running[unit] = pool.submit(make_picture, folder, kie, plan, unit)
            folder.tick(wait_s=0.05)
            for unit in [unit for unit, job in running.items() if job.done()]:
                running.pop(unit).result()
        folder.update(state="done")


if __name__ == "__main__":
    main(sys.argv[1])
