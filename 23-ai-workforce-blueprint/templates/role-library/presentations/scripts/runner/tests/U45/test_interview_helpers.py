"""U45 interview helpers, box side: the cost guess (02 R7) that starts the run, on file answers, drafts.

Fake writers and a fake store only. Rows U45-AT7 (150 first-pass calls; 1.6x one question; no second
until 3x; a price that cannot be read still starts) and the helper half of U45-AT62 (a draft is shown,
never saved; made once; a writer that is out of reach costs nothing).
"""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
RUNNER = HERE.parents[1]
SCRIPTS = HERE.parents[2]
U7 = HERE.parent / "U7"
sys.path[:0] = [str(SCRIPTS), str(HERE), str(U7)]

from helpers import (FakeClock, FakeRoom, FakeWriter, answer, decisions, events, lane,  # noqa: E402
                     make_run, open_questions, run_state, start, unit_states, wait_for)
from runner import interview_helpers as ih  # noqa: E402
from runner import money  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit, UnitFailed  # noqa: E402

SOURCE = (RUNNER / "interview_helpers.py").read_text(encoding="utf-8")
SIGNATURE_90 = {"presentation_type": "signature", "duration_min": "90",
                "deliverables": "script, voice, workbook, video, sales_checkout, vsl_page"}


def test_at7_a_150_slide_run_from_the_real_guess_makes_150_first_pass_calls_with_no_refusal(tmp_path):
    answers = dict(SIGNATURE_90)
    guess = ih.cost_guess(answers, reader=lambda: 0.1, last_path=tmp_path / "last.json", today="2026-12-24")
    assert ih.cost_words(guess).startswith("about 23 dollars")
    run_dir = make_run(tmp_path, asked=("deck",))
    writer = FakeWriter()

    def write_prompt(given):
        return given.save(given.writer.write("You write one slide.", given.unit.name).text, dollars=0.1)

    units = [Unit(f"prompt/slide-{n:03d}", "deck", "bulk", f"prompts/slide-{n:03d}.txt", write_prompt)
             for n in range(1, 151)]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=500,
                    safe_width=FakeRoom(1000), money=guess)  # the answer the plan screen showed
    thread = start(runner)
    thread.join(timeout=30)
    assert not thread.is_alive()
    assert writer.calls == 150 and len(writer.starts) == 150
    assert len(events(run_dir, "done")) == 150
    assert {line["rung"] for line in events(run_dir, "started")} == {1}
    assert decisions(run_dir) == [], "15 dollars of spend is under 1.5 times the 23 dollar guess"
    assert run_state(run_dir) == "done"


def test_at7_spend_at_1_6_times_the_guess_opens_one_question_and_keeps_finished_work(tmp_path):
    answers = dict(SIGNATURE_90)
    answers["deliverables"] = "script, workbook"
    guess = ih.cost_guess(answers, reader=lambda: 0.1, last_path=tmp_path / "last.json", today="2026-12-24")
    each = round(guess.guess * 1.6 / 4, 6)  # 4 paid units pass 1.6 times the guess together; 8 would pass 3.2
    run_dir = make_run(tmp_path, asked=("deck", "plan"))
    writer = FakeWriter()
    gate = threading.Event()

    def paid(slide):
        def work(given):
            gate.wait(10) if slide == 1 else None
            return given.save(f"prompt {slide}", dollars=each)
        return Unit(f"prompt/slide-{slide:03d}", "deck", "bulk", f"prompts/slide-{slide:03d}.txt", work,
                    needs=("plan/gate",) if slide > 1 else ())

    local_after = Unit("powerpoint/deck", "deck", "local", "delivery/deck.pptx",
                       lambda given: given.save("pptx"), needs=("prompt/slide-001",))
    units = [paid(n) for n in range(1, 9)] + [Unit("plan/gate", "plan", "local", "plan/gate.txt",
                                                   lambda given: given.save("ok")), local_after]
    runner = Runner(run_dir, modules=[lane(units)], writer=writer, provider_limit=2,
                    safe_width=FakeRoom(100), money=guess)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(events(run_dir, "decision_opened")) >= 1,
                 timeout=20)
        gate.set()
        wait_for(lambda: unit_states(run_dir).get("prompt/slide-001") == "done"
                 and unit_states(run_dir).get("powerpoint/deck") == "done"
                 and unit_states(run_dir).get("plan/gate") == "done", timeout=20)
        first = open_questions(run_dir)[0]
        assert first["id"] == "over_budget" and first["person_only"] is True
        assert run_state(run_dir) == "working_and_waiting_on_you"
        time.sleep(0.15)
        assert len(open_questions(run_dir)) == 1 and len(events(run_dir, "decision_opened")) == 1
        answer(run_dir, "run", "A")
        wait_for(lambda: unit_states(run_dir).get("prompt/slide-002") == "done", timeout=20)
        assert len(events(run_dir, "decision_opened")) == 1, \
            "no second question until spend passes 3 times the guess"
        wait_for(lambda: len(events(run_dir, "decision_opened")) == 2, timeout=20)
        assert open_questions(run_dir)[0]["id"] == "over_budget"
    finally:
        gate.set()
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_save_cost_gives_the_runner_the_same_guess_and_a_price_that_cannot_be_read_still_runs(tmp_path):
    run_dir = make_run(tmp_path)
    last = tmp_path / "last.json"
    last.write_text(json.dumps({"dollars_per_picture": 0.06, "seen_on": "2026-12-22"}), encoding="utf-8")

    def offline():
        raise RuntimeError("no price today")

    answer_ = ih.save_cost(run_dir, SIGNATURE_90, reader=offline, last_path=last, today="2026-12-23")
    saved = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
    assert saved["guess"] == round(answer_.guess, 4) and saved["usd_per_credit"] == 0.005
    assert saved["line"] == "I could not read today's price. My guess uses the last price I saw on 2026-12-22."
    assert ih.cost_words(answer_).startswith("about ") and saved["line"] in ih.cost_words(answer_)
    writer = FakeWriter()
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json",
                lambda given: given.save(given.writer.write("shared", "own").text))
    runner = Runner(run_dir, modules=[lane([unit])], writer=writer, provider_limit=10,
                    safe_width=FakeRoom(100), money=None)  # reads plan/cost.json by itself
    thread = start(runner)
    thread.join(timeout=10)
    assert not thread.is_alive() and run_state(run_dir) == "done" and writer.calls == 1
    assert decisions(run_dir) == []


def test_a_box_that_never_saw_a_price_still_shows_a_guess_and_the_line(tmp_path):
    answer_ = ih.cost_guess(SIGNATURE_90, reader=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
                            last_path=tmp_path / "never-written.json", today="2026-12-24")
    # Skill 74's own written price, with the day it was written down
    assert answer_.price.per_picture > 0 and answer_.price.live is False
    assert answer_.line.startswith("I could not read today's price. My guess uses the last price I saw on 20")
    assert answer_.line in ih.cost_words(answer_)


def test_cost_formula_matches_r7_and_reads_nothing_typed(tmp_path):
    counts = ih.plan_counts(SIGNATURE_90)
    assert counts.slides == 117, "90 minutes at the Signature floor (plan lane's own rule)"
    assert counts.workbook_pictures == 9 + 5 and counts.page_pictures == 3 and counts.infographic_pictures == 0
    assert counts.voice_dollars == pytest.approx(90 * 900 * 15.00 / 1_000_000)
    assert counts.writing_dollars > 0
    plain = ih.plan_counts({"presentation_type": "from_scratch", "duration_min": "45", "deliverables": "script"})
    assert plain.picture_count == plain.slides and plain.page_pictures == 0 and plain.voice_dollars == 0
    no_price = re.sub(r"#[0-9a-fA-F]{6}", "", SOURCE)  # the three stand-in colors are not prices
    assert not re.search(r"\$\s*\d", no_price)
    assert not re.search(r"\b(?:deepseek|sunburst|v4|gpt-4)\b", SOURCE, re.I)
    assert ih.SLIDE_SIZE == "2K" and ih.SLIDE_QUALITY == "high"  # 05 section 5


def test_on_file_answers_come_only_from_this_business_and_only_what_it_said():
    intake = {"schema": "client-intake-answers/v1", "to_confirm": [], "answers": {
        "offer_name": {"value": "The Momentum Method", "status": "provided", "source": "client"},
        "audience": {"value": "Busy parents", "status": "provided", "source": "client"},
        "price": {"value": {"amount_minor": 49700, "currency": "USD"}, "status": "provided", "source": "client"},
        "deliverables": {"value": ["The course", "Weekly calls"], "status": "provided", "source": "client"},
        "brand_colors": {"value": ["navy", "gold"], "status": "provided", "source": "client"},
        "proof": {"value": "should not be shown", "status": "provided", "source": "client"}}}
    other = {"companyId": "someone-else", "ownerContext": {"bestCustomer": "Their customers"}}
    company = {"slug": "acme", "ownerContext": {"bestCustomer": "Busy parents, 30 to 50"},
               "brand": {"primary": "#1f2937", "accent": "#3b82f6", "text": "#f8fafc"}}
    assert ih.on_file_answers([other, company], "acme") == {"audience": "Busy parents, 30 to 50"}
    got = ih.on_file_answers([company, intake], "acme")
    assert got == {"audience": "Busy parents, 30 to 50", "offer_name": "The Momentum Method",
                   "final_price": "497", "offer_stack": "The course, Weekly calls", "brand_primary": "navy and gold"}
    suggested = {"answers": {"offer_name": {"value": "A guess", "status": "suggested", "source": "agent"},
                             "price": {"value": {"amount_minor": 1000, "currency": "EUR"}, "status": "provided", "source": "client"}}}
    assert ih.on_file_answers([suggested]) == {}


# --- drafts: a fake worker in memory, the same calls `refresh` makes ---------------------------------

class Board:
    """The worker's two answers routes and what the page would read back."""

    def __init__(self, answers=None, state="open"):
        self.answers = dict(answers or {})
        self.state = state
        self.showing = {}
        self.posts = 0

    def http(self, method, url, *, token=None, body=None):
        if method == "GET" and url.endswith("/answers"):
            rows = [{"question_id": k, "value": v} for k, v in self.answers.items()]
            return 200, {"session_status": self.state, "answers": rows}
        if method == "POST" and url.endswith("/helpers") and token == "box":
            self.posts += 1
            for part, fields in body.items():
                self.showing[part] = list(fields) if isinstance(fields, list) else dict(fields)
            return 200, {"status": "stored"}
        raise AssertionError(method + " " + url)


class ScriptedWriter:
    """Writes through the real UnitFailed/Failed shapes: one answer per task word, or a script of stops."""

    def __init__(self, stops=()):
        self.stops, self.calls = list(stops), []

    def writer_for(self, unit, rung):
        def write(shared, own):
            self.calls.append((unit.name, unit.kind, rung, own.splitlines()[0][:30]))
            if self.stops:
                stop = self.stops.pop(0)
                raise stop
            task = own.splitlines()[0]
            if "worries" in task:
                items = ["Stuck", "Tired", "Guilty"]
            elif "steps or secrets" in task:
                items = ["Set one goal", "Build one habit", "Check it weekly"]
            elif "titles" in task:
                items = ["Calm at Last", "The Sunday Reset", "Home Not Perfect"]
            elif "names" in task:
                items = ["The Calm Home Way", "The Quiet Plan", "Tidy Weekly"]
            else:
                raise AssertionError(task)
            return type("A", (), {"text": json.dumps({"items": items})})()
        return type("W", (), {"write": staticmethod(write)})()


SESSION = {"worker_url": "http://worker.test", "token": "t" * 32, "company_id": "acme"}
EARLY = {"presentation_type": "signature", "topic": "Calm homes", "audience": "busy parents", "goal": "just_learn",
         "tone": "Teacher + Storyteller", "source_kind": "start_fresh"}
MATERIAL = "Set a goal. Build a habit. Check each week."


def test_drafts_are_shown_once_made_once_and_never_saved_as_an_answer(tmp_path):
    board = Board(EARLY)
    writer = ScriptedWriter()
    look = lambda w: ih.refresh(SESSION, http=board.http, box_token="box", writers=w, notes_dir=tmp_path, material=MATERIAL)
    out = look(writer)
    assert sorted(out["made"]) == ["pain_points", "teaching_steps", "title"] and out["shown"]
    assert {c[1] for c in writer.calls} == {"bulk", "strong"} and {c[2] for c in writer.calls} == {1}
    assert board.answers == EARLY, "the board got no answer from a draft"
    assert board.posts == 2, "first the on-file part, then the drafts that landed"
    assert board.showing["drafts"]["title"] == ["Calm at Last", "The Sunday Reset", "Home Not Perfect"]
    assert board.showing["drafts"]["pain_points"] == "1. Stuck\n2. Tired\n3. Guilty"
    # again: nothing made, nothing shown twice
    out = look(writer)
    assert out["made"] == [] and len(writer.calls) == 3 and board.posts == 2, "nothing made, nothing posted twice"
    # a new answer: only the drafts that lean on it are made again
    board.answers["audience"] = "tired parents of toddlers"
    out = look(writer)
    assert sorted(out["made"]) == ["pain_points", "title"] and len(writer.calls) == 5
    # an answered question brings no draft; a changed topic redoes the steps
    board.answers["pain_points"] = "what the person typed"
    board.answers["topic"] = "A calm home"
    out = look(writer)
    assert sorted(out["made"]) == ["teaching_steps", "title"] and len(writer.calls) == 7
    assert "pain_points" not in board.showing["drafts"]
    # a draft that does not come back right is tried on the next writer once, then given up
    early2 = Board({"presentation_type": "signature", "topic": "Calm homes", "audience": "busy parents"})
    failing = ScriptedWriter(stops=[RuntimeError("bad 1"), RuntimeError("bad 2")])
    out = ih.refresh(SESSION, http=early2.http, box_token="box", writers=failing, notes_dir=tmp_path / "b2")
    assert out["failed"] == ["pain_points"] and [c[2] for c in failing.calls] == [1, 3]
    assert "pain_points" not in early2.showing.get("drafts", {}), "a draft that failed is not shown"
    # both tries failed once: the next look tries again, up to the call cap
    again = ScriptedWriter(stops=[RuntimeError("x")] * 2)
    out = ih.refresh(SESSION, http=early2.http, box_token="box", writers=again, notes_dir=tmp_path / "b2")
    assert out["failed"] == ["pain_points"] and len(again.calls) == 2
    capped = ScriptedWriter(stops=[RuntimeError("y")] * 2)
    out = ih.refresh(SESSION, http=early2.http, box_token="box", writers=capped, notes_dir=tmp_path / "b2")
    assert out["failed"] == ["pain_points"] and len(capped.calls) == 2, "the 5th and 6th tries"
    done = ScriptedWriter()
    ih.refresh(SESSION, http=early2.http, box_token="box", writers=done, notes_dir=tmp_path / "b2")
    assert done.calls == [], "no more paid tries for one draft in one interview"


def test_a_writer_that_is_out_of_reach_costs_nothing_and_a_closed_interview_makes_nothing(tmp_path):
    board = Board({"presentation_type": "signature", "topic": "Calm homes", "audience": "busy parents"})
    hold = UnitFailed(Failed("The writing service is busy right now.", hold="openrouter", wait_seconds=5))
    writer = ScriptedWriter(stops=[hold])
    out = ih.refresh(SESSION, http=board.http, box_token="box", writers=writer, notes_dir=tmp_path)
    assert out["made"] == [] and len(writer.calls) == 1
    notes = json.loads((tmp_path / ih.NOTES_FILE).read_text(encoding="utf-8"))
    assert notes["drafts"]["pain_points"]["state"] == "waiting" and notes["drafts"]["pain_points"]["calls"] == 0
    out = ih.refresh(SESSION, http=board.http, box_token="box", writers=ScriptedWriter(), notes_dir=tmp_path)
    assert "pain_points" in out["made"], "a hold is tried again on the next look"
    board.state = "complete"
    writer2 = ScriptedWriter()
    out = ih.refresh(SESSION, http=board.http, box_token="box", writers=writer2, notes_dir=tmp_path)
    assert out["state"] == "closed" and writer2.calls == []
    board.state = "open"
    board.http = lambda method, url, token=None, body=None: (503, {})
    out = ih.refresh(SESSION, http=board.http, box_token="box", writers=writer2, notes_dir=tmp_path)
    assert out["state"] == "later" and writer2.calls == []


def test_one_look_at_a_time(tmp_path):
    gate = threading.Event()

    def slow_http(method, url, token=None, body=None):
        gate.wait(5)
        return 200, {"session_status": "open", "answers": []}

    out = {}
    first = threading.Thread(target=lambda: out.update(first=ih.refresh(
        SESSION, http=slow_http, box_token="box", writers=ScriptedWriter(), notes_dir=tmp_path)))
    first.start()
    wait_for(lambda: (tmp_path / ("." + ih.NOTES_FILE + ".lock")).exists())
    time.sleep(0.05)
    out["second"] = ih.refresh(SESSION, http=slow_http, box_token="box", writers=ScriptedWriter(), notes_dir=tmp_path)
    gate.set()
    first.join(timeout=5)
    assert out["second"]["state"] == "busy" and out["first"]["state"] == "open"
