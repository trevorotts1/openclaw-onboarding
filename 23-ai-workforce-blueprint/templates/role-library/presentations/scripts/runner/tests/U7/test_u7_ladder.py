"""U7 ladder and silence limits, tested directly (spec R3, R16; AT3, AT16)."""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from runner.ladder import (MAX_TRY_AGAIN, RETRIES_ON_RUNG_1, Ladder, PICTURE_RESEND_SECONDS,  # noqa: E402
                           silence_limit)


def walk(ladder, reason="the writer could not finish"):
    """Follow the ladder with failures until it asks. Returns the list of rungs each call ran at."""
    calls, rungs = [], []
    step = ladder.start()
    while step.action == "try":
        calls.append(step.rung)
        rungs.append(step.rung)
        step = ladder.failed(reason)
    return calls, step


def test_a_writing_unit_climbs_every_rung_once_with_the_right_counts():
    ladder = Ladder("bulk", "copy/slide-001", run_id="run-1")
    calls, step = walk(ladder)
    assert calls == [1, 1, 1, 2, 3, 4]  # first try, 2 retries, 1 repair, 1 next writer, 1 strong writer
    assert step.action == "ask" and step.rung == 4
    assert step.decision["id"] == "copy_fix"
    assert any(c["label"] == "Try again" for c in step.decision["choices"])
    assert step.decision["person_only"] is False and step.decision["auto_pick_after_seconds"] == 900


def test_try_again_adds_five_calls_and_the_third_question_has_no_try_again_and_no_timer():
    ladder = Ladder("bulk", "copy/slide-001", run_id="run-1")
    calls, _ = walk(ladder)
    for _ in range(MAX_TRY_AGAIN):
        again = ladder.answer("Try again")
        assert again.action == "try" and again.rung == 1
        more, step = walk(ladder)
        assert more == [1, 1, 2, 3, 4]  # 5 more calls each time
        assert step.action == "ask"
    third = step.decision
    labels = [c["label"].lower() for c in third["choices"]]
    assert "try again" not in labels
    assert third["person_only"] is True
    assert third["auto_pick_after_seconds"] is None
    with_person = ladder.answer("Let me tell you what to change")
    assert with_person.action == "try" and with_person.rung == 1


def test_a_local_unit_skips_the_writing_rungs_and_unit_fix_recommends_try_again_twice():
    ladder = Ladder("page_install", "install/sales", run_id="run-1")
    calls, step = walk(ladder)
    assert calls == [1, 1, 1, 3]  # no repair (2) and no strong writer (4)
    assert step.decision["id"] == "unit_fix"
    assert step.decision["choices"][0]["label"] == "Try again" and step.decision["choices"][0]["recommended"]
    wait = step.decision["auto_pick_after_seconds"]
    assert wait == 900 and step.decision["person_only"] is False
    answer = ladder.answer("Try again")
    more, step = walk(ladder)
    assert answer.action == "try" and more == [1, 1, 3]  # 3 calls: 2 retries, 1 next writer
    assert step.decision["choices"][0]["label"] == "Try again"
    ladder.answer("Try again")
    more2, step3 = walk(ladder)
    assert more2 == [1, 1, 3]
    labels = [c["label"].lower() for c in step3.decision["choices"]]
    assert "try again" not in labels
    assert step3.decision["person_only"] is True and step3.decision["auto_pick_after_seconds"] is None


def test_a_picture_unit_climbs_to_the_other_model_and_asks_picture_fix():
    ladder = Ladder("picture", "picture/slide-014", run_id="run-1")
    calls, step = walk(ladder)
    assert calls == [1, 1, 1, 3]
    assert step.decision["id"] == "picture_fix"
    assert step.decision["choices"][0]["label"] == "Use this one"
    assert step.decision["choices"][0]["recommended"] and step.decision["choices"][0]["key"] == "A"
    assert "Try again" in [c["label"] for c in step.decision["choices"]]
    # R16/R22: a silent picture is sent again once, then climbs to the other model (rung 3).
    ladder2 = Ladder("picture", "picture/slide-014", run_id="run-1")
    assert ladder2.start().rung == 1
    ladder2.force_rung(3)
    assert ladder2.start().rung == 3


def test_a_question_only_the_person_can_fix_opens_at_once_without_using_a_rung():
    ladder = Ladder("bulk", "copy/slide-002", run_id="run-1")
    step = ladder.failed("I need you to say what the offer is called.", ask="unit_fix")
    assert step.action == "ask" and step.decision["id"] == "unit_fix"
    assert step.decision["question"].endswith("?") and "What should I do?" in step.decision["question"]
    assert ladder.calls_at_rung == 0 and ladder.rung == 1


def test_every_question_has_at_most_four_choices_one_recommended_and_plain_words():
    for kind, names in (("bulk", ["copy_fix", "unit_fix"]), ("picture", ["picture_fix"])):
        for passes in range(3):
            ladder = Ladder(kind, f"piece/slide-00{passes}", run_id="run-1", passes=passes)
            step = walk(ladder)[1]
            q = step.decision
            assert 1 <= len(q["choices"]) <= 4
            assert sum(1 for c in q["choices"] if c.get("recommended")) == 1
            assert q["recommended"] == next(c["key"] for c in q["choices"] if c.get("recommended"))
            assert q["question"].endswith("?")
            assert not re.search(r"[_/\\{}\[\]:]|AF-|P\d-|\.(py|json)\b", q["question"]), q["question"]
            assert [c["key"] for c in q["choices"]] == sorted({c["key"] for c in q["choices"]})


def test_the_silence_limits_are_the_spec_starting_values():
    assert silence_limit("bulk") == 3 * 60
    assert silence_limit("strong") == 8 * 60
    assert silence_limit("picture") == 10 * 60
    assert silence_limit("page_install") == 10 * 60
    assert PICTURE_RESEND_SECONDS == 10 * 60
    assert RETRIES_ON_RUNG_1 == 2


def test_the_strong_writer_ladder_has_the_same_bound_as_the_bulk_writer():
    ladder = Ladder("strong", "plan/outline", run_id="run-1")
    calls, _ = walk(ladder)
    assert len(calls) == 1 + RETRIES_ON_RUNG_1 + 3  # 1 first, 2 retries, repair, next writer, strong


def test_a_typed_answer_that_is_not_a_choice_still_clears_the_open_question():
    ladder = Ladder("bulk", "copy/slide-001", run_id="run-1")
    walk(ladder)  # ends at the rung 5 question
    assert ladder.open_question is not None
    try:
        ladder.answer("make the words shorter please")
    except ValueError:
        pass
    else:
        raise AssertionError("a typed free-text answer is not one of the choices")
    assert ladder.open_question is None
    assert ladder.start().action == "try"  # the next failed() must not raise "already open"
