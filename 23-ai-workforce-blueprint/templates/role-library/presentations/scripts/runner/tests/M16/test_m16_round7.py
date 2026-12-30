"""M16 round seven (D1, D2, D3): a timer pick never pays, the chat agrees with the
ledger on a finished unit, and lane words only name buttons that are there.

Real Runner, fake lanes, fake clock: opened_at is moved into the past instead of
waiting 15 real minutes (the code's own clock settings, never a real wait).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS), str(HERE), str(HERE.parent / "U7"), str(HERE.parent / "U18")]

from helpers import FakeClock, FakeRoom, answer, events, lane, open_questions, start, wait_for  # noqa: E402
from runner.ledger import Ledger, read_lines  # noqa: E402
from runner.money import MoneyGuard  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.runner import Runner  # noqa: E402
from runner.unit_api import Failed, Unit  # noqa: E402

# kind, unit name, lane, makes, calls in the first pass (writing rungs 1-4, other rungs 1+3)
WORK_KINDS = [
    ("bulk", "copy/slide-001", "deck", "copy/slide-001.json", 6),
    ("strong", "plan/outline", "plan", "plan/outline.json", 6),
    ("picture", "picture/slide-001", "deck", "renders/slide-001.png", 4),
    ("voice", "voice/slide-001", "speech", "audio/slide-001.mp3", 4),
]


def _backdate(run_dir, unit, minutes=16):
    path = Path(run_dir) / "decisions.jsonl"
    rows = [json.loads(raw) for raw in path.read_text(encoding="utf-8").splitlines() if raw.strip()]
    when = (datetime.now().astimezone() - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    for row in rows:
        if row.get("unit") == unit and row.get("state") == "open":
            row["opened_at"] = when
    # The runner reads decisions.jsonl every loop turn: swap a whole file in, never truncate in place,
    # or a reader can see an older last line (a stale timer pick) and answer it a second time.
    tmp = path.with_name(path.name + ".backdate.tmp")
    tmp.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    os.replace(tmp, path)


def _person_only_open(run_dir, unit):
    rows = [q for q in open_questions(run_dir) if q.get("unit") == unit]
    return rows[0] if rows and rows[0].get("person_only") else None


def _broken_runner(tmp_path, kind, name, lane_name, makes):
    clock = FakeClock(0.0)
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    calls = []

    def always_broken(given):
        calls.append(given.unit.name)
        return Failed("this piece is broken")

    unit = Unit(name, lane_name, kind, makes, always_broken)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock,
                    tick_seconds=0.01, idle_seconds=0.05, decision_tick_seconds=0.0)
    return run_dir, runner, clock, calls, unit


def test_r7_timer_pick_with_nothing_saved_never_pays_again_for_paid_work_kinds(tmp_path):
    for kind, name, lane_name, makes, first_volume in WORK_KINDS:
        case = tmp_path / kind
        case.mkdir()
        run_dir, runner, clock, calls, unit = _broken_runner(case, kind, name, lane_name, makes)
        thread = start(runner)
        try:
            wait_for(lambda: len(open_questions(run_dir)) == 1 and len(calls) == first_volume,
                     timeout=20)
            _backdate(run_dir, name)
            clock.advance(60)
            wait_for(lambda: _person_only_open(run_dir, name) is not None, timeout=10)
            converted = _person_only_open(run_dir, name)
            assert converted["auto_pick_after_seconds"] is None, (kind, converted)
            assert "Try again" in [c["label"] for c in converted["choices"]], (kind, converted)
            assert "15" not in converted["question"] and "minute" not in converted["question"].lower(), \
                (kind, converted["question"])
            # Five hours pass on the code's clock, nobody answers: no paid start, one conversion.
            for _ in range(20):
                _backdate(run_dir, name)
                clock.advance(900)
                time.sleep(0.05)
            time.sleep(0.3)
            assert len(calls) == first_volume, (kind, len(calls))
            assert len(events(run_dir, "decision_opened")) == 2, (kind, events(run_dir, "decision_opened"))
        finally:
            runner.stop()
            thread.join(timeout=5)
        assert not thread.is_alive()

        # Kill and restart in between change nothing; the person's Try again pays one more pass.
        runner2 = Runner(run_dir, modules=[lane([unit])], provider_limit=20,
                         safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock,
                         tick_seconds=0.01, idle_seconds=0.05, decision_tick_seconds=0.0)
        thread2 = start(runner2)
        try:
            time.sleep(0.4)
            _backdate(run_dir, name)
            clock.advance(900)
            time.sleep(0.3)
            assert len(calls) == first_volume, (kind, len(calls), "restart paid again")
            assert _person_only_open(run_dir, name) is not None, kind
            before = len(calls)
            answer(run_dir, name, "Try again")
            wait_for(lambda: len(calls) > before and len(open_questions(run_dir)) == 1, timeout=20)
            wait_for(lambda: len(calls) >= before + (5 if kind in ("bulk", "strong") else 3)
                     and len(open_questions(run_dir)) == 1, timeout=20)
            after_pass = len(calls)
            _backdate(run_dir, name)
            clock.advance(60)
            wait_for(lambda: _person_only_open(run_dir, name) is not None, timeout=10)
            _backdate(run_dir, name)
            clock.advance(900)
            time.sleep(0.3)
            assert len(calls) == after_pass, (kind, len(calls), after_pass)
        finally:
            runner2.stop()
            thread2.join(timeout=5)
        assert not thread2.is_alive()


def test_r7_person_use_this_one_with_nothing_saved_does_not_restart_paid_work(tmp_path):
    run_dir, runner, clock, calls, _unit = _broken_runner(
        tmp_path, "bulk", "copy/slide-001", "deck", "copy/slide-001.json")
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(calls) == 6, timeout=20)
        answer(run_dir, "copy/slide-001", "Use this version")
        wait_for(lambda: _person_only_open(run_dir, "copy/slide-001") is not None, timeout=10)
        time.sleep(0.4)
        assert len(calls) == 6, "a person's Use with nothing saved must not pay for ever"
        answer(run_dir, "copy/slide-001", "Try again")
        wait_for(lambda: len(calls) == 11 and len(open_questions(run_dir)) == 1, timeout=20)
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_r7_check_kind_use_accepts_the_saved_work_without_a_paid_call(tmp_path):
    clock = FakeClock(0.0)
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    paid_calls = []

    def checker(given):
        raw = (given.answer or {}).get("answer") if isinstance(given.answer, dict) else None
        choices = (given.answer or {}).get("choices") or [] if isinstance(given.answer, dict) else []
        label = ""
        for choice in choices:
            if isinstance(choice, dict) and raw in (choice.get("key"), choice.get("label")):
                label = str(choice.get("label") or "")
        if label.lower() == "use this version":
            return given.save("accepted check")
        paid_calls.append(given.unit.name)
        return Failed("the check keeps failing")

    unit = Unit("copy_check/slide-001", "deck", "check", "checks/copy-slide-001.json", checker)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock,
                    tick_seconds=0.01, idle_seconds=0.05, decision_tick_seconds=0.0)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(paid_calls) == 6, timeout=20)
        _backdate(run_dir, "copy_check/slide-001")
        clock.advance(60)
        wait_for(lambda: not open_questions(run_dir), timeout=15)
        time.sleep(0.3)
        assert len(paid_calls) == 6, "the accept restart made no paid call"
        units = json.loads((run_dir / "units.json").read_text())["units"]
        assert units["copy_check/slide-001"]["state"] == "done"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_r7_timer_use_with_a_saved_best_file_uses_it_and_pays_nothing_more(tmp_path):
    clock = FakeClock(0.0)
    run_dir = tmp_path / "run"
    RunFolder.create(run_dir, run="run-1", title="Test run", asked=["deck"])
    calls = []

    def broken_with_best(given):
        calls.append(1)
        return Failed("broken again", best="copy/best.json")

    (run_dir / "copy").mkdir(exist_ok=True)
    (run_dir / "copy" / "best.json").write_text("the best try\n", encoding="utf-8")
    unit = Unit("copy/slide-001", "deck", "bulk", "copy/slide-001.json", broken_with_best)
    runner = Runner(run_dir, modules=[lane([unit])], provider_limit=20,
                    safe_width=FakeRoom(100), money=MoneyGuard(100.0), clock=clock,
                    tick_seconds=0.01, idle_seconds=0.05, decision_tick_seconds=0.0)
    thread = start(runner)
    try:
        wait_for(lambda: len(open_questions(run_dir)) == 1 and len(calls) == 6, timeout=20)
        _backdate(run_dir, "copy/slide-001")
        clock.advance(60)
        wait_for(lambda: not open_questions(run_dir), timeout=15)
        time.sleep(0.3)
        assert len(calls) == 6
        assert (run_dir / "copy" / "slide-001.json").read_text(encoding="utf-8") == "the best try\n"
    finally:
        runner.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()


def test_r7_page_picture_cost_reaches_the_money_guard_and_the_limit_question_opens(tmp_path, monkeypatch):
    import harness as H  # U18
    from runner.runner import Runner as RealRunner

    run_dir = H.make_run(tmp_path, asked=("sales_page",))
    (run_dir / "plan").mkdir(parents=True, exist_ok=True)
    (run_dir / "plan" / "picture_model.json").write_text(json.dumps(
        {"first": {"price": {"credits": 2.0, "usd_per_credit": 0.005}}}), encoding="utf-8")
    kie = H.FakeKie()
    kie.task_ids = ["task-%d" % i for i in range(200)]
    kie.download_bytes = b"not a picture"
    H.install_fake_kie(monkeypatch, kie)
    guard = MoneyGuard(0.004, usd_per_credit=0.005)
    runner = RealRunner(run_dir, modules=[H.FakePlanLane(), H.pages_lane], writer=H.FakeWriter(),
                        provider_limit=100, safe_width=H.FakeRoom(), money=guard,
                        tick_seconds=0.001, idle_seconds=0.002, warn=lambda line: None,
                        decision_tick_seconds=0.0)
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    try:
        def limit_open():
            rows = open_questions(run_dir)
            return any(q.get("id") == "over_budget" for q in rows)
        wait_for(lambda: guard.spend > 0 and limit_open(), timeout=30)
        assert guard.spend > 0
        failed = [l for l in read_lines(run_dir / "ledger.jsonl")
                  if l.get("event") == "failed" and float(l.get("credits") or 0) > 0]
        assert failed, "a failed page picture try must carry its credits"
    finally:
        runner.stop()
        thread.join(timeout=10)
    assert not thread.is_alive()


def test_r7_chat_says_a_finished_deck_is_finished_after_its_picture_question(tmp_path):
    from runner.doors import openclaw

    for variant, answer_event in (("person", "decision_answered"), ("timer", "picked_for_you")):
        run_dir = tmp_path / variant
        RunFolder.create(run_dir, run="run-1", title="Test talk", asked=["deck"])
        (run_dir / "renders").mkdir(exist_ok=True)
        lines = []
        for n in (1, 2):
            (run_dir / "renders" / ("slide-%03d.png" % n)).write_bytes(b"png")
            lines.append({"event": "ready", "lane": "deck", "unit": "picture/slide-%03d" % n})
            lines.append({"event": "done", "lane": "deck", "unit": "picture/slide-%03d" % n,
                          "file": "renders/slide-%03d.png" % n})
        lines.append({"event": "decision_opened", "lane": "deck", "unit": "picture/slide-001",
                      "id": "picture_fix"})
        lines.append({"event": answer_event, "lane": "deck", "unit": "picture/slide-001",
                      "id": "picture_fix", "answer": "A"})
        (run_dir / "ledger.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        book = Ledger(run_dir)
        try:
            assert book.units["picture/slide-001"]["state"] == "done", variant
        finally:
            book.close()
        line = openclaw.progress_line(run_dir)
        assert "Pictures 2/2" in line, (variant, line)
        sent = []
        gateway = type("GW", (), {"send": lambda self, text: sent.append(text)})()
        openclaw.progress_tick(run_dir, gateway)
        assert any("finished" in text for text in sent), (variant, sent)
        sent.clear()
        openclaw.progress_tick(run_dir, gateway)
        assert not any("finished" in text for text in sent), (variant, sent)


def test_r7_lane_words_only_name_buttons_that_are_on_the_question():
    from runner.ladder import Ladder, MAX_TRY_AGAIN
    from runner.lanes import pictures, speech

    pictures_src = (SCRIPTS / "runner" / "lanes" / "pictures.py").read_text(encoding="utf-8")
    speech_src = (SCRIPTS / "runner" / "lanes" / "speech.py").read_text(encoding="utf-8")
    # The timer sentence names no button, so it agrees with the third question too.
    draw_line = next(l for l in pictures_src.splitlines() if "no picture for this slide yet" in l)
    assert "Try again" not in draw_line, draw_line
    silent_line = next(l for l in pictures_src.splitlines() if "never sent it back" in l)
    assert "Pick Try again" not in silent_line, silent_line
    assert "tap Continue" not in speech_src.split("def _voice_work")[1].split("def ")[0]

    named = [
        ("Your picture credits have run out. Add credits, then pick Try again.", "credits_out"),
        ("Your picture key did not work. Add a fresh key, then pick Try again.", "key_refused"),
        ("I do not have a picture key yet. Add one, then pick Try again.", "key_refused"),
        ("Your voice service would not let me in. Check your voice key or add credits. "
         "Then pick Try again.", "key_refused"),
    ]
    for reason, ask_id in named:
        for passes in (0, MAX_TRY_AGAIN):
            ladder = Ladder("bulk", "copy/slide-001", run_id="run-1", passes=passes)
            step = ladder.failed(reason, ask=ask_id)
            labels = [c["label"] for c in step.decision["choices"]]
            assert "Try again" in labels, (reason, ask_id, passes, labels)

    # A typed "Try again" is a tap, never words inside a paid picture request.
    given = type("G", (), {
        "answer": {"answer": "Try again",
                   "choices": [{"key": "A", "label": "Tell me what to change"}]},
    })()
    prompt = pictures._final_prompt(given, "A calm room with warm window light", [], 10000)
    assert "ALSO ASKED FOR" not in prompt, prompt
    assert "Try again" not in prompt, prompt
    assert speech is not None
