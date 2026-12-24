"""U28b-AT37: a 100-slide run in claude-nine, on a computer whose safe width is 100 or more,
shows 100 prompt calls reaching the router within 10 seconds, and zero helper agents started for
prompt writing.

Every call here goes to a fake router. The fake holds each call open until 100 are in flight, so
a narrow run fails instead of quietly passing: the clock is the real one, the width comes from
providers.yaml, and no helper process is allowed to start.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner.doors import claude  # noqa: E402

ROUTER = "http://127.0.0.1:20128/v1"
BULK_MODEL = "ds/deepseek-flash"
SLIDES = 100


def test_at37_100_prompt_calls_reach_the_router_within_10_seconds_and_no_helper_agents(tmp_path, monkeypatch):
    run_dir = F.make_run(tmp_path, asked=("deck",))
    gate = F.RouterGate(want=SLIDES)
    client = claude.claude_nine_client(ROUTER, transport=gate,
                                       live_models={"router": list(F.ROUTER_LIVE)},
                                       counter_dir=tmp_path / "ctr")
    units = [F.prompt_unit(n) for n in range(1, SLIDES + 1)]
    runner = claude.build_runner(run_dir, client, modules=[F.lane(units)],
                                 safe_width=F.FakeRoom(1000), money=F.money())

    spawned = []

    def no_helper_agent(*args, **kwargs):
        spawned.append((args, kwargs))
        raise AssertionError("a helper agent was started for prompt writing")

    monkeypatch.setattr(subprocess, "Popen", no_helper_agent)

    begin = time.monotonic()
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    thread.join(timeout=45)
    assert not thread.is_alive(), "the 100-slide run did not finish"
    assert F.run_state(run_dir) == "done"

    assert gate.all_at is not None and len(gate.requests) == SLIDES
    elapsed = gate.all_at - begin
    assert elapsed <= 10.0, f"{SLIDES} prompt calls took {elapsed:.2f}s to reach the router"
    assert gate.most_active == SLIDES, "all 100 prompt calls were in flight at the router together"
    for request in gate.bodies:
        assert request["url"] == f"{ROUTER}/chat/completions"
        assert request["body"]["model"] == BULK_MODEL
        assert request["body"]["thinking"] == {"type": "enabled"}
        assert "reasoning_effort" in request["body"]
    assert spawned == [], "zero helper agents started for prompt writing"
    assert all(state == "done" for state in F.unit_states(run_dir).values())
    assert F.open_questions(run_dir) == []
    assert len(F.events(run_dir, "done")) == SLIDES
    assert "Prompts 100/100" in claude.progress_line(run_dir)
