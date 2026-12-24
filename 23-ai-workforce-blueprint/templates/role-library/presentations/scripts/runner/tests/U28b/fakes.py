"""Fakes and small helpers for the U28b door tests. No network, no real key, no real home."""
from __future__ import annotations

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

from runner import writer_client as wc  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer, Unit  # noqa: E402

DEEPSEEK_LIVE = ["deepseek-flash", "deepseek-v4.1-flash"]
OPENROUTER_LIVE = [
    "deepseek/deepseek-v4.1-flash-1214",
    "anthropic/claude-sonnet-4",
    "openai/gpt-4o",
    "google/gemini-2.5-pro",
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "anthropic/claude-haiku-3",
    "meta/llama-4-70b:free",
]
ROUTER_LIVE = [
    "ds/deepseek-flash",
    "deepseek/deepseek-v4.1-flash-1214",
    "opus-chain",
    "anthropic/claude-sonnet-4",
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "anthropic/claude-haiku-3",
]
ROUTER_LIVE_NO_DS = [mid for mid in ROUTER_LIVE if not mid.startswith("ds/")]
ALL_LIVE = {"deepseek": list(DEEPSEEK_LIVE), "openrouter": list(OPENROUTER_LIVE),
            "router": list(ROUTER_LIVE)}


def wait_for(check, timeout=15.0, every=0.01):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(every)


class FakeRoom:
    """A pretend computer with plenty of room: `capacity` is the safe width for this test."""

    def __init__(self, capacity=100):
        self.capacity = capacity
        self.calls = []

    def room(self, in_flight):
        self.calls.append(in_flight)
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


class FakeWriter:
    def __init__(self, fail=False, delay=0.0):
        self.fail, self.delay = fail, delay
        self.calls = 0
        self.lock = threading.Lock()
        self.starts = []

    def write(self, shared, own, pictures=()):
        with self.lock:
            self.calls += 1
            self.starts.append(time.monotonic())
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("the fake writer said no")
        return Answer(f"{shared} {own}".strip())


class ListStream(wc.Stream):
    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        self.closed = True


def answer_chunks(text="the answer", finish="stop", thought=None):
    out = []
    if thought is not None:
        out.append({"choices": [{"delta": {"reasoning_content": thought}}]})
    out.append({"choices": [{"delta": {"content": text}, "finish_reason": finish}]})
    return out


class FakeTransport:
    """Records every request body and counts how many calls are in flight at the service.

    make_stream(n, request) returns a Stream or raises writer_client.ProviderStatus.
    """

    def __init__(self, make_stream=None):
        self.make_stream = make_stream or (lambda n, request: ListStream(answer_chunks()))
        self.requests = []
        self.statuses = []
        self.active = 0
        self.most_active = 0
        self.lock = threading.Lock()

    def open(self, request, timeout=None):
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            inner = self.make_stream(n, request)
        except BaseException as exc:
            with self.lock:
                self.statuses.append(exc)
                self.active = max(0, self.active - 1)
            raise
        return _TrackedStream(self, inner)

    def release(self):
        with self.lock:
            self.active = max(0, self.active - 1)


class _TrackedStream(wc.Stream):
    def __init__(self, transport, inner):
        self.transport, self.inner, self.closed = transport, inner, False

    def read(self, timeout):
        try:
            return self.inner.read(timeout)
        except BaseException:
            self.close()
            raise

    def close(self):
        if not self.closed:
            self.closed = True
            self.transport.release()
            self.inner.close()


class RouterGate:
    """Holds every router call open until `want` calls are in flight (or the wait runs out), so
    the test can ask whether the run really went that wide and how long it took."""

    def __init__(self, want, timeout=10.5):
        self.want = want
        self.timeout = timeout
        self.requests = []
        self.active = 0
        self.most_active = 0
        self.gate = threading.Event()
        self.lock = threading.Lock()
        self.first_at = None
        self.all_at = None

    def open(self, request, timeout=None):
        now = time.monotonic()
        with self.lock:
            self.requests.append((now, request))
            if self.first_at is None:
                self.first_at = now
            if len(self.requests) >= self.want and self.all_at is None:
                self.all_at = now
                self.gate.set()
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        return _HeldStream(self)

    def release(self):
        with self.lock:
            self.active = max(0, self.active - 1)

    @property
    def bodies(self):
        return [request for _, request in self.requests]


class _HeldStream(wc.Stream):
    def __init__(self, router_gate):
        self.router_gate = router_gate
        self.closed = False
        self.finished = False

    def read(self, timeout):
        if self.finished:
            return wc._END
        if not self.router_gate.gate.wait(self.router_gate.timeout):
            self.router_gate.gate.set()  # let a narrow run finish so the test can say why it failed
        self.finished = True
        return {"choices": [{"delta": {"content": "the answer"}, "finish_reason": "stop"}]}

    def close(self):
        if not self.closed:
            self.closed = True
            self.router_gate.release()


def make_run(tmp_path, asked=("deck",), run_id="run-1"):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1" if run_id == "run-1" else run_id, title="Test run", asked=list(asked))
    return path


def lane(units):
    """A lane module in the shape CONTRACT.md describes: units(run_dir, asked), AFTER optional."""
    return types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: list(units))


def writer_unit(name, lane_name="deck", kind="bulk", makes=None, needs=()):
    if makes is None:
        stem = name.split("/")[-1]
        makes = f"prompts/{stem}.txt" if name.startswith("prompt/") else f"copy/{stem}.json"

    def work(given):
        return given.save(given.writer.write("You write one slide.", f"Slide {name}").text)

    return Unit(name, lane_name, kind, makes, work, needs=tuple(needs))


def copy_unit(n):
    return writer_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")


def prompt_unit(n):
    return writer_unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt")


def local_unit(name="plan/note", lane_name="plan", text="still here"):
    def work(given):
        return given.save(text)

    return Unit(name, lane_name, "local", f"{lane_name}/{name.split('/')[-1]}.txt", work)


def money():
    return MoneyGuard(100.0)


def events(run_dir, event=None, unit=None):
    return [line for line in read_lines(Path(run_dir) / "ledger.jsonl")
            if event in (None, line.get("event")) and unit in (None, line.get("unit"))]


def json_lines(path):
    try:
        raw = Path(path).read_bytes().splitlines()
    except OSError:
        return []
    out = []
    for line in raw:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def decisions(run_dir):
    return json_lines(Path(run_dir) / "decisions.jsonl")


def open_questions(run_dir):
    last = {}
    for item in decisions(run_dir):
        last[(item.get("id"), item.get("unit"))] = item
    return [item for item in last.values() if item.get("state") == "open"]


def unit_states(run_dir):
    units = json.loads((Path(run_dir) / "units.json").read_text(encoding="utf-8"))["units"]
    return {name: rec["state"] for name, rec in units.items()}


def run_state(run_dir):
    return json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))["state"]
