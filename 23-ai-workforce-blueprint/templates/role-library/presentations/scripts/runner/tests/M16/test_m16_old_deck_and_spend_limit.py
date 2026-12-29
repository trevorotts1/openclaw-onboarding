"""Two stops for the new slide maker.

A deck the older slide maker started (state.json, no RUN.json) is refused at every door, so its
work is never paid for twice. A run whose price cannot be read starts, and still has a spend limit.
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE), str(HERE.parent / "U7"), str(HERE.parent / "start_run")]

from helpers import FakeRoom, FakeWriter, answer, lane, open_questions, start, unit_states, wait_for  # noqa: E402
from test_m16_gap2_money import _finished_chat_folder  # noqa: E402
from runner import engine_switch, interview_helpers as ih, money, runner as runner_module, writer_client  # noqa: E402
from runner.doors import claude, openclaw  # noqa: E402
from runner.run_folder import ensure_run_from_interview  # noqa: E402
from runner.unit_api import Unit  # noqa: E402

ANSWERS = {"presentation_type": "from_scratch", "duration_min": "45", "deliverables": "script",
           "teaching_steps": ["a", "b", "c"]}
ROUTER = "http://127.0.0.1:9/v1"


def _never(*_args, **_kwargs):
    raise AssertionError("a runner, a writer or a program was started")


@pytest.fixture
def no_price(monkeypatch, tmp_path):
    """No live price, no Skill 74 price file and no price remembered on this computer."""
    def gone(*_args, **_kwargs):
        raise OSError("no price")

    monkeypatch.setattr(ih, "picture_price", gone)
    monkeypatch.setattr(ih, "_kie", gone)
    monkeypatch.setattr(money, "DEFAULT_LAST_PRICE", tmp_path / "never.json")


@pytest.fixture
def old_deck(monkeypatch, tmp_path, no_price):
    """A finished interview the older slide maker already started, with every way to spend closed."""
    monkeypatch.setattr(runner_module, "Runner", _never)
    monkeypatch.setattr(writer_client.WriterClient, "detect", _never)
    monkeypatch.setattr(claude, "build_runner", _never)
    monkeypatch.setattr(engine_switch.subprocess, "Popen", _never)
    root = _finished_chat_folder(tmp_path / "old", ANSWERS)
    (root / "state.json").write_text('{"job_id": "pj_old", "terminal": null}', encoding="utf-8")
    return root


def _refused(root: Path, words: str) -> None:
    assert "started by the older slide maker and has to be finished there." in words
    assert "Nothing was started" in words and "Traceback" not in words
    assert str(root) not in words
    for made in ("RUN.json", "ledger.jsonl", "plan", "runner.log", engine_switch.PID_FILE):
        assert not (root / made).exists(), f"{made} was made in the older slide maker's folder"


@pytest.mark.parametrize("door, code", [
    (lambda root: runner_module.main(["--run-dir", root]), 2),
    (lambda root: claude.main(["--run-dir", root, "--router", ROUTER]), 2),
    (lambda root: openclaw.start(root), -1),
    (lambda root: openclaw.main(["start", "--run-dir", root]), 1),
    (lambda root: engine_switch.start_new_runner(root, sys.executable), -1),
], ids=["runner", "claude", "openclaw", "openclaw program", "launcher"])
def test_an_older_deck_is_refused_in_plain_words_and_nothing_starts(old_deck, capsys, door, code):
    assert door(str(old_deck)) == code
    words = capsys.readouterr().err
    _refused(old_deck, words)
    assert "starting it again" not in words


def test_the_claude_door_refuses_an_older_deck_before_it_starts_a_program(old_deck):
    with pytest.raises(claude.DoorError) as caught:
        claude.start_runner(old_deck, router_base=ROUTER, env={}, spawn=_never)
    _refused(old_deck, str(caught.value))


@pytest.fixture
def switch_old(monkeypatch):
    monkeypatch.setenv("PRESENTATION_ENGINE", "old")


def _nothing_written(root: Path) -> None:
    for made in ("RUN.json", "ledger.jsonl", "plan", "runner.log", engine_switch.PID_FILE):
        assert not (root / made).exists(), f"{made} was made while the switch was old"


def test_runner_main_refuses_a_new_deck_when_the_switch_is_old(switch_old, tmp_path, no_price, capsys):
    root = _finished_chat_folder(tmp_path / "new", ANSWERS)
    assert runner_module.main(["--run-dir", str(root)]) == 2
    words = capsys.readouterr().err
    assert engine_switch.SWITCH_OLD_WORDS in words and "Nothing was started" in words
    _nothing_written(root)


@pytest.mark.parametrize("door, code", [
    (lambda root: claude.main(["--run-dir", root, "--router", ROUTER]), 2),
    (lambda root: openclaw.start(root), -1),
    (lambda root: openclaw.main(["start", "--run-dir", root]), 1),
    (lambda root: engine_switch.start_new_runner(root, sys.executable), -1),
], ids=["claude", "openclaw", "openclaw program", "launcher"])
def test_the_other_doors_refuse_a_new_deck_when_the_switch_is_old(switch_old, tmp_path, no_price, capsys, door, code):
    root = _finished_chat_folder(tmp_path / "new", ANSWERS)
    assert door(str(root)) == code
    assert engine_switch.SWITCH_OLD_WORDS in capsys.readouterr().err
    _nothing_written(root)


def test_the_claude_start_runner_refuses_a_new_deck_when_the_switch_is_old(switch_old, tmp_path, no_price):
    root = _finished_chat_folder(tmp_path / "new", ANSWERS)
    with pytest.raises(claude.DoorError) as caught:
        claude.start_runner(root, router_base=ROUTER, env={}, spawn=_never)
    assert engine_switch.SWITCH_OLD_WORDS in str(caught.value)
    _nothing_written(root)


def test_a_run_the_new_maker_already_has_resumes_whatever_the_switch_says(monkeypatch, tmp_path, no_price):
    monkeypatch.setattr(engine_switch.subprocess, "Popen",
                        lambda *a, **k: types.SimpleNamespace(pid=4242))
    root = _finished_chat_folder(tmp_path / "new", ANSWERS)
    ensure_run_from_interview(root)
    before = (root / "RUN.json").read_bytes()
    monkeypatch.setenv("PRESENTATION_ENGINE", "old")
    assert ensure_run_from_interview(root) == root.resolve()
    assert engine_switch.may_start(root) is None
    assert (root / "RUN.json").read_bytes() == before
    assert claude.start_runner(root, router_base=ROUTER, env={}, spawn=lambda *a, **k: "started") == "started"
    assert engine_switch.start_new_runner(root, sys.executable) == 4242


def test_a_folder_that_already_has_a_run_keeps_working(tmp_path, no_price):
    root = _finished_chat_folder(tmp_path / "both", ANSWERS)
    ensure_run_from_interview(root)
    before = (root / "RUN.json").read_bytes()
    (root / "state.json").write_text("{}", encoding="utf-8")
    assert ensure_run_from_interview(root) == root.resolve()
    assert (root / "RUN.json").read_bytes() == before
    started = claude.start_runner(root, router_base=ROUTER, env={}, spawn=lambda *a, **k: "started")
    assert started == "started"


@pytest.mark.parametrize("saved, line, asks, warned", [
    (None, "$3.27", 2, True),                         # nothing saved: the built-in $2.18 guess
    ({"guess": 0, "usd_per_credit": 0}, "$3.27", 2, True),   # old file, neither a guess nor a rate
    ({"guess": 0.31, "usd_per_credit": 0.0}, "$3.27", 2, True),  # old file, a guess without the pictures
    ({"guess": 0, "usd_per_credit": 0.005}, "$6.42", 3, False),  # old zero guess, healed to the writing cost alone
], ids=["no cost file", "old zero file", "old file without the pictures", "old zero guess"])
def test_a_run_with_no_price_starts_and_asks_once_spending_passes_the_built_in_limit(
        tmp_path, no_price, saved, line, asks, warned):
    root = _finished_chat_folder(tmp_path / "run", ANSWERS)
    ensure_run_from_interview(root)
    assert not (root / "plan" / "cost.json").exists()
    if saved is not None:
        (root / "plan" / "cost.json").write_text(json.dumps(saved), encoding="utf-8")
    writer, notes = FakeWriter(), []

    def paid(number):  # 500 credits is $2.50 each
        return Unit("prompt/slide-%03d" % number, "deck", "bulk", "prompts/slide-%03d.txt" % number,
                    lambda given: given.save(given.writer.write("shared", "own %d" % number).text, credits=500))

    runner = runner_module.Runner(root, modules=[lane([paid(n) for n in (1, 2, 3, 4)])], writer=writer,
                                  provider_limit=1, safe_width=FakeRoom(100), money=None, warn=notes.append,
                                  tick_seconds=0.01, idle_seconds=0.05)
    thread = start(runner)
    try:
        wait_for(lambda: [q["id"] for q in open_questions(root)] == ["over_budget"], timeout=10)
        assert writer.calls == asks, "new paid work waits once the line is passed"
        assert unit_states(root).get("prompt/slide-%03d" % (asks + 1)) != "done"
        assert any("passes " + line in note for note in notes) is warned
        answer(root, None, "A")
        wait_for(lambda: unit_states(root).get("prompt/slide-%03d" % (asks + 1)) == "done", timeout=10)
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_real_guess_saved_without_a_credit_rate_is_kept(tmp_path, no_price):
    root = _finished_chat_folder(tmp_path / "run", ANSWERS)
    ensure_run_from_interview(root)
    (root / "plan" / "cost.json").write_text('{"guess": 9.5, "usd_per_credit": 0.0}', encoding="utf-8")
    guard = runner_module.Runner(root, modules=[lane([])], writer=FakeWriter(), provider_limit=1,
                                 safe_width=FakeRoom(100), money=None, warn=lambda _note: None)._load_money()
    assert (guard.guess, guard.usd_per_credit) == (9.5, money.BUILT_IN_USD_PER_CREDIT)
