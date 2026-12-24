"""U7 money guard: the cost formula, the 1.5x/3x/6x lines, a person-only over_budget question, and a
price that cannot be read (spec R7, AT7). No provider, no network."""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from helpers import FakeRoom, FakeWriter, events, lane, make_run, start, wait_for  # noqa: E402
from runner import money  # noqa: E402
from runner.money import (FIRST_LINE_TIMES_GUESS, NEXT_LINE_FACTOR, MoneyGuard, PlanCost, PicturePrice,  # noqa: E402
                          cost_guess, over_budget_decision, plan_cost, read_picture_price)
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Answer, Unit  # noqa: E402


def test_the_cost_formula_is_the_one_in_r7(tmp_path):
    plan = PlanCost(slides=150, look_samples=6, workbook_pictures=5, infographic_pictures=1,
                    page_pictures=3, writing_dollars=2.5, voice_dollars=1.25)
    # (150 + 6 + 5 + 1 + 3) pictures x 0.04 dollars, plus the writing and the voice
    assert plan.picture_count == 165
    assert cost_guess(plan, 0.04) == 165 * 0.04 + 2.5 + 1.25
    assert plan_cost(plan, reader=lambda: 0.04, last_path=tmp_path / "last.json").guess == 165 * 0.04 + 3.75


def test_a_price_read_live_is_shown_with_no_warning_line(tmp_path):
    answer = plan_cost(PlanCost(slides=10), reader=lambda: {"dollars_per_picture": 0.05},
                       last_path=tmp_path / "last.json", today="2026-12-23")
    assert answer.guess == 0.5 and answer.price.live and answer.line == ""
    assert answer.estimate is True  # writing and voice are estimates until U34 measures a real run


def test_a_price_that_cannot_be_read_uses_the_last_one_and_says_the_exact_line(tmp_path):
    last = tmp_path / "last.json"
    first = read_picture_price(lambda: 0.07, last_path=last, today="2026-12-22")
    assert first.live and first.per_picture == 0.07

    def broken():
        raise ConnectionError("the live list did not answer")

    answer = plan_cost(PlanCost(slides=12, writing_dollars=1.0), reader=broken, last_path=last,
                       today="2026-12-23")
    assert answer.line == "I could not read today's price. My guess uses the last price I saw on 2026-12-22."
    assert answer.price == PicturePrice(0.07, False, "2026-12-22")
    assert answer.guess == 12 * 0.07 + 1.0


def test_with_no_last_price_at_all_the_line_still_shows_and_a_run_still_starts(tmp_path):
    answer = plan_cost(PlanCost(slides=2, writing_dollars=0.5), reader=None,
                       last_path=tmp_path / "missing.json", today="2026-12-23")
    assert answer.line.startswith("I could not read today's price. My guess uses the last price I saw on ")
    assert answer.guess == 0.5  # the picture part is zero because no price is known

    run_dir = make_run(tmp_path)
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("shared", "own").text))
    runner = Runner(run_dir, modules=[lane([unit])], writer=FakeWriter(), provider_limit=10,
                    safe_width=FakeRoom(), money=answer, clock=lambda: 0.0)
    thread = start(runner)
    wait_for(lambda: len(events(run_dir, "done")) == 1)
    thread.join(timeout=5)
    assert not thread.is_alive() and not events(run_dir, "decision_opened")


def test_the_lines_are_1_5_then_3_then_6_times_the_guess():
    guard = MoneyGuard(10.0)
    assert guard.line == 15.0
    guard.record(dollars=15.0)
    assert not guard.should_ask() and guard.allows_new_paid()
    guard.record(dollars=0.01)  # 15.01 passes 1.5 x 10
    assert guard.should_ask() and not guard.allows_new_paid()
    guard.opened()
    assert guard.asking and not guard.allows_new_paid()
    assert guard.answer("A") is True  # yes
    assert guard.line == 30.0 and not guard.asking and guard.allows_new_paid()
    guard.record(dollars=14.99)  # 30.00 is not past 3 x 10
    assert not guard.should_ask()
    guard.record(dollars=0.01)  # 30.01 passes
    assert guard.should_ask()
    guard.opened()
    assert guard.answer("Yes, keep going") is True
    assert guard.line == 60.0
    assert guard.asked == 2


def test_a_no_stops_new_paid_work_and_never_answers_itself():
    guard = MoneyGuard(4.0)
    guard.record(dollars=6.5)
    assert guard.should_ask()
    guard.opened()
    assert guard.answer("No") is False
    assert guard.paused and not guard.allows_new_paid() and not guard.should_ask()
    assert guard.asked == 1


def test_the_over_budget_question_is_person_only_and_null_timer():
    guard = MoneyGuard(2.0)
    guard.record(dollars=3.5)
    guard.opened()
    question = over_budget_decision(guard, run="run-1", opened_at="2026-12-23T10:00:00-05:00")
    assert question["id"] == "over_budget" and question["person_only"] is True
    assert question["auto_pick_after_seconds"] is None
    assert question["recommended"] == "A" and len(question["choices"]) == 2
    assert question["choices"][0]["label"].startswith("Yes") and question["choices"][0]["recommended"]
    assert question["run"] == "run-1" and question["blocks"] == []
    assert "3.50" in question["question"] and question["question"].endswith("?")


def test_the_settings_are_the_spec_starting_values():
    assert FIRST_LINE_TIMES_GUESS == 1.5 and NEXT_LINE_FACTOR == 2.0
