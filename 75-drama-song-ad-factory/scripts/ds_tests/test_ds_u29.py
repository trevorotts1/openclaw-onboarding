#!/usr/bin/env python3
"""U29: word times for every take, the voice split, the song-length rule (scripts/core/engine/timings.py).

R-SONG-8   each landed take has its own timings file before its delivery check runs; words.json and
           voice.wav exist before the cut plan is made; exactly one voice-split job is sent per run
R-SONG-11  a 60-second order with a 64-second take gives a 64-second plan and a price that matches
           it; a 75-second take is remade; a take that pushes the price over the limit raises one
           money question and sends no clip
R-SONG-10  "This check never stops a run": a take whose word times never come goes on without them
           (rows U29-F1 to U29-F3)

Free: the real plan, ledger, song part, ladder, sender, decisions and Skill 74 talk to the fake KIE
on this computer. Two small parts stand in for units that are not built yet: the delivery check and
the cut plan. They write down which files were there at the moment they could start.

The fake answers the way KIE's own pages show it: a track id that can not be guessed from the task
id, a section tag stuck to the first word, and the music before the voice. Where a wait is tested, the
clock is a planted one.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u29.py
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
import hashlib
import io
import itertools
import json
import shutil
import subprocess
import sys
import time
import wave
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from engine import decisions, ladder, ledger, planner, sender, song, timings    # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                          # noqa: E402

pytestmark = pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")

LYRICS = """[Spoken Intro]
The phone rang at midnight.

[Verse 1]
I packed my bag and left the town

[Chorus]
We rise above the noise tonight

[End]"""
SHEET = [line for line in LYRICS.splitlines() if line and not line.startswith("[")]
WORDS = len(" ".join(SHEET).split())
GENERATE = "ai-music-api/generate"
ORDER = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "see": ["sound"],
         "quality": "best", "song": {"lyrics": LYRICS, "title": "Rise", "style": "soul ballad, slow"}}


def tone(length_s, level=1):
    """A real WAV of this length. `level` tells one file from another."""
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(1000)
        f.writeframes(int(level).to_bytes(2, "little") * int(length_s * 1000))
    return out.getvalue()


def aligned(length_s):
    """Suno's answer: a word every half second, the section tag stuck to the first one."""
    words, at = [], 1.0
    for n, word in enumerate(" ".join(SHEET).split()):
        words.append({"word": "[Spoken Intro]\n" + word if n == 0 else word, "success": True,
                      "startS": at, "endS": at + 0.4, "palign": 0})
        at += 0.5
    return {"alignedWords": words, "hootCer": 0.38, "isStreamed": False}


class Killed(BaseException):
    """The engine died here."""


class Clock(FakeClock):
    """Time stands still while a call to KIE is open, and moves on 5 seconds when the engine rests."""
    calls, killed, stop_at = (lambda self: 0), (lambda self: False), float("inf")

    def all_calls_over(self):
        patience = time.monotonic() + 60
        while self.calls():
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)

    def sleep(self, seconds):
        self.all_calls_over()
        if self.now >= self.stop_at or self.killed():
            raise Killed
        self.now += 5


class Suno(FakeKie):
    """`lengths` holds what each song request in turn brings back, in seconds. Until `quiet_until`,
    KIE says `quiet` when it is asked again about a song whose files are fetched already."""

    def __init__(self, lengths, clock=time.time):
        super().__init__(clock, seconds=0.0)
        self.lengths, self.tracks, self.split_names = list(lengths), {}, ("Instrumental", "Vocals")
        self.quiet_until, self.quiet = 0, "{}"
        self.on(timings.TIMING, sync=aligned(60))

    def _create(self, asked):
        told = super()._create(asked)
        task = (told.get("data") or {}).get("taskId")
        if task and asked["model"] == GENERATE:
            made = self.lengths.pop(0) if len(self.lengths) > 1 else self.lengths[0]
            for n, length in enumerate(made):
                key = hashlib.sha256(("%s/%d" % (task, n)).encode()).hexdigest()[:32]
                self.tracks[key] = {"task": task, "data": tone(length, len(self.tracks) + 1)}
        return told

    def _info(self, task):
        told = super()._info(task)
        job, data = self.jobs.get(task), told.get("data") or {}
        if data.get("state") == "success" and job["model"] == GENERATE:
            data["resultJson"] = json.dumps({"data": [
                {"id": key, "audio_url": "%s/files/%s/%s.wav" % (self.url, task, key)}
                for key, t in self.tracks.items() if t["task"] == task]})
            if sum(t == task for _, t in self.looks) > 1 and self.clock() < self.quiet_until:
                data["resultJson"] = self.quiet
        elif data.get("state") == "success" and job["model"] == timings.SPLIT:
            data["resultJson"] = json.dumps({"resultUrls": [
                "%s/files/%s/ab12_%s.wav" % (self.url, task, name) for name in self.split_names]})
        return told

    def answer(self, method, path, body):
        name = path.rsplit("/", 1)[-1].split(".")[0]
        if path.startswith("/files/") and self.jobs[path.split("/")[2]]["model"] != timings.TIMING:
            return 200, (self.tracks[name]["data"] if name in self.tracks else
                         tone(60, 7777 if name.endswith("Vocals") else 5))
        return super().answer(method, path, body)

    def sent(self, model):
        return [s["input"] for s in self.sends if s["model"] == model and s["code"] == 200]


class Run:
    """A clean run folder on the real engine."""

    def __init__(self, folder, monkeypatch, lengths, clock=None, **order):
        self.patch, self.clock, self.seen = monkeypatch, clock, {}
        self.kie = Suno(lengths, clock.time if clock else time.time)
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(sender, "LOOK_GAPS_S", ((float("inf"), 0.01),))
        monkeypatch.setattr(decisions, "FACES", {})        # no chat, page or board in this test
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()
        planner.plan(self.folder, dict(ORDER, **order), self.kie.clock)
        self.sound = self.folder / "sound"

    def plant(self, **do):
        """The next word-times jobs go like this, and not the usual way."""
        self.kie.on(timings.TIMING, **do)
        self.kie.rules.insert(0, self.kie.rules.pop())

    def lines(self):
        return [json.loads(line) for line in (self.folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines()]

    def engine(self, pick=None, money=None, parts=None, dies_after=float("inf")):
        """Turn the engine until nothing moves; the client answers as told. With a planted clock it
        can be killed after so many seconds."""
        answers, end = {"song-choice": pick, timings.MONEY: money}, time.monotonic() + 60

        def client(run):
            for name, reply in answers.items():
                if reply and run.decisions.get(name, {}).get("status") == "open":
                    decisions.answer(self.folder, name, reply, "question box")
            assert time.monotonic() < end, "the run never came to rest: %s" % [
                (i["id"], i["status"], i.get("error")) for i in run.items.values()
                if i["status"] not in ("done", "todo")]
            return False

        # decisions.work says True for as long as a question is open; a test does not wait for that
        def decide(run):
            decisions.work(run)

        send, times = sender.Sender(), timings.Timings()
        self.patch.setattr(ledger, "_workers", lambda: parts or [
            client, self.not_built_yet, decide, ladder.work, send.work, song.work, times.work])
        if self.clock:
            self.clock.stop_at = self.clock.now + dies_after
            self.clock.calls = lambda: len(send.busy) + len(times.asking)
        try:
            told = ledger.engine(self.kie.clock, self.clock.sleep if self.clock else (
                lambda s: time.sleep(0.02)))
        except Killed:
            self.clock.all_calls_over()
            return ledger.Ledger(self.folder)
        assert "error" not in told[str(self.folder)], told
        return ledger.Ledger(self.folder)

    def not_built_yet(self, run):
        """Writers, the delivery check (U53) and the cut plan (U31), ahead of timings.py as the
        file names put them. What they could have read is noted the first time they may start."""
        for item in list(run.items.values()):
            name = item["id"]
            if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
                run.move(name, "writing")
                run.land(name)
            elif item["status"] == "ready" and name.startswith(("check-", "cut-plan")):
                self.seen.setdefault(name, sorted(p.name for p in self.sound.glob("*")))
                run.land(name)
        looks = [i for i in run.items.values() if i["id"].startswith("check-take-")]
        if all(i["status"] == "done" for i in looks) and "song-choice" not in run.decisions:
            decisions.ask(run, "song-choice", options=["Song 1", "Song 2", "Song 3"])
        return False


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(lengths=((60, 60),), **order):
        folder = tmp_path / ("run-%d" % len(made))
        folder.mkdir()
        made.append(Run(folder, monkeypatch, lengths, **order))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


# ── R-SONG-8 ────────────────────────────────────────────────────────────────

def late_files(run):
    """Every part that could start before its files were there; [] when none could."""
    bad = [name for name, files in run.seen.items() if name.startswith("check-take-")
           and "take-%d-words.json" % int(name[-2:]) not in files]
    if not {"words.json", "voice.wav", "master.wav"} <= set(run.seen.get("cut-plan", ())):
        bad.append("cut-plan")
    return bad


def test_r_song_8_times_for_every_take_and_one_voice_split(studio):
    run = studio([(60, 61), (59, 60)])
    end = run.engine(pick="Song 2")

    assert sorted(n for n in run.seen if n.startswith("check-take-")) == [
        "check-take-01", "check-take-02", "check-take-03"]
    assert late_files(run) == []

    # one question for each take, about that take: the ids KIE gave, never made up
    takes = read(run.sound / "takes.json")["takes"]
    asked = run.kie.sent(timings.TIMING)
    assert len(takes) == len(asked) == 3
    for take in takes:
        doc = read(run.sound / ("take-%d-words.json" % take["n"]))
        assert doc["file"] == take["file"] and len(doc["words"]) == len(" ".join(SHEET).split())
        key = next(k for k, t in run.kie.tracks.items()
                   if t["data"] == Path(take["file"]).read_bytes())
        assert {"task_id": run.kie.tracks[key]["task"], "audio_id": key} in asked

    # the picked song, untouched; its own voice, not the music that comes first in the answer
    picked = takes[1]
    assert (run.sound / "master.wav").read_bytes() == Path(picked["file"]).read_bytes()
    split, = run.kie.sent(timings.SPLIT)                              # exactly one a run
    key = next(k for k, t in run.kie.tracks.items()
               if t["data"] == Path(picked["file"]).read_bytes())
    assert split == {"task_id": run.kie.tracks[key]["task"], "audio_id": key,
                     "type": "separate_vocal"}
    assert (run.sound / "voice.wav").read_bytes() == tone(60, 7777)
    assert end.items["voice-split"]["status"] == "done"

    # a second engine, later: nothing is asked or paid for again
    sends = len(run.kie.sends)
    run.engine()
    assert len(run.kie.sends) == sends


def test_r_song_8_words_json_has_every_line_with_its_times(studio):
    run = studio()
    run.engine(pick="Song 1")
    doc = read(run.sound / "words.json")
    assert [(x["line"], x["part"], x["delivery"], x["text"]) for x in doc["lines"]] == [
        (1, "Intro", "spoken", SHEET[0]), (2, "Verse 1", "sung", SHEET[1]),
        (3, "Chorus", "sung", SHEET[2])]
    assert [(x["start"], x["end"]) for x in doc["lines"]] == [(1.0, 3.4), (3.5, 7.4), (7.5, 10.4)]
    assert doc["words"][0] == {"word": "The", "start": 1.0, "end": 1.4, "line": 1}   # no "[Spoken"
    assert (doc["approx"], doc["length_s"]) == (False, 60.0)


def test_lines_keep_their_times_when_the_singer_leaves_one_out_or_adds_a_word():
    parts = {"parts": [{"name": "Verse 1", "delivery": "sung", "lines": SHEET}]}
    said = "oh The phone rang at midnight yeah We rise above the noise tonight".split()
    words = [{"word": w, "start": float(n), "end": n + 0.5} for n, w in enumerate(said)]
    lines, words, silent = timings.lines_of(parts, words)
    assert [(x["text"], x["start"], x["end"]) for x in lines] == [
        (SHEET[0], 1.0, 5.5), (SHEET[2], 7.0, 12.5)]
    assert silent == [SHEET[1]]
    assert [w["word"] for w in words if w["line"] is None] == ["oh", "yeah"]


def test_r_song_8_nothing_starts_without_its_files_and_the_check_can_go_red(studio, monkeypatch):
    monkeypatch.setattr(timings.Timings, "_save_times", lambda self, run, takes: None)
    run = studio()                                 # the times never reach the disk
    run.engine(pick="Song 1")
    assert len(run.kie.sent(timings.TIMING)) == 3
    assert not [n for n in run.seen if n.startswith(("check-take-", "cut-plan"))]

    monkeypatch.setattr(timings.Timings, "_hold", lambda self, run: run.items.get(
        timings.FILES) or run.add([{"id": timings.FILES, "kind": "cut", "waits_for": []}]))
    loose = studio()                               # and nothing is held back
    loose.engine(pick="Song 1")
    assert sorted(late_files(loose)) == [
        "check-take-01", "check-take-02", "check-take-03", "cut-plan"]


def test_a_split_that_fails_is_sent_again_and_one_without_a_file_is_not(studio, monkeypatch):
    monkeypatch.setattr(timings, "AGAIN_S", 0.05)
    run = studio()
    run.kie.on(timings.SPLIT, fail=True, times=1)
    run.engine(pick="Song 1")
    assert len(run.kie.sent(timings.SPLIT)) == 2 and late_files(run) == []

    empty = studio()                               # done, paid for, and nothing in the answer
    empty.kie.split_names = ()
    end = empty.engine(pick="Song 1")
    assert len(empty.kie.sent(timings.SPLIT)) == 1 and "cut-plan" not in empty.seen
    assert end.items["voice-split"]["error"].startswith("no_file")


def test_a_voice_that_can_not_be_told_from_the_music_is_never_guessed(studio):
    run = studio()
    run.kie.split_names = ("one", "two")
    end = run.engine(pick="Song 1")
    assert not (run.sound / "voice.wav").exists() and "cut-plan" not in run.seen
    assert "which of the 2 files is the voice" in end.items["voice-split"]["error"]


# ── R-SONG-10: word times that never come do not stop the run (U29-F1 to U29-F3) ─

def held_up(run, end):
    """What still waits once a song is picked; [] when the run went on to the cut plan."""
    return late_files(run) + [n for n in ("check-take-01", "check-take-02", "check-take-03")
                              if n not in run.seen] + [
        i["id"] for i in end.items.values() if i["kind"] == "timing" and i["status"] != "done"]


def written(run):
    """{take: the number of words in its file, once for every time the file was written}"""
    found = {}
    for line in run.lines():
        if line["event"] == "timings" and "take" in line:
            found.setdefault(line["take"], []).append(line["words"])
    return found


def waited(run):
    """Seconds from the moment the songs were here to the moment every take had its words file."""
    at = {line["item"]: line["at"] for line in run.lines() if line.get("to") == "landed"}
    return max(at["words-%02d" % n] for n in (1, 2, 3)) - at["song-01"]


def test_u29_f1_a_job_that_gave_no_file_does_not_hold_the_run(studio):
    run = studio()
    run.plant(files=0, times=1)                    # done, paid for, and nothing in the answer
    run.engine()
    bare, = [n for n, words in written(run).items() if words == [0]]
    end = run.engine(pick="Song %d" % bare)        # and the client picks that very song
    assert held_up(run, end) == [] and end.decisions["song-choice"]["status"] == "answered"
    assert written(run) == {n: [0 if n == bare else WORDS] for n in (1, 2, 3)}       # each file once
    assert len(run.kie.sent(timings.TIMING)) == 3 and len(run.kie.sent(timings.SPLIT)) == 1
    assert end.items["words-%02d" % bare]["status"] == "done"
    doc = read(run.sound / "words.json")
    assert (doc["take"], doc["length_s"], doc["words"], doc["lines"]) == (bare, 60.0, [], [])
    assert "did not come out right" not in end.state()["next"]        # nothing is being made again

    sends = len(run.kie.sends)                     # a second engine, later
    run.engine()
    assert len(run.kie.sends) == sends and written(run)[bare] == [0]


@pytest.mark.parametrize("quiet_s,quiet", [
    (600, "{}"), (float("inf"), "{}"), (float("inf"), "<html>"), (float("inf"), '{"data": [7]}')])
def test_u29_f2_kie_says_what_it_calls_the_songs_late_or_never(studio, quiet_s, quiet):
    run = studio(clock=Clock())
    run.kie.quiet_until, run.kie.quiet = run.clock.now + quiet_s, quiet
    end = run.engine(pick="Song 1")
    assert held_up(run, end) == []
    split, = run.kie.sent(timings.SPLIT)
    if quiet_s == 600:                             # late, and still used
        assert written(run) == {1: [WORDS], 2: [WORDS], 3: [WORDS]}
        assert len(run.kie.sent(timings.TIMING)) == 3 and 600 <= waited(run) < 660
        assert sorted(split) == ["audio_id", "task_id", "type"]
    else:
        assert written(run) == {1: [0], 2: [0], 3: [0]} and run.kie.sent(timings.TIMING) == []
        assert ladder.RESTART_S <= waited(run) < ladder.RESTART_S + 60
        # KIE can not be told which song to split, so it is handed the file
        file = Path(read(run.sound / "takes.json")["takes"][0]["file"])
        assert split.pop("type") == "separate_vocal" and list(split) == ["audio_url"]
        assert split["audio_url"].startswith(run.kie.url + "/uploads/")
        assert split["audio_url"].endswith("/" + file.name)


JSON_ANSWER = {"data": json.dumps(aligned(60)).encode(), "ext": ".json"}


@pytest.mark.parametrize("job,words,wait", [
    (dict(JSON_ANSWER, seconds=600), WORDS, 600), ({"never": True}, 0, ladder.RESTART_S)])
def test_u29_f2_a_job_that_is_answered_late_or_never(studio, job, words, wait):
    run = studio(clock=Clock())
    run.plant(times=1, **job)
    end = run.engine(pick="Song 1")
    assert held_up(run, end) == [] and wait <= waited(run) < wait + 60
    assert sorted(written(run).values()) == sorted([[words], [WORDS], [WORDS]])
    assert len(run.kie.sent(timings.TIMING)) == 3                     # it is not sent again


def test_u29_f2_a_dead_engine_does_not_start_the_wait_again_or_lose_an_answer(studio):
    for silence in ("job", "song"):
        run = studio(clock=Clock())
        if silence == "job":
            run.plant(never=True)
        else:
            run.kie.quiet_until = float("inf")
        run.engine(dies_after=600)
        assert written(run) == {}
        run.engine()                               # 15 minutes in all, not 10 and then 15
        assert written(run) == {1: [0], 2: [0], 3: [0]}
        assert ladder.RESTART_S <= waited(run) < ladder.RESTART_S + 60

    late = studio(clock=Clock())
    late.plant(seconds=300, **JSON_ANSWER)
    late.engine(dies_after=60)
    late.clock.now += 3600                         # the answer came, and no engine was there
    late.engine()
    assert written(late) == {1: [WORDS], 2: [WORDS], 3: [WORDS]}
    assert len(late.kie.sent(timings.TIMING)) == 3


@pytest.mark.parametrize("fails,words", [(3 * 3, WORDS), (None, 0)])
def test_a_word_times_job_that_always_fails_stops_after_the_last_wait_of_the_ladder(
        studio, fails, words):
    run = studio(clock=Clock())
    run.plant(fail=True, times=fails)
    end = run.engine(pick="Song 1")
    assert held_up(run, end) == [] and written(run) == {1: [words], 2: [words], 3: [words]}
    assert len(run.kie.sent(timings.TIMING)) == 3 * 4                 # sent, twice more, once more
    assert waited(run) >= 2 * timings.AGAIN_S + ladder.RESTART_S


def test_u29_f1_and_f2_go_red_when_nothing_ends_the_wait(studio, monkeypatch):
    real = timings.Timings._send_again

    def never_closed(self, run):                   # as it was: an item without a file stays as it is
        for item in run.items.values():
            if item["kind"] == "timing" and str(item.get("error")).startswith("no_file"):
                return
        real(self, run)

    monkeypatch.setattr(timings.Timings, "_send_again", never_closed)
    run = studio(clock=Clock())
    run.plant(files=0, times=1)
    bad = held_up(run, run.engine(pick="Song 1"))
    assert sorted(b[:5] for b in bad) == ["check", "cut-p", "timin"]

    monkeypatch.setattr(timings.Timings, "_send_again", real)
    monkeypatch.setattr(timings.Timings, "_over", staticmethod(lambda run, item: False))
    for silent in ({"never": True}, None):         # as it was: the asking has no end
        run = studio(clock=Clock())
        if silent:
            run.plant(**silent)
        else:
            run.kie.quiet_until = float("inf")
        end = run.engine(pick="Song 1", dies_after=2 * ladder.RESTART_S)
        assert {"check-take-01", "check-take-02", "check-take-03", "cut-plan"} < set(
            held_up(run, end)) and written(run) == {}


class Death:
    """Kills the engine at the `moment`-th line about the word times of song 1: an even moment is just
    before the line is on the disk, an odd one just after. Nothing of a dead engine writes again."""

    def __init__(self, monkeypatch, moment):
        self.armed, self.died, self.files, count = True, False, 0, itertools.count()
        write, write_json = ledger.Ledger._write, song._write_json

        def about_song_1(line):
            names = [line.get("item")] + [i["id"] for i in line.get("items", ())]
            return {"timing-01", "words-01"} & set(names) or "tracks" in line or (
                line["event"] == "timings" and line.get("take") == 1)

        def one_line(book, lines, show=True):
            if self.is_dead():
                raise Killed
            if self.armed and any(map(about_song_1, lines)) and next(count) == moment // 2:
                self.died = True
                if moment % 2:
                    write(book, lines, show)
                raise Killed
            write(book, lines, show)

        def one_file(path, doc):
            if self.is_dead():
                raise Killed
            self.files += path.name == "take-1-words.json"
            write_json(path, doc)

        monkeypatch.setattr(ledger.Ledger, "_write", one_line)
        monkeypatch.setattr(song, "_write_json", one_file)

    def is_dead(self):
        return self.armed and self.died


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("planted", ["no file", "no name"])
def test_u29_f3_a_kill_at_any_moment_leaves_one_words_file_and_no_second_send(
        studio, monkeypatch, planted):
    monkeypatch.setattr(ladder, "RESTART_S", 60)
    for moment in itertools.count():
        run = studio(clock=Clock())
        if planted == "no file":
            run.plant(files=0)
        else:
            run.kie.quiet_until = float("inf")
        with monkeypatch.context() as patch:
            death = Death(patch, moment)
            run.clock.killed = death.is_dead
            run.engine()
            death.armed = False                    # the next engine lives
            end = run.engine(pick="Song 1")
        assert held_up(run, end) == [] and death.files == 1, moment
        assert read(run.sound / "take-1-words.json")["words"] == []
        # R-ENG-3: only a send whose own answer got lost with the engine may go out twice, marked
        lost = sum(bool(i.get("possible_double_send")) for i in end.items.values())
        most = 3 if planted == "no file" else 0
        assert most <= len(run.kie.sent(timings.TIMING)) <= most + lost, moment
        run.kie.close()
        if not death.died:
            break
    assert moment > 15                             # every line was tried, before and after


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="no FFmpeg")
def test_an_mp3_becomes_a_real_wav_of_the_same_length(tmp_path):
    (tmp_path / "in.wav").write_bytes(tone(3, 900))
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "in.wav"), "-ar", "44100",
                    str(tmp_path / "take.mp3")], check=True)
    timings._to_wav(tmp_path / "take.mp3", tmp_path / "master.wav")
    with wave.open(str(tmp_path / "master.wav"), "rb") as f:
        assert f.getframerate() == 44100
    assert timings.seconds(tmp_path / "master.wav") == pytest.approx(3, abs=0.1)
    assert timings.seconds(tmp_path / "take.mp3") == pytest.approx(3, abs=0.1)


# ── R-SONG-11 ───────────────────────────────────────────────────────────────

@pytest.fixture
def prices(tmp_path, monkeypatch):
    """The three model lists with fake prices, and the formula of R-PRICE-1 worked out from them."""
    lists = {}
    for kind, path in ladder.LISTS.items():
        lists[kind] = tmp_path / (kind + ".json")
        doc = read(Path(path))
        for row in doc.get("models") or doc["entries"]:
            pricing, name = row.get("pricing"), row["canonical_model_id"]
            if name == "happywan/video":
                pricing["usd_per_second"]["720P"] = 0.113
            elif name == ladder.GPT_MODELS[0]:
                pricing["usd_per_image"] = 0.083
            elif name == "suno-generate":
                pricing["usd"] = 0.071
            elif name == timings.TIMING:
                pricing["usd"] = 0.0035
            elif name == timings.SPLIT:
                pricing["by_type"]["separate_vocal"]["usd"] = 0.053
        lists[kind].write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(ladder, "LISTS", lists)

    def formula(length, pictures=4, songs=2):      # a face, a body, a place, the look
        total = (Decimal("0.113") * length + Decimal("0.083") * pictures + Decimal("0.071") * songs
                 + Decimal("0.0035") * 3 + Decimal("0.053")) * Decimal("1.15")
        return float(total.quantize(Decimal("0.01"), ROUND_HALF_UP))
    return formula


def clips(run):
    return sorted(i["id"] for i in run.items.values()
                  if i["kind"] == "clip" and i["status"] != "done")


def test_r_song_11_a_64_second_take_gives_a_64_second_plan_and_its_price(studio, prices):
    run = studio([(64, 64)])                       # whichever request lands first
    end = run.engine(pick="Song 1")
    assert len(run.kie.sent(GENERATE)) == 2                           # kept as it is
    assert (end.order["length_s"], end.order["asked_length_s"]) == (64.0, 60)
    plan = end.items["sound-files"]
    assert (plan["length_s"], plan["pieces"]) == (64.0, 2)
    assert plan["price_usd"] == prices(64) != prices(60) and plan["price_left"] == []
    assert "money-length" not in end.decisions                        # no limit was passed


@pytest.mark.parametrize("asked,real,longest,pieces", [
    (60, 64, 15, 5),                               # one more than the 4 that were planned
    (60, 54, 10, 6),                               # as many as were planned
    (100, 90, 10, 9)])                             # one fewer than the 10 that were planned
def test_r_song_11_the_pieces_follow_the_real_length(studio, asked, real, longest, pieces):
    run = studio([(real, real)], length_s=asked, longest_clip_s=longest)
    end = run.engine(pick="Song 1")
    want = ["clip-%02d" % n for n in range(1, pieces + 1)]
    assert clips(end) == want == sorted(end.items["join"]["waits_for"])
    for name in want:                              # every piece has its words, sound and look
        assert {"prompt-" + name, "sound-piece-" + name[-2:]} <= set(end.items[name]["waits_for"])
        assert "check-" + name in end.items
    left_over = [i for i in end.items.values() if i["note"].startswith("Not needed")]
    assert all(i["status"] == "done" and not i["counted"] and not i["jobs"] for i in left_over)


def test_r_song_11_a_75_second_take_is_made_again_and_the_others_go_on(studio):
    run = studio([(75, 60), (60, 60), (62, 63)])
    end = run.engine(pick="Song 1")
    assert len(run.kie.sent(GENERATE)) == 3
    assert sorted(i.get("remade", 0) for i in end.items.values() if i["kind"] == "sound") == [0, 1]
    takes = read(run.sound / "takes.json")["takes"]
    lengths = [timings.seconds(t["file"]) for t in takes]
    assert len(takes) == 3 and all(54 <= s <= 66 for s in lengths) and 75.0 not in lengths
    for take in takes:                             # the numbers still name the right songs
        assert timings.take_words(run.folder, take)["file"] == take["file"]
    assert late_files(run) == [] and end.order["length_s"] == lengths[0]


@pytest.mark.parametrize("real,kept", [(53.9, False), (54, True), (66, True), (66.1, False)])
def test_r_song_11_the_edges_of_90_and_110_percent(studio, real, kept):
    run = studio([(real, 60), (60, 60)])
    run.engine()
    assert len(run.kie.sent(GENERATE)) == (2 if kept else 3)


def test_r_song_11_after_two_remakes_the_real_length_counts(studio, monkeypatch):
    monkeypatch.setattr(ladder, "RESTART_S", 0.05)
    run = studio([(75, 75)], takes_per_request=2)
    end = run.engine(pick="Song 1")
    assert len(run.kie.sent(GENERATE)) == 2 * 3                       # two requests, 2 remakes each
    assert end.order["length_s"] == 75.0 and late_files(run) == []


def test_r_song_11_a_price_over_the_limit_asks_once_and_sends_no_clip(studio, prices):
    limit = prices(60)                             # enough for the 60 seconds that were ordered
    run = studio([(64, 64)], spend_limit_usd=limit)
    end = run.engine(pick="Song 1")
    asked = [d for d in end.decisions.values() if d["kind"] == "money"]
    assert [(d["id"], d["status"], d["recommended"]) for d in asked] == [("money-length", "open", None)]
    assert "64 seconds" in asked[0]["ask"] and "$%.2f" % prices(64) in asked[0]["ask"]

    def after_the_question(end):
        return ("cut-plan" in run.seen, len(run.kie.sent(timings.SPLIT)),
                [n for n in clips(end) if end.items[n]["status"] != "todo"])

    assert after_the_question(end) == (False, 0, [])
    assert after_the_question(run.engine()) == (False, 0, [])         # asked once, still waiting
    assert after_the_question(run.engine(money="No")) == (False, 0, [])          # a No is not a yes

    fine = studio([(64, 64)], spend_limit_usd=limit)
    end = fine.engine(pick="Song 1", money="Yes")
    assert late_files(fine) == [] and len(fine.kie.sent(timings.SPLIT)) == 1
    assert sum(d["kind"] == "money" for d in end.decisions.values()) == 1

    inside = studio([(60, 60)], spend_limit_usd=limit)                # the check can fail
    assert "money-length" not in inside.engine(pick="Song 1").decisions


def test_two_tries_at_every_piece_are_one_piece_and_twice_the_clip_price(studio, prices):
    plan = studio(takes_per_clip=2).engine(pick="Song 1").items["sound-files"]
    assert plan["pieces"] == 2
    assert plan["price_usd"] == pytest.approx(prices(120), abs=0.005)


def test_a_song_file_that_is_no_sound_is_made_again(studio, monkeypatch):
    def broken(path):
        raise ValueError("ffprobe could not read the file")

    monkeypatch.setattr(timings.eyes, "_probe", broken)
    run = studio()
    real, bad = run.kie.answer, []

    def answer(method, path, body):
        if path.startswith("/files/") and not bad:
            bad.append(path)
            return 200, b"<html>not a song</html>"
        return real(method, path, body)

    run.kie.answer = answer
    run.engine(pick="Song 1")
    assert bad and len(run.kie.sent(GENERATE)) == 3 and late_files(run) == []


def test_a_missing_price_is_named_and_never_made_up(studio, prices):
    doc = read(ladder.LISTS["video"])
    next(r for r in doc["models"] if r["canonical_model_id"] == "happywan/video")["pricing"] = None
    ladder.LISTS["video"].write_text(json.dumps(doc), encoding="utf-8")
    plan = studio(spend_limit_usd=1.0).engine(pick="Song 1").items["sound-files"]
    assert plan["price_usd"] is None and plan["price_left"] == ["video clips"]


def test_a_tv_drama_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path))
    run = planner.plan(tmp_path / "tv", dict(ORDER, video="tv"))
    before = run.path.read_bytes()
    assert timings.work(run) is False and run.path.read_bytes() == before


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
