#!/usr/bin/env python3
"""U22: the progress block - one block, the same in all four places.

Free: a clock the test moves, the fake KIE and a fake `openclaw`; nothing is sent or spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u22.py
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
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE))

from choice_card.intake_card import delivery_outbox                   # noqa: E402
from engine import ledger, planner, progress                          # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                # noqa: E402

#: The worked example in the spec (03, section 2): 44 parts, 8 pictures, 2 clips.
MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
TV = dict(MUSIC, video="tv", music=False)
LABELS = ["What went wrong", "What to do", "Getting back on track"]
QUIET = "Nothing is needed from you right now."


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def new_run(tmp_path, monkeypatch, clock):
    """Plans a run in a scratch run root: new_run(name, order) gives its Ledger."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(progress, "_turns", {})

    def plan(name="run", order=MUSIC, chat=False):
        run = planner.plan(tmp_path / "openclaw" / "drama-runs" / name, order, clock.time)
        if chat:
            delivery_outbox.save_origin(str(run.folder), delivery_outbox.origin_record(
                channel="telegram", conversation_id="4242", account_id="bot-1", thread_id="7"))
        return run
    return plan


class FakeOpenclaw:
    """Stands in for the `openclaw` command. Each call is kept with the time the block noted."""

    def __init__(self, monkeypatch, run, answer=None):
        self.calls, self.fail, self.run = [], False, run
        self.answer = {"payload": {"result": {"messageId": 88}}} if answer is None else answer
        monkeypatch.setattr(progress, "_openclaw", self)

    def __call__(self, argv):
        kept = json.loads((self.run.folder / progress.TELEGRAM).read_text(encoding="utf-8"))
        self.calls.append((kept["at"], argv[2], argv[argv.index("--message") + 1], argv))
        if self.fail:
            raise subprocess.CalledProcessError(1, argv[:3])
        return self.answer


def finish(run, *names):
    """Walk items to done by the ledger's own moves."""
    for name in names:
        paid = run.items[name]["kind"] in ledger.KIE_KINDS
        steps = {"todo": ["ready", "sending"], "ready": ["sending"]}.get(
            run.items[name]["status"], [])
        if steps:
            run.move(name, *steps)
            run.move(name, "sent", **({"job": {"task_id": "t-" + name}} if paid else {}))
        if run.items[name]["status"] == "sent":
            run.move(name, "landed")
        run.move(name, "checked", "done")


def counts_shown(shown):
    """(done, total) as the client reads them, from words or from the block's fields."""
    if isinstance(shown, str):
        found = re.match(r"Your video: (\d+) of (\d+) parts done   \[[#-]{20}\]\n", shown)
        return int(found.group(1)), int(found.group(2))
    return shown["done"], shown["total"]


def look(run, now):
    """What each of the four places shows now. All must agree with the items in STATE.json."""
    block = progress.read(run.folder, now)
    shown = {place: progress.for_place(place, block)
             for place in ("mini_app", "telegram", "terminal", "command_center")}
    items = json.loads((run.folder / "STATE.json").read_text(encoding="utf-8"))["items"]
    parts = [i["status"] == "done" for i in items if i["counted"]]
    assert {p: counts_shown(s) for p, s in shown.items()} == dict.fromkeys(
        shown, (sum(parts), len(parts)))
    for words in (shown["telegram"], shown["terminal"]):
        for step in shown["mini_app"]["steps"]:
            assert re.search("^%s +%s$" % (re.escape(step["name"]), re.escape(step["says"])),
                             words, re.M)
    return shown


def steps(shown):
    return {s["name"]: s["says"] for s in shown["mini_app"]["steps"]}


def labels(words):
    return [line.split(":")[0] for line in words.splitlines() if line.split(":")[0] in LABELS]


# ── R-PROG-1: one progress block, the same in every place ───────────────────

def test_r_prog_1_the_same_counts_in_all_four_places_at_every_moment(new_run, clock):
    run = new_run()
    now = clock.time()
    assert look(run, now)["telegram"] == (
        "Your video: 0 of 44 parts done   [--------------------]\n"
        "Story and words     waiting\n"
        "Song                waiting\n"
        "Pictures            waiting\n"
        "Video               waiting\n"
        "Lip sync check      waiting on video\n"
        "Putting it together waiting\n" + QUIET)

    finish(run, "bible", "lyrics-01")
    assert steps(look(run, now))["Story and words"] == "being made"
    finish(run, "lyrics-02", "lyrics-03", "reference-plan", "song-01", "song-02", "timing-01",
           "timing-02", "timing-03")
    run.decision("song-choice", kind="approval", ask="Three songs. Which one?", status="open")
    shown = look(run, now)
    assert steps(shown)["Song"] == "being made"
    assert shown["terminal"].endswith("\nWe are waiting for your answer: Three songs. Which one?")
    run.decision("song-choice", status="answered", answer="2")
    finish(run, "voice-split")

    # a picture's prompt and the look at it are parts, and are not pictures
    pictures = [n for n, i in run.items.items() if i["kind"] == "picture"]
    finish(run, *["prompt-" + n for n in pictures])
    run.move("face-01", "ready")
    assert steps(look(run, now))["Pictures"] == "1 of 8 being made"
    finish(run, *pictures)
    run.move("clip-01", "ready", "sending")
    run.move("clip-01", "sent", job={"task_id": "t"})
    assert look(run, now)["command_center"] == {
        "run": "run", "done": 27, "total": 44, "bar": "[############--------]", "next": QUIET,
        "why": None, "decisions": [], "steps": [
            {"name": "Story and words", "says": "done"},
            {"name": "Song", "says": "done - you picked song 2"},
            {"name": "Pictures", "says": "8 of 8"},
            {"name": "Video", "says": "1 of 2 being made"},
            {"name": "Lip sync check", "says": "waiting on video"},
            {"name": "Putting it together", "says": "waiting"}]}

    # one clip done is not all clips done, and a repair is a line being fixed
    finish(run, "clip-01")
    run.move("clip-02", "ready")
    assert steps(look(run, now))["Video"] == "1 of 2 done, 1 being made"
    assert steps(look(run, now))["Lip sync check"] == "waiting on video"
    finish(run, "clip-02")
    assert steps(look(run, now))["Lip sync check"] == "done"
    run.add([{"id": "repair-01", "kind": "repair", "counted": True, "note": "", "waits_for": []}])
    assert steps(look(run, now))["Lip sync check"] == "being fixed"

    # the bar is full only when every part is done
    left = [n for n, i in run.items.items() if i["status"] != "done"]
    finish(run, *left[:-1])
    finish(run, *left[-1:])
    end = look(run, now + 9999)
    assert end["mini_app"]["bar"] == "[####################]" and end["mini_app"]["done"] == 45
    assert end["telegram"].endswith("\nEverything is done. Your video is ready.")
    assert labels(end["telegram"]) == []                       # finished is never "stuck"

    almost = new_run("almost")
    finish(almost, *[n for n in almost.items if n != "check-clip-02"])
    assert look(almost, now)["mini_app"]["bar"] == "[###################-]"

    assert "Voices and music" in steps(look(new_run("tv", TV), now))
    with pytest.raises(ValueError):
        progress.for_place("a wall", end["mini_app"])


def test_r_prog_1_claude_code_prints_it_on_change_and_when_asked(new_run, clock):
    run = new_run()

    def ask(*more):
        ran = subprocess.run([sys.executable, str(CORE / "engine" / "progress.py"), "--run-dir",
                              str(run.folder), *more], capture_output=True, text=True, timeout=60)
        assert ran.returncode == 0, ran.stderr
        return ran.stdout

    first = ask("--if-changed")
    assert counts_shown(first) == (0, 44)
    assert ask("--if-changed") == ""
    assert ask() == first                                      # "status" always answers
    finish(run, "bible")
    assert counts_shown(ask("--if-changed")) == (1, 44)


# ── R-PROG-2: nothing moved for 5 minutes, and the block says why ───────────

def two_clips_at_kie(run, kie):
    """Everything before the clips is done; the engine's sender hands both clips to the fake KIE."""
    finish(run, *[n for n, i in run.items.items()
                  if i["kind"] != "join" and "clip-0" not in n or n.startswith("prompt-clip")])
    run.decision("song-choice", kind="approval", ask="Which one?", status="answered", answer="1")

    def ask_kie(path, body=None):
        with urllib.request.urlopen(kie.url + path, None if body is None else
                                    json.dumps(body).encode(), timeout=10) as got:
            return json.loads(got.read())

    def sender(r):
        for name, item in list(r.items.items()):
            if item["kind"] == "clip" and item["status"] == "retry":
                r.move(name, "ready")
            elif item["kind"] == "clip" and item["status"] == "ready":
                r.send(name, lambda n=name: (ask_kie("/api/v1/jobs/createTask", {
                    "model": "m", "input": {"item": n}}).get("data") or {}).get("taskId"))
            elif item["kind"] == "clip" and item["status"] == "sent":
                got = ask_kie("/api/v1/jobs/recordInfo?taskId=" + item["jobs"][-1]["task_id"])
                if got["data"]["state"] == "success":
                    r.land(name)
        return False
    return sender


@pytest.mark.parametrize("trouble", ["never answers", "says it is busy"])
def test_r_prog_2_a_six_minute_stall_shows_the_three_plain_parts(new_run, clock, trouble):
    run = new_run()
    with FakeKie(clock.time) as kie:
        if trouble == "never answers":
            kie.on("clip-", never=True)
        else:
            kie.on("clip-", busy=True, for_s=390)      # a 429 for every send, again and again
        sender = two_clips_at_kie(run, kie)
        for _ in range(29):                            # 4 minutes 50: still nothing to explain
            run.beat([sender])
            shown = look(run, clock.time())
            assert labels(shown["telegram"]) == [] and shown["mini_app"]["why"] is None
            assert shown["terminal"].splitlines()[-1] != ""
            clock.sleep(10)
        for _ in range(8):                             # to 6 minutes
            run.beat([sender])
            clock.sleep(10)
        assert len(kie.sends) == (2 if trouble == "never answers" else len(kie.sends)) >= 2
        assert kie.accepted() == (2 if trouble == "never answers" else 0)

        shown = look(run, clock.time())
        for words in (shown["telegram"], shown["terminal"]):
            assert words.splitlines()[-3:] == [
                "What went wrong: The video maker is busy, so 2 clips are taking longer.",
                "What to do: You do not need to do anything.",
                "Getting back on track: We keep checking, and your video carries on by itself."]
        for data in (shown["mini_app"], shown["command_center"]):
            assert data["why"] == {
                "what_went_wrong": "The video maker is busy, so 2 clips are taking longer.",
                "what_to_do": "You do not need to do anything.",
                "back_on_track": "We keep checking, and your video carries on by itself."}

        # a reminder and a memory reading are not the video moving; a clip that lands is
        run.decision("song-choice", reminders=1)
        run.log("meter", width=4)
        assert labels(look(run, clock.time())["telegram"]) == LABELS
        if trouble == "says it is busy":
            clock.sleep(60)                            # KIE takes the clips again
            for _ in range(3):
                run.beat([sender])
            assert kie.accepted() == 2 and labels(look(run, clock.time())["telegram"]) == []


def test_r_prog_2_the_five_minutes_are_counted_to_the_second(new_run, clock):
    run = new_run()
    finish(run, "bible")
    at = clock.time()
    assert labels(look(run, at + 299)["telegram"]) == []
    assert labels(look(run, at + 300)["telegram"]) == LABELS


@pytest.mark.parametrize("plant, wrong, todo, back", [
    (lambda r: r.decision("song-choice", kind="approval", ask="Which song?", status="open"),
     "We are waiting for your answer: Which song?", "Pick an answer on the card we sent you.",
     "Your video carries on as soon as you answer. The work so far is safe."),
    (lambda r: (r.decision("song-choice", kind="approval", ask="Which song?", status="open"),
                r.decision("credits", kind="problem", status="open",
                           ask="The video maker account is out of credits.")),
     "The video maker account is out of credits.", "Follow the steps on the card we sent you.",
     "When that is fixed, your video picks up right where it stopped."),
    (lambda r: r.move("face-01", "ready"),
     "The video maker is busy, so 1 picture is taking longer.", "You do not need to do anything.",
     "We keep checking, and your video carries on by itself."),
    (lambda r: (r.move("face-01", "ready"), r.move("song-01", "ready")),
     "The video maker is busy, so 2 parts are taking longer.", "You do not need to do anything.",
     "We keep checking, and your video carries on by itself."),
    (lambda r: (r.move("face-01", "ready", "sending"),
                r.move("face-01", "sent", job={"task_id": "t"}),
                r.move("face-01", "landed", "check_failed")),
     "One part of your video did not come out right.", "You do not need to do anything.",
     "We are making that part again a different way. The rest of your video is safe."),
    (lambda r: r.move("bible", "writing"), "The writing is taking longer.",
     "You do not need to do anything.", "We keep checking, and your video carries on by itself."),
    (lambda r: None, "Part of your video is taking longer.", "You do not need to do anything.",
     "We keep checking, and your video carries on by itself."),
])
def test_r_prog_2_every_reason_has_all_three_parts(new_run, clock, plant, wrong, todo, back):
    run = new_run()
    plant(run)
    words = look(run, clock.time() + 360)["telegram"]
    assert words.splitlines()[-3:] == ["What went wrong: " + wrong, "What to do: " + todo,
                                       "Getting back on track: " + back]


# ── T04-25: the counts, Telegram's one message, and the three labelled parts ─

def test_t04_25_the_engine_keeps_one_telegram_message_true(new_run, clock, monkeypatch):
    run = new_run(chat=True)
    phone = FakeOpenclaw(monkeypatch, run)
    began = clock.time()

    def rest(_):                                       # the clock stands still while a command is open
        progress._turns[str(run.folder)][1].join(30)
        clock.sleep(5)

    with FakeKie(clock.time, seconds=600) as kie:     # 10 minutes a clip: a real stall
        sender = two_clips_at_kie(run, kie)
        monkeypatch.setattr(ledger, "_workers", lambda: [
            progress.work, sender, lambda r: clock.time() - began < 540])
        ledger.engine(clock.time, rest)
        progress._turns[str(run.folder)][1].join(30)
        run = ledger.Ledger(run.folder, clock.time)
        assert clock.time() - began < 600          # looking is not working: the engine could rest

        # one message, then edits of that message
        assert [c[1] for c in phone.calls] == ["send"] + ["edit"] * (len(phone.calls) - 1)
        for _, what, _, argv in phone.calls:
            assert argv[:3] == ["openclaw", "message", what]
            for flag, value in (("--channel", "telegram"), ("--target", "4242"),
                                ("--account", "bot-1"), ("--thread-id", "7")):
                assert argv[argv.index(flag) + 1] == value
            assert ("--message-id" in argv) == (what == "edit")
            if what == "edit":
                assert argv[argv.index("--message-id") + 1] == "88"
        gaps = [b[0] - a[0] for a, b in zip(phone.calls, phone.calls[1:])]
        assert gaps and min(gaps) >= 60
        # it changed when the 5 quiet minutes were up, and says what every other place says
        assert labels(phone.calls[-1][2]) == LABELS and labels(phone.calls[-2][2]) == []
        assert 300 <= phone.calls[-1][0] - began <= 320
        assert phone.calls[-1][2] == look(run, clock.time())["terminal"]

        # the run ends: its last words reach the phone, though the engine has let the run go
        clock.sleep(600)
        monkeypatch.setattr(ledger, "_workers", lambda: [progress.work, sender, ender])
        ledger.engine(clock.time, rest)
        progress._turns[str(run.folder)][1].join(30)
    assert ledger.open_runs() == []
    assert phone.calls[-1][1] == "edit" and phone.calls[-1][2].endswith("Your video is ready.")
    assert min(b[0] - a[0] for a, b in zip(phone.calls, phone.calls[1:])) >= 60


def ender(run):
    """The rest of the engine's own work, done at once."""
    for name, item in list(run.items.items()):
        if item["kind"] in ("check", "join") and item["status"] == "ready":
            run.land(name)
    return False


def test_t04_25_edited_no_more_than_once_a_minute(new_run, clock, monkeypatch):
    run = new_run(chat=True)
    phone = FakeOpenclaw(monkeypatch, run)
    names = iter([n for n in run.items if n.startswith("lyrics") or n.startswith("prompt")])
    began = clock.time()
    for _ in range(240):                               # 4 minutes, and a part done every 20 seconds
        if (clock.time() - began) % 20 == 0:
            finish(run, next(names))
        progress.telegram(run.folder, clock.time())
        clock.sleep(1)
    assert [c[0] - began for c in phone.calls] == [0, 60, 120, 180]
    assert [counts_shown(c[2])[0] for c in phone.calls] == [1, 4, 7, 10]
    assert progress.telegram(run.folder, clock.time()) == "edited"
    clock.sleep(61)
    assert progress.telegram(run.folder, clock.time()) == "same words" and len(phone.calls) == 5


def test_t04_25_the_last_words_wait_their_minute_and_the_open_command(new_run, clock, monkeypatch):
    run = new_run(chat=True)
    phone, slept = FakeOpenclaw(monkeypatch, run), []
    monkeypatch.setattr(progress.time, "sleep", slept.append)
    assert progress.work(run) is True                  # the first message is on its way
    finish(run, *run.items)
    clock.sleep(20)
    assert progress.work(run) is True                  # the only turn a finished run gets
    progress._turns[str(run.folder)][1].join(30)
    assert [(c[1], c[2].splitlines()[-1]) for c in phone.calls][-1] == (
        "edit", "Everything is done. Your video is ready.")
    assert slept[-1] == 40 and phone.calls[-1][0] - phone.calls[0][0] == 60


@pytest.mark.parametrize("answer, fails, sends", [({}, False, 1), (None, True, 3)])
def test_t04_25_a_message_that_goes_wrong_is_never_a_row_of_messages(
        new_run, clock, monkeypatch, capfd, answer, fails, sends):
    """No message id came back: it cannot be edited, and no second one is sent. The command
    fails: tried again a minute apart, three times in all, and the run goes on."""
    run = new_run(chat=True)
    phone = FakeOpenclaw(monkeypatch, run, answer)
    phone.fail = fails
    names = iter([n for n in run.items if n.startswith("prompt")])
    for _ in range(8):
        finish(run, next(names))
        progress.work(run)
        progress._turns[str(run.folder)][1].join(30)
        clock.sleep(61)
    assert [c[1] for c in phone.calls] == ["send"] * sends
    assert ("CalledProcessError" in capfd.readouterr().err) == fails


def test_t04_25_a_file_it_cannot_read_never_stops_the_run(new_run, clock, monkeypatch, capfd):
    run = new_run(chat=True)
    phone = FakeOpenclaw(monkeypatch, run)
    (run.folder / "STATE.json").write_text("half a fi", encoding="utf-8")
    assert progress.work(run) is False and phone.calls == []
    assert "progress: run: JSONDecodeError" in capfd.readouterr().err


def test_t04_25_no_telegram_chat_means_no_message(new_run, clock, monkeypatch):
    run = new_run()
    phone = FakeOpenclaw(monkeypatch, run)
    assert progress.work(run) is False and progress.telegram(run.folder, 0) == "no chat"
    delivery_outbox.save_origin(str(run.folder), delivery_outbox.origin_record(
        channel="slack", conversation_id="C1"))
    assert progress.work(run) is False and progress.telegram(run.folder, 0) == "no chat"
    assert phone.calls == []


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
