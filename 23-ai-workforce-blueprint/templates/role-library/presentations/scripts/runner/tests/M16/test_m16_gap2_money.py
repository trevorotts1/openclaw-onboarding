"""M16 GAP 2 (R7): a run made from a finished chat interview gets plan/cost.json.

The guess must be the interview page's own guess (runner.interview_helpers.save_cost), written
before RUN.json exists so a crash between the two files never leaves a run with no money guard.
A slow or unreadable price read still starts the run with the last written-down price.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U7"), str(HERE.parent / "start_run")]

from helpers import FakeRoom, FakeWriter, answer, events, lane, open_questions, start, unit_states, wait_for  # noqa: E402
import test_start_makes_run as SR  # noqa: E402
from runner import interview_helpers as ih  # noqa: E402
from runner.run_folder import ensure_run_from_interview  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Unit  # noqa: E402


def _finished_chat_folder(root: Path, answers, *, sp_answers=None):
    """The files a finished chat interview leaves: complete ledger, signed transcript, intake."""
    root.mkdir(parents=True)
    (root / "working" / "interview").mkdir(parents=True)
    (root / "working" / "copy").mkdir(parents=True)
    (root / "working" / "interview" / "intake_ledger.json").write_text(
        json.dumps({"status": "complete", "complete": True}), encoding="utf-8")
    (root / "working" / "interview" / "intake_transcript.json").write_text(
        json.dumps({"format": "sp-intake-transcript-v1", "driver_signature": "signed"}), encoding="utf-8")
    (root / "working" / "copy" / "intake.json").write_text(json.dumps({
        "interview_confirmed": True, "deck_type": "signature" if sp_answers else "presentation",
        "run_id": "run-1", "answers": answers}), encoding="utf-8")
    if sp_answers is not None:
        (root / "working" / "copy" / "sp_intake.json").write_text(json.dumps({
            "record_committed_atomically": True, "signature_frame": "rulebook",
            "answers": sp_answers}), encoding="utf-8")
    return root


def _cost_answers(intake_doc):
    answers = dict(intake_doc.get("answers") or {})
    return answers


def test_gap2_real_chat_interview_run_gets_the_same_guess_the_page_saves(tmp_path):
    run_dir = SR.finished_interview(tmp_path)
    intake_doc = json.loads((run_dir / "working" / "copy" / "intake.json").read_text(encoding="utf-8"))
    ensure_run_from_interview(run_dir)
    saved = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
    expected = ih.cost_guess(_cost_answers(intake_doc),
                             reader=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
                             last_path=tmp_path / "never.json")
    assert saved["guess"] == round(expected.guess, 4) > 0
    assert saved["usd_per_credit"] > 0
    assert saved["line"].startswith("I could not read today's price. My guess uses the last price I saw on ")
    before = (run_dir / "plan" / "cost.json").read_bytes()
    ensure_run_from_interview(run_dir)
    assert (run_dir / "plan" / "cost.json").read_bytes() == before, "a run that has a cost file keeps it"


def test_gap2_slow_price_read_still_starts_with_the_last_written_price(tmp_path, monkeypatch):
    answers = {"presentation_type": "from_scratch", "duration_min": "45",
               "deliverables": "script, workbook", "teaching_steps": ["a", "b", "c"]}
    run_dir = _finished_chat_folder(tmp_path / "chat", answers)
    monkeypatch.setattr(ih, "picture_price", lambda adapter=None: threading.Event().wait())
    began = time.monotonic()
    ensure_run_from_interview(run_dir)
    assert time.monotonic() - began < 25, "the run must start without waiting for the price read"
    saved = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
    assert saved["guess"] > 0 and saved["usd_per_credit"] > 0
    assert "last price I saw on" in saved["line"]


def test_gap2_signature_chat_run_gets_a_cost_file(tmp_path, monkeypatch):
    monkeypatch.setattr(ih, "picture_price",
                        lambda adapter=None: (_ for _ in ()).throw(RuntimeError("offline")))
    sp = {"q%d" % n: "answer %d" % n for n in range(1, 9)}
    run_dir = _finished_chat_folder(tmp_path / "sig-chat", {"q1": "A talk"}, sp_answers=sp)
    ensure_run_from_interview(run_dir)
    saved = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
    assert saved["guess"] > 0


def _spending_run(tmp_path, monkeypatch, word):
    monkeypatch.setattr(ih, "picture_price",
                        lambda adapter=None: (_ for _ in ()).throw(RuntimeError("offline")))
    answers = {"presentation_type": "from_scratch", "duration_min": "45",
               "deliverables": "script", "teaching_steps": ["a", "b", "c"]}
    run_dir = _finished_chat_folder(tmp_path / ("spend-" + word), answers)
    ensure_run_from_interview(run_dir)
    guess = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))["guess"]
    each = guess * 0.8
    writer = FakeWriter()

    def paid(number):
        def work(given):
            return given.save(given.writer.write("shared", "own %d" % number).text, dollars=each)
        return Unit("prompt/slide-%03d" % number, "deck", "bulk",
                    "prompts/slide-%03d.txt" % number, work)

    runner = Runner(run_dir, modules=[lane([paid(1), paid(2), paid(3)])], writer=writer,
                    provider_limit=1, safe_width=FakeRoom(100), money=None,
                    tick_seconds=0.01, idle_seconds=0.05)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1
                 and open_questions(run_dir)[0]["id"] == "over_budget", timeout=25)
        time.sleep(0.3)
        assert len(events(run_dir, "decision_opened")) == 1, "over_budget opens once"
        assert writer.calls == 2, "new paid work waits while the money question is open"
        assert unit_states(run_dir).get("prompt/slide-003") != "done"
        answer(run_dir, None, word)  # the money question is written with unit null, as on main
        if word == "A":
            wait_for(lambda: unit_states(run_dir).get("prompt/slide-003") == "done", timeout=25)
            assert writer.calls == 3, "yes lets the waiting paid work go on"
        else:
            time.sleep(0.8)
            assert writer.calls == 2, "no stops new paid work"
            assert unit_states(run_dir).get("prompt/slide-003") != "done"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_gap2_spending_past_the_guess_asks_once_and_yes_continues(tmp_path, monkeypatch):
    _spending_run(tmp_path, monkeypatch, "A")


def test_gap2_spending_past_the_guess_no_stops_new_paid_work(tmp_path, monkeypatch):
    _spending_run(tmp_path, monkeypatch, "B")
