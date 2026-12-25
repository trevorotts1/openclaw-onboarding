"""A very small runner for the U9a kill test: fake pictures, fake files, no network.

Reads plan/outline.json from the run folder. Starts its own twin when it takes the run lock.
"""
import fcntl
import json
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]
from runner import watchdog  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunBusy, RunFolder  # noqa: E402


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
    path.parent.mkdir(parents=True, exist_ok=True)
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
    """Remembers every call in a file in the run's fake service folder, so it outlives a killed runner."""

    def __init__(self, root):
        self.root = Path(root)

    def calls(self, op, unit=None):
        lines = _read_lines(self.root / "calls.jsonl")
        return [line for line in lines if line["op"] == op and unit in (None, line["unit"])]

    def _note(self, **call):
        _append_line(self.root / "calls.jsonl", (json.dumps(call) + "\n").encode("utf-8"))

    def start(self, unit, tag):
        task_id = uuid.uuid4().hex
        self._note(op="start", unit=unit, tag=tag, task_id=task_id, at=time.time())
        return task_id

    def find(self, tag):
        return next((call["task_id"] for call in self.calls("start") if call["tag"] == tag), None)

    def look(self, unit, task_id, render_s):
        started = [call["at"] for call in self.calls("start") if call["task_id"] == task_id]
        return f"picture {task_id} " if started and time.time() - started[0] >= render_s else None


def send_line(folder, event, unit, **fields):
    folder.ledger.send(event, "deck", unit, **fields).result()


def make_picture(folder, kie, plan, unit):
    rec = dict(folder.ledger.units[unit])
    send_line(folder, "started", unit)
    task_id = rec["task_ids"][0] if rec["task_ids"] else None
    if not task_id and rec["tag"]:
        task_id = kie.find(rec["tag"])
        if task_id:
            send_line(folder, "found_by_tag", unit, tag=rec["tag"], task_id=task_id)
        else:
            send_line(folder, "possible_double_pay", unit, tag=rec["tag"])
    if not task_id:
        tag = uuid.uuid4().hex
        send_line(folder, "submitting", unit, tag=tag)
        task_id = kie.start(unit, tag)
        send_line(folder, "submitted", unit, tag=tag, task_id=task_id)
    while True:
        picture = kie.look(unit, task_id, plan["render_s"])
        if picture:
            break
        time.sleep(0.01)
    file = f"renders/{unit.split('/')[1]}.png"
    folder.write(file, picture)
    send_line(folder, "done", unit, file=file)


def main(run_dir):
    run_dir = Path(run_dir)
    try:
        with ThreadPoolExecutor(32) as pool, RunFolder(run_dir) as folder:
            watchdog.write_runner_pid(folder.path)
            plan = json.loads((folder.path / "plan/outline.json").read_text())
            python = sys.executable
            keeper = watchdog.TwinKeeper(
                folder.path, [python, str(Path(__file__).resolve()), "--run-dir", str(folder.path)],
                check_seconds=plan.get("watchdog_check_s", watchdog.CHECK_SECONDS))
            keeper.check(force=True)
            kie = FakeKie(plan["kie"])
            silent = plan.get("silent_unit")
            pictures = [f"picture/slide-{n:03d}" for n in range(1, plan["slides"] + 1)]
            units = ([silent] if silent else []) + pictures
            folder.resume(("deck", unit) for unit in units)
            folder.update(state="working")
            running, silent_started = {}, None
            while not all(folder.ledger.is_done(unit) for unit in units):
                keeper.check()
                lost_units = {line.get("unit") for line in read_lines(folder.path / "ledger.jsonl")
                              if line.get("event") == "lost"}
                if silent and not folder.ledger.is_done(silent) and silent not in running:
                    if silent in lost_units:
                        file = f"copy/{silent.split('/')[1]}.json"
                        send_line(folder, "started", silent)
                        folder.write(file, "the words")
                        send_line(folder, "done", silent, file=file)
                    elif silent_started is None:
                        send_line(folder, "started", silent)
                        silent_started = (silent, time.monotonic())
                if silent_started and time.monotonic() - silent_started[1] >= plan.get("silence_s", 0.2):
                    send_line(folder, "lost", silent_started[0])
                    silent_started = None
                for unit in pictures:
                    if folder.ledger.is_done(unit) or unit in running:
                        continue
                    if folder.ledger.units[unit]["state"] not in ("waiting", "ready"):
                        continue
                    if len(running) < plan.get("width", 4):
                        running[unit] = pool.submit(make_picture, folder, kie, plan, unit)
                folder.tick(wait_s=0.01)
                for unit in [unit for unit, job in running.items() if job.done()]:
                    running.pop(unit).result()
            folder.update(state="done")
    except RunBusy:
        sys.exit(0)


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--run-dir") + 1])
