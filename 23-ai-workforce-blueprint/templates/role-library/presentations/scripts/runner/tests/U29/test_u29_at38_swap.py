"""U29-AT38 — ultra never refuses to start: a made-up chosen model is swapped by the 02 R38 rule
with a named replacement and a one-line note, and the run starts within 10 seconds."""
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import harness as H  # noqa: E402
from runner import model_pick  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import UnitFailed  # noqa: E402


def _runner(run_dir, started):
    units = [H.write_unit("copy/slide-001")]
    return Runner(run_dir, modules=[H.lane(units)], writers=started.client,
                  provider_limit=started.client, safe_width=H.FakeRoom(100),
                  money=MoneyGuard(100.0))


def test_at38_made_up_model_same_family_newest_and_the_run_starts_within_10_seconds(tmp_path):
    live = H.live(deepseek=["deepseek-flash", "deepseek-v4.1-flash-1214", "deepseek-v4.2-flash-1401"],
                  openrouter=list(H.OPENROUTER_LIVE))
    transport = H.FakeTransport()
    started = model_pick.start_ultra(box=H.box_both(), live_models=live,
                                     chosen="deepseek-v9-hallucination",
                                     transport=transport, counter_dir=tmp_path / "ctr")
    assert started.picks["bulk"].model == "deepseek-v4.2-flash-1401"
    assert started.picks["bulk"].provider == "deepseek"
    assert len(started.swaps) == 1
    swap = started.swaps[0]
    assert (swap.rule, swap.chosen, swap.model, swap.provider) == (
        "same-family-newest", "deepseek-v9-hallucination", "deepseek-v4.2-flash-1401", "deepseek")
    assert swap.note_id == "model_swapped" and swap.record()["id"] == "model_swapped"

    # It says so in one line and goes: one plain line, no slash, no model id as typed, and the
    # replacement is named in plain words.
    assert started.note == ("The writing model you picked is not there today. "
                            "I am using Deepseek V4.2 Flash 1401 instead.")
    assert "\n" not in started.note and "/" not in started.note
    assert "deepseek-v4.2-flash-1401" not in started.note
    assert swap.record()["line"] == started.note

    run_dir = H.make_run(tmp_path)
    runner = _runner(run_dir, started)
    t0 = time.monotonic()
    thread = H.start(runner)
    H.wait_for(lambda: H.events(run_dir, "started"))
    elapsed = time.monotonic() - t0
    H.wait_for(lambda: H.unit_states(run_dir).get("copy/slide-001") == "done")
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert elapsed < 10.0, f"the run took {elapsed:.1f}s to start"
    assert transport.requests and transport.requests[0]["body"]["model"] == "deepseek-v4.2-flash-1401"
    assert H.run_state(run_dir) == "done"
    assert H.decisions(run_dir) == []


def test_at38_unknown_family_falls_to_the_next_row_of_the_r49_table_for_this_box(tmp_path):
    live = H.live(deepseek=list(H.DEEPSEEK_LIVE), openrouter=list(H.OPENROUTER_LIVE))
    transport = H.FakeTransport()
    both = model_pick.start_ultra(box=H.box_both(), live_models=live, chosen="acme/phantom-9000",
                                  transport=transport, counter_dir=tmp_path / "ctr-both")
    assert both.swaps[0].rule == "next-row"
    assert both.swaps[0].model == "deepseek/deepseek-v4.1-flash-1214"
    assert both.swaps[0].provider == "openrouter"
    assert both.picks["bulk"].provider == "openrouter"
    assert both.note == ("The writing model you picked is not there today. "
                         "I am using Deepseek V4.1 Flash 1214 instead.")

    # The run starts on that named replacement: the box's next writer (rung 3's model).
    run_dir = H.make_run(tmp_path)
    runner = _runner(run_dir, both)
    thread = H.start(runner)
    H.wait_for(lambda: H.unit_states(run_dir).get("copy/slide-001") == "done")
    thread.join(timeout=5)
    assert not thread.is_alive()
    request = transport.requests[0]
    assert request["url"] == "http://fake.openrouter/v1/chat/completions"
    assert request["body"]["model"] == "deepseek/deepseek-v4.1-flash-1214"
    assert request["body"]["provider"]["sort"] == "throughput"

    deep = model_pick.start_ultra(box=H.box_deepseek_only(),
                                  live_models=H.live(deepseek=list(H.DEEPSEEK_LIVE)),
                                  chosen="acme/phantom-9000", transport=H.FakeTransport(),
                                  counter_dir=tmp_path / "ctr-deep")
    assert deep.swaps[0].rule == "next-row"
    assert (deep.swaps[0].model, deep.swaps[0].provider) == ("deepseek-v4.1-flash", "deepseek")
    assert deep.picks["bulk"].model == "deepseek-v4.1-flash"
    assert deep.picks["bulk"].limit_key == "deepseek.flash"


def test_at38_when_the_next_row_is_not_on_the_list_it_takes_the_first_flash_model(tmp_path):
    # A both-keys box's 02 R49 row needs an OpenRouter flash model for its next writer. This fake
    # OpenRouter list has none, so the next row cannot be built and R38 drops to step 3.
    live = H.live(deepseek=list(H.DEEPSEEK_LIVE),
                  openrouter=["anthropic/claude-sonnet-4", "openai/gpt-4o", "google/gemini-2.5-pro"])
    transport = H.FakeTransport()
    started = model_pick.start_ultra(box=H.box_both(), live_models=live, chosen="acme/phantom-9000",
                                     transport=transport, counter_dir=tmp_path / "ctr")
    assert len(started.swaps) == 1
    assert started.swaps[0].rule == "first-flash"
    assert (started.swaps[0].model, started.swaps[0].provider) == ("deepseek-flash", "deepseek")
    assert started.picks["bulk"].model == "deepseek-flash"

    run_dir = H.make_run(tmp_path)
    runner = _runner(run_dir, started)
    thread = H.start(runner)
    H.wait_for(lambda: H.unit_states(run_dir).get("copy/slide-001") == "done")
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert transport.requests[0]["url"] == "http://fake.deepseek/v1/chat/completions"
    assert transport.requests[0]["body"]["model"] == "deepseek-flash"


def test_at38_first_on_list_is_the_safety_net_when_no_flash_model_is_listed(tmp_path):
    live = H.live(deepseek=["deepseek-v4.1-pro", "deepseek-v4"],
                  openrouter=["anthropic/claude-sonnet-4", "openai/gpt-4o"])
    started = model_pick.start_ultra(box=H.box_both(), live_models=live, chosen="acme/phantom-9000",
                                     transport=H.FakeTransport(), counter_dir=tmp_path / "ctr")
    assert started.swaps[0].rule == "first-on-list"
    assert started.swaps[0].model == "deepseek-v4.1-pro"
    assert started.picks["bulk"].model == "deepseek-v4.1-pro"
    assert started.picks["bulk"].limit_key == "deepseek.pro"


def test_at38_a_chosen_model_on_the_live_list_is_used_as_it_is_with_no_note(tmp_path):
    live = H.live(deepseek=list(H.DEEPSEEK_LIVE), openrouter=list(H.OPENROUTER_LIVE))
    started = model_pick.start_ultra(box=H.box_both(), live_models=live, chosen="deepseek-v4.1-flash",
                                     transport=H.FakeTransport(), counter_dir=tmp_path / "ctr")
    assert started.swaps == () and started.note is None
    assert started.picks["bulk"].model == "deepseek-v4.1-flash"
    assert started.picks["bulk"].role == "bulk" and started.picks["bulk"].limit_key == "deepseek.flash"
    # the rest of the box's 02 R49 table is unchanged
    assert started.picks["next"].model == "deepseek/deepseek-v4.1-flash-1214"
    assert started.picks["strong"].model == "deepseek-v4.1-flash"


def test_at38_a_live_list_that_cannot_be_read_is_a_wait_not_a_refusal(tmp_path):
    def offline(provider):
        raise RuntimeError("the list could not be read")

    started = model_pick.start_ultra(box=H.box_both(), chosen="made-up-model-9000",
                                     live_fetcher=offline, transport=H.FakeTransport(),
                                     counter_dir=tmp_path / "ctr")
    assert started.picks == {} and started.swaps == () and started.note is None
    assert started.hold == "deepseek"
    assert started.wait_seconds and started.wait_seconds > 0
    with pytest.raises(UnitFailed) as caught:
        started.client.write("shared", "own")
    failed = caught.value.failed
    assert failed.hold and failed.wait_seconds and failed.wait_seconds > 0
    assert "writing models" in failed.reason and "try again" in failed.reason.lower()
