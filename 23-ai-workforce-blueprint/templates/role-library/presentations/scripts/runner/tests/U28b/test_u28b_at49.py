"""U28b-AT49: writer order at this door - DeepSeek Direct first, OpenRouter as the fallback (R49, P7).

The claude-nine router is asked for a `ds/` DeepSeek Direct id first and an OpenRouter id second;
a plain Claude Code box with both keys sends first tries to DeepSeek Direct, an OpenRouter-only
box carries the provider block and starts with no question, a failing DeepSeek ends every unit on
OpenRouter at rung 3, and a box with no writer key opens `slow_provider` without dying.
Fakes only; every key and address here is a fake sentinel.
"""
from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.doors import claude  # noqa: E402

ROUTER = "http://127.0.0.1:20128/v1"
DS_MODEL = "deepseek-flash"
OR_FLASH = "deepseek/deepseek-v4.1-flash-1214"
PROVIDER_BLOCK = {"sort": "throughput", "max_price": {"prompt": 0.30, "completion": 1.20}}

BOTH_ENV = {
    "DEEPSEEK_API_KEY": "fake-deepseek-key-value",
    "OPENROUTER_API_KEY": "fake-openrouter-key-value",
    "DEEPSEEK_BASE_URL": "http://fake.deepseek/v1",
    "OPENROUTER_BASE_URL": "http://fake.openrouter/v1",
}
OR_ONLY_ENV = {
    "OPENROUTER_API_KEY": "fake-openrouter-key-value",
    "OPENROUTER_BASE_URL": "http://fake.openrouter/v1",
}


def _claude_code(tmp_path, env, transport):
    return claude.claude_code_client(
        env=env, openclaw_path=tmp_path / "missing.json", claude_settings_path=tmp_path / "missing.json",
        transport=transport, live_models=dict(F.ALL_LIVE), counter_dir=tmp_path / "ctr")


def _run(run_dir, client, units, safe=F.FakeRoom(200)):
    runner = claude.build_runner(run_dir, client, modules=[F.lane(units)], safe_width=safe, money=F.money())
    summary = runner.run()
    assert summary["state"] == "done" and F.run_state(run_dir) == "done"
    return summary


def test_at49_router_report_confirms_the_ds_rule_and_the_strong_writer_id():
    report = claude.router_report(ROUTER, live_models=F.ROUTER_LIVE)
    assert report["bulk_id"] == "ds/deepseek-flash"
    assert report["next_id"] == OR_FLASH
    assert report["strong_id"] == "opus-chain"
    assert report["checker_id"] == "google/gemini-2.5-flash"
    assert report["ds_ids_on_list"] is True and report["ds_rule_holds"] is True
    assert report["strong_chain_on_list"] is True and report["strong_on_list"] is True
    assert report["strong_rule_holds"] is True

    # Without a strong chain id on the list the strong writer is the first Claude Sonnet/Opus id.
    no_chain = [mid for mid in F.ROUTER_LIVE if mid != "opus-chain"]
    fallback = claude.router_report(ROUTER, live_models=no_chain)
    assert fallback["strong_id"] == "anthropic/claude-sonnet-4"
    assert fallback["strong_chain_on_list"] is False and fallback["strong_on_list"] is True
    assert fallback["strong_rule_holds"] is True

    # With no ds/ id on the list, the chain id stands in only because no ds/ id exists.
    no_ds = ["deepseek-chain", "opus-chain", "anthropic/claude-sonnet-4", "google/gemini-2.5-flash"]
    chain = claude.router_report(ROUTER, live_models=no_ds)
    assert chain["bulk_id"] == "deepseek-chain"
    assert chain["ds_ids_on_list"] is False and chain["ds_rule_holds"] is False


def test_at49_read_live_list_asks_the_router_models_endpoint_and_the_report_uses_it():
    seen = {}

    def fake_fetch(url):
        seen["url"] = url
        return {"data": [{"id": mid} for mid in F.ROUTER_LIVE]}

    ids = claude.read_live_router_ids(ROUTER + "/", fetch=fake_fetch)
    assert seen["url"] == f"{ROUTER}/models"
    assert ids == F.ROUTER_LIVE
    report = claude.router_report(ROUTER, fetch=fake_fetch)
    assert report["bulk_id"] == "ds/deepseek-flash" and report["strong_id"] == "opus-chain"
    assert report["ds_rule_holds"] is True and report["strong_rule_holds"] is True


def test_at49_claude_nine_both_routes_on_the_router_use_ds_first_and_confirm_on_the_live_list(tmp_path):
    run_dir = F.make_run(tmp_path)
    transport = F.FakeTransport()
    client = claude.claude_nine_client(ROUTER, transport=transport,
                                       live_models={"router": list(F.ROUTER_LIVE)},
                                       counter_dir=tmp_path / "ctr")
    assert client.box.kind == "claude-nine"
    assert client.box.deepseek_key == "" and client.box.openrouter_key == "", "no key is read"
    _run(run_dir, client, [F.copy_unit(1), F.copy_unit(2)])
    assert len(transport.requests) == 2
    for request in transport.requests:
        assert request["url"] == f"{ROUTER}/chat/completions"
        assert request["body"]["model"] == "ds/deepseek-flash"
        assert request["body"]["thinking"] == {"type": "enabled"}
        assert request["body"]["reasoning_effort"] == "high"
        assert "provider" not in request["body"], "a DeepSeek Direct call carries no OpenRouter block"
    assert F.decisions(run_dir) == [] and not F.events(run_dir, "decision_opened")


def test_at49_claude_nine_router_with_only_openrouter_ids_carries_the_provider_block_and_no_question(tmp_path):
    report = claude.router_report(ROUTER, live_models=F.ROUTER_LIVE_NO_DS)
    assert report["ds_ids_on_list"] is False and report["ds_rule_holds"] is False
    assert report["bulk_id"] == OR_FLASH

    run_dir = F.make_run(tmp_path)
    transport = F.FakeTransport()
    client = claude.claude_nine_client(ROUTER, transport=transport,
                                       live_models={"router": list(F.ROUTER_LIVE_NO_DS)},
                                       counter_dir=tmp_path / "ctr")
    _run(run_dir, client, [F.copy_unit(1), F.copy_unit(2)])
    assert len(transport.requests) == 2
    for request in transport.requests:
        assert request["url"] == f"{ROUTER}/chat/completions"
        assert request["body"]["model"] == OR_FLASH
        assert request["body"]["provider"] == PROVIDER_BLOCK
        assert request["body"]["reasoning"] == {"effort": "high"}
    assert F.decisions(run_dir) == [] and not F.events(run_dir, "decision_opened"), \
        "an OpenRouter-only router starts with no question"


def test_at49_plain_claude_code_with_both_keys_goes_to_deepseek_direct(tmp_path):
    run_dir = F.make_run(tmp_path)
    transport = F.FakeTransport()
    client = _claude_code(tmp_path, BOTH_ENV, transport)
    assert client.box.kind == "claude-code" and wc.box_row(client.box) == "both"
    _run(run_dir, client, [F.copy_unit(1), F.copy_unit(2), F.copy_unit(3)])
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request["url"] == "http://fake.deepseek/v1/chat/completions"
        assert request["body"]["model"] == DS_MODEL
    assert not any("fake.openrouter" in request["url"] for request in transport.requests)
    assert F.decisions(run_dir) == []


def test_at49_plain_claude_code_with_only_openrouter_key_carries_the_provider_block_and_no_question(tmp_path):
    run_dir = F.make_run(tmp_path)
    transport = F.FakeTransport()
    client = _claude_code(tmp_path, OR_ONLY_ENV, transport)
    assert wc.box_row(client.box) == "openrouter-only"
    _run(run_dir, client, [F.copy_unit(1), F.copy_unit(2)])
    assert len(transport.requests) == 2
    for request in transport.requests:
        assert request["url"] == "http://fake.openrouter/v1/chat/completions"
        assert request["body"]["model"] == OR_FLASH
        assert request["body"]["provider"] == PROVIDER_BLOCK
    assert F.decisions(run_dir) == [] and not F.events(run_dir, "decision_opened")


def test_at49_both_keys_with_a_failing_deepseek_every_unit_ends_done_on_openrouter_at_rung_3(tmp_path):
    run_dir = F.make_run(tmp_path)

    def make_stream(n, request):
        if "fake.deepseek" in request["url"]:
            raise wc.ProviderStatus(500, detail="fake DeepSeek is down")
        return F.ListStream(F.answer_chunks(text="written by OpenRouter"))

    transport = F.FakeTransport(make_stream)
    client = _claude_code(tmp_path, BOTH_ENV, transport)
    _run(run_dir, client, [F.copy_unit(1), F.copy_unit(2)])

    for n in (1, 2):
        name = f"copy/slide-{n:03d}"
        mine = [request for request in transport.requests if name in json.dumps(request["body"])]
        assert len(mine) == 5, f"{name}: 3 first tries + 1 repair on DeepSeek, then 1 on OpenRouter"
        for request in mine[:4]:
            assert "fake.deepseek" in request["url"] and request["body"]["model"] == DS_MODEL
        assert "fake.openrouter" in mine[4]["url"]
        assert mine[4]["body"]["model"] == OR_FLASH
        assert mine[4]["body"]["provider"] == PROVIDER_BLOCK
        done = F.events(run_dir, "done", name)
        assert len(done) == 1 and done[0]["rung"] == 3
        assert 3 in [line["rung"] for line in F.events(run_dir, "rung_up", name)]
        assert [line["rung"] for line in F.events(run_dir, "failed", name)] == [1, 1, 1, 2]
    assert F.open_questions(run_dir) == []
    assert not F.events(run_dir, "decision_opened")


def test_at49_no_writer_key_opens_slow_provider_and_the_run_is_not_dead(tmp_path):
    run_dir = F.make_run(tmp_path, asked=("deck", "plan"))
    client = _claude_code(tmp_path, {}, F.FakeTransport())
    assert wc.box_row(client.box) == "none" and client.picks() == {}

    sent = []
    opened = claude.open_slow_provider(run_dir, client, base_url="https://deck.example.test",
                                       notify=sent.append)
    assert opened is not None
    record = opened.decision
    assert record["id"] == "slow_provider" and record["unit"] == "run" and record["state"] == "open"
    assert record["blocks"] == []
    assert record["choices"][0]["label"] == "Keep going" and record["choices"][0]["recommended"] is True
    assert [choice["label"] for choice in record["choices"][1:]] == \
        ["Add a DeepSeek key (best)", "Add an OpenRouter key"]
    assert len(sent) == 1 and sent[0].startswith("Your deck needs you. Tap to answer.")
    assert "/d/" in sent[0]
    assert claude.open_slow_provider(run_dir, client) is None, "already open: one question only"

    runner = claude.build_runner(run_dir, client,
                                 modules=[F.lane([F.copy_unit(1),
                                                  F.local_unit("plan/note", "plan", "local work goes on")])],
                                 safe_width=F.FakeRoom(100), money=F.money())
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        F.wait_for(lambda: F.unit_states(run_dir).get("plan/note") == "done"
                   and F.unit_states(run_dir).get("copy/slide-001") == "asking")
        assert thread.is_alive(), "the run is not dead"
        assert F.run_state(run_dir) == "working_and_waiting_on_you"
        open_now = F.open_questions(run_dir)
        assert {"slow_provider"} == {item["id"] for item in open_now}
        assert any(item["unit"] == "copy/slide-001" for item in open_now)
        assert any(item["unit"] == "run" for item in open_now)
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
