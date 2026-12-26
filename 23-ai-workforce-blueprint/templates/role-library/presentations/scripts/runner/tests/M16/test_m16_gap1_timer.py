"""M16 GAP 1 (R30): a question with no answer is picked after 15 minutes by the runner itself.

Real Runner, fake lane and fake clock. The opened_at stamps are moved into the past instead of
waiting 15 real minutes; the runner must then pick the recommended answer, keep the waiting piece
going, and stop at the ladder's own limit (the third question waits for the person).
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U7")]

from helpers import FakeClock, FakeRoom, answer, events, lane, open_questions, start, wait_for  # noqa: E402
from runner.decisions import Decisions, timer_may_answer  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402


def _backdate(run_dir, unit, minutes):
    path = Path(run_dir) / "decisions.jsonl"
    rows = [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip()]
    when = (datetime.now().astimezone() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    for row in rows:
        if row.get("unit") == unit and row.get("state") == "open":
            row["opened_at"] = when
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _broken_run(tmp_path, *, pick_for_me=True):
    clock = FakeClock(0.0)
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"], pick_for_me=pick_for_me)
    calls = []

    def always_broken(given):
        calls.append(given.unit.name)
        return Failed("this piece is broken")

    unit = Unit("copy/slide-001", "deck", "local", "copy/slide-001.json", always_broken)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock,
                    tick_seconds=0.01, idle_seconds=0.05)
    return run_dir, runner, clock, calls


def test_gap1_timer_picks_try_again_until_the_ladder_says_stop(tmp_path):
    run_dir, runner, clock, calls = _broken_run(tmp_path)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(calls) == 4, timeout=20)
        first = open_questions(run_dir)[0]
        assert first["id"] == "unit_fix" and first["person_only"] is False
        _backdate(run_dir, "copy/slide-001", 16)
        clock.advance(60)
        # First timer pick: Try again (pass 2: rung 1 twice more, rung 3 once = 3 more calls).
        wait_for(lambda: len(calls) == 7 and len(open_questions(run_dir)) == 1, timeout=20)
        _backdate(run_dir, "copy/slide-001", 16)
        clock.advance(60)
        # Second timer pick: Try again (pass 3: 3 more calls), then a person_only question.
        wait_for(lambda: len(calls) == 10 and len(open_questions(run_dir)) == 1, timeout=20)
        third = open_questions(run_dir)[0]
        assert third["person_only"] is True and third["auto_pick_after_seconds"] is None
        assert "try again" not in [c["label"].lower() for c in third["choices"]]
        clock.advance(3600)
        time.sleep(0.5)
        assert len(calls) == 10, "the timer must not start an endless paid circle"
        lines = read_lines(run_dir / "ledger.jsonl")
        assert len([l for l in lines if l["event"] == "decision_opened"]) == 3
        assert len([l for l in lines if l["event"] == "picked_for_you"]) == 2
        assert len([l for l in lines if l["event"] == "decision_answered"
                    and l.get("answer") == "A" and l.get("state") == "picked_for_you"]) == 0
        # Reminders for the person_only question: 8 in the first 2 hours, once each.
        _backdate(run_dir, "copy/slide-001", 180)
        clock.advance(3600)
        wait_for(lambda: len(events(run_dir, "reminder_sent")) >= 8, timeout=20)
        time.sleep(0.4)
        assert len(events(run_dir, "reminder_sent")) == 8
        assert len([l for l in read_lines(run_dir / "ledger.jsonl")
                    if l["event"] == "decision_opened"]) == 3
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_gap1_timer_never_picks_crash_loop_but_still_picks_other_questions(tmp_path):
    """The watchdog's tick (progress close first) and the runner's tick leave crash_loop
    alone; a plain Decisions.tick() still picks it, as U10's catalogue promise says."""
    from datetime import datetime, timedelta, timezone
    from runner import watchdog
    base = datetime(2026, 12, 22, 21, 0, tzinfo=timezone(timedelta(hours=-5)))
    moment = [base]
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    with RunFolder(run_dir) as folder:
        book = Decisions(folder.path, folder.ledger, clock=lambda: moment[0])
        crash = book.open("crash_loop", "run", "Keep trying?",
                          [{"key": "A", "label": "Keep trying"}], "A")
        other = book.open("unit_fix", "copy/slide-001", "Try again?",
                          [{"key": "A", "label": "Try again"}], "A", blocks=["copy/slide-001"])
        assert timer_may_answer(crash.decision) is True
        assert timer_may_answer(other.decision) is True
        moment[0] = base + timedelta(minutes=16)
        sup = watchdog.Supervisor(folder.path, clock=lambda: moment[0])
        sup.state["phase"] = "waiting"
        sup.state["next_restart_at"] = (base + timedelta(days=1)).isoformat(timespec="seconds")
        sup.tick(moment[0])
        assert book.get("crash_loop", "run")["state"] == "open"
        assert book.get("unit_fix", "copy/slide-001")["state"] == "picked_for_you"


def test_gap1_runner_timer_leaves_crash_loop_to_the_watchdog(tmp_path):
    run_dir, runner, clock, calls = _broken_run(tmp_path)
    Decisions(run_dir).open("crash_loop", "run", "Keep trying?",
                            [{"key": "A", "label": "Keep trying"}], "A")
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 2 and len(calls) == 4, timeout=20)
        _backdate(run_dir, "run", 16)
        _backdate(run_dir, "copy/slide-001", 16)
        clock.advance(60)
        # The runner picks its own question (Try again: 3 more calls) and leaves crash_loop open.
        wait_for(lambda: len(calls) == 7 and len(open_questions(run_dir)) == 1, timeout=20)
        assert Decisions(run_dir).get("crash_loop", "run")["state"] == "open"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_gap1_third_ask_only_the_person_can_answer_keeps_try_again():
    from runner.ladder import MAX_TRY_AGAIN, Ladder
    for ask_id in ("key_refused", "credits_out"):
        ladder = Ladder("bulk", "copy/slide-001", run_id="run-1", passes=MAX_TRY_AGAIN)
        step = ladder.failed("Add a key or credits, then pick Try again.", ask=ask_id)
        labels = [c["label"].lower() for c in step.decision["choices"]]
        assert "try again" in labels, (ask_id, labels)
        assert ladder.answer("A").action == "try"
    ladder = Ladder("bulk", "copy/slide-001", run_id="run-1", passes=MAX_TRY_AGAIN)
    step = ladder.failed("This piece is broken.", ask="unit_fix")
    labels = [c["label"].lower() for c in step.decision["choices"]]
    assert "try again" not in labels
    assert step.decision["person_only"] is True and step.decision["auto_pick_after_seconds"] is None


def test_gap1_pick_for_me_off_never_picks(tmp_path):
    run_dir, runner, clock, calls = _broken_run(tmp_path, pick_for_me=False)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(calls) == 4, timeout=20)
        _backdate(run_dir, "copy/slide-001", 120)
        clock.advance(7200)
        time.sleep(0.6)
        assert len(calls) == 4
        assert len(open_questions(run_dir)) == 1
        assert not events(run_dir, "picked_for_you")
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
