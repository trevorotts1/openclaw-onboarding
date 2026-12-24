"""Fakes and a tiny ladder loop for the U8 writer client tests.

No network, no real key, no real home: every transport and clock here is a fake, and the writer
client is given a Box and a live model list directly. The tiny loop follows RUN/CONTRACT.md and
02 R3 just far enough to run U8's acceptance rows before U7's runner is folded into this tree:
write-first ledger lines through the real Ledger, rung 1 retries (2), repair (rung 2), next
writer (rung 3), strong writer (rung 4), then a `copy_fix` decision; a hold waits without using
a rung; a failed ask opens its decision.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Done, Given, Unit, run_once  # noqa: E402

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


def wait_for(check, timeout=15.0, every=0.01):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(every)


class PhaseGate:
    """First `first` streams wait on gate 1; later streams wait on gate 2."""

    def __init__(self, first=100):
        self.first = first
        self.lock = threading.Lock()
        self.started = 0
        self.g1 = threading.Event()
        self.g2 = threading.Event()

    def wait(self, timeout=None):
        with self.lock:
            n = self.started
            self.started += 1
        (self.g1 if n < self.first else self.g2).wait(timeout if timeout is not None else 30)


class FakeClock:
    """A clock that only moves when someone sleeps. Thread-safe for the single-thread stall tests."""

    def __init__(self, start=1000.0):
        self.t = float(start)
        self._lock = threading.Lock()

    def now(self):
        with self._lock:
            return self.t

    def sleep(self, seconds):
        with self._lock:
            self.t += float(seconds)


class ListStream(wc.Stream):
    """A stream that hands back the chunks in a list, then ends. close() marks it cancelled."""

    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        self.closed = True


class ScriptedStream(wc.Stream):
    """Chunks arriving on the test FakeClock: events = [(seconds after open, chunk or _END)]."""

    def __init__(self, events, clock: FakeClock):
        self.events = list(events)
        self.clock = clock
        self.start = clock.now()
        self.i = 0
        self.closed = False

    def read(self, timeout):
        now = self.clock.now()
        if self.i >= len(self.events):
            self.clock.sleep(timeout)
            return None
        due, chunk = self.events[self.i]
        due_t = self.start + float(due)
        if due_t - now > timeout:
            self.clock.sleep(timeout)
            return None
        if due_t > now:
            self.clock.sleep(due_t - now)
        self.i += 1
        return chunk

    def close(self):
        self.closed = True


class GateStream(wc.Stream):
    """A stream that stays open (in flight) until the gate is set, then sends the answer."""

    def __init__(self, gate: threading.Event, text="answer"):
        self.gate, self.text = gate, text
        self.steps = 0
        self.closed = False

    def read(self, timeout):
        self.steps += 1
        if self.steps == 1:
            self.gate.wait(30)
            return {"choices": [{"delta": {"content": self.text}, "finish_reason": "stop"}]}
        return wc._END

    def close(self):
        self.closed = True


class TrackedStream(wc.Stream):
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
            self.transport._release_active()
            self.inner.close()


class FakeTransport:
    """Records every request body and counts how many calls are in flight at the provider.

    make_stream(n, request) returns a Stream or raises writer_client.ProviderStatus.
    """

    def __init__(self, make_stream):
        self.make_stream = make_stream
        self.requests = []
        self.statuses = []
        self.active = 0
        self.most_active = 0
        self.lock = threading.Lock()

    def open(self, request, timeout=None):
        with self.lock:
            self.requests.append(request)
            n = len(self.requests)
        with self.lock:
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            inner = self.make_stream(n, request)
        except BaseException as exc:
            with self.lock:
                self.statuses.append(exc)
            self._release_active()
            raise
        return TrackedStream(self, inner)

    def _release_active(self):
        with self.lock:
            self.active = max(0, self.active - 1)


def answer_chunks(thought=None, text="the answer", finish="stop"):
    out = []
    if thought is not None:
        out.append({"choices": [{"delta": {"reasoning_content": thought}}]})
    delta = {"content": text} if text else {}
    out.append({"choices": [{"delta": delta, "finish_reason": finish}]})
    return out


def answering_transport(thought=None, text="the answer"):
    """A transport that answers every request cleanly, recording the bodies."""
    return FakeTransport(lambda n, request: ListStream(answer_chunks(thought=thought, text=text)))


def box_both(**kw):
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  openrouter_key="sk-fake-openrouter-sentinel",
                  deepseek_base="http://fake.deepseek/v1", openrouter_base="http://fake.openrouter/v1", **kw)


def box_deepseek_only(**kw):
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  deepseek_base="http://fake.deepseek/v1", **kw)


def box_openrouter_only(**kw):
    return wc.Box(kind="openclaw", openrouter_key="sk-fake-openrouter-sentinel",
                  openrouter_base="http://fake.openrouter/v1", **kw)


def box_ollama(ollama_model="deepseek-v4.1-flash", **kw):
    return wc.Box(kind="openclaw", ollama_key="sk-fake-ollama-sentinel",
                  ollama_base="http://fake.ollama", ollama_model=ollama_model, **kw)


def box_router(router_base="http://127.0.0.1:20128/v1", **kw):
    return wc.Box(kind="claude-nine", router_base=router_base, **kw)


def live_all():
    return {"deepseek": list(DEEPSEEK_LIVE), "openrouter": list(OPENROUTER_LIVE),
            "router": list(ROUTER_LIVE)}


def make_client(box, transport=None, **kwargs):
    kwargs.setdefault("live_models", live_all())
    kwargs.setdefault("transport", transport or answering_transport())
    return wc.WriterClient(box=box, **kwargs)


def write_unit(name, lane="deck", kind="bulk", makes=None, needs=()):
    """A unit that writes one file through given.writer and saves the answer."""
    makes = makes or f"{kind}/{name.split('/')[-1]}.txt"
    if kind == "bulk" and "/" in name and name.split("/")[0] == "copy":
        makes = f"copy/{name.split('/')[-1]}.json"
    if kind == "strong":
        makes = "plan/outline.txt"

    def work(given):
        answer = given.writer.write("You write one slide.", f"Slide {name}")
        return given.save(answer.text)

    return Unit(name, lane, kind, makes, work, needs=tuple(needs))


def local_unit(name="plan/note", lane="plan", text="local work"):
    def work(given):
        return given.save(text)
    return Unit(name, lane, "local", f"{lane}/local.txt", work)


class RunOutcome:
    def __init__(self, run_dir, states, ledger, decisions):
        self.run_dir = run_dir
        self.states = states
        self.ledger = ledger
        self.decisions = decisions

    def events(self, event=None, unit=None):
        return [line for line in self.ledger
                if event in (None, line.get("event")) and unit in (None, line.get("unit"))]


def _json_lines(path: Path):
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


def _open_decision(folder, unit, decision_id, reason, rung):
    from runner.ledger import now
    record = {
        "id": decision_id, "unit": unit.name, "run": "run-1", "state": "open",
        "opened_at": now().isoformat(timespec="seconds"), "question": reason,
        "choices": [{"key": "A", "label": "Try again", "recommended": True},
                    {"key": "B", "label": "Tell me what to change"}],
        "recommended": "A", "auto_pick_after_seconds": 900, "person_only": False,
        "allow_typed_answer": True, "blocks": [unit.name], "answer": None,
        "answered_at": None, "answered_by": None, "answered_from": None,
    }
    with open(folder.path / "decisions.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
        fh.flush()
    folder.ledger.send("decision_opened", unit.lane, unit.name, rung=rung, id=decision_id,
                       question=reason).result()


def _given(folder, unit, client, rung):
    def write_line(line):
        fields = {k: v for k, v in line.items() if k not in ("lane", "unit", "event", "rung")}
        return folder.ledger.send(line["event"], line.get("lane", unit.lane),
                                  line.get("unit", unit.name), rung=line.get("rung", rung), **fields).result()

    return Given(unit=unit, run_dir=folder.path, inputs={}, writer=client.writer_for(unit, rung),
                 write_line=write_line, run_program=lambda argv: None, alive=lambda: None,
                 overdue=lambda: False, rung=rung)


def _worker(folder, unit, client, states, lock, errors):
    try:
        rung, calls_at_rung = 1, 0
        while True:
            with lock:
                states[unit.name] = "started"
            given = _given(folder, unit, client, rung)
            result = run_once(given)
            if isinstance(result, Done):
                folder.ledger.send("done", unit.lane, unit.name, rung=rung, file=result.file,
                                   credits=result.credits, dollars=result.dollars).result()
                with lock:
                    states[unit.name] = "done"
                return
            failed = result
            if failed.hold:
                fields = {"provider": failed.hold}
                if failed.tag:
                    fields["tag"] = failed.tag
                if failed.wait_seconds is not None:
                    fields["wait_seconds"] = failed.wait_seconds
                folder.ledger.send("provider_slow_down", unit.lane, unit.name, rung=rung, **fields).result()
                folder.ledger.send("ready", unit.lane, unit.name, rung=rung,
                                   reason="waiting for the service to come back").result()
                continue
            fields = {"reason": failed.reason, "credits": failed.credits, "dollars": failed.dollars}
            if failed.tag:
                fields["tag"] = failed.tag
            if failed.ask:
                fields["ask"] = failed.ask
            folder.ledger.send("failed", unit.lane, unit.name, rung=rung, **fields).result()
            if failed.ask:
                _open_decision(folder, unit, failed.ask, failed.reason, rung)
                with lock:
                    states[unit.name] = "asking"
                return
            calls_at_rung += 1
            if rung == 1 and calls_at_rung < 3:
                continue
            if rung == 1:
                rung, calls_at_rung = 2, 0
            elif rung == 2:
                rung, calls_at_rung = 3, 0
            elif rung == 3:
                rung, calls_at_rung = 4, 0
            else:
                _open_decision(folder, unit, "copy_fix", failed.reason, rung)
                with lock:
                    states[unit.name] = "asking"
                return
            folder.ledger.send("rung_up", unit.lane, unit.name, rung=rung,
                               reason="trying the next way").result()
    except BaseException as exc:  # noqa: BLE001
        with lock:
            errors.append((unit.name, repr(exc)))


def run_units(run_dir, units, client, asked=("deck",), timeout=60.0):
    """Run units through the real Ledger and RunFolder with a tiny ladder loop."""
    run_dir = Path(run_dir)
    units = list(units)
    if not (run_dir / "RUN.json").exists():
        RunFolder.create(run_dir, run="run-1", title="Test run", asked=list(asked))
    states = {u.name: "waiting" for u in units}
    lock = threading.Lock()
    errors = []
    with RunFolder(run_dir) as folder:
        folder.resume([(u.lane, u.name) for u in units])
        client.sink = folder.ledger.send
        threads = []
        for unit in units:
            thread = threading.Thread(target=_worker, args=(folder, unit, client, states, lock, errors),
                                      daemon=True)
            threads.append(thread)
            thread.start()
        deadline = time.monotonic() + timeout
        while any(t.is_alive() for t in threads):
            folder.tick(wait_s=0.02)
            if time.monotonic() > deadline:
                break
        for thread in threads:
            thread.join(timeout=2)
        folder.tick()
        lines = read_lines(run_dir / "ledger.jsonl")
        decisions = _json_lines(run_dir / "decisions.jsonl")
        if errors:
            raise AssertionError(errors)
        return RunOutcome(run_dir, states, lines, decisions)
