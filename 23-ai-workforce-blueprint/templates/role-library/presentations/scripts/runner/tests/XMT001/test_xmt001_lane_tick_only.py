"""A waiting picture check or page install must not answer the crash_loop question.

The lane waits inside work and runs the 15 minute timer itself. That timer now ticks only
the lane's own question: an open crash_loop question ("I keep having to restart and I am
not getting further.") is the watchdog's, closed by progress, and stays open while a lane
waits. The lane's own question is still picked after 15 minutes.
"""
from __future__ import annotations

import sys
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner.decisions import Decisions  # noqa: E402
from runner.lanes import page_install, picture_check  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

BASE = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
CRASH_CHOICES = [{"key": "keep_trying", "label": "Keep trying"},
                 {"key": "send_report", "label": "Send the report to support"},
                 {"key": "stop", "label": "Stop"}]


def _run(tmp_path):
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    return run_dir


def _crash_loop(book, minutes_ago):
    book.open("crash_loop", "run", "I keep having to restart and I am not getting further.",
              CRASH_CHOICES, recommended="keep_trying",
              now=BASE - timedelta(minutes=minutes_ago))


def test_picture_check_wait_leaves_the_crash_loop_question_open(tmp_path, monkeypatch):
    run_dir = _run(tmp_path)
    book = Decisions(run_dir, clock=lambda: BASE)
    _crash_loop(book, minutes_ago=16)
    book.open("picture_fix", "picture/slide-001", "Slide 1 still has a problem. What should I do?",
              [{"key": "A", "label": "Use this one", "image": "renders/slide-001.png"},
               {"key": "B", "label": "Try again"}],
              recommended="A", blocks=["picture/slide-001"], now=BASE)
    monkeypatch.setattr(picture_check, "POLL_SECONDS", 0.01)
    given = types.SimpleNamespace(alive=lambda: None, run_dir=run_dir)
    done = threading.Event()

    def wait():
        picture_check._wait_for_decision(given, book, "picture/slide-001")
        done.set()

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    try:
        time.sleep(0.4)
        assert book.get("crash_loop", "run")["state"] == "open", (
            "the waiting picture check answered the crash_loop question with its timer")
    finally:
        book.answer("picture_fix", "picture/slide-001", "A", answered_from="chat", now=BASE)
        thread.join(5)
    assert done.is_set() and not thread.is_alive()


def test_picture_check_still_picks_its_own_question_after_15_minutes(tmp_path, monkeypatch):
    run_dir = _run(tmp_path)
    book = Decisions(run_dir, clock=lambda: BASE)
    book.open("picture_fix", "picture/slide-001", "Slide 1 still has a problem. What should I do?",
              [{"key": "A", "label": "Use this one", "image": "renders/slide-001.png"},
               {"key": "B", "label": "Try again"}],
              recommended="A", blocks=["picture/slide-001"], now=BASE - timedelta(minutes=16))
    monkeypatch.setattr(picture_check, "POLL_SECONDS", 0.01)
    given = types.SimpleNamespace(alive=lambda: None, run_dir=run_dir)
    box = {}

    def wait():
        box["record"] = picture_check._wait_for_decision(given, book, "picture/slide-001")

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()
    assert box["record"]["state"] == "picked_for_you" and box["record"]["answered_by"] == "timer"


def test_page_install_wait_leaves_the_crash_loop_question_open(tmp_path, monkeypatch):
    run_dir = _run(tmp_path)
    book = Decisions(run_dir, clock=lambda: BASE)
    _crash_loop(book, minutes_ago=16)
    monkeypatch.setattr(page_install, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(page_install, "_decisions", lambda _run_dir: Decisions(run_dir, clock=lambda: BASE))
    given = types.SimpleNamespace(alive=lambda: None, run_dir=run_dir, rung=1)
    box = {}

    def wait():
        box["record"] = page_install._ask(
            given, "connect_pages", page_install.CONNECT,
            blocks=("install/sales", "install/checkout", "install/vsl"))

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    try:
        time.sleep(0.4)
        assert book.get("crash_loop", "run")["state"] == "open", (
            "the waiting page install answered the crash_loop question with its timer")
    finally:
        book.answer("connect_pages", "run", "B", answered_from="chat", now=BASE)
        thread.join(5)
    assert not thread.is_alive() and box["record"]["state"] == "answered"
