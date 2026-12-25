"""U8-AT66 — the ramp and the brake (02 R9) and one shared in-flight counter per provider account."""
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import writer_client as wc  # noqa: E402
from runner.unit_api import UnitFailed  # noqa: E402


def _settings():
    return wc.WriterSettings.from_providers(wc.load_providers())


def test_at66a_never_seen_box_starts_at_100_and_doubles_after_50_clean_answers(tmp_path):
    width = wc.ProviderWidth(None, _settings(), "ultra", saved_width=0)
    assert width.width == 100 and width.room(0) == 100 and width.room(100) == 0
    for _ in range(49):
        width.clean()
    assert width.width == 100, "49 clean answers are not 50"
    width.clean()
    assert width.width == 200 and width.room(0) == 200, "doubles after 50 clean answers in a row"

    # The same through the writer client: 300 ready units, exactly 100 in flight at first,
    # then 200 after 50 clean answers.
    gate = H.PhaseGate(first=100)
    transport = H.FakeTransport(lambda n, request: H.GateStream(gate))
    client = H.make_client(H.box_openrouter_only(), transport=transport,
                           live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                           counter_dir=tmp_path / "ctr")
    units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
             for n in range(1, 301)]
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault(
        "out", H.run_units(tmp_path / "run", units, client, timeout=60)), daemon=True)
    thread.start()
    H.wait_for(lambda: transport.active == 100, timeout=10)
    time.sleep(0.25)
    assert transport.active == 100, "no more than 100 started before 50 clean answers"
    gate.g1.set()
    H.wait_for(lambda: transport.active >= 200, timeout=15)
    assert transport.active == 200 and transport.most_active == 200
    gate.g2.set()
    thread.join(timeout=60)
    out = box["out"]
    assert all(state == "done" for state in out.states.values())
    assert transport.most_active <= 200


def test_at66b_429_halves_the_number_in_flight_within_one_loop_then_climbs_10_percent_per_20_clean_answers(tmp_path):
    width = wc.ProviderWidth(None, _settings(), "ultra", saved_width=0)
    for _ in range(50):
        width.clean()
    assert width.width == 200
    wait = width.brake()
    assert wait == _settings().brake_wait_seconds
    assert width.width == 100, "halved within the same loop"
    assert width.room(100) == 0 and width.room(99) == 1
    for _ in range(19):
        width.clean()
    assert width.width == 100, "19 clean answers are not 20"
    width.clean()
    assert width.width == 110, "climbs 10 percent after 20 clean answers"
    for _ in range(20):
        width.clean()
    assert width.width == 121, "another 10 percent after the next 20 clean answers"

    # A fake OpenRouter (no published limit) answers 429: the width is cut in half at once.
    def status(n, request):
        raise wc.ProviderStatus(429, retry_after=12.0, detail="fake slow down")

    client = H.make_client(H.box_openrouter_only(), transport=H.FakeTransport(status),
                           live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                           counter_dir=tmp_path / "ctr")
    with pytest.raises(UnitFailed) as caught:
        client.write("shared", "own")
    failed = caught.value.failed
    assert failed.hold == "openrouter"
    assert failed.wait_seconds == 12.0, "the provider's Retry-After is honoured"
    manager = client._manager_for(client.picks()["bulk"])
    assert manager.width == 50, "100 cut in half within one loop"
    assert client.room(100) == 0 and client.room(49) == 1


def test_at66c_highest_clean_width_is_saved_and_is_the_start_of_the_next_run(tmp_path):
    shared_dir = tmp_path / "ctr"
    client = H.make_client(H.box_openrouter_only(), live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                           counter_dir=shared_dir)
    manager = client._manager_for(client.picks()["bulk"])
    assert manager.width == 100
    for _ in range(50):
        manager.clean()
    assert manager.width == 200
    manager.clean()  # one clean answer at the new width saves it
    shared = client._shared_for(client.picks()["bulk"])
    assert shared.saved_width() == 200
    assert (shared.dir / "width.json").is_file()
    assert "sk-fake" not in (shared.dir / "width.json").read_text(), "no key in the counter folder"

    next_run = H.make_client(H.box_openrouter_only(), live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                             counter_dir=shared_dir)
    next_manager = next_run._manager_for(next_run.picks()["bulk"])
    assert next_manager.width == 200, "the next run starts at the saved clean width"
    assert next_manager.room(0) == 200


def test_at66d_two_runners_on_one_box_never_have_more_than_150_in_flight_together(tmp_path):
    gate = threading.Event()
    transport = H.FakeTransport(lambda n, request: H.GateStream(gate))
    clients, units_by_run, threads, box = [], [], [], []

    for index in (1, 2):
        client = H.make_client(H.box_both(), transport=transport, counter_dir=tmp_path / "ctr",
                               provider_limits={"deepseek.flash": 150})
        client.limit_for_box = 150
        clients.append(client)
        units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
                 for n in range(1, 101)]
        units_by_run.append(units)
        run_dir = tmp_path / f"run{index}"

        def go(c=client, u=units, d=run_dir):
            box.append(H.run_units(d, u, c, timeout=60))

        thread = threading.Thread(target=go, daemon=True)
        threads.append(thread)
        thread.start()

    H.wait_for(lambda: transport.active == 150, timeout=15)
    time.sleep(0.3)
    assert transport.active == 150 and transport.most_active == 150, \
        "two runners share the one counter and never pass 150 together"
    gate.set()
    for thread in threads:
        thread.join(timeout=60)
    assert len(box) == 2
    for outcome in box:
        assert all(state == "done" for state in outcome.states.values())
    assert transport.most_active <= 150
    assert len(transport.requests) == 200


def test_at66e_a_standard_run_with_500_ready_units_never_has_more_than_100_writers_in_flight(tmp_path):
    gate = threading.Event()
    transport = H.FakeTransport(lambda n, request: H.GateStream(gate))
    client = H.make_client(H.box_openrouter_only(), transport=transport,
                           live_models={"openrouter": list(H.OPENROUTER_LIVE)},
                           mode="standard", counter_dir=tmp_path / "ctr")
    units = [H.write_unit(f"copy/slide-{n:03d}", "deck", "bulk", f"copy/slide-{n:03d}.json")
             for n in range(1, 501)]
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault(
        "out", H.run_units(tmp_path / "run", units, client, timeout=120)), daemon=True)
    thread.start()
    H.wait_for(lambda: transport.active == 100, timeout=15)
    time.sleep(0.3)
    assert transport.active == 100 and transport.most_active == 100
    gate.set()
    thread.join(timeout=120)
    out = box["out"]
    assert all(state == "done" for state in out.states.values())
    assert transport.most_active <= 100, "Standard mode never has more than 100 writers at once"
    assert len(out.events("done")) == 500
