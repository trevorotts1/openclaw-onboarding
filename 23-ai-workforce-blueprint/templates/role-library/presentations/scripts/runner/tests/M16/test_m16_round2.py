"""M16 round two: the five points the controller read in round one.

1. The over_budget question must be visible and answerable at every door, once,
   with one opened line and one answered line, reminders but no timer pick;
   a question written the old way (unit null) must still be read.
2. A cost file must never silently turn the money guard off: a guess of 0 or a
   credit rate of 0 is healed from the last written-down Skill 74 price, and
   when even that cannot be read no file is left and the person is told.
3. write_page keeps only a page this run did not make itself (no simple-builder
   marker; a ledger done line proves nothing, because keeping a page writes one
   too -- round three), still audits its button and links, and tells the person
   when that audit fails without throwing the page away.
4. The delivery words about simple pages must be true for each page and said
   once per run.
5. The answer's ledger line must stand before the piece starts again, whoever
   answered, and no later answer line may rewind a started or done piece.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U7"), str(HERE.parent / "U18")]

import harness as H  # noqa: E402
import page_brief  # noqa: E402
from helpers import FakeRoom, events, lane, open_questions, start, unit_states, wait_for  # noqa: E402
from runner import deliver, interview_helpers as ih  # noqa: E402
from runner.decisions import Decisions  # noqa: E402
from runner.doors import claude, openclaw  # noqa: E402
from runner.ledger import Ledger, read_lines  # noqa: E402
from runner.money import MoneyGuard, over_budget_decision  # noqa: E402
from runner.run_folder import RunFolder, ensure_run_from_interview  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402

BASE = datetime.now().astimezone()  # from now, so the 7-day page link never runs out
SIMPLE_SALES = b"<html><body><!-- ZHC-SALES-CHECKOUT-BUILDER marker=ZHC-SC-test --><p>old simple</p></body></html>\n"
KEPT_CHECKOUT = b'<html><body><a href="https://example.test/order">Order</a></body></html>\n'
KEPT_SALES = b'<html><body><a href="https://example.test/checkout">Buy</a></body></html>\n'


def _folder(tmp_path, name="run"):
    run_dir = tmp_path / name
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    return run_dir


def _write_money_open(run_dir, *, unit="run", opened_at=None):
    guard = MoneyGuard(2.0)
    guard.record(dollars=3.5)
    guard.opened()
    dec = over_budget_decision(guard, run="run-1",
                               opened_at=(opened_at or BASE).isoformat(timespec="seconds"), blocks=[])
    if unit != "run":
        dec = dict(dec, unit=unit)
    with open(Path(run_dir) / "decisions.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(dec) + "\n")
    return dec


# ---- point 1: the budget question can be seen and answered --------------------


def test_r2_budget_question_is_visible_and_answerable_by_chat_and_page(tmp_path):
    run_dir = _folder(tmp_path)
    _write_money_open(run_dir)
    book = Decisions(run_dir)
    opened = book.current(open_only=True)
    assert len(opened) == 1 and opened[0]["id"] == "over_budget" and opened[0]["unit"] == "run"
    sent = []
    notices = claude.notify_open_decisions(run_dir, base_url="https://deck.example.test", notify=sent.append)
    assert len(notices) == 1 and notices[0]["sent"] is True, notices
    token = notices[0]["link"].rsplit("/d/", 1)[1]
    assert claude.answer_from_page(run_dir, token, "A")["answer"] == "A"
    assert book.get("over_budget", "run")["state"] == "answered"

    run_dir2 = _folder(tmp_path, "run2")
    _write_money_open(run_dir2)
    assert openclaw.handle_reply(run_dir2, "B") == "Saved your answer: B. Thank you."
    assert Decisions(run_dir2).get("over_budget", "run")["answer"] == "B"


def test_r2_budget_question_written_with_null_unit_before_the_update_is_still_read(tmp_path):
    run_dir = _folder(tmp_path)
    _write_money_open(run_dir, unit=None)
    book = Decisions(run_dir)
    found = book.get("over_budget", "run")
    assert found is not None and found["unit"] == "run" and found["state"] == "open"
    assert [d["id"] for d in book.current(open_only=True)] == ["over_budget"]
    saved = book.answer("over_budget", "run", "B", answered_from="chat")
    assert saved["state"] == "answered" and saved["answer"] == "B"


def test_r2_budget_question_reminds_but_the_timer_never_answers_it(tmp_path):
    run_dir = _folder(tmp_path)
    _write_money_open(run_dir)
    with RunFolder(run_dir) as folder:
        book = Decisions(run_dir, folder.ledger, clock=lambda: BASE + timedelta(hours=3))
        book.tick()
    lines = read_lines(run_dir / "ledger.jsonl")
    assert len([l for l in lines if l["event"] == "decision_opened"]) == 1
    assert len([l for l in lines if l["event"] == "reminder_sent"]) == 8
    assert not [l for l in lines if l["event"] == "picked_for_you"]
    assert Decisions(run_dir).get("over_budget", "run")["state"] == "open"


def test_r2_budget_answer_through_the_page_link_stops_new_paid_work_once(tmp_path):
    run_dir = _folder(tmp_path, "spend")
    calls = []

    def paid(number):
        def work(given):
            calls.append(number)
            return given.save("prompt %d" % number, dollars=0.8)
        return Unit("prompt/slide-%03d" % number, "deck", "bulk",
                    "prompts/slide-%03d.txt" % number, work)
    runner = Runner(run_dir, modules=[lane([paid(1), paid(2), paid(3)])], provider_limit=1,
                    safe_width=FakeRoom(100), money=MoneyGuard(1.0),
                    tick_seconds=0.01, idle_seconds=0.05)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1
                 and open_questions(run_dir)[0]["id"] == "over_budget", timeout=20)
        sent = []
        notices = claude.notify_open_decisions(run_dir, base_url="https://deck.example.test",
                                               notify=sent.append)
        assert len(notices) == 1 and notices[0]["sent"] is True, notices
        token = notices[0]["link"].rsplit("/d/", 1)[1]
        claude.answer_from_page(run_dir, token, "B")
        time.sleep(0.8)
        assert calls == [1, 2], "no means no new paid work"
        assert unit_states(run_dir).get("prompt/slide-003") != "done"
        lines = events(run_dir, "decision_opened") + events(run_dir, "decision_answered")
        assert len([l for l in lines if l["event"] == "decision_opened"]) == 1
        assert len([l for l in lines if l["event"] == "decision_answered"]) == 1
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


# ---- point 2: the guard is never silently off ---------------------------------


def _finished_chat_folder(root: Path):
    root.mkdir(parents=True)
    (root / "working" / "interview").mkdir(parents=True)
    (root / "working" / "copy").mkdir(parents=True)
    (root / "working" / "interview" / "intake_ledger.json").write_text(
        json.dumps({"status": "complete", "complete": True}), encoding="utf-8")
    (root / "working" / "interview" / "intake_transcript.json").write_text(
        json.dumps({"format": "sp-intake-transcript-v1", "driver_signature": "signed"}), encoding="utf-8")
    (root / "working" / "copy" / "intake.json").write_text(json.dumps({
        "interview_confirmed": True, "deck_type": "presentation", "run_id": "run-1",
        "answers": {"presentation_type": "from_scratch", "duration_min": "45",
                    "deliverables": "script", "teaching_steps": ["a", "b", "c"]}}), encoding="utf-8")
    return root


def test_r2_when_no_price_can_be_read_no_cost_file_is_left(tmp_path, monkeypatch):
    class NoEvidence:
        def load_price_evidence(self):
            raise OSError("no written-down price")
    monkeypatch.setattr(ih, "picture_price",
                        lambda adapter=None: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(ih, "_kie", lambda: NoEvidence())
    run_dir = _finished_chat_folder(tmp_path / "chat")
    ensure_run_from_interview(run_dir)
    assert (run_dir / "RUN.json").is_file(), "the run still starts"
    assert not (run_dir / "plan" / "cost.json").is_file(), \
        "a guess of 0 or a credit rate of 0 must not be saved as if it were a guard"


def _runner_with_cost_file(tmp_path, cost, name):
    from helpers import make_run
    run_dir = make_run(tmp_path / name)
    plan = run_dir / "plan"
    plan.mkdir(parents=True, exist_ok=True)
    (plan / "intake.json").write_text(json.dumps({
        "deck_type": "presentation", "interview_confirmed": True,
        "answers": {"presentation_type": "from_scratch", "duration_min": "45",
                    "deliverables": "script", "teaching_steps": ["a", "b", "c"]}}), encoding="utf-8")
    (plan / "cost.json").write_text(json.dumps(cost), encoding="utf-8")
    unit = Unit("copy/slide-001", "deck", "local", "copy/slide-001.json",
                lambda given: given.save("words"))
    notes = []
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10,
                    safe_width=FakeRoom(100), warn=notes.append,
                    tick_seconds=0.01, idle_seconds=0.05)
    thread = start(runner)
    thread.join(timeout=15)
    assert not thread.is_alive()
    return runner, notes


def test_r2_runner_heals_a_zero_credit_rate_from_the_written_down_price(tmp_path):
    runner, _notes = _runner_with_cost_file(
        tmp_path, {"guess": 2.0, "usd_per_credit": 0.0, "line": ""}, "rate0")
    assert runner._money.guess == 2.0
    assert runner._money.usd_per_credit > 0


def test_r2_runner_heals_a_zero_guess_from_the_written_down_price(tmp_path):
    runner, _notes = _runner_with_cost_file(
        tmp_path, {"guess": 0.0, "usd_per_credit": 0.0, "line": ""}, "guess0")
    assert runner._money.guess > 0
    assert runner._money.usd_per_credit > 0


# ---- point 3: a simple page can be made again ---------------------------------


def _signature_run(tmp_path):
    run_dir = H.make_run(tmp_path, asked=("sales_page", "checkout_page"))
    with RunFolder(run_dir) as folder:
        folder.update(pages="signature")
    handed = page_brief.hand_off_signature_pages(run_dir)
    assert handed["status"] == "handed_off"
    return run_dir


def _sales_unit(run_dir):
    return H.unit_named(run_dir, "page/sales", asked=("sales_page", "checkout_page"))


def test_r2_runs_own_simple_page_is_rebuilt_with_the_new_words(tmp_path):
    run_dir = _signature_run(tmp_path)
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(SIMPLE_SALES)
    data = dict(H.PAGE_REPLIES["sales"], headline="NEWHEADLINE987")
    H.write_copy(run_dir, "sales", data)
    H.write_design(run_dir, "sales")
    result = H.run_unit(_sales_unit(run_dir), run_dir, H.FakeWriter())
    assert not isinstance(result, Failed), result
    assert "NEWHEADLINE987" in out.read_text(encoding="utf-8"), "the second making must rebuild"


def test_r2_a_ledger_line_alone_never_makes_a_kept_page_the_runs_own(tmp_path):
    # Round three reversed round two's reading: the runner writes a done line when a
    # kept Signature page is saved, so that line cannot prove the run made the page.
    # Only the simple builders' marker proves that; without it the page stays as it is.
    run_dir = _signature_run(tmp_path)
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(KEPT_SALES)
    with open(run_dir / "ledger.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"event": "done", "lane": "sales_page", "unit": "page/sales",
                             "file": "pages/sales.html"}) + "\n")
    data = dict(H.PAGE_REPLIES["sales"], headline="LEDGERHEADLINE654")
    H.write_copy(run_dir, "sales", data)
    H.write_design(run_dir, "sales")
    result = H.run_unit(_sales_unit(run_dir), run_dir, H.FakeWriter())
    assert not isinstance(result, Failed), result
    assert out.read_bytes() == KEPT_SALES


def test_r2_finished_signature_page_is_kept(tmp_path):
    run_dir = _signature_run(tmp_path)
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(KEPT_SALES)
    H.write_copy(run_dir, "sales")
    H.write_design(run_dir, "sales")
    result = H.run_unit(_sales_unit(run_dir), run_dir, H.FakeWriter())
    assert not isinstance(result, Failed), result
    assert out.read_bytes() == KEPT_SALES


def test_r2_kept_page_failing_the_button_check_is_told_and_not_thrown_away(tmp_path):
    run_dir = _signature_run(tmp_path)
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    bad = b"<html><body>NO BUTTON HERE</body></html>\n"
    out.write_bytes(bad)
    H.write_copy(run_dir, "sales")
    H.write_design(run_dir, "sales")
    result = H.run_unit(_sales_unit(run_dir), run_dir, H.FakeWriter())
    assert isinstance(result, Failed), result
    assert out.read_bytes() == bad, "the kept page stays as it is"


# ---- point 4: the delivery sentence is true, once per run ----------------------


def _deliver_folder(tmp_path, sales, checkout):
    run_dir = H.make_run(tmp_path, asked=("sales_page", "checkout_page"))
    pages = run_dir / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    (pages / "sales.html").write_bytes(sales)
    (pages / "checkout.html").write_bytes(checkout)
    (pages / "signature-brief.json").write_text(json.dumps(
        {"status": "handed_off", "written": ["working/skills"], "briefs": []}), encoding="utf-8")
    return run_dir


def test_r2_delivery_sentence_is_true_for_each_page_and_said_once(tmp_path):
    run_dir = _deliver_folder(tmp_path, SIMPLE_SALES, KEPT_CHECKOUT)
    sales_notes = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "These are the simple pages." not in sales_notes
    assert "checkout page" in sales_notes and "kept as it is" in sales_notes, sales_notes
    checkout_notes = " ".join(deliver._notes(run_dir, "checkout_page"))
    assert "simple pages" not in checkout_notes.lower(), checkout_notes
    assert "Signature page brief is ready" not in checkout_notes, checkout_notes


def test_r2_delivery_sentence_for_all_simple_pages(tmp_path):
    run_dir = _deliver_folder(tmp_path, SIMPLE_SALES, SIMPLE_SALES)
    sales_notes = " ".join(deliver._notes(run_dir, "sales_page"))
    assert "These are the simple pages." in sales_notes
    assert "Signature page brief is ready" in sales_notes


# ---- point 5: the answer line stands before the piece starts again -------------


def test_r2_answer_line_stands_before_the_piece_is_made_again(tmp_path):
    from helpers import make_run
    run_dir = make_run(tmp_path)
    calls = []

    def needs_person(given):
        calls.append(given.unit.name)
        if given.answer is None:
            return Failed("I need you to connect your page account.", ask="connect_pages")
        return given.save("installed after the answer")

    unit = Unit("install/sales", "sales_page", "page_install", "pages/sales-install.json", needs_person)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=10,
                    safe_width=FakeRoom(50), money=MoneyGuard(100.0),
                    tick_seconds=0.01, idle_seconds=0.05, decision_tick_seconds=30.0)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1, timeout=20)
        Decisions(run_dir).answer("connect_pages", "install/sales", "A", answered_from="terminal")
        thread.join(timeout=20)
        assert not thread.is_alive()
        lines = read_lines(run_dir / "ledger.jsonl")
        answered = [i for i, l in enumerate(lines)
                    if l["event"] == "decision_answered" and l.get("unit") == "install/sales"]
        done = [i for i, l in enumerate(lines)
                if l["event"] == "done" and l.get("unit") == "install/sales"]
        assert len(answered) == 1, lines
        assert done and answered[0] < done[0], "the line must stand before the piece starts again"
        assert calls == ["install/sales", "install/sales"], "made again once, never paid twice"
        assert unit_states(run_dir)["install/sales"] == "done"
    finally:
        runner.stop()
        thread.join(timeout=5)


def test_r2_a_late_answer_line_does_not_rewind_a_started_or_done_piece(tmp_path):
    run_dir = _folder(tmp_path, "late")
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("<html><body>done page</body></html>\n", encoding="utf-8")
    (run_dir / "ledger.jsonl").write_text("".join(json.dumps(line) + "\n" for line in [
        {"event": "ready", "lane": "sales_page", "unit": "page/sales"},
        {"event": "decision_opened", "lane": "sales_page", "unit": "page/sales", "id": "unit_fix"},
        {"event": "done", "lane": "sales_page", "unit": "page/sales", "file": "pages/sales.html"},
        {"event": "decision_answered", "lane": "sales_page", "unit": "page/sales",
         "id": "unit_fix", "answer": "A"},
    ]), encoding="utf-8")
    book = Ledger(run_dir)
    try:
        assert book.units["page/sales"]["state"] == "done"
        assert book.is_done("page/sales")
    finally:
        book.close()


# ---- point 6 (M19 repair): a question about a done picture must not move it -----
# The check waits inside its own work for the picture_fix answer (unit = the picture,
# already done). The runner's tick writing decision_opened/answered for that unit must
# not put the picture back in line: only the check's own sent-back line may do that.


def test_r2_opened_and_answer_lines_do_not_move_a_done_or_started_piece(tmp_path):
    run_dir = _folder(tmp_path, "qdone")
    out = run_dir / "pages" / "sales.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("<html><body>done page</body></html>\n", encoding="utf-8")
    (run_dir / "ledger.jsonl").write_text("".join(json.dumps(line) + "\n" for line in [
        {"event": "ready", "lane": "sales_page", "unit": "page/sales"},
        {"event": "done", "lane": "sales_page", "unit": "page/sales", "file": "pages/sales.html"},
        {"event": "decision_opened", "lane": "sales_page", "unit": "page/sales", "id": "picture_fix"},
        {"event": "decision_answered", "lane": "sales_page", "unit": "page/sales",
         "id": "picture_fix", "answer": "A"},
    ]), encoding="utf-8")
    book = Ledger(run_dir)
    try:
        assert book.units["page/sales"]["state"] == "done"
        assert book.is_done("page/sales")
    finally:
        book.close()


def _u15harness():
    import importlib.util
    spec = importlib.util.spec_from_file_location("u15_harness_m16", HERE.parent / "U15" / "harness.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pic_setup(tmp_path, monkeypatch):
    h15 = _u15harness()
    fakes = h15.F
    from runner.lanes import picture_check, pictures  # noqa: E402
    run = tmp_path / "run"
    fakes.make_deck(run, 1, copies=h15.copies_for(1))
    fakes.isolate(monkeypatch, tmp_path)
    h15.patch_pictures(monkeypatch)
    fakes.fast_clock(monkeypatch, 50)
    kie = fakes.plug_in(monkeypatch, fakes.FakeKie())
    writers = h15.FakeWriters(failing=[1], problems=["The headline spells Blueprint wrong as Bluprint."])
    # shortcut: hold the check asleep between looks (50x fast clock: 200s -> 4s real) so the
    # runner's tick is certain to run before the check can read any answer. Upgrade: a gate
    # in picture_check._wait_for_decision the test can release.
    monkeypatch.setattr(picture_check, "POLL_SECONDS", 200)
    runner = h15.runner_for(run, [fakes.feeder(), pictures, picture_check], writers)
    return h15, fakes, run, kie, runner


def _pic_rows(run):
    path = Path(run) / "decisions.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and json.loads(line).get("id") == "picture_fix"
            and json.loads(line).get("unit") == "picture/slide-001"]


def _pic_wait_question(fakes, run, kie, at_least):
    fakes.wait_for(lambda: len(_pic_rows(run)) >= at_least and _pic_rows(run)[-1].get("state") == "open"
                   and len(kie.starts(1)) >= 4, limit=90)
    return _pic_rows(run)[-1]


def _pic_models(kie):
    return [job.model for job in kie.starts(1)]


def _pic_start(runner):
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    return thread


def _pic_stop(runner, thread):
    runner.stop()
    thread.join(timeout=20)
    assert not thread.is_alive()


def test_r2_try_again_on_done_picture_gives_first_first_other(tmp_path, monkeypatch):
    h15, fakes, run, kie, runner = _pic_setup(tmp_path, monkeypatch)
    thread = _pic_start(runner)
    try:
        q1 = _pic_wait_question(fakes, run, kie, 1)
        h15.answer_decision(run, q1, "Try again")
        _pic_wait_question(fakes, run, kie, 3)
        assert _pic_models(kie) == [fakes.SUNBURST[0]] * 3 + [fakes.FLARE[0]] \
            + [fakes.SUNBURST[0], fakes.SUNBURST[0], fakes.FLARE[0]]
    finally:
        _pic_stop(runner, thread)


def test_r2_use_this_one_by_person_starts_no_new_paid_picture(tmp_path, monkeypatch):
    h15, fakes, run, kie, runner = _pic_setup(tmp_path, monkeypatch)
    thread = _pic_start(runner)
    try:
        q1 = _pic_wait_question(fakes, run, kie, 1)
        h15.answer_decision(run, q1, "A")
        fakes.wait_for(lambda: h15.units_json(run).get("picture_check/slide-001", {}).get("state") == "done",
                       limit=90)
        assert len(kie.starts(1)) == 4
        assert h15.units_json(run)["picture/slide-001"]["state"] == "done"
    finally:
        _pic_stop(runner, thread)


def test_r2_use_this_one_by_timer_starts_no_new_paid_picture(tmp_path, monkeypatch):
    h15, fakes, run, kie, runner = _pic_setup(tmp_path, monkeypatch)
    thread = _pic_start(runner)
    try:
        _pic_wait_question(fakes, run, kie, 1)
        path = Path(run) / "decisions.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        when = (datetime.now().astimezone() - timedelta(minutes=16)).isoformat(timespec="seconds")
        for row in rows:
            if row.get("id") == "picture_fix" and row.get("state") == "open":
                row["opened_at"] = when
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        fakes.wait_for(lambda: h15.units_json(run).get("picture_check/slide-001", {}).get("state") == "done",
                       limit=90)
        assert len(kie.starts(1)) == 4
        assert h15.units_json(run)["picture/slide-001"]["state"] == "done"
    finally:
        _pic_stop(runner, thread)


def test_r2_try_again_still_first_first_other_after_runner_restart_with_question_open(tmp_path, monkeypatch):
    h15, fakes, run, kie, runner = _pic_setup(tmp_path, monkeypatch)
    thread = _pic_start(runner)
    q1 = _pic_wait_question(fakes, run, kie, 1)
    _pic_stop(runner, thread)
    from runner.lanes import picture_check, pictures  # noqa: E402
    runner2 = h15.runner_for(run, [fakes.feeder(), pictures, picture_check],
                             h15.FakeWriters(failing=[1], problems=["The headline spells Blueprint wrong as Bluprint."]))
    thread2 = _pic_start(runner2)
    try:
        h15.answer_decision(run, q1, "Try again")
        _pic_wait_question(fakes, run, kie, 3)
        assert _pic_models(kie) == [fakes.SUNBURST[0]] * 3 + [fakes.FLARE[0]] \
            + [fakes.SUNBURST[0], fakes.SUNBURST[0], fakes.FLARE[0]]
    finally:
        _pic_stop(runner2, thread2)
