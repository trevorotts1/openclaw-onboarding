"""U15-AT24 and the picture-reading model pick (02 R21, R24, R61).

A different model family checks than wrote, except on the "DeepSeek key only" test box, where the
receipt carries the named exception line. The picture-reading model is the writer client's checker
pick: Gemini Flash family first, then GPT mini, then Claude Haiku. Its id, limit and price are read
at run time and recorded in the check result file; no model id, limit or price is typed in the lane.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import unit_api  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.lanes import picture_check  # noqa: E402

DEEPSEEK_LIVE = ["deepseek-flash", "deepseek-v4.1-flash"]
EXCEPTION = "Add an OpenRouter key so a different model can check the work."


# --- the real writer client over a fake transport ------------------------------------------------------

class ListStream(wc.Stream):
    def __init__(self, chunks=()):
        self.chunks = list(chunks)
        self.closed = False

    def read(self, timeout):
        return self.chunks.pop(0) if self.chunks else wc._END

    def close(self):
        self.closed = True


class FakeTransport:
    def __init__(self, text):
        self.text = text
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return ListStream([
            {"choices": [{"delta": {"content": self.text}, "finish_reason": "stop"}]},
        ])


def _client(box, live, transport, tmp_path):
    return wc.WriterClient(box=box, live_models=live, transport=transport,
                           counter_dir=tmp_path / "ctr")


def _box_both():
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  openrouter_key="sk-fake-openrouter-sentinel",
                  deepseek_base="http://fake.deepseek/v1", openrouter_base="http://fake.openrouter/v1")


def _box_deepseek_only():
    return wc.Box(kind="openclaw", deepseek_key="sk-fake-deepseek-sentinel",
                  deepseek_base="http://fake.deepseek/v1")


def _box_openrouter_only():
    return wc.Box(kind="openclaw", openrouter_key="sk-fake-openrouter-sentinel",
                  openrouter_base="http://fake.openrouter/v1")


def _box_router():
    return wc.Box(kind="claude-nine", router_base="http://127.0.0.1:20128/v1", router_token="sk-fake-router")


def _box_ollama():
    return wc.Box(kind="openclaw", ollama_key="sk-fake-ollama-sentinel", ollama_base="http://fake.ollama",
                  ollama_model="deepseek-v4.1-flash")


OPENROUTER_ROWS = [
    {"id": "google/gemini-2.5-flash:free", "context_length": 1000000,
     "pricing": {"prompt": "0", "completion": "0"}},
    {"id": "anthropic/claude-haiku-3", "context_length": 200000,
     "pricing": {"prompt": "0.00000025", "completion": "0.00000125"}},
    {"id": "openai/gpt-4o-mini", "context_length": 128000,
     "pricing": {"prompt": "0.00000015", "completion": "0.0000006"}},
    {"id": "google/gemini-2.5-flash", "context_length": 1000000,
     "top_provider": {"max_completion_tokens": 65536},
     "pricing": {"prompt": "0.0000003", "completion": "0.0000025"}},
    {"id": "deepseek/deepseek-v4.1-flash-1214", "context_length": 128000},
]


def _openrouter_rows(extra=(), drop=()):
    rows = [row for row in OPENROUTER_ROWS if row["id"] not in drop]
    return {"openrouter": rows + list(extra)}


def _both_live():
    return {"deepseek": list(DEEPSEEK_LIVE), "openrouter": _openrouter_rows()["openrouter"]}


# --- AT24: different family, one named exception --------------------------------------------------------

def test_at24_every_normal_boxes_checker_differs_from_its_writers(tmp_path):
    cases = [
        ("both keys", _box_both(), _both_live()),
        ("OpenRouter only", _box_openrouter_only(), _openrouter_rows()),
        ("claude-nine router", _box_router(), {"router": ["ds/deepseek-flash", "opus-chain",
                                                          "deepseek/deepseek-v4.1-flash-1214",
                                                          "google/gemini-2.5-flash", "openai/gpt-4o-mini",
                                                          "anthropic/claude-haiku-3"]}),
        ("Ollama only", _box_ollama(), {"ollama": [
            {"id": "deepseek-v4.1-flash", "size": 30}, {"id": "llama-3-70b", "size": 70},
            {"id": "gemini-2.5-flash", "size": 20}, {"id": "gpt-4o-mini", "size": 10}]}),
    ]
    for index, (label, box, live) in enumerate(cases):
        client = _client(box, live, FakeTransport("{}"), tmp_path / ("c%d" % index))
        picks = client.picks()
        checker = picks["checker"]
        for role in ("bulk", "next", "strong"):
            assert checker.family != picks[role].family, (label, role)
        assert client.checker_exception() is None, label
        assert not checker.model.lower().endswith(":free"), (label, checker.model)
        # The same through the runner's unit path: a check unit gets the checker pick at every rung.
        unit = type("U", (), {"lane": "deck", "name": "picture_check/slide-001", "kind": "check", "needs": ()})()
        for rung in (1, 2, 3, 4):
            picked = client.pick(unit, rung)
            assert picked.family != picks["bulk"].family, (label, rung)


def test_at24_the_deepseek_key_only_box_receipt_carries_the_exception_line(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    client = _client(_box_deepseek_only(), {"deepseek": list(DEEPSEEK_LIVE)},
                     FakeTransport(json.dumps({"passed": True, "problems": []})), tmp_path)
    picks = client.picks()
    assert picks["checker"].family == picks["bulk"].family == "deepseek"
    assert client.checker_exception()["receipt_line"] == EXCEPTION
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, client.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    saved = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert saved["family_exception"] is True
    assert saved["receipt_line"] == EXCEPTION
    assert saved["checker_family"] == saved["writer_family"] == "deepseek"
    assert saved["picture_reader"]["model"] == picks["checker"].model
    assert saved["picture_reader"]["calls_at_once_limit"] is not None
    assert EXCEPTION in (run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8")
    assert client.transport.requests[0]["body"]["model"] == picks["checker"].model


def test_a_same_family_check_without_the_exception_is_refused_before_a_paid_call(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    transport = FakeTransport(json.dumps({"passed": True, "problems": []}))
    client = _client(_box_router(), {"router": ["ds/deepseek-flash"]}, transport, tmp_path)
    picks = client.picks()
    assert picks["checker"].family == picks["bulk"].family == "deepseek"
    assert client.checker_exception() is None
    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, client.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert "same model family" in result.reason
    assert transport.requests == [], "no paid check call when the checker shares the writer family"
    assert not (run / "checks" / "picture-slide-001.json").exists()

    writers = H.FakeWriters(checker_family="deepseek", bulk_family="deepseek")
    result, _ = H.run_unit(unit, run, writers.writer_for(unit, 1))
    assert isinstance(result, unit_api.Failed)
    assert writers.calls == [] and not (run / "checks" / "picture-slide-001.json").exists()


# --- the picture-reading model pick, its limit and its price at run time --------------------------------

def test_the_picture_reading_model_is_picked_in_r21_order_and_skips_free_models(tmp_path):
    flash_next = "deepseek/deepseek-v4.1-flash-1214"
    live = {"deepseek": list(DEEPSEEK_LIVE), "openrouter": [
        flash_next,
        "google/gemini-2.5-flash:free",
        "anthropic/claude-haiku-3",
        "openai/gpt-4o-mini",
        "google/gemini-2.5-flash",
    ]}
    assert _client(_box_both(), live, FakeTransport("{}"), tmp_path / "a").picks()["checker"].model == \
        "google/gemini-2.5-flash"
    no_gemini = {"deepseek": list(DEEPSEEK_LIVE), "openrouter": [
        flash_next, "anthropic/claude-haiku-3", "openai/gpt-4o-mini"]}
    assert _client(_box_both(), no_gemini, FakeTransport("{}"), tmp_path / "b").picks()["checker"].model == \
        "openai/gpt-4o-mini"
    only_haiku = {"deepseek": list(DEEPSEEK_LIVE),
                  "openrouter": [flash_next, "anthropic/claude-haiku-3"]}
    checker = _client(_box_both(), only_haiku, FakeTransport("{}"), tmp_path / "c").picks()["checker"]
    assert checker.model == "anthropic/claude-haiku-3" and checker.family == "claude"


def test_the_picture_reader_record_carries_the_id_limit_and_price_read_from_the_live_list(tmp_path, quiet_ocr):
    run = H.make_run(tmp_path / "run", slides=1, copies=H.copies_for(1))
    H.put_picture(run, 1)
    transport = FakeTransport(json.dumps({"passed": True, "problems": []}))
    client = _client(_box_both(), _both_live(), transport, tmp_path)
    record = picture_check.picture_reader_record(client)
    assert record["model"] == "google/gemini-2.5-flash"
    assert record["provider"] == "openrouter" and record["family"] == "gemini"
    assert record["bulk_writer_family"] == "deepseek"
    assert record["calls_at_once_limit"] is None, "OpenRouter publishes no calls-at-once number: 02 R9 ramp"
    assert record["context_limit"] == 1000000
    assert record["output_limit"] == 65536
    assert record["price"] == {"prompt_per_million": 0.3, "completion_per_million": 2.5}
    assert record["price_unit"] == "USD per million tokens"
    assert record["read_from"] == "live model list"

    unit = H.unit_for(run, 1)
    result, _ = H.run_unit(unit, run, client.writer_for(unit, 1))
    assert isinstance(result, unit_api.Done), getattr(result, "reason", result)
    saved = json.loads((run / "checks" / "picture-slide-001.json").read_text(encoding="utf-8"))
    assert saved["picture_reader"] == record
    body = transport.requests[0]["body"]
    assert body["model"] == record["model"]
    parts = body["messages"][-1]["content"]
    assert isinstance(parts, list) and any(part.get("type") == "image_url" for part in parts)
    assert saved["checker_family"] == "gemini" and saved["writer_family"] == "deepseek"
    assert saved["receipt_line"] == "" and saved["family_exception"] is False
