"""U28b-AT29: one decision, shown everywhere the person is, first answer wins, the page link works
with the session idle or closed, and the blocked unit goes on.

Fakes only: a real runner, the real run folder and the real decisions module. No network, no key.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE)]

import fakes as F  # noqa: E402
from runner import decisions as d  # noqa: E402
from runner.doors import claude  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402

BASE_URL = "https://deck.example.test"
NOTICE = "Your deck needs you. Tap to answer."


def _page_units():
    def needs_person(given):
        if given.answer is None:
            return Failed("I need you to connect your page account.", ask="connect_pages")
        return given.save("installed after the answer")

    return [Unit("install/sales", "sales_page", "page_install", "pages/sales-install.json", needs_person),
            F.local_unit("plan/note", "plan", "plan is fine")]


def _run_thread(run_dir, units):
    runner = Runner(run_dir, modules=[F.lane(units)], provider_limit=10,
                    safe_width=F.FakeRoom(50), money=F.money())
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    return runner, thread


def test_at29_decision_shows_everywhere_first_answer_wins_and_blocked_unit_goes_on(tmp_path):
    run_dir = F.make_run(tmp_path, asked=("sales_page", "plan"))
    runner, thread = _run_thread(run_dir, _page_units())
    try:
        F.wait_for(lambda: F.open_questions(run_dir)
                   and F.unit_states(run_dir).get("install/sales") == "asking"
                   and F.unit_states(run_dir).get("plan/note") == "done")
        [opened] = F.open_questions(run_dir)
        assert opened["id"] == "connect_pages" and opened["unit"] == "install/sales"

        # Connected places read the one shape from the run folder (the page and the card do).
        page_view = d.Decisions(run_dir).current(open_only=True)
        assert page_view == [opened]

        # The session's own text (fallback until the host's question box is used) carries the
        # question, the choices, how to type an answer and the page link.
        printed = claude.decision_text(opened, link="/d/pending")
        assert opened["question"] in printed
        for choice in opened["choices"]:
            assert f"{choice['key']}. {choice['label']}" in printed
        assert "Recommended" in printed or "(recommended)" in printed
        assert "Type A or B." in printed
        assert "/d/pending" in printed and str(tmp_path) not in printed

        # No keystroke in the session: the notice fires from the run folder and carries the link.
        sent = []
        notices = claude.notify_open_decisions(run_dir, base_url=BASE_URL, notify=sent.append)
        assert len(notices) == 1 and notices[0]["sent"] is True
        link = notices[0]["link"]
        assert link.startswith(f"{BASE_URL}/d/")
        assert sent == [f"{NOTICE} {link}"]
        token = link.rsplit("/d/", 1)[1]
        # The page link resolves to the same open question.
        assert d.Decisions(run_dir).resolve_token(token)["id"] == "connect_pages"
        # A second look sends nothing again.
        assert claude.notify_open_decisions(run_dir, base_url=BASE_URL, notify=sent.append) == []
        assert len(sent) == 1

        # Answer it in one place: the decision page, with no session involved.
        answered = claude.answer_from_page(run_dir, token, "B")
        assert answered["state"] == "answered" and answered["answer"] == "B"
        assert answered["answered_from"] == "page"

        # The other places show "Already answered: B." and a later answer loses.
        with pytest.raises(d.AlreadyAnswered) as late:
            claude.answer_from_terminal(run_dir, "connect_pages", "install/sales", "A")
        assert str(late.value) == "Already answered: B."
        assert late.value.decision["answer"] == "B"
        latest = d.Decisions(run_dir).get("connect_pages", "install/sales")
        assert claude.decision_text(latest, link=link) == "Already answered: B."
        assert claude.decision_text(d.Decisions(run_dir).resolve_token(token), link=link) == \
            "Already answered: B."

        # The blocked unit goes on and the run finishes.
        F.wait_for(lambda: F.unit_states(run_dir).get("install/sales") == "done", timeout=10)
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert F.run_state(run_dir) == "done"
        assert (run_dir / "pages/sales-install.json").read_text(encoding="utf-8") == \
            "installed after the answer"
        assert "decision_answered" in [line["event"] for line in F.events(run_dir)]
        assert "It is finished." in claude.progress_line(run_dir)
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_at29_page_takes_the_answer_with_the_session_closed_and_blocked_unit_goes_on(tmp_path):
    """The runner is stopped (session closed, no program watching): the page link still takes the
    answer, and a fresh runner on the same folder applies it and finishes the blocked unit."""
    run_dir = F.make_run(tmp_path, asked=("sales_page", "plan"))
    runner, thread = _run_thread(run_dir, _page_units())
    F.wait_for(lambda: F.open_questions(run_dir)
               and F.unit_states(run_dir).get("install/sales") == "asking")
    runner.stop()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert F.unit_states(run_dir)["install/sales"] == "asking"

    sent = []
    [notice] = claude.notify_open_decisions(run_dir, base_url=BASE_URL, notify=sent.append)
    token = notice["link"].rsplit("/d/", 1)[1]
    answered = claude.answer_from_page(run_dir, token, "A")
    assert answered["state"] == "answered" and answered["answer"] == "A"
    assert d.Decisions(run_dir).resolve_token(token)["state"] == "answered"
    assert claude.decision_text(d.Decisions(run_dir).resolve_token(token)) == "Already answered: A."

    runner2, thread2 = _run_thread(run_dir, _page_units())
    thread2.join(timeout=10)
    assert not thread2.is_alive()
    assert F.run_state(run_dir) == "done"
    assert F.unit_states(run_dir) == {"install/sales": "done", "plan/note": "done"}
    answered_lines = [line for line in F.events(run_dir, "decision_answered")]
    assert answered_lines and answered_lines[-1]["answer"] == "A"
    assert (run_dir / "pages/sales-install.json").read_text(encoding="utf-8") == \
        "installed after the answer"
