"""Small fakes for the U7 runner tests. No network, no real provider, no paid call."""
import json
import sys
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer, Done, Failed, Unit  # noqa: E402


class FakeClock:
    def __init__(self, t=0.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)


class FakeRoom:
    """A pretend computer with plenty of usable memory. Records every room() call and its time."""

    def __init__(self, capacity=1000):
        self.capacity = capacity
        self.calls = []
        self.times = []

    def room(self, in_flight):
        self.calls.append(in_flight)
        self.times.append(time.monotonic())
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


class FakeWriter:
    def __init__(self, fail=False, delay=0.0):
        self.fail, self.delay = fail, delay
        self.calls = 0
        self.active = 0
        self.most = 0
        self.starts = []
        self.lock = threading.Lock()

    def write(self, shared, own, pictures=()):
        with self.lock:
            self.calls += 1
            self.active += 1
            self.most = max(self.most, self.active)
            self.starts.append(time.monotonic())
        try:
            if self.delay:
                time.sleep(self.delay)
            if self.fail:
                raise RuntimeError("the writer said no")
            return Answer(f"{shared} {own}".strip())
        finally:
            with self.lock:
                self.active -= 1


def make_run(tmp_path, asked=("deck",), run_id="run-1"):
    path = tmp_path / "run"
    RunFolder.create(path, run=run_id, title="Test run", asked=list(asked))
    return path


def lane(units):
    """A lane module in the shape CONTRACT.md describes: units(run_dir, asked), AFTER optional."""
    return types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: list(units))


def start(runner):
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    return thread


def wait_for(check, timeout=15.0, every=0.01):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(every)


def ledger(run_dir):
    return read_lines(Path(run_dir) / "ledger.jsonl")


def events(run_dir, event=None, unit=None):
    return [line for line in ledger(run_dir)
            if event in (None, line["event"]) and unit in (None, line.get("unit"))]


def decisions(run_dir):
    path = Path(run_dir) / "decisions.jsonl"
    if not path.exists():
        return []
    out = []
    for raw in path.read_bytes().splitlines():
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def open_questions(run_dir):
    """The questions that are still open right now (the last line for each id and unit)."""
    last = {}
    for d in decisions(run_dir):
        last[(d.get("id"), d.get("unit"))] = d
    return [d for d in last.values() if d.get("state") == "open"]


def answer(run_dir, unit, choice):
    opened = [d for d in open_questions(run_dir) if d.get("unit") == unit]
    assert opened, f"no decision is open for {unit}"
    question = opened[-1]
    line = {"id": question["id"], "unit": unit, "run": question.get("run"), "state": "answered",
            "answer": choice}
    with open(Path(run_dir) / "decisions.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
        fh.flush()
    return question


def run_state(run_dir):
    return json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))["state"]


def unit_states(run_dir):
    units = json.loads((Path(run_dir) / "units.json").read_text(encoding="utf-8"))["units"]
    return {name: rec["state"] for name, rec in units.items()}
