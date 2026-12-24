"""U29-AT49 — writer order through the real runner (02 R49, P7): DeepSeek Direct first, OpenRouter
as the fallback; a box with no writer key opens slow_provider and the run is not dead."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import model_pick  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402


def _run(tmp_path, box, live_models, units, transport, *, counter="ctr", timeout=30.0):
    started = model_pick.start_ultra(box=box, live_models=live_models, transport=transport,
                                     counter_dir=tmp_path / counter)
    run_dir = H.make_run(tmp_path)
    runner = Runner(run_dir, modules=[H.lane(units)], writers=started.client,
                    provider_limit=started.client, safe_width=H.FakeRoom(100),
                    money=MoneyGuard(100.0))
    thread = H.start(runner)
    thread.join(timeout=timeout)
    assert not thread.is_alive(), "the run did not finish"
    return started, run_dir


def _slide_of(request, names):
    text = " ".join(str(message.get("content", "")) for message in request["body"]["messages"])
    for name in names:
        if name in text:
            return name
    return "?"


def test_at49_both_keys_every_first_try_bulk_call_goes_to_deepseek_direct(tmp_path):
    transport = H.FakeTransport()
    units = [H.write_unit(f"copy/slide-{n:03d}") for n in (1, 2, 3)]
    started, run_dir = _run(tmp_path, H.box_both(),
                            H.live(deepseek=list(H.DEEPSEEK_LIVE),
                                   openrouter=list(H.OPENROUTER_LIVE)),
                            units, transport)
    assert started.picks["bulk"].provider == "deepseek"
    assert H.unit_states(run_dir) == {unit.name: "done" for unit in units}
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request["url"] == "http://fake.deepseek/v1/chat/completions"
        assert request["body"]["model"] == "deepseek-flash"
    assert not any("fake.openrouter" in request["url"] for request in transport.requests)
    assert H.decisions(run_dir) == [] and not H.events(run_dir, "decision_opened")


def test_at49_openrouter_only_every_bulk_call_goes_to_openrouter_with_the_provider_block_and_no_question(tmp_path):
    transport = H.FakeTransport()
    units = [H.write_unit(f"copy/slide-{n:03d}") for n in (1, 2, 3)]
    started, run_dir = _run(tmp_path, H.box_openrouter_only(),
                            H.live(openrouter=list(H.OPENROUTER_LIVE)), units, transport)
    assert H.unit_states(run_dir) == {unit.name: "done" for unit in units}
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request["url"] == "http://fake.openrouter/v1/chat/completions"
        assert request["body"]["model"] == "deepseek/deepseek-v4.1-flash-1214"
        assert request["body"]["provider"] == {
            "sort": "throughput", "max_price": {"prompt": 0.30, "completion": 1.20}}
        assert request["body"]["reasoning"] == {"effort": "high"}
    assert H.decisions(run_dir) == [] and not H.events(run_dir, "decision_opened"), \
        "an OpenRouter-only box starts with no question"


def test_at49_both_keys_with_fake_deepseek_always_failing_ends_done_on_openrouter_at_rung_3(tmp_path):
    names = ("copy/slide-001", "copy/slide-002")

    def make_stream(n, request):
        if "fake.deepseek" in request["url"]:
            raise wc.ProviderStatus(500, detail="fake DeepSeek is down")
        return H.ListStream(H.answer_chunks(text="written by OpenRouter"))

    transport = H.FakeTransport(make_stream)
    units = [H.write_unit(name) for name in names]
    started, run_dir = _run(tmp_path, H.box_both(),
                            H.live(deepseek=list(H.DEEPSEEK_LIVE),
                                   openrouter=list(H.OPENROUTER_LIVE)),
                            units, transport, timeout=60.0)
    assert H.unit_states(run_dir) == {name: "done" for name in names}
    assert len(transport.requests) == 10, "each unit: 3 rung-1 tries + 1 repair + 1 next writer"

    for name in names:
        mine = [request for request in transport.requests if _slide_of(request, names) == name]
        assert len(mine) == 5
        for request in mine[:4]:
            assert "fake.deepseek" in request["url"]
            assert request["body"]["model"] == "deepseek-flash"
        assert "fake.openrouter" in mine[4]["url"], "the next writer is OpenRouter"
        assert mine[4]["body"]["model"] == "deepseek/deepseek-v4.1-flash-1214"
        assert mine[4]["body"]["provider"]["sort"] == "throughput"
        done = H.events(run_dir, "done", name)
        assert len(done) == 1 and done[0]["rung"] == 3
        assert [line["rung"] for line in H.events(run_dir, "failed", name)] == [1, 1, 1, 2]
        assert 3 in [line["rung"] for line in H.events(run_dir, "rung_up", name)]
    assert H.decisions(run_dir) == [] and not H.events(run_dir, "decision_opened")
    assert len(H.events(run_dir, "done")) == 2


def test_at49_no_writer_key_opens_slow_provider_and_the_run_is_not_dead(tmp_path):
    started = model_pick.start_ultra(box=H.box_none(), live_models={}, transport=H.FakeTransport(),
                                     counter_dir=tmp_path / "ctr")
    assert started.picks == {}
    assert started.decision is not None and started.decision["id"] == "slow_provider"
    assert started.decision["state"] == "open"
    assert started.decision["recommended"] == "A"
    assert started.decision["choices"][0]["label"] == "Keep going"
    assert started.decision["choices"][0]["recommended"]

    run_dir = H.make_run(tmp_path)
    units = [H.write_unit("copy/slide-001"), H.local_unit("plan/note", "plan", "still here")]
    runner = Runner(run_dir, modules=[H.lane(units)], writers=started.client,
                    provider_limit=started.client, safe_width=H.FakeRoom(100),
                    money=MoneyGuard(100.0))
    thread = H.start(runner)
    try:
        H.wait_for(lambda: H.unit_states(run_dir).get("plan/note") == "done"
                   and H.unit_states(run_dir).get("copy/slide-001") == "asking"
                   and H.open_questions(run_dir)
                   and H.run_state(run_dir) == "working_and_waiting_on_you")
        opened = [dec for dec in H.open_questions(run_dir) if dec.get("id") == "slow_provider"]
        assert opened and opened[-1]["unit"] == "copy/slide-001"
        assert any(line.get("id") == "slow_provider" for line in H.events(run_dir, "decision_opened"))
        assert H.run_state(run_dir) == "working_and_waiting_on_you"
        assert thread.is_alive(), "the run is not dead: it waits on slow_provider and keeps going"
        assert H.events(run_dir, "done", "plan/note"), "work that needs no writer still finishes"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
