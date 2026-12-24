"""U8-AT49 — writer order: DeepSeek Direct first, OpenRouter as the fallback (02 R49, P7)."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402


def _slide(body):
    text = " ".join(str(part.get("text", "")) if isinstance(part, dict) else str(part)
                    for msg in body.get("messages", []) for part in (
                        [msg.get("content")] if isinstance(msg.get("content"), list) else [msg.get("content")]))
    for name in ("copy/slide-001", "copy/slide-002", "copy/slide-003"):
        if name in text:
            return name
    return "?"


def test_at49_both_keys_every_first_try_bulk_call_goes_to_deepseek_direct(tmp_path):
    transport = H.answering_transport()
    client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr")
    units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
             for n in (1, 2, 3)]
    outcome = H.run_units(tmp_path / "run", units, client)
    assert outcome.states == {u.name: "done" for u in units}
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request["url"] == "http://fake.deepseek/v1/chat/completions", request["url"]
        assert request["body"]["model"] == "deepseek-flash"
    assert not any("fake.openrouter" in r["url"] for r in transport.requests)
    assert outcome.decisions == [] and not outcome.events("decision_opened")


def test_at49_openrouter_only_every_bulk_call_carries_the_provider_block_and_no_question(tmp_path):
    transport = H.answering_transport()
    client = H.make_client(H.box_openrouter_only(), transport=transport,
                           live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                           counter_dir=tmp_path / "ctr")
    units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
             for n in (1, 2, 3)]
    outcome = H.run_units(tmp_path / "run", units, client)
    assert outcome.states == {u.name: "done" for u in units}
    assert len(transport.requests) == 3
    for request in transport.requests:
        assert request["url"] == "http://fake.openrouter/v1/chat/completions"
        assert request["body"]["model"] == "deepseek/deepseek-v4.1-flash-1214"
        assert request["body"]["provider"] == {
            "sort": "throughput", "max_price": {"prompt": 0.30, "completion": 1.20}}
        assert request["body"]["reasoning"] == {"effort": "high"}
    assert outcome.decisions == [] and not outcome.events("decision_opened"), \
        "an OpenRouter-only box starts with no question"


def test_at49_both_keys_deepseek_always_fails_then_every_unit_ends_done_on_openrouter_at_rung_3(tmp_path):
    def make_stream(n, request):
        if "fake.deepseek" in request["url"]:
            raise wc.ProviderStatus(500, detail="fake DeepSeek is down")
        return H.ListStream(H.answer_chunks(text="written by OpenRouter"))

    transport = H.FakeTransport(make_stream)
    client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr")
    units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
             for n in (1, 2)]
    outcome = H.run_units(tmp_path / "run", units, client)
    assert outcome.states == {u.name: "done" for u in units}

    for name in ("copy/slide-001", "copy/slide-002"):
        mine = [r for r in transport.requests if _slide(r["body"]) == name]
        assert len(mine) == 5, f"{name}: 3 rung-1 tries + 1 repair + 1 next writer"
        for request in mine[:4]:
            assert "fake.deepseek" in request["url"]
            assert request["body"]["model"] == "deepseek-flash"
        assert "fake.openrouter" in mine[4]["url"], "the next writer is OpenRouter"
        assert mine[4]["body"]["model"] == "deepseek/deepseek-v4.1-flash-1214"
        assert mine[4]["body"]["provider"]["sort"] == "throughput"
        done = outcome.events("done", name)
        assert len(done) == 1 and done[0]["rung"] == 3
        ups = [line["rung"] for line in outcome.events("rung_up", name)]
        assert 3 in ups
        failed = outcome.events("failed", name)
        assert [line["rung"] for line in failed] == [1, 1, 1, 2], "rung 3 worked at once"
    assert outcome.decisions == [] and not outcome.events("decision_opened")
    assert len(outcome.events("done")) == 2


def test_at49_no_writer_key_opens_slow_provider_and_the_run_is_not_dead(tmp_path):
    client = H.make_client(wc.Box(kind="openclaw"), counter_dir=tmp_path / "ctr")
    assert client.picks() == {}
    bulk = H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json")
    other = H.local_unit("plan/note", "plan", "still here")
    outcome = H.run_units(tmp_path / "run", [bulk, other], client)
    assert outcome.states["plan/note"] == "done", "work that needs no writer keeps going"
    assert outcome.states["copy/slide-001"] == "asking"
    opened = [d for d in outcome.decisions if d.get("id") == "slow_provider"]
    assert opened and opened[-1]["state"] == "open" and opened[-1]["unit"] == "copy/slide-001"
    events = outcome.events("decision_opened")
    assert any(e.get("id") == "slow_provider" for e in events)
    assert outcome.events("done", "plan/note")
    helper = client.slow_provider_decision(run="run-1")
    assert helper["id"] == "slow_provider"
    assert helper["recommended"] == "A"
    assert helper["choices"][0]["label"] == "Keep going" and helper["choices"][0]["recommended"]
    assert "Add a DeepSeek key (best) or an OpenRouter key" in helper["question"]


def test_at49_detect_box_reads_openclaw_json_and_claude_nine(tmp_path):
    """02 R49: OpenClaw reads openclaw.json models.providers; claude-nine reads the router address only."""
    openclaw = tmp_path / "openclaw.json"
    openclaw.write_text(json.dumps({"models": {"providers": {
        "deepseek": {"apiKey": "sk-box-ds", "baseUrl": "http://box.ds/v1"},
        "openrouter": {"apiKey": "sk-box-or", "baseUrl": "http://box.or/v1"},
        "ollama": {"apiKey": "${OLLAMA_CLOUD_API_KEY}", "baseUrl": "https://ollama.com"},
    }}}), encoding="utf-8")
    box = wc.detect_box(env={}, openclaw_path=openclaw, claude_settings_path=tmp_path / "none.json")
    assert box.kind == "openclaw"
    assert box.deepseek_key == "sk-box-ds" and box.openrouter_key == "sk-box-or"
    assert box.deepseek_base == "http://box.ds/v1" and box.openrouter_base == "http://box.or/v1"
    assert box.ollama_key == "", "an env-name placeholder in apiKey is not a key"
    assert wc.box_row(box) == "both"

    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://127.0.0.1:20128/v1"}}),
                        encoding="utf-8")
    nine = wc.detect_box(env={}, host="claude-nine", openclaw_path=openclaw,
                         claude_settings_path=settings)
    assert nine.kind == "claude-nine"
    assert nine.router_base == "http://127.0.0.1:20128/v1"
    assert nine.deepseek_key == "" and nine.openrouter_key == "", "claude-nine reads no key"

    code = wc.detect_box(env={"DEEPSEEK_API_KEY": "sk-env-ds"}, host="claude-code",
                         openclaw_path=tmp_path / "missing.json",
                         claude_settings_path=tmp_path / "missing.json")
    assert code.kind == "claude-code" and code.deepseek_key == "sk-env-ds"
    assert wc.box_row(code) == "deepseek-only"
