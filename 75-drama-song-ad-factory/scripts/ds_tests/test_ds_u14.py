#!/usr/bin/env python3
"""U14: the pauses, and starting again by itself (scripts/core/engine/pauses.py).

R-FIN-1  KIE down for 20 minutes, 6 failed clips, 1 slow picture, a 429 storm, memory for 4 workers
         and the engine killed 5 times: a complete video is delivered with every piece, with no
         person doing anything but the scripted approvals
R-FIN-2  the same run with the credit balance at zero for 10 minutes: nothing is sent while it is
         zero, the client gets one three-part message, the run goes on within 5 minutes of credits
and every other row of the pause table, one by one.

Free: the real ledger, writers, meter, ladder, sender, questions, reminders and Skill 74 talk to the fake
KIE and the fake writer on this computer. The clock is a fake one that stands still while the engine
has a call open, so half an hour takes seconds and a slow computer changes nothing. In the two big
runs the engine is a program of its own (this file with --engine) that is killed for real, by what the
fakes see and never by a timer. In those two, rest() plays the parts that write the requests, cut the
sound, look at what came and join it: each of them has a test of its own, and needs FFmpeg.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u14.py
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
import base64
import collections
import functools
import io
import json
import mmap
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from choice_card.intake_card import channel_send, delivery_outbox           # noqa: E402
from engine import (decisions, ladder, ledger, meter, pauses, pictures,     # noqa: E402
                    planner, progress, reference_planner, reminders, roads, sender, song, timings,
                    writers)
from engine.testing.fake_kie import FakeKie                                 # noqa: E402
from engine.testing.fake_writer import FakeWriter                           # noqa: E402

pytestmark = pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")
MINUTE, HOUR = 60, 3600
BEAT_S = 1.0
JPEG = b"\xff\xd8\xff\xe0 a photo"
AGAIN = "Still waiting on you."


# ── the clock ───────────────────────────────────────────────────────────────

class Clock:
    """The time is 8 bytes in a file, so a killed engine and the next one share it with the fakes. It
    moves only when the engine rests and every thread it started is over or waits for the clock."""

    def __init__(self, path):
        if not path.exists():
            path.write_bytes(struct.pack("d", 1_000_000.0))
        with open(path, "r+b") as f:
            self.map = mmap.mmap(f.fileno(), 8)
        self.turn, self.parked, self.others = threading.Condition(), {}, set()

    def time(self):
        return struct.unpack("d", self.map[:])[0]

    def nap(self, seconds):                        # the engine's threads sleep with this
        me = threading.get_ident()
        with self.turn:
            until = self.parked[me] = self.time() + seconds
            assert self.turn.wait_for(lambda: self.time() >= until, timeout=600)

    def rest(self):
        """Wait until nothing of the engine is on its way."""
        patience = time.monotonic() + 300
        while True:
            with self.turn:
                if not [t for t in threading.enumerate() if t is not threading.current_thread()
                        and t not in self.others and t.ident not in self.parked]:
                    return
            if time.monotonic() > patience:
                import traceback
                frames = sys._current_frames()
                raise AssertionError("a call never came back: %s" % [
                    (t.name, "".join(traceback.format_stack(frames[t.ident])[-2:]).strip().replace(
                        "\n", " | ")) for t in threading.enumerate() if t.ident in frames])
            time.sleep(0.0003)

    def sleep(self, seconds):                      # the engine itself sleeps with this
        self.rest()
        with self.turn:
            now = round(self.time() + seconds, 6)
            self.map[:] = struct.pack("d", now)
            self.parked = {who: until for who, until in self.parked.items() if until > now}
            self.turn.notify_all()


# ── the fakes ───────────────────────────────────────────────────────────────

def tag(text):
    """Which item a request is for. Every prompt here names it."""
    found = re.search(r"\b(?:face|body|place|style|song|timing|voice|clip)-[a-z0-9]+\b", str(text))
    return found and found[0]


class Kie(FakeKie):
    """A KIE that notes every question. With `trouble` it has the bad day of R-FIN-1: down from the
    first job on, then a storm of 429s. With `broke_s` its credits are gone from the moment the
    clips are due. `seen(what, how often)` is called at every step a test may kill the engine at."""

    def __init__(self, clock, trouble=False, broke_s=0):
        super().__init__(clock, seconds=30)
        self.trouble, self.broke_s = trouble, broke_s
        self.down_at = self.broke_at = None
        self.refused, self.asked, self.count = [], [], collections.Counter()
        self.seen = lambda what, often: None

    def note(self, what):
        with self.lock:
            self.count[what] += 1
            often = self.count[what]
        self.seen(what, often)

    def answer(self, method, path, body):
        what, now = path.split("?")[0].rsplit("/", 1)[-1], self.clock()
        if what == "createTask" and self.trouble and self.down_at is None:
            self.down_at = now
        if self.down_at is not None and now < self.down_at + 20 * MINUTE:
            if what == "createTask":
                self.refused.append((now, 503, tag(body)))
                self.note("down")
            return 503, {"code": 503, "msg": "Service unavailable"}
        clips = tag(body) or "" if what == "createTask" else ""
        rest_made = sum(tag(j["request"]) == "place-02" for j in self.jobs.values()) >= 2
        if self.broke_s and self.broke_at is None and rest_made and (
                what == "credit" or clips.startswith("clip")):
            self.broke_at = now
        if self.broke_at is not None:
            self.credits = 1e6 if now >= self.broke_at + self.broke_s else 0
        if what == "credit":
            self.asked.append((now, self.credits))
            self.note("credit" if self.credits else "no credits")
        if what == "recordInfo":
            self.note("look " + str(tag(self.jobs[path.rsplit("=", 1)[-1]]["request"])))
        return super().answer(method, path, body)

    def _create(self, asked):
        now, name = self.clock(), tag(asked)
        if self.down_at is not None and now < self.down_at + 25 * MINUTE:
            self.refused.append((now, 429, name))
            self.note("storm")
            return {"code": 429, "msg": "Too many requests"}
        told = super()._create(asked)
        if told["code"] == 200:
            self.note("yes " + str(name))
        return told

    def taken(self, name):
        return [j for j in self.jobs.values() if tag(j["request"]) == name]


# ── the engine as a program of its own ──────────────────────────────────────

def rest(run):
    """The parts that ask KIE for each piece, look at what came, cut the sound, ask for the
    approvals, and join and hand over the video."""
    items = list(run.items.values())

    def done(*starts):
        return all(i["status"] == "done" for i in items if i["id"].startswith(starts))

    for item in items:
        name, kind, words = item["id"], item["kind"], run.items.get("prompt-" + item["id"], {})
        if kind in ledger.KIE_KINDS and not item.get("request") and (words.get("file") or not words):
            model, more = {"picture": (ladder.NANO, {}), "sound": ("ai-music-api/generate", {}),
                           "timing": (timings.TIMING, {}), "split": (timings.SPLIT, {}),
                           "clip": (ladder.VIDEO_BEST, {"duration": 45, "resolution": "1080P"})}[kind]
            if kind == "clip" and not run.items["face-01"]["file"]:
                continue                           # a real clip waits for the pictures it shows
            run.note(name, request={"model": model, "input": dict(more, prompt="[%s]" % name)})
        elif item["status"] == "ready" and name == "join":
            video = run.folder / "video.mp4"
            video.write_bytes(b"".join(b"== %s\n%s\n" % (n.encode(), Path(
                run.items[n]["file"]).read_bytes()) for n in item["waits_for"]))
            run.land(name, file=video)
        elif item["status"] == "ready" and name == "delivery":
            decisions.ask(run, "delivery", show=[{"file": run.items["join"]["file"]}])
            if "chat" in (run.decisions["delivery"].get("shown") or {}):
                run.land(name)
        elif item["status"] == "ready" and (kind == "cut" or kind == "check" and run.items[
                item["checks"]]["kind"] != "text"):
            run.land(name)
    if "lyrics-01" in run.items and done("lyrics-"):
        decisions.ask(run, "script-ok", show=[{"item": "lyrics-01",
                                               "file": run.items["lyrics-01"]["file"]}])
    if done("check-take-") and any(n.startswith("check-take-") for n in run.items):
        decisions.ask(run, "song-choice", options=["Song 1", "Song 2", "Song 3"])
    if "face-01" in run.items and done("face-", "body-", "place-", "style-"):
        decisions.ask(run, "pictures-ok", show=[{"item": "face-01",
                                                 "file": run.items["face-01"]["file"]}])
    return False


def client(script, clock):
    """The client of the script: {question: [answer, how long after it was asked]}. Any question that
    is not in it stays open."""
    def work(run):
        for name, (reply, after) in script.items():
            card = run.decisions.get(name)
            if card is None and name.endswith("*"):
                card = next((d for d in run.decisions.values() if d["id"].startswith(
                    name[:-1]) and d["status"] == "open"), None)
            if card and card["status"] == "open" and clock.time() >= card["opened_at"] + after:
                decisions.answer(run.folder, card["id"], reply, "telegram", clock.time)
        return False
    return work


def dies_before(turn, clock):
    """pauses.work, in an engine that is killed just before pauses.py writes its `turn`-th line. Its
    other calls may come home first: what a kill does to those is the ledger's own rule."""
    real, left = ledger.Ledger._write, [turn]

    def work(run):
        def write(self, *args, **more):
            if threading.current_thread() is threading.main_thread():
                left[0] -= 1
                if not left[0]:
                    clock.rest()
                    os.kill(os.getpid(), signal.SIGKILL)
            return real(self, *args, **more)

        ledger.Ledger._write = write
        try:
            return pauses.work(run)
        finally:
            ledger.Ledger._write = real
    return work


def engine_program(config):
    """What this file does when it is started with --engine."""
    how = json.loads(Path(config).read_text(encoding="utf-8"))
    os.environ.update(how["env"])
    clock, sent = Clock(Path(how["clock"])), Path(how["chat"])

    def send(argv):
        with open(sent, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
        return {"message_id": "m%d" % len(sent.read_text(encoding="utf-8").splitlines())}

    channel_send._run_send = send
    GB = 1024 ** 3                                 # a computer with room for `workers` more
    total, own, each = 16 * GB, 200 * 1024 ** 2, 100 * 1024 ** 2
    left = total - meter.reserve(total) - own - (how["workers"] + 0.5) * each
    meter.METER = meter.Meter(
        memory=lambda: (total, total - left - own - each * len(meter.METER.open)),
        used_by=lambda pid: own + each * len(meter.METER.open), disk=lambda folder: total)
    ledger.BEAT_S = BEAT_S
    ladder.SLEEP = pauses.SLEEP = clock.nap
    writers.Pool = functools.partial(writers.Pool, clock=clock.time, sleep=clock.nap)
    pausing = dies_before(how["dies"], clock) if how.get("dies") else pauses.work
    ledger._workers = lambda: [client(how["client"], clock), rest, decisions.work, ladder.work,
                               meter.work] + ([pausing] if how["pauses"] else []) + [
        reminders.work, sender.Sender(sleep=clock.nap).work, writers.work]
    told = ledger.engine(clock.time, clock.sleep)
    sys.exit(0 if told and all(t.get("next", "").startswith("Everything is done")
                               for t in told.values()) else "the engine rests: %s" % json.dumps(told))


if __name__ == "__main__" and sys.argv[1:2] == ["--engine"]:
    engine_program(sys.argv[2])


# ── what both kinds of test stand on ────────────────────────────────────────

class Place:
    """A clean computer with one run on it, the fake KIE and the fake writer."""

    def __init__(self, tmp, **kie):
        self.tmp = tmp
        for name in ("data", "tmp"):
            (tmp / name).mkdir()
        self.clock = Clock(tmp / "clock")
        self.kie = Kie(self.clock.time, **kie)
        self.writer = FakeWriter(self.clock.time)
        self.folder = (tmp / "openclaw" / "drama-runs" / "run").resolve()
        self.env = {
            "OPENCLAW_HOME": tmp / "openclaw", "OPENCLAW_DATA_ROOT": tmp / "data",
            "DSAF_GOVERNOR_DIR": tmp / "counter", "KIE_LIVE_CACHE_DIR": tmp / "cache",
            "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
            "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
            "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1", "CC_WORKSPACE": "",
            "TMPDIR": tmp / "tmp"}
        self.env = {k: str(v) for k, v in self.env.items()}

    def close(self):
        self.kie.close()
        self.writer.close()

    def chat(self):
        """The commands that reached the client's chat, oldest first."""
        return self.sent

    def book(self):
        return ledger.Ledger(self.folder, self.clock.time)

    def lines(self, name):
        path = self.folder / name
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if (
            path.exists()) else []


def said(argv):
    """The words of a chat command, or "" when it only changes a message that is there."""
    return argv[argv.index("--message") + 1] if argv[2] == "send" else ""


def three_parts(words):
    """Is this a message in the three plain parts, with no code name in it?"""
    found = re.match(r"What went wrong: (.+)\nWhat to do: (.+)\nGetting back on track: (.+)", words)
    return bool(found) and not re.search(r"\{|_|\b40\d\b|None", words)


# ── R-FIN-1 and R-FIN-2: the whole run ──────────────────────────────────────

FULL = {"video": "music", "length_s": 270, "longest_clip_s": 45, "takes_per_clip": 1,
        "takes_per_request": 2, "characters": 2, "places": 2, "products": 0,
        "see": ["script", "pictures"]}
CLIPS = ["clip-%02d" % n for n in range(1, 7)]
APPROVALS = {"script-ok": ["Good to go", 40], "pictures-ok": ["Looks right", 90],
             "ladder5-*": ["Yes", 30]}
KILLS = {("writer", 3), ("down", 5), ("storm", 4), ("yes body-01", 1), ("look clip-04", 2)}


class Whole(Place):
    """A whole video, made by engines that are killed and started again."""

    def __init__(self, tmp, monkeypatch, order=FULL, script=APPROVALS, kills=KILLS, **more):
        super().__init__(tmp, **{k: more.pop(k) for k in ("trouble", "broke_s") if k in more})
        self.how = dict({"env": self.env, "clock": str(tmp / "clock"), "chat": str(tmp / "chat"),
                         "client": script, "workers": 4, "pauses": True}, **more)
        self.killed, self.program, self.count = [], None, collections.Counter()
        self.kills = set(kills)
        monkeypatch.setenv("OPENCLAW_HOME", self.env["OPENCLAW_HOME"])
        self.kie.seen = self.seen
        answer = self.writer.answer

        def writing(method, path, raw):
            if path.endswith("/chat/completions"):
                with self.writer.lock:
                    self.count["writer"] += 1
                    often = self.count["writer"]
                self.seen("writer", often)
            return answer(method, path, raw)

        self.writer.answer = writing
        run = planner.plan(self.folder, dict(order, writer={
            "url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}),
            clock=self.clock.time)
        run.add([{"id": "delivery", "kind": "cut", "counted": False, "waits_for": ["join"],
                  "note": "Handing the video over"}])
        delivery_outbox.save_origin(str(self.folder), {
            "channel": "telegram", "conversation_id": "1001", "account_id": "main"})

    def seen(self, what, often):
        """In the middle of a call: the engine that made it never gets the answer."""
        if (what, often) in self.kills:
            self.kills.discard((what, often))
            self.killed.append(what)
            self.program.kill()
            self.program.wait(60)

    def carry_on(self, most=20):
        """Start the engine until the run is finished, as the computer's own timer does."""
        config = self.tmp / "engine.json"
        config.write_text(json.dumps(self.how), encoding="utf-8")
        for _ in range(most):
            with open(self.tmp / "errors", "a", encoding="utf-8") as errors:
                self.program = subprocess.Popen(
                    [sys.executable, os.path.abspath(__file__), "--engine", str(config)],
                    env=dict(os.environ, TMPDIR=self.env["TMPDIR"]), stderr=errors)
            try:
                code = self.program.wait(600)      # only for an engine that never rests
            except subprocess.TimeoutExpired:
                self.program.kill()
                self.program.wait(60)
                lines = (self.folder / ledger.LEDGER).read_text(encoding="utf-8").splitlines()
                state = json.loads((self.folder / ledger.STATE).read_text(encoding="utf-8"))
                raise AssertionError("the engine never rested. next: %s\nlines: %s\nerrors: %s" % (
                    state["next"], "\n".join(lines[-12:]),
                    (self.tmp / "errors").read_text(encoding="utf-8")[-1500:]))
            if code != -signal.SIGKILL:
                assert code == 0, (self.tmp / "errors").read_text(encoding="utf-8")[-4000:]
                self.sent = [json.loads(x) for x in Path(self.how["chat"]).read_text(
                    encoding="utf-8").splitlines()]
                return self.book()
        raise AssertionError("still not finished after %d engines" % most)


@pytest.fixture
def whole(tmp_path, monkeypatch):
    made = []

    def build(**how):
        made.append(Whole(tmp_path, monkeypatch, **how))
        return made[-1]

    yield build
    for one in made:
        one.close()


def not_delivered(place, run):
    """What is wrong with the video the client got; [] when it is there with every piece."""
    bad = [i["id"] for i in run.items.values() if i["status"] != "done"]
    sent = [a for a in place.chat() if "Your video is ready" in said(a)]
    if bad or len(sent) != 1 or "--media" not in sent[0]:
        return bad + ["the video reached the client %d times" % len(sent)]
    video = Path(run.items["join"]["file"]).read_bytes()
    for name in [i["id"] for i in planner.items(FULL) if i["kind"] == "clip"]:
        good = [j["data"] for j in place.kie.taken(name) if not j.get("fail")]
        if not any(b"== %s\n%s\n" % (name.encode(), data) in video for data in good):
            bad.append(name + " is not in it")
    return bad


def test_r_fin_1_every_piece_is_delivered_however_bad_the_day(whole):
    place = whole(trouble=True)
    kie = place.kie
    kie.on("[place-02]", seconds=10 ** 9, times=1)                 # the slow picture
    for name in CLIPS:                                             # the 6 failed clips
        kie.on("[%s]" % name, fail=True, times=3 if name == "clip-03" else 1)
    kie.on("clip-03", data=b"clip-03, written again")
    run = place.carry_on()

    assert not_delivered(place, run) == []
    assert len(place.killed) == 5 and not place.kills
    # the bad day was really there
    down = [at for at, code, _ in kie.refused if code == 503]
    storm = [at for at, code, _ in kie.refused if code == 429]
    assert max(down) - min(down) > 15 * MINUTE and len(storm) > 20
    assert min(j["at"] for j in kie.jobs.values()) >= kie.down_at + 25 * MINUTE
    assert {n for n in CLIPS if any(j.get("fail") for j in kie.taken(n))} == set(CLIPS)
    assert "rewrite-clip-03-1" in run.items                        # three times: other words
    assert [j["twin"] for j in run.items["place-02"]["jobs"]] == [False, True]
    widths = [x["width"] for x in place.lines("ledger.jsonl")
              if x["event"] == "meter" and x.get("kind") == "writer"]
    # the meter's first PROBE workers are always allowed; after that the squeezed room of 4 holds
    assert max(widths) <= 5 and max(widths[widths.index(5) + 1:] or [4]) <= 4 and 4 in widths
    assert place.writer.most_open <= 5, (widths, place.writer.most_open)
    # nobody did anything but the approvals, and nothing was sent for nothing
    asked = [d["id"] for d in run.decisions.values() if d["answered_by"] != "question 15"]
    assert sorted(asked) == ["delivery", "pictures-ok", "script-ok"]
    for name, item in run.items.items():
        if item["kind"] in ledger.KIE_KINDS and name != "clip-03":
            lost = sum(x.get("possible_double_send") is True and x["item"] == name
                       for x in place.lines("ledger.jsonl") if x["event"] == "note")
            assert len(item["jobs"]) <= len(kie.taken(name)) <= len(item["jobs"]) + lost, name

    # the check can fail: a video that misses one piece
    video = Path(run.items["join"]["file"])
    video.write_bytes(video.read_bytes().replace(b"== clip-05\n", b"== \n"))
    assert not_delivered(place, run) == ["clip-05 is not in it"]


def not_paused(place):
    """What is wrong with the way the run waited for credits; [] when it is as R-FIN-2 says."""
    kie, bad = place.kie, []
    back = kie.broke_at + kie.broke_s
    early = [s for s in kie.sends if kie.broke_at <= s["at"] < back]
    if early:
        bad.append("%d jobs were sent with no credits" % len(early))
    told = [a for a in place.chat() if three_parts(said(a))]
    if len(told) != 1 or "no credits left" not in said(told[0]):
        bad.append("the client got %d three-part messages" % len(told))
    if min(s["at"] for s in kie.sends if s["at"] >= back) - back > 5 * MINUTE:
        bad.append("it did not go on within 5 minutes")
    return bad


def test_r_fin_2_nothing_is_sent_while_the_credits_are_gone(whole):
    place = whole(trouble=True, broke_s=10 * MINUTE, kills=KILLS | {("no credits", 2)})
    place.kie.on("[place-02]", seconds=10 ** 9, times=1)
    for name in CLIPS:
        place.kie.on("[%s]" % name, fail=True, times=1)
    run = place.carry_on()
    assert not_delivered(place, run) == [] and not_paused(place) == []
    assert len(place.killed) == 6              # one of them while there were no credits
    assert run.decisions["credits"]["status"] == "closed" and "credits-2" not in run.decisions
    told = place.lines(roads.RECORD)
    assert [(x["kind"], x["pause"]) for x in told] == [("paused", "credits")]
    looks = [at - place.kie.broke_at for at, left in place.kie.asked if not left]
    assert len(looks) <= 4                     # every 5 minutes, and once after the kill


def test_r_fin_2_the_check_goes_red_without_the_pauses(whole):
    place = whole(broke_s=10 * MINUTE, kills=(), pauses=False)
    place.kie.on("[place-02]", seconds=10 ** 9, times=1)
    place.carry_on()
    assert [re.sub(r"\d+", "N", b) for b in not_paused(place)] == [
        "N jobs were sent with no credits", "the client got N three-part messages"]


# ── one pause at a time ─────────────────────────────────────────────────────

class Desk(Place):
    """The same engine inside the test: go(seconds) lets it work for that long."""

    def __init__(self, tmp, monkeypatch, **order):
        super().__init__(tmp)
        for name, value in self.env.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(ladder, "SLEEP", self.clock.nap)
        monkeypatch.setattr(pauses, "SLEEP", self.clock.nap)
        self.sent = []

        def send(argv):
            self.sent.append(argv)
            return {"message_id": "m%d" % len(self.sent)}

        monkeypatch.setattr(channel_send, "_run_send", send)
        self.order, self.kie.credits, self.kie.price = order, 1e6, 1800
        self.others = {}                           # more parts of the engine, by the name of the file

    def plan(self, *items):
        """Every item is (id, kind, more facts), or a row of planner.py."""
        ledger.start(self.folder, self.order, [i if isinstance(i, dict) else dict({
            "id": i[0], "kind": i[1], "note": i[0]}, **i[2]) for i in items], self.clock.time)
        delivery_outbox.save_origin(str(self.folder), {
            "channel": "telegram", "conversation_id": "1001", "account_id": "main"})
        return self.start()

    def start(self):
        """A new engine takes the run over."""
        self.run = self.book()
        self.run.take_over()
        parts = dict({"decisions": decisions.work, "ladder": ladder.work, "reminders": reminders.work,
                      "pauses": pauses.Pauses().work,
                      "sender": sender.Sender(sleep=self.clock.nap).work}, **self.others)
        self.parts = [parts[name] for name in sorted(parts)]               # as the engine finds them
        return self.run

    def go(self, seconds):
        self.clock.others = set(threading.enumerate())
        end = self.clock.time() + seconds
        while self.clock.time() < end and not self.run.finished():
            was = self.run.changes
            self.awake = self.run.beat(self.parts)
            if self.run.changes == was:
                self.clock.sleep(BEAT_S)
        self.clock.rest()

    def tap(self, name, reply):
        told = decisions.answer(self.folder, name, reply, "telegram", self.clock.time)
        assert told["saved"], told

    def limit(self, usd):
        self.run._write([{"event": "add", "items": [],
                          "order": dict(self.run.order, spend_limit_usd=usd)}])

    def status(self, *names):
        return [self.run.items[n]["status"] for n in names]

    def opened(self):
        """The questions that are open now."""
        return [d["id"] for d in self.run.decisions.values() if d["status"] == "open"]

    def messages(self):
        """The new messages in the client's chat, without the reminders."""
        return [said(a) for a in self.sent if said(a) and not said(a).startswith(AGAIN)]

    def reminded(self):
        return sum(said(a).startswith(AGAIN) for a in self.sent)

    def write(self, name, words):
        """A text item whose words are here."""
        file = self.tmp / (name + ".txt")
        file.write_text(words, encoding="utf-8")
        self.run.move(name, "writing")
        self.run.land(name, file=file)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    made = []

    def build(**order):
        folder = tmp_path / ("desk-%d" % len(made))
        folder.mkdir()
        made.append(Desk(folder, monkeypatch, **order))
        return made[-1]

    yield build
    for one in made:
        one.close()


def clip(name, seconds=45, **more):
    return name, "clip", dict({"request": {"model": ladder.VIDEO_BEST, "input": {
        "prompt": "[%s]" % name, "duration": seconds, "resolution": "1080P"}}}, **more)


def picture(name, model=ladder.NANO, **more):
    return name, "picture", dict({"request": {"model": model, "input": {
        "prompt": "[%s]" % name}}}, **more)


def price():
    """What one clip costs, out of the model list."""
    return ladder.twin_price_usd(None, clip("clip-01")[2])


def test_the_engine_finds_this_part_and_it_comes_before_the_sender():
    parts = [part.__module__.rsplit(".", 1)[-1] for part in ledger._workers()]
    assert parts.index("ladder") < parts.index("pauses") < parts.index("sender")


# money ───────────────────────────────────────────────────────────────────────

def test_a_burst_over_the_limit_is_one_money_question_and_a_yes_carries_on(desk):
    one = desk(spend_limit_usd=2.5 * price())
    one.plan(*[clip("clip-%02d" % n) for n in range(1, 5)])
    one.go(HOUR)
    assert sorted(one.status(*CLIPS[:4])) == ["done", "done", "ready", "ready"]
    assert len(one.kie.jobs) == 2 and one.opened() == ["money-more"]
    card = one.run.decisions["money-more"]
    assert card["kind"] == "money" and card["recommended"] is None
    assert len(one.messages()) == 1 and three_parts(one.messages()[0])
    assert "$%d" % -(-4 * price() // 1) in card["parts"][1]            # rounded up to whole dollars
    assert one.lines(roads.RECORD) == []           # a question is no trouble for the operator
    assert one.reminded() >= 3                     # and it is asked again on the usual clock

    one.start()                                    # an engine that is new asks nothing twice
    one.go(HOUR)
    assert len(one.kie.jobs) == 2 and len(one.messages()) == 1
    one.tap("money-more", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and len(one.kie.jobs) == 4
    assert all(len(one.kie.taken(n)) == 1 for n in CLIPS[:4]) and one.opened() == []


@pytest.mark.parametrize("way", ["the answer changes", "the limit goes up"])
def test_a_no_to_money_stops_everything_paid_until_the_client_comes_back(desk, way):
    one = desk(spend_limit_usd=1.5 * price())
    one.plan(clip("clip-01"), clip("clip-02"), clip("clip-03", waits_for=["later"]))
    one.go(5 * MINUTE)
    one.tap("money-more", "No")
    one.go(MINUTE)
    one.run.decision("later", status="answered")   # one more that has to be paid for
    one.go(HOUR)
    assert one.status(*CLIPS[:3]) == ["done", "ready", "ready"] and len(one.kie.jobs) == 1
    assert Path(one.run.items["clip-01"]["file"]).is_file()            # what is made is kept
    assert one.opened() == ["money-more-2"] and len(one.messages()) == 1
    assert [x["pause"] for x in one.lines(roads.RECORD)] == ["money-more-2"]
    one.start()
    one.tap("money-more-2", "No")                  # still no: the next card is as quiet
    one.go(HOUR)
    assert one.opened() == ["money-more-3"] and len(one.messages()) == 1
    assert len(one.lines(roads.RECORD)) == 1 and len(one.kie.jobs) == 1
    assert one.reminded() == 0                     # nobody who said No is asked again and again
    first, last = [one.run.decisions[n] for n in ("money-more", "money-more-3")]
    assert (last["parts"], last["options"]) == (first["parts"], first["options"])

    if way == "the limit goes up":
        one.limit(10 * price())
    else:
        one.tap("money-more-3", "Yes")             # to the amount that was read, and no more
        one.go(5 * MINUTE)
        assert len(one.kie.jobs) == 2 and one.opened() == ["money-more-4"]
        assert len(one.messages()) == 2
        one.tap("money-more-4", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and len(one.kie.jobs) == 3
    assert one.opened() == []


def test_a_limit_that_goes_up_too_little_is_a_new_question(desk):
    one = desk(spend_limit_usd=1.5 * price())
    one.plan(*[clip("clip-%02d" % n) for n in range(1, 4)])
    one.go(5 * MINUTE)
    one.tap("money-more", "No")
    one.go(5 * MINUTE)
    one.limit(2.5 * price())
    one.go(5 * MINUTE)
    assert one.status(*CLIPS[:3]) == ["done", "done", "ready"]
    assert one.opened() == ["money-more-3"] and len(one.messages()) == 2
    assert not one.run.decisions["money-more-3"].get("stopped")


def test_a_question_does_not_come_and_go_with_every_try(desk):
    """Money for one clip and credits for none: the two take turns to ask KIE, and the client still
    reads each question once. The question about credits ends when they are there."""
    one = desk(spend_limit_usd=1.5 * price())
    one.kie.credits = one.kie.price - 1
    one.kie.on("[clip-01]", fail=True, times=2)
    one.plan(clip("clip-01"), clip("clip-02"))
    one.go(HOUR)
    assert sorted(one.opened()) == ["credits", "money-more"] and len(one.messages()) == 2
    one.kie.credits = 1e6
    one.go(10 * MINUTE)
    assert one.status("clip-01", "clip-02") == ["done", "ready"]
    assert one.opened() == ["money-more"] and len(one.messages()) == 2


def test_a_no_to_money_ends_the_question_about_credits(desk):
    one = desk(spend_limit_usd=1.5 * price())
    one.kie.credits = 0
    one.plan(clip("clip-01"), clip("clip-02"))
    one.go(MINUTE)
    assert sorted(one.opened()) == ["credits", "money-more"]
    one.tap("money-more", "No")
    one.go(20 * MINUTE)
    assert one.opened() == ["money-more-2"] and one.reminded() == 0 and one.kie.sends == []
    one.kie.credits = 1e6
    one.tap("money-more-2", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and len(one.kie.jobs) == 2


@pytest.fixture
def unknown(tmp_path, monkeypatch):
    """A picture maker that is in the model list without a price."""
    doc = json.loads(Path(ladder.LISTS["image"]).read_text(encoding="utf-8"))
    row = ladder._row({"image": doc}, "image", ladder.GPT_MODELS[1])
    row["pricing"] = None
    (tmp_path / "image.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "image", tmp_path / "image.json")
    return row["canonical_model_id"]


def test_a_price_nobody_knows_is_asked_before_it_is_paid(desk, unknown):
    one = desk(spend_limit_usd=100)
    one.plan(picture("face-01", unknown), picture("face-02", unknown), picture("place-01"))
    one.go(HOUR)
    assert one.status("face-01", "face-02", "place-01") == ["ready", "ready", "done"]
    assert one.opened() == ["money-price"] and len(one.messages()) == 1
    assert three_parts(one.messages()[0]) and "$100.00" in one.messages()[0]
    one.tap("money-price", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and [len(one.kie.taken(n)) for n in ("face-01", "face-02")] == [1, 1]

    free = desk()                                  # no limit: nothing to ask
    free.plan(picture("face-01", unknown))
    free.go(5 * MINUTE)
    assert free.run.finished() and free.messages() == []


def test_a_yes_to_an_unknown_price_is_no_yes_to_more_than_the_limit(desk, unknown):
    one = desk(spend_limit_usd=100)
    one.kie.price = 60 / ladder._credits_usd()     # what it turns out to cost
    one.plan(picture("face-01", unknown), picture("face-02", unknown, waits_for=["face-01"]))
    one.go(MINUTE)
    one.tap("money-price", "Yes")
    one.go(HOUR)
    assert one.status("face-01", "face-02") == ["done", "ready"]
    assert one.opened() == ["money-more"] and "$120" in one.messages()[-1]


BIBLE = """## STORY
1. ANNA sings on the ROOFTOP.

## CHARACTERS
### ANNA
Age: 30
Face: brown eyes, round face
Hair: short and black
Build: tall
Voice: warm
Outfits:
- red coat

## PLACES
### ROOFTOP
What it looks like: a flat roof over the city
Night: neon light from below

## LOOK
Warm film."""
LYRICS = "[Verse 1]\nI packed my bag and left the town\n\n[Chorus]\nWe rise above the noise tonight\n\n[End]"


def tone(length_s):
    """A real WAV of this length."""
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(1000)
        f.writeframes(b"\1\0" * int(length_s * 1000))
    return out.getvalue()


def run_with_pictures_over_the_limit(desk, **order):
    """reference_planner.py asks about the price of the whole video, and nothing it can leave out
    makes that fit. Gives back (the desk, the question, is that part done?)."""
    one = desk(**dict({"spend_limit_usd": 10, "length_s": 100, "takes_per_clip": 1}, **order))
    one.others = {"reference_planner": reference_planner.work}
    one.plan(("bible", "text", {}), (reference_planner.PLAN, "text", {"waits_for": ["bible"]}),
             clip("clip-extra", 5, waits_for=["later"]))
    one.write("bible", BIBLE)
    one.go(5)
    one.write(reference_planner.PLAN, "no extra pictures")
    return one, reference_planner.MONEY, lambda: one.status(reference_planner.LIBRARY) == ["done"]


def run_with_a_song_over_the_limit(desk):
    """timings.py asks: the song came out longer, and the video for it costs more than the limit."""
    one = desk(video="music", length_s=60, longest_clip_s=45, takes_per_clip=1, takes_per_request=2,
               characters=0, places=0, products=0, see=["sound"], spend_limit_usd=5)
    kie, info, one.kie.price = one.kie, one.kie._info, 1
    words = [{"word": w, "success": True, "startS": n, "endS": n + 0.5}
             for n, w in enumerate("I packed my bag and left the town".split())]
    kie.on(timings.TIMING, sync={"alignedWords": words})
    kie.on(song.sheet()["route_model"], songs=2, ext=".wav", data=tone(64))
    kie.on(timings.SPLIT, data=tone(64))

    def names(task):                               # KIE names the two files of a split
        told = info(task)
        if kie.jobs[task]["model"] == timings.SPLIT and told["data"].get("resultJson"):
            told["data"]["resultJson"] = json.dumps({"resultUrls": [
                "%s/files/%s/%s.wav" % (kie.url, task, n) for n in ("Instrumental", "Vocals")]})
        return told

    def words_and_looks(run):                      # writers.py and delivery_check.py
        for item in list(run.items.values()):
            if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
                one.write(item["id"], LYRICS)
            elif item["kind"] == "check" and item["status"] == "ready":
                run.land(item["id"])
        if all(i["status"] == "done" for i in run.items.values() if i["id"].startswith("check-take")):
            decisions.ask(run, "song-choice", options=["Song 1", "Song 2", "Song 3"])
        return False

    kie._info = names
    one.others = {"song": song.work, "timings": timings.Timings().work, "delivery_check": words_and_looks}
    one.order["song"] = {"lyrics": LYRICS, "title": "Rise", "style": "soul ballad, slow"}
    one.plan(*planner.items(one.order), clip("clip-extra", 5, waits_for=["later"]))
    one.go(5 * MINUTE)
    one.tap("song-choice", "Song 1")
    return one, timings.MONEY, lambda: (one.status(timings.FILES), len(
        [j for j in kie.jobs.values() if j["model"] == timings.SPLIT])) == (["done"], 1)


@pytest.mark.parametrize("way", ["the answer changes", "the limit goes up"])
@pytest.mark.parametrize("build", [run_with_pictures_over_the_limit, run_with_a_song_over_the_limit])
def test_a_no_to_another_parts_price_is_a_pause_the_client_can_see(desk, build, way):
    one, base, over = build(desk)
    one.go(5 * MINUTE)
    assert one.opened() == [base] and not over()
    messages, paid = len(one.messages()), len(one.kie.jobs)
    one.tap(base, "No")
    one.go(MINUTE)
    one.run.decision("later", status="answered")   # there is one more thing to pay for, and it fits
    one.go(20)
    one.start()
    one.go(20 * MINUTE)
    again = base + "-2"
    assert one.status("clip-extra") == ["ready"] and len(one.kie.jobs) == paid and not over()
    assert one.opened() == [again] and one.reminded() == 0
    # the plain question, and then once what the No means, in the three parts
    assert len(one.messages()) == messages + 1 and three_parts(one.messages()[-1])
    assert "On No we stop here and keep what is made." in one.messages()[-1]
    assert [(x["pause"], x["code"]) for x in one.lines(roads.RECORD)] == [(again, "problem-more-money")]
    assert all(Path(i["file"]).is_file() for i in one.run.items.values() if i["file"])

    if way == "the limit goes up":
        one.limit(500)
    else:
        one.tap(again, "Yes")
    one.go(10 * MINUTE)
    assert over() and one.status("clip-extra") == ["done"]
    assert one.opened() == [] and len(one.messages()) == messages + 1
    assert len(one.kie.taken("clip-extra")) == 1


@pytest.mark.parametrize("build", [run_with_pictures_over_the_limit, run_with_a_song_over_the_limit])
def test_a_limit_that_goes_up_is_an_answer_too(desk, build):
    one, base, over = build(desk)
    one.go(MINUTE)
    assert one.opened() == [base] and not over()
    messages = len(one.messages())
    one.limit(500)
    one.go(5 * MINUTE)
    assert over() and one.opened() == [] and len(one.messages()) == messages
    assert one.lines(roads.RECORD) == []


def test_a_no_to_an_unknown_total_can_be_taken_back(desk, monkeypatch, tmp_path):
    doc = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    for row in doc["models"]:
        row["pricing"] = None
    (tmp_path / "video.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", tmp_path / "video.json")
    one, base, over = run_with_pictures_over_the_limit(desk)
    one.go(MINUTE)
    one.tap(base, "No")
    one.run.decision("later", status="answered")
    one.go(5 * MINUTE)
    assert one.opened() == [base + "-2"] and one.kie.sends == [] and not over()
    assert "We do not know the price" in one.messages()[-1] and "$10.00" in one.messages()[-1]
    one.limit(20)                                  # more room is no price: it is asked again
    one.go(5 * MINUTE)
    assert one.opened() == [base + "-3"] and "$20.00" in one.messages()[-1] and one.kie.sends == []
    one.tap(base + "-3", "Yes")
    one.go(5 * MINUTE)
    assert over() and one.status("clip-extra") == ["done"] and one.opened() == []


def test_a_no_to_the_price_of_a_picture_can_be_taken_back(desk, unknown):
    one = desk(spend_limit_usd=100, picture_maker=unknown)
    one.others = {"pictures": pictures.work}
    one.plan(("bible", "text", {}), ("prompt-place-01", "text", {"waits_for": ["bible"]}),
             ("place-01", "picture", {"shot": "place", "who": ["ROOFTOP"], "label": "the ROOFTOP",
                                      "waits_for": ["prompt-place-01"]}),
             clip("clip-01", waits_for=["later"]))
    one.write("bible", BIBLE)
    one.go(5)
    one.write("prompt-place-01", "[place-01] a flat roof")
    one.go(MINUTE)
    assert one.opened() == [pictures.PRICE] and len(one.messages()) == 1
    one.tap(pictures.PRICE, "No")
    one.run.decision("later", status="answered")
    one.go(20 * MINUTE)
    assert one.opened() == [pictures.PRICE + "-2"] and one.kie.sends == []
    assert len(one.messages()) == 1                # that question has said what a No means
    assert [x["pause"] for x in one.lines(roads.RECORD)] == [pictures.PRICE + "-2"]
    one.tap(pictures.PRICE + "-2", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and one.opened() == []
    assert len(one.messages()) == 1                # a Yes there is not asked for again here
    assert [len(one.kie.taken(n)) for n in ("place-01", "clip-01")] == [1, 1]


@pytest.mark.parametrize("base, options", [
    (reference_planner.MONEY, ["Yes", {"label": "No", "note": "We leave out the extra pictures."}]),
    ("money-songs", ["Yes", {"label": "No", "note": "You get the songs as they are."}]),
    ("money-songs", ["Yes", "No"]), ("twin-face-01", ["Yes", "No"])])
def test_a_no_the_run_can_go_on_with_is_no_pause(desk, base, options):
    one = desk(spend_limit_usd=100)
    one.plan((reference_planner.LIBRARY, "cut", {}), picture("face-01"))
    decisions.ask(one.run, base, kind="money", ask="May it cost more?", options=options)
    one.go(5)
    one.tap(base, "No")
    one.go(5 * MINUTE)
    assert one.status("face-01") == ["done"] and one.opened() == []
    assert one.lines(roads.RECORD) == []


def test_a_yes_to_more_songs_is_not_asked_again(desk):
    one = desk(spend_limit_usd=0.01)
    song = {"model": "ai-music-api/generate", "input": {"prompt": "[song-01]"}}
    one.plan(("song-01", "sound", {"request": song, "remade": 1}))
    decisions.ask(one.run, "money-songs", kind="money", ask="May the songs cost more?")
    one.tap("money-songs", "Yes")
    one.go(5 * MINUTE)
    assert one.run.finished() and "money-more" not in one.run.decisions


# credits ─────────────────────────────────────────────────────────────────────

def test_no_credits_is_one_message_and_a_look_every_five_minutes(desk):
    one = desk()
    one.kie.credits = 0
    one.plan(clip("clip-01"), clip("clip-02"))
    one.go(31 * MINUTE)
    assert one.kie.sends == [] and one.opened() == ["credits"] and one.awake
    assert len(one.messages()) == 1 and three_parts(one.messages()[0])
    page = {"label": "Show me how", "link": "https://kie.ai/pricing"}  # out of client-messages.json
    assert one.run.decisions["credits"]["show"] == [page] and page["link"] in one.messages()[0]
    looks = [at for at, _ in one.kie.asked]
    assert len(looks) == 7 and all(b - a <= 5 * MINUTE for a, b in zip(looks, looks[1:]))
    one.tap("credits", "I added credits")          # it is looked at now; still none: told again
    one.go(20)
    assert len(one.kie.asked) == 8 and one.opened() == ["credits-2"]
    assert len(one.messages()) == 2 and three_parts(one.messages()[1])
    one.kie.credits, back = 1e6, one.clock.time()
    one.go(6 * MINUTE)
    assert one.run.finished() and max(s["at"] for s in one.kie.sends) - back <= 5 * MINUTE
    assert one.opened() == [] and [len(one.kie.taken(n)) for n in CLIPS[:2]] == [1, 1]
    assert one.run.decisions["credits-2"]["status"] == "closed" and one.run.decisions["credits"]["over"]
    assert [(x["pause"], x["code"]) for x in one.lines(roads.RECORD)] == [
        ("credits", "problem-credits-out")]


def test_too_few_credits_for_a_job_is_the_same_pause(desk):
    one = desk()
    one.kie.credits = one.kie.price - 1            # there is something, and KIE says 402
    one.plan(clip("clip-01"))
    one.go(HOUR)
    assert one.opened() == ["credits"] and len(one.messages()) == 1
    assert 2 < len(one.kie.sends) <= 2 + 13        # tried twice, then once in 5 minutes
    one.kie.credits = 1e6
    one.go(6 * MINUTE)
    assert one.run.finished() and one.opened() == [] and len(one.kie.jobs) == 1


def test_credits_that_are_ours_to_add_ask_nothing_of_the_client(desk):
    one = desk(kie_key_owner="operator")
    one.kie.credits = 0
    one.plan(clip("clip-01"))
    one.go(HOUR)
    assert "Our team has been told." in one.messages()[0] and "http" not in one.messages()[0]
    assert one.reminded() == 0
    one.tap("credits", "OK")
    one.go(20 * MINUTE)
    assert len(one.messages()) == 1 and one.kie.sends == [] and one.awake
    one.kie.credits = 1e6
    one.go(6 * MINUTE)
    assert one.run.finished() and len(one.lines(roads.RECORD)) == 1


def test_a_balance_that_can_not_be_read_stops_nothing(desk):
    one = desk()
    answer = one.kie.answer
    one.kie.answer = lambda method, path, body: (
        (200, {"code": 500, "msg": "no"}) if path.endswith("/credit") else answer(method, path, body))
    one.plan(clip("clip-01"))
    one.go(5 * MINUTE)
    assert one.run.finished() and one.messages() == []


def test_a_second_copy_waits_for_credits_too(desk):
    one = desk(slow_after_s={"picture": 100})     # slow at 100 s, dropped at 200
    one.kie.on("[face-01]", seconds=10 ** 9, times=1)
    one.plan(picture("face-01"))
    one.go(90)
    one.kie.credits = 0
    one.go(15)                                     # the second copy is due at 100
    assert len(one.kie.sends) == 1 and one.opened() == ["credits"]
    one.kie.credits = 1e6
    one.tap("credits", "I added credits")
    one.go(5 * MINUTE)
    assert one.run.finished() and len(one.kie.sends) == 2
    assert [j["twin"] for j in one.run.items["face-01"]["jobs"]] == [False, True]
    assert one.run.decisions["credits"]["over"] and one.opened() == []


def test_a_second_copy_that_comes_too_late_is_not_paid_for(desk):
    """After twice the slow time the ladder drops both copies: one new job, not a twin and then one."""
    one = desk(slow_after_s={"picture": 100})
    one.kie.on("[face-01]", seconds=10 ** 9, times=1)
    one.plan(picture("face-01"))
    one.go(90)
    one.kie.credits = 0
    one.go(10 * MINUTE)
    assert len(one.kie.sends) == 1
    one.kie.credits = 1e6
    one.go(6 * MINUTE)
    assert one.run.finished() and len(one.kie.sends) == 2
    assert [j["twin"] for j in one.run.items["face-01"]["jobs"]] == [False, False]


def test_an_engine_that_starts_late_sends_no_second_copy_before_it_has_looked(desk):
    one = desk(slow_after_s={"picture": 100})
    one.kie.on("[face-01]", seconds=10 ** 9, times=1)
    one.plan(picture("face-01"))
    while one.status("face-01") != ["sent"]:
        one.go(BEAT_S)
    one.kie.credits = 0
    one.clock.sleep(2 * MINUTE)                    # killed right after the send, or the computer slept
    one.start()
    one.go(MINUTE)
    assert len(one.kie.sends) == 1 and one.opened() == ["credits"]


# a photo or a link ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("photo, base, code", [
    ("photos/star.heic", "photo", "problem-photo-unusable"),
    ("https://example.com/star.jpg", "link", "problem-link-dead")])
def test_a_photo_nobody_can_open_holds_only_what_needs_it(desk, photo, base, code):
    one = desk(star_photos=[photo])
    needs = clip("clip-01")[2]["request"]
    needs = dict(needs, input=dict(needs["input"], image_urls=[{"file": photo}]))
    one.plan(clip("clip-01", request=needs), clip("clip-02"))
    file = one.folder / photo
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"\0\0\0\x18ftypheic")
    one.go(HOUR)
    assert one.status("clip-01", "clip-02") == ["ready", "done"]
    assert one.opened() == [base] and len(one.messages()) == 1 and three_parts(one.messages()[0])
    assert [(x["pause"], x["code"]) for x in one.lines(roads.RECORD)] == [(base, code)]
    before = one.reminded()
    assert before >= 3
    one.tap(base, "I sent it")                     # and it is not there: the question stays, quietly
    one.go(10 * MINUTE)
    assert one.opened() == [base + "-2"] and len(one.messages()) == 1
    one.go(10 * MINUTE)
    assert one.reminded() == before + 1 and len(one.lines(roads.RECORD)) == 1
    file.write_bytes(JPEG)                         # the client sends a new one
    one.go(5 * MINUTE)
    assert one.run.finished() and one.opened() == [] and len(one.kie.taken("clip-01")) == 1


# KIE is down ──────────────────────────────────────────────────────────────────

def test_kie_down_is_waited_out_with_the_senders_own_waits(desk):
    one = desk()
    answer, until = one.kie.answer, one.clock.time() + 12 * MINUTE
    tries = []

    def down(method, path, body):
        if path.endswith("createTask"):
            tries.append(one.clock.time())
        return answer(method, path, body) if one.clock.time() >= until else (
            503, {"code": 503, "msg": "Service unavailable"})

    one.kie.answer = down
    one.plan(clip("clip-01"))
    one.go(4 * MINUTE)
    assert not one.run.items["clip-01"].get("trouble")
    one.go(4 * MINUTE)
    trouble = one.run.items["clip-01"]["trouble"]
    assert three_parts("What went wrong: %(what_went_wrong)s\nWhat to do: %(what_to_do)s\n"
                       "Getting back on track: %(getting_back_on_track)s" % trouble)
    why = progress.read(one.folder, one.clock.time())["why"]           # the progress block says it
    assert why and all(why.values())
    one.go(10 * MINUTE)
    assert one.run.finished() and one.messages() == [] and one.run.items["clip-01"]["trouble"] is None
    waits = [b - a for a, b in zip(tries, tries[1:])]
    for n, wait in enumerate(waits):               # R-KIE-4, with this part in between
        least = (10, 20, 40, 60)[min(n, 3)]
        assert least <= wait <= least * 1.1 + 5 * BEAT_S, waits


def test_a_key_kie_does_not_take_is_told_to_the_operator_once(desk):
    one = desk()
    answer = one.kie.answer
    one.kie.answer = lambda method, path, body: (
        (200, {"code": 401, "msg": "no access"}) if path.endswith(("createTask", "/credit"))
        else answer(method, path, body))
    one.plan(clip("clip-01"), clip("clip-02"))
    one.go(30 * MINUTE)
    assert [(x["pause"], x["code"]) for x in one.lines(roads.RECORD)] == [("kie-key", 401)]


# the session road ─────────────────────────────────────────────────────────────

def test_a_closed_chat_window_is_said_and_opening_it_is_the_answer(desk):
    one = desk(writer={"session": True})
    one.others = {"roads": roads.work}
    one.plan(("bible", "text", {}), ("lyrics-01", "text", {"waits_for": ["bible"]}))
    one.go(HOUR)
    wait = roads.load()["session_wait_line"]
    assert one.run.state()["next"].startswith(wait) and one.awake
    assert len(one.run.decisions[pauses.CHAT]["parts"]) == 3
    assert one.messages() == [] and one.status("bible") == ["todo"]    # nothing to tap, so no card
    folder = one.folder / roads.SESSION_DIR
    folder.mkdir(exist_ok=True)
    (folder / roads.SESSION_OPEN).write_text("{}", encoding="utf-8")
    one.go(2 * BEAT_S)
    assert one.opened() == [] and one.status("bible") == ["writing"]


# starting again ───────────────────────────────────────────────────────────────

def test_an_engine_that_only_looks_leaves_nothing_behind(desk):
    one = desk(spend_limit_usd=0.5 * price(), star_photos=["gone.jpg"])
    one.plan(clip("clip-01"), ("face-01", "picture", {}))
    one.go(MINUTE)
    assert sorted(one.opened()) == ["money-more", "photo"]
    was = one.run.path.read_bytes()
    for _ in range(3):
        one.start()
        one.go(MINUTE)
    assert one.run.path.read_bytes() == was


def test_a_kill_before_every_line_this_part_writes_changes_nothing(whole):
    """No credits, a No and then a Yes to money, and a slow picture, with an engine that dies before
    its second line of pauses.py every time: every state in between is seen."""
    order = {"spend_limit_usd": 1.5 * price()}
    place = whole(order=FULL, kills=(), workers=9, dies=2, script={
        "money-more": ["No", 60], "money-more-2": ["Yes", 60]})
    for path in (place.folder / ledger.LEDGER, place.folder / ledger.STATE):
        path.unlink()
    ledger.start(place.folder, order, [
        dict({"id": name, "kind": kind, "note": name}, **more) for name, kind, more in (
            clip("clip-01"), clip("clip-02"), picture("place-02"))]
        + [{"id": "join", "kind": "cut", "note": ""}], place.clock.time)
    place.kie.credits, place.kie.price = 0, 1
    real, back = place.kie.answer, place.clock.time() + 7 * MINUTE

    def answer(method, path, body):
        if place.kie.credits == 0 and place.clock.time() >= back:
            place.kie.credits = 1e6
        return real(method, path, body)

    place.kie.answer = answer
    place.kie.on("[place-02]", seconds=10 ** 9, times=1)
    run = place.carry_on(most=80)
    assert run.finished()
    assert {n: len(place.kie.taken(n)) for n in ("clip-01", "clip-02", "place-02")} == {
        "clip-01": 1, "clip-02": 1, "place-02": 2}
    assert not any(i.get("possible_double_send") for i in run.items.values())
    # the No ends the question about credits, and after the Yes there are still none
    assert sorted(run.decisions) == ["credits", "credits-2", "money-more", "money-more-2"]
    assert [three_parts(said(a)) for a in place.chat() if said(a)] == [True] * 3
    assert sorted(x["pause"] for x in place.lines(roads.RECORD)) == [
        "credits", "credits-2", "money-more-2"]


# ── a refused picture-plan line stops nothing ───────────────────────────────
# reference_planner puts the refused lines on the `library` item as a LIST of {line, why};
# sender puts KIE's "not now" on a KIE item under the same name as a DICT {code, why, times,
# since}. pauses must read only the second shape, wherever the first is already in a ledger.

GOOD_LINE = "ANNA | crying, close on the face | scene 1 | she sings the chorus to the city"
#: One line for each of the six refusal kinds of reference_planner.extras(), with a word of its why.
REFUSED_LINES = [
    ("ZED | waving | scene 1 | he waves at her", "nobody"),
    ("ANNA | laughing | scene 9 | she laughs at the chorus", "no scene"),
    ("ANNA | laughing | scene 1 |", "why"),
    ("ANNA | | scene 1 | she laughs at the chorus", "what it shows"),
    ("ANNA + ROOFTOP | waving | scene 1 | they wave at the city", "together"),
    ("ANNA | face | scene 1 | she needs her face again", "already"),
]


def _refused_run_words(body):
    """Fake words for a run that goes through the real engine parts: the eyes see who is in a
    picture (the fake KIE echoes the prompt back), a checker passes, a picture prompt carries
    its tag and its person. The bible and the picture plan come from planted rules instead."""
    content = body["messages"][-1]["content"]
    if isinstance(content, list):                     # a look at one or two pictures
        head = content[0]["text"] if content and isinstance(content[0], dict) else ""
        if head.startswith("LOOK: "):
            return '{"people": "yes", "place": "yes", "broken": "no"}'

        def who_is_in(part):
            data = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
            found = re.search(rb"This is ([A-Z ]+)\.", data)
            return found and found[1]

        pics = [who_is_in(part) for part in content[1:]]
        return json.dumps({"same": "yes" if len(pics) > 1 and pics[0] and pics[0] == pics[1]
                           else "no"})
    head = str(content).split("\n")[0]
    if head.startswith("CHECK "):
        return "PASS"
    found = re.fullmatch(r"WRITE (?:prompt-(?!clip|pictures)|rewrite-)(.*)", head)
    if not found:
        return "Fake words for: %s" % head
    if head.startswith("WRITE rewrite-"):             # the same person, in other words
        old = re.search(r"Old prompt: \[(.*?)\](?: This is (\w+)\.)?", str(content))
        name, who = found[1], old and old[2]
    else:
        lines = str(content).split("\n")
        name = found[1]
        who = next((w for w in ("ANNA",) if len(lines) > 1 and w in lines[1]), None)
    said_words = "[%s] %s" % (name, "This is %s. " % who if who else "")
    return (said_words + "Soft light falls on the scene from the left side. " * 40)[:900].strip()


@pytest.mark.parametrize("line, word", REFUSED_LINES)
def test_a_refused_picture_line_stops_nothing_and_a_restart_goes_on(tmp_path, monkeypatch, line, word):
    """First run through ledger.engine with every real part _workers() finds (pauses included):
    the good line and the floor are made once each, the refused line is not made, and a second
    engine on the same ledger (the refused LIST still on `library`) sends nothing again."""
    kie, writer = FakeKie(time.time, seconds=0), FakeWriter(time.time)
    kie.on("", ext=".png")                           # a picture the next picture is fed from is a png
    try:
        writer.words = _refused_run_words
        writer.on("WRITE bible", text=BIBLE)
        writer.on("WRITE reference-plan", text=GOOD_LINE + "\n" + line)
        gb = 1024 ** 3
        monkeypatch.setattr(meter, "METER", meter.Meter(
            memory=lambda: (64 * gb, 60 * gb), used_by=lambda pid: 0,
            files=lambda: 4096, disk=lambda folder: 10 ** 12))
        writers._POOLS.clear()
        folder = tmp_path / "openclaw" / "drama-runs" / "run"
        (tmp_path / "tmp").mkdir()
        for name, value in {
                "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
                "DSAF_GOVERNOR_DIR": tmp_path / "counter", "KIE_LIVE_CACHE_DIR": tmp_path / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1",
                "CC_WORKSPACE": "", "TMPDIR": tmp_path / "tmp"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(channel_send, "_run_send",
                            lambda argv: {"message_id": "m%d" % len(argv)})
        road = {"url": writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        order = {"video": "music", "length_s": 45, "longest_clip_s": 45, "takes_per_clip": 1,
                 "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "see": [],
                 "writer": road,
                 "vision": dict(road, model="fake-eyes", modalities=["text", "vision"])}
        ledger.start(folder, order, [
            {"id": "bible", "kind": "text", "note": "The story", "waits_for": []},
            {"id": "reference-plan", "kind": "text", "note": "Which pictures",
             "waits_for": ["bible"]}], time.time)
        # a new engine process starts its sender and pauses clean; in this one process the cached
        # door would still point at the last test's fake KIE, so each part gets a fresh instance
        monkeypatch.setattr(sender, "work", sender.Sender().work)
        monkeypatch.setattr(pauses, "work", pauses.Pauses().work)
        # the real parts, found by the engine itself: pauses.py is one of them. One guard part
        # only says how long the run may take to come to rest, so a stuck run fails instead of hanging.
        real_workers = ledger._workers
        assert any(w.__module__ == "engine.pauses" for w in real_workers())
        deadline = [time.monotonic() + 180]

        def in_time(run):
            assert time.monotonic() < deadline[0], "the run never came to rest"
            return False

        monkeypatch.setattr(ledger, "_workers", lambda: [*real_workers(), in_time])
        told = ledger.engine(time.time, lambda seconds: time.sleep(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        run = ledger.Ledger(folder, time.time)
        assert run.finished(), [i["id"] for i in run.items.values() if i["status"] != "done"]
        library = run.items["library"]
        assert [r["line"] for r in library["refused"]] == [line]
        assert word in library["refused"][0]["why"], library["refused"]
        made = {i["id"] for i in run.items.values() if i["kind"] == "picture" and not i.get("unused")}
        assert made == {"face-01", "body-01", "place-01", "style-01", "view-01"}   # floor + good line
        assert all(kie.accepted("[%s]" % name) == 1 for name in made)               # nothing paid twice
        assert len(kie.jobs) == len(made)

        ledger.open_run(folder)                       # a fresh engine takes the stuck-shaped ledger over
        deadline[0] = time.monotonic() + 180
        told = ledger.engine(time.time, lambda seconds: time.sleep(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        run = ledger.Ledger(folder, time.time)
        assert run.finished() and len(kie.jobs) == len(made)
        assert run.items["library"]["refused"] == library["refused"]
    finally:
        kie.close()


# ── a next episode: after a No, only the pictures still to make are priced ────
# planner._new_pictures asks about the new pictures only (planner.py:306-308): the rows of the
# library whose who is not kept. pauses._asked_price must ask that same amount again after a No.

NEXT_STORY = """## STORY
1. ANNA meets BETH in the GARDEN.
2. BETH shows ANNA the ROOFTOP.

## CHARACTERS
### BETH
Age: 28
Face: blue eyes, straight nose
Hair: long and fair
Build: tall and slim
Voice: clear and low
Outfits:
- blue coat

## PLACES
### GARDEN
What it looks like: a small sunny garden behind the house
"""


def _kept_next_words(body):
    """Fake words for the next-episode run: a picture prompt names its person or place, a check
    passes, and a look at pictures of one person says they are the same."""
    content = body["messages"][-1]["content"]
    if isinstance(content, list):
        head = content[0]["text"] if content and isinstance(content[0], dict) else ""
        if head.startswith("LOOK: "):
            return '{"people": "yes", "place": "yes", "broken": "no"}'

        def who_is_in(part):
            data = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
            found = re.search(rb"This is ([A-Z ]+)\.", data)
            return found and found[1]

        pics = [who_is_in(part) for part in content[1:]]
        return json.dumps({"same": "yes" if len(pics) > 1 and pics[0] and pics[0] == pics[1]
                           else "no"})
    head = str(content).split("\n")[0]
    if head.startswith("CHECK "):
        return "PASS"
    found = re.fullmatch(r"WRITE (?:prompt-(?!clip|pictures)|rewrite-)(.*)", head)
    if not found:
        return "Fake words for: %s" % head
    who = {"face-02": "BETH", "body-02": "BETH", "place-02": "GARDEN"}.get(found[1])
    said_words = "[%s] %s" % (found[1], "This is %s. " % who if who else "")
    return (said_words + "Soft light falls on the scene from the left side. " * 40)[:900].strip()


def test_a_next_episode_after_a_no_counts_only_the_pictures_still_to_make(tmp_path, monkeypatch):
    """Kept face ANNA and place ROOFTOP, new BETH and GARDEN. The limit starts at a cent, the client
    says No, one cent under the new pictures' price still waits, and exactly that price goes on:
    the new pictures are sent once each, the kept ones never, and no amount on a card counts them."""
    kie, writer = FakeKie(time.time, seconds=0), FakeWriter(time.time)
    kie.on("", ext=".png")
    try:
        writer.words = _kept_next_words
        writer.on("WRITE bible", text=NEXT_STORY)
        writer.on("WRITE reference-plan", text="no extra pictures")
        gb = 1024 ** 3
        monkeypatch.setattr(meter, "METER", meter.Meter(
            memory=lambda: (64 * gb, 60 * gb), used_by=lambda pid: 0,
            files=lambda: 4096, disk=lambda folder: 10 ** 12))
        writers._POOLS.clear()
        folder = tmp_path / "openclaw" / "drama-runs" / "two"
        (folder / "kept").mkdir(parents=True)
        (tmp_path / "tmp").mkdir(exist_ok=True)
        for name, value in {
                "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
                "DSAF_GOVERNOR_DIR": tmp_path / "counter", "KIE_LIVE_CACHE_DIR": tmp_path / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1",
                "CC_WORKSPACE": "", "TMPDIR": tmp_path / "tmp"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(channel_send, "_run_send",
                            lambda argv: {"message_id": "m%d" % len(argv)})
        monkeypatch.setattr(sender, "work", sender.Sender().work)
        monkeypatch.setattr(pauses, "work", pauses.Pauses().work)
        monkeypatch.setattr(decisions, "AWAKE_S", 2)      # the engine may rest with a card open
        road = {"url": writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        kept_rows = [
            {"id": "face-01", "shot": "face", "who": ["ANNA"], "label": "ANNA, face"},
            {"id": "body-01", "shot": "body", "who": ["ANNA"], "label": "ANNA, full body, red coat"},
            {"id": "place-01", "shot": "place", "who": ["ROOFTOP"], "label": "the ROOFTOP"}]
        for row in kept_rows:
            row["file"] = str(folder / "kept" / (row["id"] + ".png"))
            Path(row["file"]).write_bytes(b"a kept picture: " + row["id"].encode())
        order = {"video": "music", "length_s": 45, "longest_clip_s": 45, "takes_per_clip": 1,
                 "takes_per_request": 2, "characters": 2, "places": 2, "products": 0, "see": [],
                 "writer": road, "vision": dict(road, model="fake-eyes", modalities=["text", "vision"]),
                 "picture_maker": ladder.NANO,
                 "spend_limit_usd": 0.01,
                 "kept": {"pictures": kept_rows, "bible": BIBLE,
                          "story": ["ANNA sings on the ROOFTOP."]}}
        ledger.start(folder, order, [
            {"id": "bible", "kind": "text", "note": "The story", "waits_for": []},
            {"id": "check-bible", "kind": "check", "counted": False, "note": "A look at: bible",
             "waits_for": ["bible", planner.HOLD], "checks": "bible"},
            {"id": "reference-plan", "kind": "text", "note": "Which pictures",
             "waits_for": ["bible"]},
            *planner._kept(kept_rows)], time.time)
        real_workers = ledger._workers
        assert any(w.__module__ == "engine.pauses" for w in real_workers())
        deadline = [time.monotonic() + 180]

        def in_time(run):
            if time.monotonic() >= deadline[0]:
                raise AssertionError("the run never came to rest: undone=%r decisions=%r" % (
                    [(i["id"], i["status"], i.get("error")) for i in run.items.values()
                     if i["status"] != "done"],
                    {k: (v["status"], v.get("kind")) for k, v in run.decisions.items()}))
            return False

        monkeypatch.setattr(ledger, "_workers", lambda: [*real_workers(), in_time])

        def go():
            deadline[0] = time.monotonic() + 45
            told = ledger.engine(time.time, lambda seconds: time.sleep(0.005))
            assert told and all("error" not in v for v in told.values()), told
            return ledger.Ledger(folder, time.time)

        def set_limit(usd):
            run = ledger.Ledger(folder, time.time)
            run._write([{"event": "add", "items": [],
                         "order": dict(run.order, spend_limit_usd=usd)}])

        run = go()
        card = run.decisions[reference_planner.MONEY]
        assert card["status"] == "open", run.state()
        amounts = re.findall(r"\$(\d+\.\d{2})", card["ask"])
        expected = float(amounts[0])
        assert amounts[1] == "0.01"
        rows = reference_planner.library(
            Path(run.items["bible"]["file"]).read_text(encoding="utf-8"),
            Path(run.items[reference_planner.PLAN]["file"]).read_text(encoding="utf-8"), order)[0]
        kept_names = {name.upper() for row in kept_rows for name in row["who"]}
        filtered = [row for row in rows if row["who"]
                    and not kept_names & {name.upper() for name in row["who"]}]
        assert {row["id"] for row in filtered} == {"face-02", "body-02", "place-02"}
        assert {"face-01", "place-01"} <= {row["id"] for row in rows}
        assert reference_planner.price(run, filtered)["usd"] == expected
        assert reference_planner.price(run, rows)["usd"] > expected
        assert pauses._asked_price(run, reference_planner.MONEY) == expected

        told = decisions.answer(folder, reference_planner.MONEY, "No", "telegram", time.time)
        assert told["saved"], told
        run = go()
        again = run.decisions[reference_planner.MONEY + "-2"]
        assert again["status"] == "open" and again.get("stopped")
        read = [float(x) for d in run.decisions.values() if d.get("kind") == "money"
                for part in d.get("parts") or [] for x in re.findall(r"\$(\d+(?:\.\d+)?)", part)]
        assert read and max(read) <= -(-expected // 1), read

        set_limit(expected - 0.01)
        run = go()
        assert run.items[reference_planner.LIBRARY]["status"] != "done"
        assert kie.jobs == {}
        assert pauses._asked_price(run, reference_planner.MONEY) > expected - 0.01

        set_limit(expected)
        run = go()
        assert run.finished(), ([(i["id"], i["status"], i.get("error"), bool(i.get("request")))
                                 for i in run.items.values() if i["status"] != "done"],
                                {k: (v["status"], v.get("kind"), v.get("stopped"))
                                 for k, v in run.decisions.items()})
        assert run.items[reference_planner.LIBRARY]["run_price_usd"] == expected
        assert sorted(tag(j["request"]) for j in kie.jobs.values()) == [
            "body-02", "face-02", "place-02"]
        assert all(kie.accepted("[%s]" % name) == 0
                   for name in ("face-01", "body-01", "place-01"))
        assert all(run.items[name]["price_usd"] == 0 for name in ("face-01", "body-01", "place-01"))
    finally:
        kie.close()
        writer.close()
        writer.close()
