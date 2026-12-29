"""U7 runner core: rows AT2, AT3, AT7, AT9, AT16 and the rules under them. Fake providers only."""
import ast
import json
import os
import re
import sys
import threading
import time
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

from helpers import (FakeClock, FakeRoom, FakeWriter, answer, decisions, events, lane,  # noqa: E402
                     ledger, make_run, open_questions, run_state, start, unit_states, wait_for)
from runner import ladder as ladder_module  # noqa: E402
from runner import ledger as ledger_module  # noqa: E402
from runner import money as money_module  # noqa: E402
from runner import runner as runner_module  # noqa: E402
from runner import unit_api  # noqa: E402
from runner.money import MoneyGuard, PlanCost, plan_cost  # noqa: E402
from runner.run_folder import RUN_STATES  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Answer, Done, Failed, Unit  # noqa: E402

RUNNER_FILES = [SCRIPTS / "runner" / name for name in ("runner.py", "ladder.py", "money.py")]
FORBIDDEN_STATES = {"blocked", "parked", "failed", "partial"}


# --- helpers written for the tests ---------------------------------------------------------------

def state_values(source):
    """Every string the code uses as a state: dict values under a 'state' key, comparisons with a
    state field, and module variables whose name holds STATE."""
    tree, found = ast.parse(source), set()

    def add(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.add(node.value)
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            for item in node.elts:
                add(item)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "state":
                    add(value)

    def is_state(node):
        if isinstance(node, ast.Attribute):
            return node.attr == "state"
        if isinstance(node, ast.Name):
            return "state" in node.id.lower()
        if isinstance(node, ast.Subscript):
            return isinstance(node.slice, ast.Constant) and node.slice.value == "state"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            return bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == "state"
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            if any(isinstance(t, ast.Name) and "STATE" in t.id.upper() for t in node.targets):
                add(node.value)
            if any(is_state(t) for t in node.targets):
                add(node.value)
        if isinstance(node, ast.Dict):
            add(node)
        if isinstance(node, ast.Compare) and is_state(node.left):
            for comp in node.comparators:
                add(comp)
    return found


def test_at2_no_forbidden_unit_or_run_state_anywhere_in_the_runner():
    found = set()
    for path in RUNNER_FILES:
        found |= state_values(path.read_text(encoding="utf-8"))
    found |= set(unit_api.STATES) | set(ledger_module.UNIT_STATES) | set(RUN_STATES)
    assert set(unit_api.STATES) == {"waiting", "ready", "started", "done", "asking"}
    assert set(RUN_STATES) == {"asking", "working", "working_and_waiting_on_you", "done", "stopped_by_you"}
    assert sum(1 for name in FORBIDDEN_STATES if name in found) == 0
    assert not (FORBIDDEN_STATES & found)


def test_at2_one_unit_failing_forever_and_an_open_decision_do_not_hold_other_lanes(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path, asked=("deck", "speech", "emails", "sales_page"))

    def fails_forever(given):
        return Failed("the words did not come back")

    def needs_person(given):
        return Failed("I need you to connect your page account.", ask="connect_pages")

    def good(given):
        return given.save(given.writer.write("shared", "own").text)

    def picture(given):
        return given.save(b"png")

    units = [
        Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", fails_forever),
        Unit("install/sales", "sales_page", "page_install", "pages/sales-install.json", needs_person),
        Unit("script/slide-001", "speech", "bulk", "speech/slide-001.txt", good),
        Unit("email/email-001", "emails", "bulk", "extras/email-001.json", good),
        Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", picture),
    ]
    runner = Runner(run_dir, modules=[lane(units)], writer=FakeWriter(), provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread = start(runner)
    wait_for(lambda: len(events(run_dir, "decision_opened")) == 2
             and run_state(run_dir) == "working_and_waiting_on_you"
             and all(unit_states(run_dir).get(name) == "done"
                     for name in ("script/slide-001", "email/email-001", "picture/slide-001"))
             and unit_states(run_dir).get("copy/slide-001") == "asking"
             and unit_states(run_dir).get("install/sales") == "asking")
    assert run_state(run_dir) == "working_and_waiting_on_you"
    states = unit_states(run_dir)
    assert states["copy/slide-001"] == "asking" and states["install/sales"] == "asking"
    assert states["script/slide-001"] == states["email/email-001"] == states["picture/slide-001"] == "done"
    assert not (set(states.values()) & FORBIDDEN_STATES)
    runner.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()


# --- AT3: the ladder, end to end through the runner ---------------------------------------------

def test_at3_six_calls_then_two_try_agains_of_five_calls_and_a_third_question_without_try_again(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    writer = FakeWriter(fail=True)
    bad = "copy/slide-005"

    def write_copy(given):
        answer_text = given.writer.write("You write one slide.", "Slide 5")
        return given.save(answer_text.text)

    other = Unit("plan/outline", "plan", "strong", "plan/outline.json", lambda given: given.save("outline"))
    units = [Unit(bad, "deck", "bulk", "copy/slide-005.json", write_copy), other]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(events(run_dir, "decision_opened")) == 1)
        assert writer.calls == 6, "first try, 2 retries, repair, next writer, strong writer; no more"
        assert [line["rung"] for line in events(run_dir, "started", bad)] == [1, 1, 1, 2, 3, 4]
        assert unit_states(run_dir)["plan/outline"] == "done", "no other unit is held"
        first = open_questions(run_dir)[0]
        assert first["id"] == "copy_fix" and any(c["label"] == "Try again" for c in first["choices"])
        assert first["choices"][0]["label"] == "Use this version" and first["choices"][0]["recommended"]

        answer(run_dir, bad, "Try again")
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 2 and len(open_questions(run_dir)) == 1)
        assert writer.calls == 11, "5 more calls after the first Try again"
        assert [line["rung"] for line in events(run_dir, "started", bad)[6:]] == [1, 1, 2, 3, 4]

        answer(run_dir, bad, "Try again")
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 3 and len(open_questions(run_dir)) == 1)
        assert writer.calls == 16, "5 more calls after the second Try again"
        assert [line["rung"] for line in events(run_dir, "started", bad)[11:]] == [1, 1, 2, 3, 4]

        third = open_questions(run_dir)[0]
        labels = [c["label"].lower() for c in third["choices"]]
        assert "try again" not in labels
        assert third["person_only"] is True and third["auto_pick_after_seconds"] is None

        clock.advance(60 * 60)  # an hour with nobody answering
        time.sleep(0.2)
        assert writer.calls == 16, "nothing more is called while the question waits"
        time.sleep(0.05)
        assert len(events(run_dir, "decision_opened")) == 3 and len(open_questions(run_dir)) == 1
        assert len(decisions(run_dir)) == 5  # 3 open lines and 2 answers
        wait_for(lambda: unit_states(run_dir).get(bad) == "asking"
                 and run_state(run_dir) == "working_and_waiting_on_you")
        assert thread.is_alive()  # the runner is still alive, waiting for the person
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


# --- AT7: no 128 cap, 1.5x then 3x the guess, a price that cannot be read ------------------------

def test_at7_a_150_slide_run_makes_150_first_pass_prompt_calls_with_no_refusal(tmp_path):
    run_dir = make_run(tmp_path, asked=("deck",))
    writer = FakeWriter()

    def write_prompt(given):
        return given.save(given.writer.write("You write one slide.", given.unit.name).text)

    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt", write_prompt)
             for n in range(1, 151)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=500,
                    safe_width=FakeRoom(1000), money=MoneyGuard(100.0))
    thread = start(runner)
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert writer.calls == 150 and len(writer.starts) == 150
    assert len(events(run_dir, "done")) == 150
    assert {line["rung"] for line in events(run_dir, "started")} == {1}
    assert run_state(run_dir) == "done"
    assert decisions(run_dir) == []


def test_at7_spend_at_1_6_times_opens_one_question_holds_only_new_paid_work_and_doubles_the_line(tmp_path):
    run_dir = make_run(tmp_path, asked=("deck", "plan"))
    writer = FakeWriter()
    p8_started = threading.Event()

    def paid(slide):
        def work(given):
            if slide == 8:
                p8_started.set()
                time.sleep(0.45)
            return given.save(f"prompt {slide}", dollars=0.4)
        return Unit(f"prompt/slide-{slide:03d}", "deck", "bulk", f"prompts/slide-{slide:03d}.txt", work,
                    needs=("prompt/slide-007", "plan/gate") if slide == 8 else ())

    gate = Unit("plan/gate", "plan", "local", "plan/gate.txt", lambda given: given.save("ok"))
    local_after_paid = Unit("powerpoint/deck", "deck", "local", "delivery/deck.pptx",
                            lambda given: given.save("pptx"), needs=("prompt/slide-004",))
    units = [paid(n) for n in range(1, 9)] + [gate, local_after_paid]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=4,
                    safe_width=FakeRoom(100), money=MoneyGuard(1.0))
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(events(run_dir, "decision_opened")) >= 1 and
                 unit_states(run_dir).get("powerpoint/deck") == "done" and
                 unit_states(run_dir).get("plan/gate") == "done")
        states = unit_states(run_dir)
        assert all(states[f"prompt/slide-{n:03d}"] == "done" for n in (1, 2, 3, 4))
        assert all(states[f"prompt/slide-{n:03d}"] == "ready" for n in (5, 6, 7))
        assert states["prompt/slide-008"] == "waiting"
        assert not events(run_dir, "started", "prompt/slide-005")
        first = open_questions(run_dir)[0]
        assert first["id"] == "over_budget" and first["person_only"] is True
        assert first["auto_pick_after_seconds"] is None
        assert "costing more than I guessed" in first["question"]
        assert run_state(run_dir) == "working_and_waiting_on_you"
        time.sleep(0.15)
        assert len(open_questions(run_dir)) == 1 and len(events(run_dir, "decision_opened")) == 1  # exactly one
        assert not events(run_dir, "started", "prompt/slide-005")

        answer(run_dir, None, "A")  # yes, keep going
        wait_for(lambda: p8_started.is_set() and
                 all(unit_states(run_dir).get(f"prompt/slide-{n:03d}") == "done" for n in (5, 6, 7)))
        assert len(open_questions(run_dir)) == 0 and len(events(run_dir, "decision_opened")) == 1, \
            "no second question until spend passes 3 times the guess (2.8 <= 3.0)"
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 2)
        wait_for(lambda: unit_states(run_dir).get("prompt/slide-008") == "done")  # spend 3.2 passes 3 x 1.0
        second = open_questions(run_dir)[0]
        assert second["id"] == "over_budget" and second["person_only"] is True
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_at7_a_price_reader_that_fails_shows_the_line_and_the_run_still_starts(tmp_path):
    last = tmp_path / "last.json"
    from runner.money import read_picture_price
    read_picture_price(lambda: 0.06, last_path=last, today="2026-12-22")
    cost = plan_cost(PlanCost(slides=4, writing_dollars=0.01), reader=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
                     last_path=last, today="2026-12-23")
    assert cost.line == "I could not read today's price. My guess uses the last price I saw on 2026-12-22."

    run_dir = make_run(tmp_path)
    writer = FakeWriter()
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("shared", "own").text))
    runner = Runner(run_dir, modules=[lane([unit])], writer=writer, provider_limit=10,
                    safe_width=FakeRoom(100), money=cost)
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert len(events(run_dir, "done")) == 1 and decisions(run_dir) == []


# --- AT9: width = the smallest of ready, provider limit and safe width ---------------------------

def test_at9_100_ready_prompt_units_are_all_in_flight_within_5_seconds(tmp_path):
    run_dir = make_run(tmp_path, asked=("deck",))
    writer = FakeWriter(delay=0.4)
    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt",
                  lambda given: given.save(given.writer.write("shared", "own").text)) for n in range(1, 101)]
    room = FakeRoom(1000)
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=500,
                    safe_width=room, money=MoneyGuard(100.0))
    begin = time.monotonic()
    thread = start(runner)
    thread.join(timeout=20)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert writer.calls == 100 and len(writer.starts) == 100
    assert writer.most == 100, "all 100 were in flight together"
    assert max(writer.starts) - begin <= 5.0, "all 100 were in flight within 5 seconds"
    assert room.calls, "safe_width.room() was asked"


def test_at9_a_slow_disk_does_not_delay_starting_ready_prompt_units(tmp_path, monkeypatch):
    real_save, spent = os.fsync, []

    def slow_save(fd):  # a busy disk: 20 ms for each save that reaches it
        began = time.monotonic()
        real_save(fd)
        time.sleep(0.02)
        spent.append(time.monotonic() - began)

    monkeypatch.setattr(os, "fsync", slow_save)
    run_dir = make_run(tmp_path, asked=("deck",))
    writer = FakeWriter(delay=0.4)
    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt",
                  lambda given: given.save(given.writer.write("shared", "own").text)) for n in range(1, 101)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=500,
                    safe_width=FakeRoom(1000), money=MoneyGuard(100.0))
    begin = time.monotonic()
    thread = start(runner)
    thread.join(timeout=60)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert spent, "the slow disk was used"
    assert writer.calls == 100 and len(writer.starts) == 100
    assert writer.most == 100, "all 100 were in flight together on a slow disk"
    assert max(writer.starts) - begin <= 5.0, (
        f"all 100 were in flight within 5 seconds on a slow disk: took {max(writer.starts) - begin:.2f}s, "
        f"the last unit started {sum(spent):.2f}s after saves in total")
    assert all(line["event"] in ("ready", "started", "done")
               for line in (json.loads(raw) for raw in (run_dir / "ledger.jsonl").read_text().splitlines()))

@pytest.mark.parametrize("provider, safe, expected", [(3, 100, 3), (100, 4, 4), (2, 2, 2)])
def test_width_is_the_smallest_of_ready_provider_and_computer(tmp_path, provider, safe, expected):
    run_dir = make_run(tmp_path)
    writer = FakeWriter(delay=0.08)
    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt",
                  lambda given: given.save(given.writer.write("shared", "own").text)) for n in range(1, 11)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=provider,
                    safe_width=FakeRoom(safe), money=MoneyGuard(100.0), tick_seconds=0.005)
    thread = start(runner)
    thread.join(timeout=20)
    assert not thread.is_alive()
    assert writer.calls == 10 and writer.most == expected


# --- AT16: a silent picture is re-sent once; other kinds are marked lost and still finish --------

class FakeKie:
    """The first task never finishes; the second one does."""

    def __init__(self):
        self.starts = []
        self.looks = []
        self.lock = threading.Lock()

    def start(self, tag):
        with self.lock:
            self.starts.append(tag)
            return f"job-{len(self.starts)}"

    def look(self, task_id):
        with self.lock:
            self.looks.append(task_id)
        return b"png" if task_id == "job-2" else None


def test_at16_a_picture_that_never_finishes_is_resent_once_at_10_minutes_and_still_ends_done(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path, asked=("deck",))
    kie = FakeKie()

    def make_picture(given):
        ids = list(given.task_ids)
        if not ids:
            if given.open_tag:
                given.send("possible_double_pay", tag=given.open_tag)
            tag = given.new_tag()
            given.send("submitting", tag=tag)
            task_id = kie.start(tag)
            given.send("submitted", tag=tag, task_id=task_id)
            ids.append(task_id)
        while True:
            for task_id in list(ids):
                picture = kie.look(task_id)
                if picture:
                    return given.save(picture)
            if given.overdue():
                tag = given.new_tag()
                given.send("submitting", tag=tag)
                task_id = kie.start(tag)
                given.send("resent", tag=tag, task_id=task_id)
                ids.append(task_id)
            time.sleep(0.01)

    unit = Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", make_picture)
    runner = Runner(run_dir, modules=[lane([unit])], writer=None, provider_limit=10,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock, tick_seconds=0.01)
    thread = start(runner)
    wait_for(lambda: len(events(run_dir, "submitted")) == 1)
    assert len(kie.starts) == 1 and not events(run_dir, "resent")
    clock.advance(601)  # ten minutes and one second
    wait_for(lambda: len(events(run_dir, "done")) == 1)
    thread.join(timeout=5)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert len(events(run_dir, "resent")) == 1 and len(kie.starts) == 2
    tasks = {line["task_id"] for line in ledger(run_dir) if line["event"] in ("submitted", "resent")}
    assert tasks == {"job-1", "job-2"}, "both task ids are written down"
    assert events(run_dir, "done")[0]["file"] == "renders/slide-001.png"


@pytest.mark.parametrize("kind, name, lane_name, makes", [
    ("bulk", "copy/slide-001", "deck", "copy/slide-001.json"),
    ("strong", "plan/outline", "plan", "plan/outline.json"),
    ("page_install", "install/sales", "sales_page", "pages/sales-install.json"),
])
def test_at16_a_unit_silent_past_its_limit_is_marked_lost_and_still_ends_done(tmp_path, kind, name, lane_name, makes):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    limit = ladder_module.silence_limit(kind)
    calls, lock = [], threading.Lock()

    def work(given):
        with lock:
            calls.append(1)
            number = len(calls)
        if number == 1:
            clock.advance(limit + 1)
            time.sleep(0.3)
            return given.save("too late")
        return given.save("made")

    unit = Unit(name, lane_name, kind, makes, work)
    runner = Runner(run_dir, modules=[lane([unit])], writer=FakeWriter(), provider_limit=10,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock, tick_seconds=0.01)
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert len(events(run_dir, "lost", name)) == 1
    assert len(events(run_dir, "done", name)) == 1
    events_in_order = [line["event"] for line in ledger(run_dir) if line.get("unit") == name]
    assert events_in_order.index("lost") < events_in_order.index("done")
    assert [line["rung"] for line in events(run_dir, "started", name)] == [1, 1], "lost uses no rung"
    wait_for(lambda: len(calls) == 2, timeout=2)
    assert unit_states(run_dir)[name] == "done"


def test_after_a_try_is_given_up_send_and_save_raise(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    seen, calls_guard, started = {}, threading.Lock(), []

    def work(given):
        with calls_guard:
            started.append(1)
            first = len(started) == 1
        if first:
            clock.advance(181)
            time.sleep(0.25)
            try:
                given.send("submitting", tag="late-tag")
                seen["send"] = None
            except Exception as exc:  # noqa: BLE001
                seen["send"] = exc
            try:
                given.save("late picture")
                seen["save"] = None
            except Exception as exc:  # noqa: BLE001
                seen["save"] = exc
            return Failed("too late")
        return given.save("made")

    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", work)
    runner = Runner(run_dir, modules=[lane([unit])], writer=FakeWriter(), provider_limit=10,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock, tick_seconds=0.01)
    thread = start(runner)
    thread.join(timeout=5)
    wait_for(lambda: "send" in seen and "save" in seen, timeout=2)
    assert isinstance(seen["send"], RuntimeError) and "over" in str(seen["send"])
    assert isinstance(seen["save"], RuntimeError) and "over" in str(seen["save"])
    assert [line["tag"] for line in events(run_dir, "submitting")] == []
    assert len(events(run_dir, "lost")) == 1 and len(events(run_dir, "done")) == 1


# --- duties the contract leaves to the runner ----------------------------------------------------

def test_warns_when_the_environment_turns_the_memory_reader_off(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    notes = []
    unit = Unit("plan/gate", "plan", "local", "plan/gate.txt", lambda given: given.save("ok"))
    monkeypatch.setenv("PRESENTATION_HARDWARE_BUDGET", "0")
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10, safe_width=FakeRoom(100),
                    money=MoneyGuard(100.0), warn=notes.append)
    thread = start(runner)
    thread.join(timeout=5)
    assert any("PRESENTATION_HARDWARE_BUDGET=0" in note for note in notes)
    assert runner.warnings


def test_no_warning_when_the_memory_reader_is_left_on(tmp_path, monkeypatch):
    monkeypatch.delenv("PRESENTATION_HARDWARE_BUDGET", raising=False)
    run_dir = make_run(tmp_path)
    notes = []
    unit = Unit("plan/gate", "plan", "local", "plan/gate.txt", lambda given: given.save("ok"))
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10, safe_width=FakeRoom(100),
                    money=MoneyGuard(100.0), warn=notes.append)
    thread = start(runner)
    thread.join(timeout=5)
    assert notes == []


def test_safe_width_room_is_asked_at_least_once_a_second(tmp_path):
    run_dir = make_run(tmp_path)
    room = FakeRoom(100)

    def slow(given):
        time.sleep(1.1)
        return given.save("late but alive")

    unit = Unit("clip/slide-001", "video", "local", "clips/slide-001.mp4", slow)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10, safe_width=room,
                    money=MoneyGuard(100.0), tick_seconds=0.02, idle_seconds=0.1)
    thread = start(runner)
    thread.join(timeout=5)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert len(room.times) >= 3
    gaps = [later - earlier for earlier, later in zip(room.times, room.times[1:])]
    assert max(gaps) <= 1.0, f"a gap of {max(gaps):.2f}s between room() calls"


# --- the rest of what the lane contract asks the runner to honour --------------------------------

def test_a_lane_with_after_is_asked_only_once_its_units_are_done(tmp_path):
    run_dir = make_run(tmp_path)
    seen = []

    def second_units(run_dir, asked):
        seen.append(unit_states(run_dir).get("copy/slide-001"))
        return [Unit("powerpoint/deck", "deck", "local", "delivery/deck.pptx", lambda given: given.save("pptx"))]

    first = lane([Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", lambda given: given.save("copy"))])
    second = types.SimpleNamespace(AFTER=("copy/slide-001",), units=second_units)
    runner = Runner(run_dir, modules=[first, second], provider_limit=10, safe_width=FakeRoom(100),
                    money=MoneyGuard(100.0))
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert seen == ["done"]
    assert set(unit_states(run_dir).values()) == {"done"}


def test_at_once_caps_how_many_units_of_one_step_run_together(tmp_path):
    run_dir = make_run(tmp_path)
    writer = FakeWriter(delay=0.1)
    cap = lambda: 2  # noqa: E731
    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt",
                  lambda given: given.save(given.writer.write("shared", "own").text), at_once=cap)
             for n in range(1, 6)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=100,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), tick_seconds=0.005)
    thread = start(runner)
    thread.join(timeout=15)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert writer.calls == 5 and writer.most == 2


def test_a_service_that_says_slow_down_is_a_wait_not_a_failure(tmp_path):
    run_dir = make_run(tmp_path)
    rungs = []

    def work(given):
        rungs.append(given.rung)
        if len(rungs) == 1:
            return Failed("The picture service is busy right now.", hold="kie", wait_seconds=0.05, tag="t1")
        return given.save("picture")

    unit = Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", work)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10, safe_width=FakeRoom(100),
                    money=MoneyGuard(100.0))
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert rungs == [1, 1], "a slow-down uses no rung"
    assert not events(run_dir, "failed")
    [slow] = events(run_dir, "provider_slow_down")
    assert slow["provider"] == "kie" and slow["tag"] == "t1" and slow["wait_seconds"] == 0.05
    assert len(events(run_dir, "done")) == 1


def test_a_check_can_send_the_unit_it_checked_back_once(tmp_path):
    run_dir = make_run(tmp_path)
    calls = {"picture": 0, "check": 0}
    reasons = []

    def make_picture(given):
        calls["picture"] += 1
        return given.save("first try" if calls["picture"] == 1 else "second try")

    def check(given):
        calls["check"] += 1
        reasons.append(given.last_reason)
        if calls["check"] == 1:
            return Failed("The words in this picture are wrong.", redo="picture/slide-001")
        return given.save("passed")

    units = [
        Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", make_picture),
        Unit("picture_check/slide-001", "deck", "check", "checks/picture-slide-001.json", check,
             needs=("picture/slide-001",)),
    ]
    runner = Runner(run_dir, modules=[lane(units)], writer=FakeWriter(), provider_limit=10,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0))
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert calls == {"picture": 2, "check": 2}
    assert reasons[1] == "The words in this picture are wrong."
    [back] = events(run_dir, "failed", "picture_check/slide-001")
    assert back["redo"] == "picture/slide-001" and back["rung"] == 1
    assert (run_dir / "renders/slide-001.png").read_text() == "second try"
    assert (run_dir / "checks/picture-slide-001.json").read_text() == "passed"


# --- repair round 2 (check 1 defects D1-D5) ----------------------------------------------------------------

def _failing_copy_unit(bad, work=None):
    def write_copy(given):
        return given.save(given.writer.write("You write one slide.", "Slide 5").text)
    return Unit(bad, "deck", "bulk", "copy/slide-005.json", work or write_copy)


def test_a_typed_answer_does_not_crash_the_next_failure_cycle(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    writer = FakeWriter(fail=True)
    bad = "copy/slide-005"
    other = Unit("plan/outline", "plan", "strong", "plan/outline.json", lambda given: given.save("outline"))
    runner = Runner(run_dir, modules=[lane([_failing_copy_unit(bad), other])], writer=writer,
                    provider_limit=20, safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and writer.calls == 6)
        answer(run_dir, bad, "make the words shorter please")  # typed free text, not a choice label
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 2)
        assert thread.is_alive(), "the runner must not crash on the next failed try"
        assert writer.calls == 12  # a fresh pass: 1 + 2 retries, repair, next writer, strong writer
        assert [line["rung"] for line in events(run_dir, "started", bad)[6:]] == [1, 1, 1, 2, 3, 4]
        assert unit_states(run_dir)["plan/outline"] == "done"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_question_open_at_restart_can_be_answered_after_restart(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    writer = FakeWriter(fail=True)
    bad = "copy/slide-005"
    units = [_failing_copy_unit(bad)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread = start(runner)
    wait_for(lambda: len(open_questions(run_dir)) == 1 and writer.calls == 6)
    runner.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()
    runner2 = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=20,
                     safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread2 = start(runner2)
    try:
        answer(run_dir, bad, "Try again")
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 2)
        assert thread2.is_alive()
        assert writer.calls == 11  # passes restored: the repeat pass is 5 calls, not 6
        assert [line["rung"] for line in events(run_dir, "started", bad)[6:]] == [1, 1, 2, 3, 4]
    finally:
        runner2.stop()
        thread2.join(timeout=5)
    assert not thread2.is_alive()


def test_an_answer_given_while_the_runner_was_stopped_is_applied_on_restart(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path)
    writer = FakeWriter(fail=True)
    bad = "copy/slide-005"
    seen_answers = []

    def work(given):
        seen_answers.append(given.answer)
        if given.answer is None:
            return given.save(given.writer.write("You write one slide.", "Slide 5").text)
        return given.save("fixed with the person's words")

    units = [_failing_copy_unit(bad, work)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread = start(runner)
    wait_for(lambda: len(open_questions(run_dir)) == 1 and writer.calls == 6)
    runner.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()
    answer(run_dir, bad, "Let me tell you what to change")  # answered while no runner is running
    runner2 = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=20,
                     safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock)
    thread2 = start(runner2)
    thread2.join(timeout=10)
    assert not thread2.is_alive() and run_state(run_dir) == "done"
    assert writer.calls == 6, "the rerun used the answer instead of a new writer call"
    assert seen_answers and seen_answers[-1] is not None and seen_answers[-1].get("state") == "answered"
    assert unit_states(run_dir)[bad] == "done"


def test_a_picture_silent_before_any_submit_is_marked_lost_and_still_ends_done(tmp_path):
    clock = FakeClock(0.0)
    run_dir = make_run(tmp_path, asked=("deck",))
    calls, lock = [], threading.Lock()

    def work(given):
        with lock:
            calls.append(1)
            number = len(calls)
        if number == 1:
            clock.advance(601)  # 10 minutes of silence, and nothing was ever submitted
            time.sleep(0.3)
            return given.save(b"too late")
        return given.save(b"png")

    unit = Unit("picture/slide-001", "deck", "picture", "renders/slide-001.png", work)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10, safe_width=FakeRoom(100),
                    money=MoneyGuard(100.0), clock=clock, tick_seconds=0.01)
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done"
    assert len(events(run_dir, "lost", "picture/slide-001")) == 1
    assert len(events(run_dir, "done", "picture/slide-001")) == 1
    assert not events(run_dir, "submitted") and not events(run_dir, "resent")
    assert [line["rung"] for line in events(run_dir, "started", "picture/slide-001")] == [1, 1], \
        "a pre-submit loss uses no rung"
    wait_for(lambda: len(calls) == 2, timeout=2)


def test_no_cost_guess_warning_says_the_run_goes_on_and_paid_work_still_runs(tmp_path):
    run_dir = make_run(tmp_path)  # no plan/cost.json and no cost guess in RUN.json
    notes = []
    writer = FakeWriter()
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("shared", "own").text))
    runner = Runner(run_dir, modules=[lane([unit])], writer=writer, provider_limit=10,
                    safe_width=FakeRoom(100), warn=notes.append)  # money=None: no guess found
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done" and writer.calls == 1
    assert any("No usable cost guess was found" in note and "asks about cost once spending passes" in note
               for note in notes)
    assert not any("will ask before any new paid work" in note for note in notes)
    assert not events(run_dir, "decision_opened")
