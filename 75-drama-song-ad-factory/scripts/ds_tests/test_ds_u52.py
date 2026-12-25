#!/usr/bin/env python3
"""U52: the reminder clock (scripts/core/engine/reminders.py). R-DEC-5, R-DEC-6, T04-17, T04-18.

Free: a clock the test moves, a chat that only writes down what it would send, a pretend `openclaw`
that kills the engine, and the fake KIE behind the real Skill 74. Nothing is sent or spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u52.py
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path.insert(0, str(CORE))

from engine import decisions, ledger, progress, reminders, sender        # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                   # noqa: E402
from choice_card.intake_card import channel_send, delivery_outbox        # noqa: E402

TOP = "Still waiting on you. Your video is saved."
#: The clock of R-DEC-5, in minutes, written out: 8 in the first 2 hours and 4 more by hour 50.
FIRST = [15, 30, 45, 60, 75, 90, 105, 120]
LATER = [14 * 60, 26 * 60, 38 * 60, 50 * 60]
SCRIPT = {"see": ["script"]}
CARDS = {
    "script-ok": {},
    "money-01": {"kind": "money", "ask": "This needs about $4 more than your limit. OK?"},
    "quick-test": {},
    "no-credits": {"kind": "problem", "options": ["Show me how", "I added credits"], "parts": [
        "The video maker account is out of credits.", "Add credits to your KIE account.",
        "We check every 5 minutes. Nothing is lost."]},
    "delivery": {}}


class Studio:
    """Runs with a chat, on a clock the test moves."""

    def __init__(self, tmp, monkeypatch):
        monkeypatch.setenv("OPENCLAW_HOME", str(tmp / "openclaw"))
        monkeypatch.setenv("CC_WORKSPACE", "")
        monkeypatch.setattr(channel_send, "_run_send", self.send)
        self.patch, self.clock, self.began = monkeypatch, FakeClock(), FakeClock().now
        self.sent, self.on_send = [], lambda: None

    def send(self, argv):
        self.on_send()
        self.sent.append((self.minute(), argv[2], argv[argv.index("--message") + 1]))
        return {"ok": True, "message_id": "m%d" % len(self.sent)}

    def minute(self):
        return round((self.clock.now - self.began) / 60, 3)

    def run(self, *cards, items=(), chat="telegram"):
        folder = ledger.run_root() / "r1"
        run = ledger.start(folder, SCRIPT, list(items), self.clock.time)
        (folder / "control").mkdir()
        delivery_outbox.save_origin(str(folder), {"channel": chat, "conversation_id": "1001"})
        for name in cards:
            decisions.ask(run, name, **CARDS[name])
        return run

    def new_engine(self, run):
        """The computer was started again: what the engine knows is what is on the disk."""
        self.patch.setattr(decisions, "_calls", {})
        self.patch.setattr(reminders, "_late", {})
        return ledger.Ledger(run.folder, self.clock.time)

    def turn(self, run):
        """The two parts have their turns, in the engine's order, until every call is back."""
        for _ in range(3):
            decisions.work(run)
            reminders.work(run)
            came_back()

    def wait(self, run, until, also=lambda: None):
        """The engine works on to this minute: by the minute for 3 hours, then in tens."""
        self.turn(run)
        while self.minute() < until:
            self.clock.sleep(60 if self.minute() < 180 else 600)
            also()
            self.turn(run)

    def reminded(self, name="script-ok"):
        """The minutes at which the chat got this card again with the line on top."""
        ask = CARDS[name].get("ask") or (CARDS[name].get("parts") or [None])[0] or (
            decisions.CARDS[name]["ask"])
        return [at for at, what, words in self.sent if ask in words and words.startswith(TOP + "\n")]


def came_back():
    for call in list(decisions._calls.values()):
        if "thread" in call:
            call["thread"].join(60)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    return Studio(tmp_path, monkeypatch)


def record(run, name):
    return json.loads((run.folder / "decisions" / (name + ".json")).read_text(encoding="utf-8"))


# ── T04-18, R-DEC-5: 8 in the first 2 hours, 4 more by hour 50, none after, no answer filled in ──

def three_days(studio, run, also=lambda: None):
    """What is wrong after every card was left alone for 3 days; [] when nothing is."""
    studio.wait(run, 72 * 60, also)
    bad = []
    for name in CARDS:
        want, got = [] if name == "delivery" else FIRST + LATER, studio.reminded(name)
        if got != want:
            bad.append("%s was reminded at %s" % (name, got))
        for d in (run.decisions[name], record(run, name)):
            if (d["status"], d["answer"], d["answered_by"], d["answered_at"]) != (
                    "open", None, None, None):
                bad.append("%s was answered" % name)
            if d["reminders"] != len(want):
                bad.append("%s counts %d" % (name, d["reminders"]))
        if (run.folder / "decisions" / (name + ".answer.json")).exists():
            bad.append("%s has an answer" % name)
    if len(studio.sent) != len(CARDS) + 4 * len(FIRST + LATER):
        bad.append("%d messages" % len(studio.sent))
    return bad


def test_t04_18_every_kind_of_card_is_reminded_on_the_clock_and_never_answered(studio):
    run = studio.run(*CARDS)
    assert three_days(studio, run) == []
    # it is the same card, with one line on top
    first, again = [words for _, _, words in studio.sent if "Here is the story" in words][:2]
    assert again == TOP + "\n" + first
    # the order stays saved, and the client can still answer
    assert ledger.open_runs() == [str(run.folder)]
    studio.clock.sleep(30 * 24 * 3600)
    late = studio.new_engine(run)
    studio.turn(late)
    assert decisions.hand_in("yes", "Telegram", str(run.folder), "script-ok")["saved"]
    studio.turn(late)
    assert late.decisions["script-ok"]["answer"] == "Good to go"


@pytest.mark.parametrize("planted, found", [
    ("the old ladder", "script-ok was reminded at [120.0, 1440.0]"),
    ("one more after hour 50", "money-01 counts 13"),
    ("the engine picks for the client", "script-ok was answered")])
def test_t04_18_goes_red_on_a_planted_mistake(studio, monkeypatch, planted, found):
    def also():
        if planted == "the engine picks for the client" and studio.minute() == 51 * 60:
            decisions.answer(run.folder, "script-ok", "recommended", "engine", studio.clock.time)
    if planted == "the old ladder":
        monkeypatch.setattr(reminders, "AT_S", (2 * 3600, 24 * 3600))
    if planted == "one more after hour 50":
        monkeypatch.setattr(reminders, "AT_S", reminders.AT_S + (62 * 3600,))
    run = studio.run(*CARDS)
    assert found in three_days(studio, run, also)


@pytest.mark.parametrize("place", ["Telegram", "question box", "mini app", "it solved itself"])
def test_r_dec_5_an_answer_at_minute_20_stops_every_later_reminder(studio, monkeypatch, place):
    reply = []
    monkeypatch.setitem(decisions.FACES, "mini app", (
        lambda folder, d, mark: {}, lambda folder, d, mark: reply and reply[0]))
    run = studio.run("script-ok", "money-01")
    studio.wait(run, 20)
    if place == "mini app":
        reply.append("1")                          # tapped on the phone; the engine has to look
    elif place == "it solved itself":
        decisions.close(run, "script-ok")
    else:
        assert decisions.hand_in("yes", place, str(run.folder), "script-ok")["saved"]
    studio.wait(run, 72 * 60)
    assert studio.reminded("script-ok") == [15]
    assert run.decisions["script-ok"]["answer"] == (
        None if place == "it solved itself" else "Good to go")
    assert run.decisions["script-ok"]["reminders"] == 1
    if place != "mini app":                        # the other question keeps its own clock
        assert studio.reminded("money-01") == FIRST + LATER


def test_a_card_that_comes_back_changed_has_a_clock_of_its_own_and_a_step_not_shown_has_none(studio):
    run = studio.run("script-ok")
    decisions.ask(run, "sound-ok")                 # question 15: the client does not want to see it
    run.decision("no-card", ask="Good?", status="open")                  # ask() never opened it
    studio.wait(run, 40)
    run.decision("script-ok", status="answered", remade={"script-ok": "script-ok-2"})
    decisions.ask(run, "script-ok")
    studio.wait(run, 72 * 60)
    assert studio.reminded() == [15, 30] + [40 + m for m in FIRST + LATER]
    assert run.decisions["sound-ok"]["reminders"] == 0


def test_a_reminder_is_not_the_video_moving(studio):
    """After 5 quiet minutes the progress block says why, and a reminder does not hush it."""
    run = studio.run("script-ok", items=[{"id": "clip-01", "kind": "clip",
                                          "waits_for": ["script-ok"]}])
    studio.wait(run, 16)
    assert studio.reminded() == [15]
    assert progress.read(run.folder, studio.clock.time())["why"]["what_went_wrong"].startswith(
        "We are waiting for your answer: Here is the story")


# ── the computer slept, the engine was killed, the chat was away ────────────────────────────────

def test_a_computer_that_slept_sends_one_reminder_for_all_it_missed(studio):
    run = studio.run("script-ok")
    studio.wait(run, 20)
    studio.clock.sleep(84 * 60)                    # it missed 30, 45, 60, 75 and 90, and 105 is near
    studio.turn(run)
    assert studio.reminded() == [15]               # first the places may say that it is answered
    studio.clock.sleep(30)
    studio.turn(run)
    studio.clock.sleep(30)
    studio.wait(run, 130)
    assert studio.reminded() == [15, 104.5, 120]

    studio.clock.sleep(15 * 3600)                  # a second sleep, over hour 14
    studio.turn(run)
    assert len(studio.reminded()) == 3
    studio.wait(run, 72 * 60)
    assert studio.reminded() == [15, 104.5, 120, 1040] + LATER[1:]
    assert run.decisions["script-ok"]["reminders"] == 7

    again = studio.new_engine(run)                 # the last one went out: quiet, awake or not
    studio.clock.sleep(5 * 24 * 3600)
    studio.wait(again, studio.minute() + 60)
    assert len(studio.reminded()) == 7


def test_a_computer_that_was_off_past_the_last_time_sends_one_and_goes_quiet(studio):
    run = studio.run("money-01")
    studio.wait(run, 1)
    studio.clock.sleep(4 * 24 * 3600)
    run = studio.new_engine(run)
    decisions.work(run)
    assert reminders.work(run) is True             # this keeps the engine up for the half minute
    woke = studio.minute()
    studio.wait(run, woke + 48 * 60)
    assert studio.reminded("money-01") == [woke + 10]                      # the test's step is 10
    assert reminders.work(run) is False and run.decisions["money-01"]["status"] == "open"


@pytest.mark.parametrize("settle, asked_again", [(reminders.SETTLE_S, 0), (0, 1)])
def test_no_reminder_when_the_client_answered_while_the_computer_was_off(
        studio, monkeypatch, settle, asked_again):
    """The mini app is a web page: it takes an answer while this computer sleeps. The network is
    back 5 seconds after the wake. Without the half minute the client is asked again."""
    back = studio.began + 9 * 3600 + 5
    monkeypatch.setitem(decisions.FACES, "mini app", (
        lambda folder, d, mark: {}, lambda folder, d, mark: studio.clock.now >= back and "1"))
    monkeypatch.setattr(reminders, "SETTLE_S", settle)
    run = studio.run("script-ok")
    studio.turn(run)
    studio.clock.sleep(9 * 3600)
    run = studio.new_engine(run)
    for _ in range(100):
        studio.turn(run)
        studio.clock.sleep(1)
    assert run.decisions["script-ok"]["answered_by"] == "mini app"
    assert len(studio.reminded()) == asked_again


ENGINE = """
import sys, time
sys.path.insert(0, sys.argv[1])
from engine import decisions, ledger, reminders
if sys.argv[3] == "no claim":
    decisions.FACES["chat"] = (decisions._chat, None)
began = time.time()
ledger.engine(lambda: float(sys.argv[2]) + time.time() - began)
"""


@pytest.mark.parametrize("claim, sent_again", [("claim", 0), ("no claim", 1)])
def test_a_reminder_that_left_just_before_a_kill_is_not_sent_twice(
        studio, monkeypatch, tmp_path, claim, sent_again):
    """The whole engine in a process of its own. `openclaw` sends, and then the engine is dead: the
    ledger never hears that the reminder left."""
    run = studio.run("script-ok", chat="slack")
    studio.turn(run)
    (tmp_path / "bin").mkdir()
    openclaw, log = tmp_path / "bin" / "openclaw", tmp_path / "log"
    openclaw.write_text('#!/bin/sh\nprintf "%%s\\n" "$*" >> "%s"\nkill -9 $PPID\n' % log)
    openclaw.chmod(0o755)
    ran = subprocess.run(
        [sys.executable, "-c", ENGINE, str(CORE), str(studio.began + 900), claim], timeout=120,
        env=dict(os.environ, PATH="%s%s%s" % (tmp_path / "bin", os.pathsep, os.environ["PATH"])))
    assert ran.returncode == -9
    assert log.read_text(encoding="utf-8").count(TOP) == 1

    if claim == "no claim":
        monkeypatch.setitem(decisions.FACES, "chat", (decisions._chat, None))
    studio.clock.sleep(15 * 60 + 20)
    run = studio.new_engine(run)
    studio.turn(run)
    assert run.decisions["script-ok"]["reminders"] == 1
    assert len(studio.reminded()) == sent_again
    studio.clock.sleep(14 * 60 + 40)               # the next one comes at its own time
    studio.turn(run)
    assert studio.reminded()[sent_again:] == [30]


@pytest.mark.parametrize("dies", ["before the ledger line", "before it is sent"])
def test_a_reminder_that_had_not_left_before_a_kill_goes_out_once(studio, monkeypatch, dies):
    run = studio.run("script-ok")
    studio.turn(run)
    studio.clock.sleep(15 * 60)
    if dies == "before the ledger line":
        monkeypatch.setattr(run, "decision", lambda *a, **k: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            reminders.work(run)
    else:
        reminders.work(run)
    assert record(run, "script-ok")["reminders"] == 1 and studio.reminded() == []
    run = studio.new_engine(run)
    studio.wait(run, 40)
    assert studio.reminded() == [15, 30]
    assert run.decisions["script-ok"]["reminders"] == record(run, "script-ok")["reminders"] == 2


def test_a_chat_that_is_away_gets_one_reminder_when_it_is_back_and_no_chat_gets_none(studio):
    run = studio.run("script-ok")
    studio.wait(run, 14)
    studio.on_send = lambda: 1 / 0
    studio.wait(run, 50)                           # 15, 30 and 45 came and went
    studio.on_send = lambda: None
    studio.wait(run, 62)
    assert studio.reminded() == [51, 60]

    decisions._calls.clear()
    (run.folder / "control" / "origin.json").unlink()                    # a run from a terminal
    studio.wait(run, 80)
    assert studio.reminded() == [51, 60] and run.decisions["script-ok"]["reminders"] == 5
    delivery_outbox.save_origin(str(run.folder), {"channel": "telegram", "conversation_id": "1"})
    studio.wait(run, 89)                           # what never left is not lost
    assert studio.reminded() == [51, 60, 81]


# ── an answer that lands around a reminder wins ─────────────────────────────────────────────────

@pytest.mark.parametrize("lands, left", [("while it is sent", [15]), ("just before", []),
                                         ("before the engine took it in", [])])
def test_an_answer_that_lands_around_a_reminder_wins(studio, lands, left):
    run = studio.run("script-ok")
    studio.turn(run)
    studio.clock.sleep(15 * 60)

    def say_yes():
        assert decisions.answer(run.folder, "script-ok", "yes", "question box",
                                studio.clock.time)["saved"]
        studio.on_send = lambda: None

    if lands == "while it is sent":
        studio.on_send = say_yes
    elif lands == "before the engine took it in":
        say_yes()
        reminders.work(run)
        assert run.decisions["script-ok"]["reminders"] == 0
    else:
        reminders.work(run)                        # noted, and about to be sent
        d = dict(run.decisions["script-ok"])
        say_yes()
        assert decisions.FACES["chat"][0](run.folder, d, d["shown"]["chat"]) == d["shown"]["chat"]
    studio.wait(run, 72 * 60)
    assert studio.reminded() == left
    d = run.decisions["script-ok"]
    assert (d["status"], d["answer"], d["answered_by"]) == ("answered", "Good to go", "question box")
    # every copy the client has is closed, the reminder too
    closed = [words for _, what, words in studio.sent if what == "edit"]
    assert len(closed) == 1 + len(left) and all("Answered: Good to go." in w for w in closed)


# ── T04-17, R-DEC-6: money always waits ─────────────────────────────────────────────────────────

@pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")
def test_t04_17_money_left_alone_for_3_days_sends_nothing_over_the_limit(
        studio, monkeypatch, tmp_path):
    """The whole engine with every part it has, started again every 10 minutes when it rests, as
    the keep-alive does. One picture is inside the limit; the clip is what the money is for."""
    clock = studio.clock
    with FakeKie(clock.time) as kie:
        (tmp_path / "data").mkdir()
        for name, value in {
                "OPENCLAW_DATA_ROOT": tmp_path / "data", "DSAF_GOVERNOR_DIR": tmp_path / "counter",
                "KIE_LIVE_CACHE_DIR": tmp_path / "cache", "KIE_API_KEY": "not-a-real-key",
                "KIE_LIVE_ADAPTER_MODE": "active", "KIE_LIVE_API_BASE": kie.url,
                "KIE_LIVE_UPLOAD_BASE": kie.url, "KIE_LIVE_MIN_SPACING": "0",
                "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        part = sender.Sender()                     # its own, so no other test's service is used
        monkeypatch.setattr(sender, "work", part.work)

        def rest(_):                               # the clock stands still while a call is open
            until = time.monotonic() + 60
            while part.busy:
                assert time.monotonic() < until, "a call never came back"
                time.sleep(0.001)
            came_back()
            clock.sleep(60)

        def work_until(minute):
            while studio.minute() < minute:
                told = ledger.engine(clock.time, rest)
                assert "error" not in told[str(run.folder)], told
                clock.sleep(600)
            return ledger.Ledger(run.folder, clock.time)

        run = studio.run("money-01", chat="slack", items=[
            {"id": name, "kind": kind, "note": name, "waits_for": waits, "request": {
                "model": "fake/" + kind, "input": {"prompt": "[%s]" % name}}}
            for name, kind, waits in (("face-01", "picture", []), ("clip-01", "clip", ["money-01"]))])
        end = work_until(72 * 60)
        assert [s["input"]["prompt"] for s in kie.sends] == ["[face-01]"]
        assert end.items["clip-01"]["status"] == "todo"
        assert studio.reminded("money-01") == FIRST + LATER

        # "you pick" is not an answer to a question about money
        told = decisions.answer(run.folder, "money-01", "you pick", "Telegram")
        assert told == {"saved": False,
                        "say": "This one is about money, so only you can say yes or no."}
        assert not (run.folder / "decisions" / "money-01.answer.json").exists()
        end = work_until(studio.minute() + 60)
        assert len(kie.sends) == 1 and end.decisions["money-01"]["status"] == "open"

        # and the count can fail: with an answer the clip goes to KIE at once
        assert decisions.answer(run.folder, "money-01", "Yes", "Telegram")["saved"]
        assert work_until(studio.minute() + 1).finished()
        assert kie.accepted("[clip-01]") == 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
