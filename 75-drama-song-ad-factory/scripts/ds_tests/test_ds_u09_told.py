#!/usr/bin/env python3
"""U09, an error of the engine itself is told (R-ERR-3), and two writers of one run never take its
state file from each other (R-ENG-1, R-KIE-4).

Free: a clock the test moves, scratch folders and planted parts; nothing is sent and nothing spent.
Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u09_told.py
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
import argparse
import contextlib
import io
import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "core"
sys.path.insert(0, str(CORE))

from choice_card.intake_card import delivery_outbox                   # noqa: E402
from engine import ladder, ledger, planner, progress, sender          # noqa: E402
from engine.testing.fake_kie import FakeClock                         # noqa: E402
from intake_preflight import factory                                  # noqa: E402

MUSIC = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 2, "products": 1, "see": []}
TV = dict(MUSIC, video="tv", music=False, characters=1, places=1, products=0)

#: What the client reads: the words of R-ERR-3 in the spec, and the follow-up, three parts each.
SAFE_PARTS = ("Something went wrong that we have not seen before.", "You do not need to do anything.",
              "Your work is saved and we are trying another way. If it is still stuck in 15 minutes, "
              "we will tell you what we need.")
STUCK_PARTS = ("That part of your video is still stuck.", "You do not need to do anything.",
               "Our team has been told and is looking at it now. Your work is saved.")
SAFE, STUCK = " ".join(SAFE_PARTS), " ".join(STUCK_PARTS)
SAFE_LINES, STUCK_LINES = ("\nWhat went wrong: %s\nWhat to do: %s\nGetting back on track: %s" % parts
                           for parts in (SAFE_PARTS, STUCK_PARTS))
DONE = "Everything is done. Your video is ready."
RAW = "PLANTED_BACKEND_CODE at /srv/odd"


@pytest.fixture
def clock(tmp_path, monkeypatch):
    """The clock the test moves, and a scratch run root."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    return FakeClock()


def plan(clock, name="run", order=TV):
    return planner.plan(ledger.run_root() / name, order, clock.time).folder


def broken(run):
    raise KeyError(RAW)


def timer(monkeypatch, clock, minutes, *parts):
    """What the timer does: a new engine every minute. Gives back what the last one told."""
    monkeypatch.setattr(ledger, "_workers", lambda: list(parts))
    for _ in range(minutes):
        told = ledger.engine(clock.time, clock.sleep)
        clock.sleep(60)
    return told


def rows(path):
    told = path.read_text(encoding="utf-8") if path.exists() else ""
    return [json.loads(line) for line in told.splitlines()]


def said(folder):
    """(the operator's lines, the client's notices), as [(kind, when)] and [when]."""
    return ([(r["kind"], r["at"]) for r in rows(folder / "operator-report.jsonl")],
            [r["at"] for r in rows(folder / "control" / "client-notices.jsonl")])


def state_of(folder):
    return json.loads((folder / "STATE.json").read_text(encoding="utf-8"))


def block_of(folder, clock):
    """What the chat and the terminal show now."""
    return progress.text(progress.read(folder, clock.time()))


def client_reads(folder):
    """STATE.json's own line and what `factory.py status` prints."""
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        assert factory.cmd_status(argparse.Namespace(run_dir=str(folder))) == 0
    return state_of(folder)["next"], printed.getvalue()


# ── PART 1  R-ERR-3: an error of the engine itself is told ──────────────────

@pytest.mark.parametrize("order", [TV, MUSIC], ids=["tv", "music"])
def test_r_err_3_the_client_and_the_operator_hear_of_a_part_that_breaks(clock, monkeypatch, order):
    folder, start = plan(clock, order=order), clock.time()
    before = client_reads(folder)[0]
    told = timer(monkeypatch, clock, 1, broken)
    assert RAW in told[str(folder)]["error"]                       # as before: the timer's log has it

    # at once: the safe message with its three parts, and the raw detail for the operator only
    line, status = client_reads(folder)
    assert line == SAFE and status.endswith("What the engine will do next: %s\n" % SAFE)
    assert state_of(folder)["trouble"] == dict(zip(factory.CLIENT_MESSAGE_PARTS, SAFE_PARTS))
    assert block_of(folder, clock).endswith(SAFE_LINES)
    assert "PLANTED" not in (folder / "STATE.json").read_text(encoding="utf-8") + status
    report = rows(folder / "operator-report.jsonl")
    assert [(r["kind"], r["at"]) for r in report] == [("unknown-error", start)]
    assert RAW in report[0]["raw_detail"] and "in broken" in report[0]["raw_detail"]

    # 14 more minutes, each with a new engine: nobody hears it twice
    timer(monkeypatch, clock, 14, broken)
    assert said(folder) == ([("unknown-error", start)], []) and client_reads(folder)[0] == SAFE

    # minute 15: the follow-up and the operator's notice, once each, however long it goes on
    timer(monkeypatch, clock, 20, broken)
    once = [("unknown-error", start), ("still-stuck", start + 900)], [start + 900]
    assert said(folder) == once
    line, status = client_reads(folder)
    assert line == STUCK and STUCK in status and "PLANTED" not in status
    assert state_of(folder)["trouble"] == dict(zip(factory.CLIENT_MESSAGE_PARTS, STUCK_PARTS))
    assert RAW in rows(folder / "operator-report.jsonl")[1]["raw_detail"]
    assert [r["text"].count("PLANTED") for r in rows(folder / "control/client-notices.jsonl")] == [0]

    # it is mended: the usual line is back. What breaks later is a new error with its own 15 minutes
    timer(monkeypatch, clock, 1, lambda run: False)
    assert client_reads(folder)[0] == before and "trouble" not in state_of(folder)
    assert factory._trouble_load(folder) == [] and said(folder) == once
    again = clock.time()
    timer(monkeypatch, clock, 15, broken)
    assert said(folder) == (once[0] + [("unknown-error", again)], once[1])
    assert client_reads(folder)[0] == SAFE


def test_r_err_3_a_question_that_is_open_is_still_shown_beside_it(clock, monkeypatch):
    folder = plan(clock)
    ledger.Ledger(folder, clock.time).decision("song-choice", kind="approval", status="open",
                                               ask="Three songs. Which one?")
    timer(monkeypatch, clock, 1, broken)
    assert client_reads(folder)[1].splitlines()[1:] == [
        "What it is waiting for: Three songs. Which one?", "What the engine will do next: " + SAFE]


def test_r_err_3_mended_before_minute_15_sends_no_follow_up(clock, monkeypatch):
    folder, start = plan(clock), clock.time()
    timer(monkeypatch, clock, 15, broken)                          # minutes 0 to 14
    timer(monkeypatch, clock, 10, lambda run: False)
    assert said(folder) == ([("unknown-error", start)], [])
    assert SAFE not in client_reads(folder)[0]


def test_r_err_3_one_engine_that_stays_awake_for_another_run(clock, monkeypatch):
    """The other run is not stopped, the broken one is tried again every minute, and is told of once."""
    bad, good, start, tries = plan(clock, "bad"), plan(clock, "good"), clock.time(), []
    ledger.Ledger(bad, clock.time).move("face-01", "ready")
    posts, runs = [], []

    def part(run):
        if run.folder == bad:
            tries.append(clock.time())
            runs.append(run)
            if run.items["face-01"]["status"] == "ready":
                run.send("face-01", lambda: posts.append(1) or "task-1")
            raise ValueError("%s, try %d" % (RAW, len(tries)))     # other words every time: one error
        if clock.time() < start + 1200:
            return True
        for name, item in list(run.items.items()):
            if item["status"] == "todo":
                run.move(name, "ready")
            if item["status"] == "ready":
                run.land(name, **({} if item["kind"] not in ledger.KIE_KINDS else {
                    "job": {"task_id": "t-" + name}}))
        return False

    monkeypatch.setattr(ledger, "_workers", lambda: [part])
    monkeypatch.setattr(ledger.Ledger, "land", _land_unpaid)
    told = ledger.engine(clock.time, lambda seconds: clock.sleep(1))
    assert all(i["status"] == "done" for i in told[str(good)]["items"]) and "error" in told[str(bad)]
    assert len(tries) >= 19 and all(60 <= b - a <= 62 for a, b in zip(tries, tries[1:]))
    kinds, notices = said(bad)
    assert [k for k, _ in kinds] == ["unknown-error", "still-stuck"] and len(notices) == 1
    assert kinds[0][1] == start and start + 900 <= notices[0] == kinds[1][1] < start + 962
    assert "try 1" in rows(bad / "operator-report.jsonl")[0]["raw_detail"]
    assert said(good) == ([], []) and client_reads(good)[0] == DONE
    assert posts == [1] and runs[-1].items == ledger.Ledger(bad).items      # nothing told behind its back


def _land_unpaid(run, name, **facts):
    """land() for a test in which nothing is sent: a paid item gets a task id nobody paid for."""
    steps = ("sending", "sent")
    run.move(name, *steps, **facts)
    run.move(name, "landed")


class _Killed(BaseException):
    """The engine died here. Not an Exception, so nothing in the engine can catch it."""


def killed_at(monkeypatch, clock, folder, nth):
    """The story of one error, with the engine killed right before its nth write of any kind (the
    ledger, STATE.json, the report, the notices, the list of troubles) and started again at once.
    Gives back whether it came to that."""
    writes, start = [], clock.time()

    def deadly(real):
        def write(*args, **more):
            writes.append(1)
            if len(writes) == nth:
                raise _Killed
            return real(*args, **more)
        return write

    with monkeypatch.context() as patch:
        for where, name in ((ledger.Ledger, "_write"), (ledger, "_replace"),
                            (factory, "_jsonl_append"), (factory, "_write_json")):
            patch.setattr(where, name, deadly(getattr(where, name)))
        for minute, part in ((0, broken), (1, broken), (15, broken), (16, broken), (17, bool)):
            clock.now = start + 60 * minute
            patch.setattr(ledger, "_workers", lambda part=part: [
                part if part is broken else lambda run: False])
            try:
                ledger.engine(clock.time, clock.sleep)
            except _Killed:
                ledger.engine(clock.time, clock.sleep)
    return len(writes) >= nth


def test_r_err_3_a_kill_before_any_write_loses_nothing_and_says_nothing_twice(clock, monkeypatch):
    def tell(name):
        """{the write it was killed before: what was said}"""
        out, nth = {}, 1
        while True:
            folder = plan(clock, "%s-%d" % (name, nth))
            came = killed_at(monkeypatch, clock, folder, nth)
            kinds, notices = said(folder)
            out[nth] = [k for k, _ in kinds], len(notices), "trouble" in state_of(folder)
            ledger._list_run(folder, False)
            if not came:
                return out
            nth += 1

    all_of_it = tell("run")
    assert len(all_of_it) > 15                                     # every write of the story was met
    assert set(map(repr, all_of_it.values())) == {repr((["unknown-error", "still-stuck"], 1, False))}
    # planted: an engine that does not look what is there already says it twice after some of the kills
    monkeypatch.setattr(ledger, "_told", lambda *args: False)
    assert any(len(kinds) > 2 or notices > 1 for kinds, notices, _ in tell("blind").values())


@pytest.mark.parametrize("first", [True, False], ids=["breaks before it", "breaks after it"])
def test_r_err_3_the_clients_chat_hears_it_wherever_the_broken_part_stands(clock, monkeypatch, first):
    """progress.py keeps the client's one message; a part that breaks before its turn must not keep
    the news from the client: the safe message, the follow-up, and when it is over the usual words."""
    folder, sent = plan(clock), []
    delivery_outbox.save_origin(str(folder), delivery_outbox.origin_record(
        channel="telegram", conversation_id="4242", account_id="bot-1", thread_id="7"))
    monkeypatch.setattr(progress, "_turns", {})
    monkeypatch.setattr(progress, "_openclaw", lambda argv: sent.append(
        (argv[2], argv[argv.index("--message") + 1])) or {"messageId": 88})

    def settle():
        for thread in (progress._turns[str(folder)][1], progress._cards[str(folder)]["last"]):
            if thread:
                thread.join(20)

    def breaks_after(run):
        settle()                                                   # the chat was told before this breaks
        broken(run)

    def minutes(count, *parts):
        """What the chat was sent in these minutes: [(send or edit, its last lines)]."""
        del sent[:]
        for _ in range(count):
            timer(monkeypatch, clock, 1, *parts)
            settle()
        assert not [words for _, words in sent if "PLANTED" in words]
        return [(verb, next((kind for kind in (SAFE_LINES, STUCK_LINES) if words.endswith(kind)), None))
                for verb, words in sent]

    parts = (broken, progress.work) if first else (progress.work, breaks_after)
    usual = [] if first else [("send", None)]                      # its turn came before the trouble
    assert minutes(3, *parts) == usual + [("send" if first else "edit", SAFE_LINES)]
    assert minutes(14, *parts) == [("edit", STUCK_LINES)]          # to minute 16, one message all along
    assert minutes(3, progress.work) == [("edit", None)]           # mended: the trouble is gone from it


def test_r_err_3_the_progress_block_says_it_for_as_long_as_it_lasts(clock, monkeypatch):
    """From minute 5 on the block has words of its own for a part that takes long. They must not hide
    the trouble, and must be back, letter for letter, when it is over."""
    bad, calm, start = plan(clock, "bad"), plan(clock, "calm"), clock.time()

    def part(run):
        if run.folder == bad:
            broken(run)

    for minute, parts in ((0, SAFE_PARTS), (4, SAFE_PARTS), (5, SAFE_PARTS), (14, SAFE_PARTS),
                          (15, STUCK_PARTS), (40, STUCK_PARTS)):
        timer(monkeypatch, clock, minute + 1 - int((clock.time() - start) / 60), part)
        now = start + 60 * minute
        assert progress.read(bad, now)["why"] == dict(zip(
            ("what_went_wrong", "what_to_do", "back_on_track"), parts)), minute
        assert progress.text(progress.read(bad, now)).endswith(
            SAFE_LINES if parts is SAFE_PARTS else STUCK_LINES), minute
        assert (progress.read(calm, now)["why"] is None) is (minute < 5)      # no trouble: as ever
    timer(monkeypatch, clock, 1, lambda run: False)
    assert "What went wrong: Part of your video is taking longer." in block_of(calm, clock)
    assert block_of(bad, clock) == block_of(calm, clock)


def test_r_err_3_a_run_that_ends_in_the_turn_that_mends_it_says_it_is_done(clock, monkeypatch):
    """A finished run gets no turn after that one: what the chat reads in it stays there for good."""
    folder, shown = plan(clock), []

    def ends(run):
        for name, item in list(run.items.items()):
            run.move(name, "ready")
            _land_unpaid(run, name, **({} if item["kind"] not in ledger.KIE_KINDS else {
                "job": {"task_id": "t-" + name}}))
            run.move(name, "checked", "done")
        assert "trouble" in state_of(folder)
        shown.append(block_of(folder, clock))

    timer(monkeypatch, clock, 1, broken)
    timer(monkeypatch, clock, 1, ends)
    assert shown[0].endswith("\n" + DONE) and block_of(folder, clock) == shown[0]
    assert ledger.open_runs() == []


def test_r_err_3_a_run_whose_ledger_can_not_be_read_stops_nobody(clock, monkeypatch, capsys):
    """There is no place to say it in: the timer's log and what `resume` answers have it, as before."""
    bad, good = plan(clock, "bad"), plan(clock, "good")
    (bad / "ledger.jsonl").unlink()
    (bad / "ledger.jsonl").mkdir()
    seen = []
    told = timer(monkeypatch, clock, 2, lambda run: bool(seen.append(run.folder)))
    assert seen == [good, good] and "error" not in told[str(good)]
    assert "IsADirectoryError" in told[str(bad)]["error"] and said(bad) == ([], [])
    assert "telling it" in capsys.readouterr().err
    answer = factory.cmd_resume(argparse.Namespace(run_dir=str(bad), all=False))
    assert (answer["outcome"], answer["reason_code"]) == ("error", "engine-run-failed")
    assert all(answer["client_message"][part] for part in factory.CLIENT_MESSAGE_PARTS)


# ── and no paid job is sent twice because of it ─────────────────────────────

@pytest.mark.parametrize("order", [TV, MUSIC], ids=["tv", "music"])
def test_r_lg_2_telling_moves_no_item_and_the_engine_knows_all_the_disk_does(clock, monkeypatch, order):
    folder, posts, runs = plan(clock, order=order), [], []
    run = ledger.Ledger(folder, clock.time)
    run.move("face-01", "ready")
    run.move("place-01", "ready", "sending")
    run.move("place-01", "sent", job={"task_id": "t-1", "twin": False, "sent_at": clock.time()})
    run.move("clip-01", "ready", "sending")
    run.move("clip-01", "sent", job={"task_id": "t-2", "twin": False, "sent_at": clock.time()})
    run.move("clip-01", "landed", "check_failed")

    def sender(run):
        runs.append(run)
        for name, item in list(run.items.items()):
            if item["kind"] in ledger.KIE_KINDS and item["status"] == "ready":
                run.send(name, lambda: posts.append(name) or "task-%d" % len(posts))
        return False

    timer(monkeypatch, clock, 20, sender, broken)
    now = ledger.Ledger(folder).items
    assert posts == ["face-01"]                                    # the one that was still to be sent
    assert {n: now[n]["status"] for n in ("face-01", "place-01", "clip-01")} == {
        "face-01": "sent", "place-01": "sent", "clip-01": "check_failed"}
    assert not [i["id"] for i in now.values() if i["tries"] or "ladder_step" in i]
    assert runs[-1].items == now and runs[-1].decisions == {}
    assert len(said(folder)[0]) == 2                               # both were told all the same
    # planted: the helper with the item in its hand sends a paid job back to `ready`
    factory.unknown_error(folder, "place-01", RAW, clock=clock.time)
    timer(monkeypatch, clock, 1, sender, broken)
    assert posts == ["face-01", "place-01"]


@pytest.mark.parametrize("twin", [False, True], ids=["a job", "a twin"])
def test_r_lg_2_the_engine_waits_for_a_send_that_is_on_its_way(clock, monkeypatch, twin):
    """The part breaks while KIE's yes to a paid job is still on its way, on a thread. An engine that
    goes home then takes the thread with it: the yes is noted by nobody and the job is paid again."""
    folder, posts = plan(clock), []
    run = ledger.Ledger(folder, clock.time)
    run.move("face-01", "ready")
    if twin:                                                       # its first job is with KIE already
        assert run.send("face-01", lambda: "task-0") == "task-0"
    monkeypatch.setattr(threading, "excepthook", lambda what: None)

    def engine():
        """One engine process. Its thread gets KIE's yes when the engine waits, or dies with it."""
        asked, go_on, waited, threads = threading.Event(), threading.Event(), [], []

        def post():
            posts.append(clock.time())
            asked.set()
            assert go_on.wait(20)
            if not waited:
                raise _Killed
            return "task-%d" % len(posts)

        def ask(self, run, command, *more, **facts):               # KIE, for the ladder
            if command == "cmd_submit":
                return {"state": "queued", "task_id": post()}
            return {"state": "validated", "data": {}, "saved_paths": [], "error": None}

        def sends(run):
            if len(run.items["face-01"]["jobs"]) == twin and not threads:
                if twin:                                           # the ladder's own way to send it
                    monkeypatch.setattr(sender.Sender, "_ask", ask)
                    assert ladder._start_twin(run, "face-01", 1)
                    threads.extend(t for t in threading.enumerate() if t.name == "ladder-twin")
                else:
                    threads.append(threading.Thread(target=run.send, args=("face-01", post), daemon=True))
                    threads[0].start()
                assert asked.wait(20)
            return False

        def rest(seconds):                                         # only an engine that stays gets here
            waited.append(seconds)
            go_on.set()
            threads[0].join(20)
            clock.sleep(seconds)

        monkeypatch.setattr(ledger, "_workers", lambda: [sends, broken])
        ledger.engine(clock.time, rest)
        go_on.set()
        for thread in threads:
            thread.join(20)

    for _ in range(6):
        engine()
        clock.sleep(60)
    item = ledger.Ledger(folder).items["face-01"]
    assert len(posts) == 1, "paid %d times" % len(posts)
    assert item["status"] == "sent"
    assert [j["task_id"] for j in item["jobs"]] == ["task-0"] * twin + ["task-1"]
    assert "possible_double_send" not in item and "error" not in item


def test_r_lg_2_no_send_starts_once_the_engine_has_gone(clock, monkeypatch):
    folder, posts, runs = plan(clock), [], []
    ledger.Ledger(folder, clock.time).move("face-01", "ready")
    timer(monkeypatch, clock, 1, lambda run: bool(runs.append(run)), broken)
    assert runs[0].send("face-01", lambda: posts.append(1) or "task-1") is None      # a late thread
    assert posts == [] and ledger.Ledger(folder).items["face-01"]["status"] == "ready"
    # the next engine sends it, and one that found something on its way and stayed sends on
    timer(monkeypatch, clock, 1, lambda run: bool(run.items["face-01"]["status"] == "ready" and run.send(
        "face-01", lambda: posts.append(1) or "task-1") and None))
    assert posts == [1]
    later = ledger.Ledger(folder, clock.time)
    later.move("place-01", "ready")

    def post():
        with pytest.raises(ValueError):                            # a second send of the same is refused,
            later.send("place-01", post)
        return "task-2" if later.leave() is False else None        # and the first is still on its way
    assert later.send("place-01", post) == "task-2" and later.leave() is True
    assert runs[0].leave() is True and runs[0].beat([]) is False and runs[0]._leaving is False


# ── PART 2: two writers of one run ──────────────────────────────────────────

@pytest.fixture
def pair(clock, monkeypatch):
    """Two Ledgers on one run, and a second writer that comes in between the scratch file of every
    STATE.json the first one writes and its swap: the worst order there is, every time."""
    folder = plan(clock)
    ledger.Ledger(folder, clock.time).move("face-01", "ready")
    one, two = ledger.Ledger(folder, clock.time), ledger.Ledger(folder, clock.time)
    real, inside = os.replace, []

    def replace(new, path):
        if Path(path).name == ledger.STATE and not inside:
            inside.append(1)
            try:
                two.log("two", words="b" * 20000)
            finally:
                inside.clear()
        real(new, path)
        json.loads(Path(path).read_text(encoding="utf-8"))         # a reader never sees half a file

    monkeypatch.setattr(os, "replace", replace)
    return one, two


def test_two_writers_of_one_run_never_take_the_state_file_from_each_other(pair):
    one, _ = pair
    for n in range(20):
        one.log("one", n=n, words="a" * 20000 * (n % 2))
    lines = rows(one.path)                                         # each line whole
    assert [x["n"] for x in lines if x["event"] == "one"] == list(range(20))
    assert sum(x["event"] == "two" for x in lines) == 20
    assert {p.name for p in one.folder.iterdir()} == {"ledger.jsonl", "STATE.json"}  # no scratch left


def test_two_writers_and_a_paid_job_is_sent_once(pair, clock):
    one, _ = pair
    posts = []
    assert one.send("face-01", lambda: posts.append(1) or "task-1") == "task-1"
    item = one.items["face-01"]
    assert (item["status"], len(item["jobs"]), item.get("error")) == ("sent", 1, None)
    clock.sleep(600)                                               # and the next engine leaves it alone
    later = ledger.Ledger(one.folder, clock.time)
    later.take_over()
    later.beat([lambda run: run.items["face-01"]["status"] == "ready" and run.send(
        "face-01", lambda: posts.append(1) or "task-2")])
    assert posts == [1] and later.items["face-01"]["status"] == "sent"


def test_the_ledger_line_is_on_the_disk_before_the_state_is_swapped(clock, monkeypatch):
    run, steps = ledger.Ledger(plan(clock), clock.time), []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: steps.append("line safe") or fsync(fd))
    monkeypatch.setattr(os, "replace", lambda a, b: steps.append(Path(b).name) or replace(a, b))
    run.log("one")
    assert steps == ["line safe", "STATE.json"]


def test_a_swapped_file_keeps_its_permissions_and_a_failed_swap_the_old_one(tmp_path, monkeypatch):
    file, plain = tmp_path / "STATE.json", tmp_path / "plain"
    before = os.umask(0o027)
    try:
        ledger._replace(file, "one")
        plain.write_text("made the usual way", encoding="utf-8")
    finally:
        os.umask(before)
    assert stat.S_IMODE(file.stat().st_mode) == stat.S_IMODE(plain.stat().st_mode) == 0o640

    def full(new, path):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="No space"):
        ledger._replace(file, "two")
    assert file.read_text(encoding="utf-8") == "one"
    assert {p.name for p in tmp_path.iterdir()} == {"STATE.json", "plain"}


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
