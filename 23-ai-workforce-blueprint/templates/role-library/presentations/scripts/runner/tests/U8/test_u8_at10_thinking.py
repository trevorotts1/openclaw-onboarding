"""U8-AT10 — thinking stays ON for every writing, planning and checking call.

Fake providers only. Every request body is captured and checked against the 02 R10 table;
the empty-answer guard is run through the real Ledger and RunFolder (harness.py).
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402


def _walk(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def _thinking_off_fields(bodies):
    """Every forbidden thinking-off marker in the captured request bodies."""
    hits = []
    for body in bodies:
        for node in _walk(body):
            if node.get("type") == "disabled":
                hits.append(("disabled", node))
            effort = node.get("effort")
            if isinstance(effort, str) and effort.lower() in ("none", "exclude"):
                hits.append(("effort", node))
            if node.get("think") is False:
                hits.append(("think false", node))
            if isinstance(node.get("reasoning"), dict):
                if node["reasoning"].get("exclude") is True:
                    hits.append(("exclude", node))
    return hits


def test_at10_every_writing_planning_checking_request_carries_thinking_on(tmp_path):
    transport = H.answering_transport()
    client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr",
                           u2_results_path=tmp_path / "no-u2.json")
    units = [
        H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json"),
        H.write_unit("plan/outline", "plan", "strong", "plan/outline.json"),
        H.write_unit("copy_check/slide-001", "deck", "check", "checks/copy-slide-001.json"),
    ]
    outcome = H.run_units(tmp_path / "run", units, client, asked=("deck", "plan"))
    assert outcome.states == {u.name: "done" for u in units}
    assert len(outcome.events("done")) == 3
    assert len(transport.requests) == 3

    settings = client.settings
    room = settings.output_room_tokens
    assert room > 0
    by_kind = {}
    for request in transport.requests:
        body = request["body"]
        model = body["model"]
        if request["url"].startswith("http://fake.deepseek"):
            by_kind.setdefault("deepseek", []).append((request, body))
        elif request["url"].startswith("http://fake.openrouter"):
            by_kind.setdefault("openrouter", []).append((request, body))

    deepseek_bodies = [b for _, b in by_kind["deepseek"]]
    assert len(deepseek_bodies) == 2  # bulk + strong
    for body in deepseek_bodies:
        assert body["thinking"] == {"type": "enabled"}, body
        assert body["reasoning_effort"] in ("low", "high", "max")
        assert body["stream"] is True
        assert body["max_tokens"] >= room
    bulk = next(b for r, b in by_kind["deepseek"] if r["body"]["model"] == client.picks()["bulk"].model)
    strong = next(b for r, b in by_kind["deepseek"] if r["body"]["model"] == client.picks()["strong"].model)
    assert bulk["reasoning_effort"] == "high" and bulk["reasoning_effort"] != "max"
    assert strong["reasoning_effort"] == "high"

    [or_request] = [r for r, _ in by_kind["openrouter"]]
    or_body = or_request["body"]
    assert or_body["model"] == client.picks()["checker"].model
    assert or_body["reasoning"] == {"effort": "low"}, "a checker thinks on at low"
    assert or_body["stream"] is True and or_body["max_tokens"] >= room
    yaml_block = wc.load_providers(client.providers_path)["openrouter"]
    assert or_body["provider"] == {
        "sort": yaml_block["provider_sort"],
        "max_price": {"prompt": yaml_block["max_price_prompt"],
                      "completion": yaml_block["max_price_completion"]},
    }
    assert or_body["provider"]["sort"] == "throughput"
    assert or_body["provider"]["max_price"] == {"prompt": 0.30, "completion": 1.20}

    bodies = [r["body"] for r in transport.requests]
    assert _thinking_off_fields(bodies) == [], "no request may turn thinking off"
    for body in bodies:
        text = json.dumps(body).lower()
        assert "disabled" not in text

    # No key value appears in the ledger or in the writer's events.
    blob = json.dumps(outcome.ledger) + json.dumps(client.events)
    assert "sk-fake-deepseek-sentinel" not in blob
    assert "sk-fake-openrouter-sentinel" not in blob


def test_at10_u2_results_file_is_the_only_way_bulk_may_ask_for_max(tmp_path):
    def run_with(u2_doc):
        transport = H.answering_transport()
        u2_path = tmp_path / "u2.json"
        u2_path.write_text(json.dumps(u2_doc), encoding="utf-8")
        client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr2",
                               u2_results_path=u2_path)
        unit = H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json")
        outcome = H.run_units(tmp_path / "run2", [unit], client)
        assert outcome.states[unit.name] == "done"
        return transport.requests[0]["body"]

    unsafe = {"rows": [{"provider": "deepseek", "level": "max", "whole_answer": True,
                        "thinking_tokens": 20000, "output_room": 64000}]}
    assert run_with(unsafe)["reasoning_effort"] == "high", "max used over a quarter of the room"

    partial = {"rows": [{"provider": "deepseek", "level": "max", "whole_answer": False,
                         "thinking_tokens": 100, "output_room": 64000}]}
    assert run_with(partial)["reasoning_effort"] == "high", "max did not return the whole answer"

    safe = {"rows": [{"provider": "deepseek", "level": "max", "whole_answer": True,
                      "thinking_tokens": 1000, "output_room": 64000}]}
    body = run_with(safe)
    assert body["reasoning_effort"] == "max"
    assert body["thinking"] == {"type": "enabled"}, "thinking is still on at max"


def test_at10_empty_answer_guard_ledger_line_step_down_and_done(tmp_path):
    chunks = [
        H.ListStream(H.answer_chunks(thought="thinking " * 200, text="", finish="length")),
        H.ListStream(H.answer_chunks(thought="a little", text="the written words", finish="stop")),
    ]
    transport = H.FakeTransport(lambda n, request: chunks[n - 1])
    client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr",
                           u2_results_path=tmp_path / "no-u2.json")
    unit = H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json")
    outcome = H.run_units(tmp_path / "run", [unit], client)
    assert outcome.states[unit.name] == "done"
    assert len(transport.requests) == 2

    first, second = transport.requests[0]["body"], transport.requests[1]["body"]
    assert first["reasoning_effort"] == "high" and second["reasoning_effort"] == "low", \
        "the unit is sent again one level lower"
    for body in (first, second):
        assert body["thinking"] == {"type": "enabled"}, "thinking stays on"
        assert body["stream"] is True
        assert body["max_tokens"] >= client.settings.output_room_tokens
    assert len(_thinking_off_fields([first, second])) == 0

    used = outcome.events("thinking_used_all_room")
    assert len(used) == 1
    assert used[0]["level"] == "high" and used[0]["unit"] == "copy/slide-001"
    assert used[0]["lane"] == "deck"
    assert outcome.events("done", "copy/slide-001")

    order = [line["event"] for line in outcome.ledger if line.get("unit") == "copy/slide-001"]
    assert order.index("thinking_used_all_room") < order.index("done")
    submitting = outcome.events("submitting", "copy/slide-001")
    assert len(submitting) == 2 and submitting[0]["tag"] != submitting[1]["tag"]


def test_at10_ollama_and_local_router_carry_their_providers_thinking_fields(tmp_path):
    transport = H.answering_transport()
    ollama_live = {"ollama": [{"id": "deepseek-v4.1-flash", "size": 30},
                              {"id": "llama-3-70b", "size": 70},
                              {"id": "gemini-2.5-flash", "size": 20}]}
    client = H.make_client(H.box_ollama(), transport=transport, live_models=ollama_live,
                           counter_dir=tmp_path / "ctr-o")
    answer = client.write("shared", "own")
    assert answer.text == "the answer"
    body = transport.requests[0]["body"]
    assert body["think"] in ("low", "medium", "high") and body["think"] is not False
    assert body["options"]["num_predict"] >= client.settings.output_room_tokens
    assert body["stream"] is True
    assert transport.requests[0]["url"] == "http://fake.ollama/api/chat"

    transport2 = H.answering_transport()
    router = H.make_client(H.box_router(), transport=transport2,
                           live_models={"router": list(H.ROUTER_LIVE)},
                           counter_dir=tmp_path / "ctr-r")
    picks = router.picks()
    assert picks["bulk"].model.startswith("ds/")
    assert "opus" in picks["strong"].model and "chain" in picks["strong"].model
    router.write("shared", "own")
    rbody = transport2.requests[0]["body"]
    assert rbody["thinking"] == {"type": "enabled"}, "ds/ is DeepSeek Direct behind the router"
    assert rbody["reasoning_effort"] == "high"
    assert "Authorization" not in transport2.requests[0]["headers"], "claude-nine reads no key"
    assert transport2.requests[0]["url"] == "http://127.0.0.1:20128/v1/chat/completions"

    # Rung 3 on the same router asks for an OpenRouter flash id: OpenRouter's fields go out.
    unit = H.write_unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json")
    router.writer_for(unit, 3).write("shared", "own")
    nbody = transport2.requests[1]["body"]
    assert nbody["reasoning"] == {"effort": "high"}
    assert nbody["provider"]["max_price"] == {"prompt": 0.30, "completion": 1.20}
    assert "thinking" not in nbody
    assert len(_thinking_off_fields([body, rbody, nbody])) == 0
