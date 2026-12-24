"""W1-D1: the runner gives the writer client the ledger's send function.

A real WriterClient (fake transport, fake box) handed to Runner as writers= must have its
`submitting` and `thinking_used_all_room` lines land in ledger.jsonl, not only in the client's
memory list. CONTRACT.md lines 118-120.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from helpers import FakeRoom, events, lane, make_run, run_state  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402


class _Stream(wc.Stream):
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END


class _Transport:
    """First call comes back empty (thinking used all the room); the retry answers."""

    def __init__(self):
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        if self.calls == 1:
            return _Stream([{"choices": [{"delta": {}, "finish_reason": "stop"}]}])
        return _Stream([{"choices": [{"delta": {"content": "hello slide one"},
                                       "finish_reason": "stop"}]}])


def test_runner_attaches_ledger_sink_to_a_real_writer_client(tmp_path):
    run_dir = make_run(tmp_path, asked=("deck",))
    client = wc.WriterClient(
        box=wc.Box(kind="openclaw", deepseek_key="fake-test-key",
                   deepseek_base="http://127.0.0.1:9/v1"),
        live_models={"deepseek": ["fake-flash-1", "fake-pro-1"]},
        transport=_Transport(), counter_dir=str(tmp_path / "counter"))
    assert client.sink is None  # the runner, not the test harness, must attach it

    def work(given):
        return given.save(given.writer.write("You write one slide.", "Slide one").text)

    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", work)
    runner = Runner(run_dir, modules=[lane([unit])], writers=client, provider_limit=client,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0))
    summary = runner.run()
    assert summary["state"] == "done" and run_state(run_dir) == "done"
    assert (run_dir / "copy" / "slide-001.json").read_text() == "hello slide one"

    submitting = events(run_dir, "submitting", "copy/slide-001")
    assert submitting, "the writer's submitting line never reached the ledger"
    assert all(line.get("tag") and line.get("model") == "fake-flash-1" for line in submitting)
    thinking = events(run_dir, "thinking_used_all_room", "copy/slide-001")
    assert thinking and thinking[0].get("level"), "thinking_used_all_room never reached the ledger"
    assert len(events(run_dir, "done", "copy/slide-001")) == 1
    # The in-memory list is not the record: the lines above came from ledger.jsonl on disk.
    assert events(run_dir, "started", "copy/slide-001")
