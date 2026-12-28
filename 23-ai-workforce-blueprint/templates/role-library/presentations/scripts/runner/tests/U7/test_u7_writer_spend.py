"""U7 money guard: the writer client's own paid calls count in the run's MoneyGuard (R7).

The writer client is the one that pays the writing models (CONTRACT.md: "The writer client
counts its own"), so one streamed call whose usage carries 100k prompt and 50k completion
tokens must land its dollar cost in the guard, and past the 1.5x line the over_budget
question opens. Offline: fake transport, no network, no paid call.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from helpers import FakeRoom, lane, make_run, open_questions, start, wait_for  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

USAGE = {"prompt_tokens": 100_000, "completion_tokens": 50_000}


class _Stream(wc.Stream):
    def __init__(self, chunks):
        self.chunks = list(chunks)

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END


class _Transport:
    def __init__(self):
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return _Stream([
            {"choices": [{"delta": {"content": "hello slide one"}, "finish_reason": None}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": USAGE},
        ])


def test_writer_token_spend_counts_in_the_money_guard_and_passes_the_line(tmp_path):
    run_dir = make_run(tmp_path, asked=("deck",))
    transport = _Transport()
    client = wc.WriterClient(
        box=wc.Box(kind="openclaw", deepseek_key="fake-test-key",
                   deepseek_base="http://127.0.0.1:9/v1"),
        live_models={"deepseek": ["fake-flash-1", "fake-pro-1"]},
        transport=transport, counter_dir=str(tmp_path / "counter"))
    guard = MoneyGuard(0.05)  # 1.5x line is 0.075; the one call below costs 0.09 at the ceiling
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("You write one slide.", "Slide one").text))
    runner = Runner(run_dir, modules=[lane([unit])], writers=client, provider_limit=client,
                    safe_width=FakeRoom(100), money=guard, tick_seconds=0.01, idle_seconds=0.05)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1, timeout=15)
        question = open_questions(run_dir)[0]
        assert question["id"] == "over_budget"
        # 100,000 x $0.30/M + 50,000 x $1.20/M = 0.03 + 0.06
        assert abs(guard.spend - 0.09) < 1e-9, guard.spend
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert transport.requests[0]["body"]["stream_options"] == {"include_usage": True}
