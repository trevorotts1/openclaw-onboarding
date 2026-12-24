"""Fakes for the U29 tests: fake providers only, no network, no real key, no real home."""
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
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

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


class ListStream(wc.Stream):
    """A stream that hands back the chunks in a list, then ends."""

    def __init__(self, chunks=()):
        self.chunks = list(chunks)

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        pass


class FakeTransport:
    """Records every request body. make_stream(n, request) returns a Stream or raises ProviderStatus."""

    def __init__(self, make_stream=None):
        self.make_stream = make_stream or (lambda n, request: ListStream(answer_chunks()))
        self.requests = []
        self.lock = threading.Lock()

    def open(self, request, timeout=None):
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
        return self.make_stream(n, request)


def answer_chunks(thought=None, text="the answer", finish="stop"):
    out = []
    if thought is not None:
        out.append({"choices": [{"delta": {"reasoning_content": thought}}]})
    delta = {"content": text} if text else {}
    out.append({"choices": [{"delta": delta, "finish_reason": finish}]})
    return out


def box_both(**kw):
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  openrouter_key="sk-fake-openrouter-sentinel",
                  deepseek_base="http://fake.deepseek/v1",
                  openrouter_base="http://fake.openrouter/v1", **kw)


def box_deepseek_only(**kw):
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  deepseek_base="http://fake.deepseek/v1", **kw)


def box_openrouter_only(**kw):
    return wc.Box(kind="openclaw", openrouter_key="sk-fake-openrouter-sentinel",
                  openrouter_base="http://fake.openrouter/v1", **kw)


def box_none(**kw):
    return wc.Box(kind="openclaw", **kw)


def live(deepseek=None, openrouter=None):
    out = {}
    if deepseek is not None:
        out["deepseek"] = list(deepseek)
    if openrouter is not None:
        out["openrouter"] = list(openrouter)
    return out


class FakeRoom:
    """A pretend computer with plenty of usable memory."""

    def __init__(self, capacity=1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


def make_run(tmp_path, asked=("deck",), run_id="run-1"):
    path = tmp_path / "run"
    RunFolder.create(path, run=run_id, title="U29 test run", asked=list(asked))
    return path


def lane(units):
    """A lane module in the shape CONTRACT.md describes."""
    return types.SimpleNamespace(AFTER=(), units=lambda run_dir, asked: list(units))


def write_unit(name, lane_name="deck", kind="bulk", makes=None):
    """A unit that writes one file through given.writer and saves the answer."""
    makes = makes or f"copy/{name.split('/')[-1]}.json"

    def work(given):
        answer = given.writer.write("You write one slide.", f"Slide {name}")
        return given.save(answer.text)

    return Unit(name, lane_name, kind, makes, work)


def local_unit(name="plan/note", lane_name="plan", text="local work"):
    def work(given):
        return given.save(text)

    return Unit(name, lane_name, "local", f"{lane_name}/local.txt", work)


def start(runner):
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    return thread


def wait_for(check, timeout=15.0, every=0.01):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(every)


def ledger(run_dir):
    return read_lines(Path(run_dir) / "ledger.jsonl")


def events(run_dir, event=None, unit=None):
    return [line for line in ledger(run_dir)
            if event in (None, line.get("event")) and unit in (None, line.get("unit"))]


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
    last = {}
    for dec in decisions(run_dir):
        last[(dec.get("id"), dec.get("unit"))] = dec
    return [dec for dec in last.values() if dec.get("state") == "open"]


def unit_states(run_dir):
    data = json.loads((Path(run_dir) / "units.json").read_text(encoding="utf-8"))
    return {name: rec["state"] for name, rec in data["units"].items()}


def run_state(run_dir):
    return json.loads((Path(run_dir) / "RUN.json").read_text(encoding="utf-8"))["state"]
