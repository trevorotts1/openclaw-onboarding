"""U8-AT14 — streaming with the stall watch (02 R14).

Every case uses a fake clock, a fake scripted stream and a fake provider: no real waiting,
no network. The elapsed time is the fake clock's, so a 30 second watch and a 90 second stream
run in milliseconds.
"""
import json
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.unit_api import UnitFailed  # noqa: E402


def _unit(name="copy/slide-001", kind="bulk"):
    return types.SimpleNamespace(lane="deck", name=name, kind=kind, needs=())


def _client(tmp_path, events, *, u2=None, kind="bulk"):
    clock = H.FakeClock(1000.0)
    streams = []

    def make_stream(n, request):
        stream = H.ScriptedStream(events, clock)
        streams.append(stream)
        return stream

    transport = H.FakeTransport(make_stream)
    u2_path = tmp_path / "u2.json"
    if u2 is not None:
        u2_path.write_text(json.dumps(u2), encoding="utf-8")
    client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr",
                           clock=clock.now, sleep=clock.sleep,
                           u2_results_path=u2_path if u2 is not None else tmp_path / "none.json")
    return client, clock, streams, transport


def _stall_call(client, kind="bulk"):
    unit = _unit(kind=kind)
    start = client.clock()
    with pytest.raises(UnitFailed) as caught:
        client.writer_for(unit, 1).write("shared", "own")
    return caught.value.failed, client.clock() - start


def test_at14a_a_writer_that_sends_nothing_is_cancelled_at_30_to_35_seconds(tmp_path):
    client, clock, streams, transport = _client(tmp_path, [])
    failed, elapsed = _stall_call(client)
    assert 30.0 <= elapsed <= 35.0, f"cancelled at {elapsed}, not 30-35"
    assert elapsed != 600 and elapsed < 600
    assert streams and streams[0].closed, "the stream was cancelled"
    assert "stall" in failed.detail
    assert failed.hold is None, "a stall climbs the ladder, it is not a slow-down hold"


def test_at14b_streaming_thinking_for_90_seconds_then_the_answer_is_not_cancelled(tmp_path):
    events = [(float(second), {"choices": [{"delta": {"reasoning_content": "think "}}]})
              for second in range(0, 91, 5)]
    events.append((90.0, {"choices": [{"delta": {"content": "the answer"}, "finish_reason": "stop"}]}))
    events.append((90.0, wc._END))
    client, clock, streams, transport = _client(tmp_path, events)
    unit = _unit()
    answer = client.writer_for(unit, 1).write("shared", "own")
    assert answer.text == "the answer"
    assert client.clock() - 1000.0 >= 90.0
    assert len(transport.requests) == 1
    assert streams[0].closed  # closed normally after the answer, not by a stall
    assert not client.events or all(e["event"] != "thinking_used_all_room" for e in client.events)


def test_at14c_streaming_for_10_seconds_then_quiet_is_cancelled_20_to_25_seconds_after(tmp_path):
    events = [(float(second), {"choices": [{"delta": {"reasoning_content": "piece"}}]})
              for second in range(0, 11)]
    client, clock, streams, transport = _client(tmp_path, events)
    last_piece_at = 1000.0 + 10.0
    failed, elapsed = _stall_call(client)
    gap = client.clock() - last_piece_at
    assert 20.0 <= gap <= 25.0, f"cancelled {gap} s after its last piece, not 20-25"
    assert elapsed >= 30.0
    assert streams[0].closed
    assert "middle" in failed.reason


def test_at14d_a_provider_that_does_not_stream_thinking_waits_the_silence_limit(tmp_path):
    events = [(100.0, {"choices": [{"delta": {"content": "late answer"}, "finish_reason": "stop"}]}),
              (100.0, wc._END)]
    u2 = {"rows": [{"provider": "deepseek", "level": "high", "thinking_streamed": False}]}
    client, clock, streams, transport = _client(tmp_path, events, u2=u2)
    unit = _unit()
    start = client.clock()
    answer = client.writer_for(unit, 1).write("shared", "own")
    assert answer.text == "late answer"
    assert client.clock() - start == pytest.approx(100.0, abs=1.0)
    assert len(transport.requests) == 1

    # Control: the same provider when nothing says it does not stream its thinking is cancelled at 30.
    client2, clock2, streams2, transport2 = _client(tmp_path / "control", events)
    failed, elapsed = _stall_call(client2)
    assert 30.0 <= elapsed <= 35.0
    assert streams2[0].closed
