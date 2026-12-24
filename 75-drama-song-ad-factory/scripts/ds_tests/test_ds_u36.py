#!/usr/bin/env python3
"""U36: the mouth check and OmniHuman repairs (scripts/core/engine/lipsync.py).

R-LIP-1  every piece that has a sung or spoken line carries its voice-only sound as Audio1, and a
         piece with lines and no audio is refused before sending; a TV drama goes the same way
R-LIP-2  every line is checked by the eyes: 6 frames for each second of the line plus 3; a line
         where somebody else sings is flagged by the name the words give; one "no" fails the line
R-LIP-3  one planted bad line gives exactly one OmniHuman 2.0 job with 4 seconds or more of sound,
         one picture and a prompt of 300 characters or less; the join shows the insert on the
         frames of the line and not on the frames of the padding
R-LIP-4  3 of 4 lines bad remakes the piece once (ladder rewrite) and then repairs; 1 of 4 bad
         repairs at once; a piece that always fails still finishes with OmniHuman inserts
R-LIP-5  the cheaper road (H3) plans an OmniHuman job for every line marked close-up
R-LIP-6  a fresh Best plan has zero OmniHuman jobs; one planted failed line adds exactly one

Free: the real engine runs on a clean scratch folder with the fake KIE and the fake writer on this
computer. The clips are tiny real videos made by this Mac's FFmpeg; a test without FFmpeg skips
those rows with "skipped: no FFmpeg". Nothing is spent and no model is called.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u36.py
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
import functools
import io
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from array import array
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from engine import (clips, cut_plan, decisions, eyes, join, ladder, ledger, lipsync, meter, pauses,
                    planner, reference_planner, sender, tv_drama)                       # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie                                  # noqa: E402
from engine.testing.fake_writer import FakeWriter                                       # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="skipped: no FFmpeg")
GOOD_LOOK = json.dumps({"people": "yes", "place": "yes", "broken": "no"})
GOOD_MOUTH = json.dumps({"moving": "yes", "still": "yes"})
BAD_STILL = json.dumps({"moving": "yes", "still": "no"})
BAD_MOVING = json.dumps({"moving": "no", "still": "yes"})
OH = "omnihuman-2-0"
PARTS = ("clips", "cut_plan", "decisions", "eyes", "join", "ladder", "lipsync", "meter", "pauses",
         "reference_planner", "sender", "story", "tv_drama", "video_generic", "video_h3",
         "video_happywan", "writers")
RATE, W, H = 1000, 320, 320
AVAILABLE = None

STORY = """## STORY
1. MAYA counts every dollar in the KITCHEN before dawn.
2. TASHA walks into the KITCHEN and asks MAYA to teach the class.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face
Hair: dark braids
Build: short and strong
Voice: low and warm
Outfits:
- denim apron

### TASHA
Age: 41
Face: olive skin, sharp cheekbones
Hair: short black curls
Build: tall and slim
Voice: bright and quick
Outfits:
- mustard cardigan

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter

## KEY PROPS
### RED APRON
What it is: a worn denim apron

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera.
"""
LINES = [
    {"text": "I counted every dollar", "speaker": "MAYA", "delivery": "sung", "start": 0.5, "end": 2.5},
    {"text": "Come here and see", "speaker": "TASHA", "delivery": "sung", "start": 3.0, "end": 4.2},
    {"text": "Every cent was counted twice", "speaker": "MAYA", "delivery": "sung", "start": 5.0, "end": 7.0},
    {"text": "Now tell me please", "speaker": "TASHA", "delivery": "spoken", "start": 7.5, "end": 9.5},
]
LEN = 12
ORDER = {"longest_clip_s": 45, "takes_per_clip": 1, "takes_per_request": 2, "characters": 2,
         "places": 1, "products": 1, "see": [], "quality": "best", "music": False}


# ── tiny real files made here ───────────────────────────────────────────────

def sound(length_s, level=1000, rate=RATE):
    """A plain WAV of this many seconds at one level, as bytes."""
    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as f:
            f.setparams((1, 2, rate, 0, "NONE", None))
            f.writeframes(level.to_bytes(2, "little", signed=True) * round(length_s * rate))
        return buffer.getvalue()


@functools.lru_cache(maxsize=None)
def video(seconds, colour, size=(W, H)):
    """H.264 bytes of one solid colour, so the joined frames can be read by colour."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "clip.mp4"
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=24:d=%g" % (
                colour, size[0], size[1], seconds), "-f", "lavfi", "-i",
            "sine=f=333:d=%g" % seconds, "-map", "0:v", "-map", "1:a", "-shortest",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
            "-c:a", "aac", "-b:a", "32k", str(file)], check=True)
        return file.read_bytes()


@functools.lru_cache(maxsize=None)
def picture_bytes(colour="gray"):
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "p.png"
        subprocess.run(eyes.FFMPEG + ["-v", "error", "-f", "lavfi", "-i",
                                      "color=c=%s:s=%dx%d:d=1" % (colour, W, H), "-frames:v", "1",
                                      str(file)], check=True)
        return file.read_bytes()


def colour_of_frame(rgb):
    return ("red", "blue")[rgb[2] > rgb[0]]


def frame_colours(path):
    """The colour of each frame of a video, red or blue."""
    raw = subprocess.run(eyes.FFMPEG + ["-v", "error", "-i", str(path), "-vf",
                                        "crop=2:2:%d:%d,scale=1:1,format=rgb24" % (W // 2, H // 2),
                                        "-f", "rawvideo", "-"], check=True, capture_output=True).stdout
    return [colour_of_frame(raw[n:n + 3]) for n in range(0, len(raw), 3)]


def words_document(lines):
    """words.json in the shape timings.py and tv_drama.py write."""
    rows, words = [], []
    for number, line in enumerate(lines, 1):
        nested = [dict(word=w, start=round(w_start, 3), end=round(w_end, 3)) for w, w_start, w_end in
                  zip(line["text"].split(),
                      [line["start"] + k * (line["end"] - line["start"]) / len(line["text"].split())
                       for k in range(len(line["text"].split()))],
                      [line["start"] + (k + 1) * (line["end"] - line["start"]) / len(line["text"].split())
                       for k in range(len(line["text"].split()))])]
        rows.append(dict({k: v for k, v in line.items() if k not in ("words",)}, line=number,
                         part="Verse 1", feeling="quiet", words=nested))
        words += nested
    return {"lines": rows, "words": words}


# ── the fake writer: vision answers, and the ladder's one rewrite ───────────

FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 25


class StudioWriter(FakeWriter):
    """The fake writer: the eyes' answers come from planted rules; the ladder's rewrite gets text."""

    def words(self, body):
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        if head.startswith("WRITE "):
            return "Another way. " + said.split("Old prompt:")[-1].strip()[:300]
        return "Fake words for: %s" % head


class Killed(BaseException):
    """The engine died here."""


class Clock(FakeClock):
    """Time stands still while a call to KIE is open, and moves on a second when the engine rests."""
    calls, killed = (lambda self: 0), (lambda self: False)

    @staticmethod
    def sleep_a_call(seconds):
        raise AssertionError("a call waited %g seconds for something" % seconds)

    def all_calls_over(self):
        patience = time.monotonic() + 90
        while self.calls():
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)

    def sleep(self, seconds):
        self.all_calls_over()
        if self.killed():
            raise Killed
        self.now += 1


class Run:
    """One run on the real engine: real eyes, ladder, lipsync, sender, join and FFmpeg; the fake
    KIE, the fake writer and this stand-in for the parts other units own."""

    def __init__(self, folder, monkeypatch, lines=None, length=LEN, script=None, close_up=(),
                 bad=(), bad_names=(), **order):
        self.patch, self.clock = monkeypatch, Clock()
        self.lines = [dict(one, close_up=one.get("close_up", i in close_up))
                      for i, one in enumerate(LINES if lines is None else lines, 1)]
        self.kie = FakeKie(self.clock.time, seconds=30)
        self.writer = StudioWriter()
        self.before_beat = lambda run: None
        self.replies = {}
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(decisions, "FACES", {})
        monkeypatch.setattr(decisions, "AWAKE_S", 0)
        monkeypatch.setattr(pauses, "SLEEP", self.clock.sleep_a_call)
        monkeypatch.setattr(meter, "METER", meter.Meter(
            memory=lambda: (64 * 1024 ** 3, 60 * 1024 ** 3), used_by=lambda pid: 0,
            files=lambda: 4096, disk=lambda folder: 10 ** 12))
        import engine.writers as writers
        writers._POOLS.clear()
        self.bad = list(bad)
        self.bad_names = list(bad_names)
        self.script = script
        self.length = length
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        vision = {"url": self.writer.url + "/v1", "model": "fake-checker",
                  "modalities": ["text", "vision"]}
        base = dict(ORDER, video="tv" if script else "music",
                    length_s=length, writer=road, vision=vision)
        base.update(order)
        self.book = planner.plan(self.folder, base, self.clock.time)
        if not script:
            self.book.decision("song-choice", status="answered", answer="Song 1")
            (self.folder / "sound").mkdir(exist_ok=True)
            for file, level in (("master.wav", 7), ("voice.wav", -7)):
                (self.folder / "sound" / file).write_bytes(sound(length, level))
            (self.folder / "sound" / "words.json").write_text(
                json.dumps(words_document(self.lines)), encoding="utf-8")
        else:
            for n, line in enumerate(script["scenes"][0]["lines"], 1):
                self.kie.on('"text": "%s"' % line["words"], data=sound(2.0, n * 100 + 500),
                            ext=".wav", seconds=5)
        self.kie.on("", data=video(13, "red"), ext=".mp4")
        self.kie.on('"model": "%s"' % OH, data=video(6, "blue"), ext=".mp4")
        self.kie.rules.insert(0, self.kie.rules.pop())        # OmniHuman's own answer comes first
        self.writer.on("LOOK: ", text=GOOD_LOOK)
        for n in self.bad:
            self.writer.on(" line %d." % n, text=BAD_STILL)
        for name in self.bad_names:
            self.writer.on("mouth of %s" % name, text=BAD_MOVING)
        self.writer.on("MOUTH: ", text=GOOD_MOUTH)

    def engine(self, *front, dead=lambda: False):
        end = time.monotonic() + 120

        def in_time(run):
            assert time.monotonic() < end, "the run never came to rest: %s" % [
                (i["id"], i["status"], i.get("error"), i.get("sent_back")) for i in run.items.values()
                if i["status"] != "done"]
            self.before_beat(run)
        found = {w.__module__.split(".")[-1]: w for w in ALL_PARTS()}
        assert list(found) == sorted(found)
        send, pausing = sender.Sender(sleep=self.clock.sleep), pauses.Pauses()
        found.update(sender=send.work, pauses=pausing.work)
        self.patch.setattr(ledger, "_workers", lambda: [
            in_time, self.decide, *front, *(found[name] for name in PARTS if name != "writers"),
            self.stand_in, found["writers"]])
        self.clock.calls, self.clock.killed = (lambda: len(send.busy) + pausing.looking), dead
        try:
            told = ledger.engine(self.clock.time, self.clock.sleep)
        except Killed:
            self.clock.all_calls_over()
        else:
            assert "error" not in (told.get(str(self.folder)) or {}), told
        self.book = ledger.Ledger(self.folder, self.clock.time)
        return self.book

    def decide(self, run):
        for name, reply in self.replies.items():
            if run.decisions.get(name, {}).get("status") == "open":
                decisions.answer(self.folder, name, reply, "question box")
        return False

    def stand_in(self, run):
        """The writers of ordinary items, the picture maker, the landing of the other parts."""
        for item in list(run.items.values()):
            name, kind = item["id"], item["kind"]
            if kind == "text" and item["status"] == "todo" and run.can_start(item) and not name.startswith(
                    "rewrite-"):
                run.move(name, "writing")
                (self.folder / "words").mkdir(exist_ok=True)
                file = self.folder / "words" / (name + ".txt")
                file.write_text(self.words(run, item), encoding="utf-8")
                run.land(name, file=file)
            elif (kind == "check" and item["status"] == "ready"
                  and (run.items.get(item.get("checks")) or {}).get("kind") not in ("clip", "picture")):
                run.land(name)
            elif item["status"] == "ready" and kind not in ("clip", "join", "repair", "check") and not (
                    item.get("request")) and (name not in ("library", "voice-track", "cut-plan")
                                              and not name.startswith("sound-piece-")):
                if kind == "picture":
                    file = self.folder / "pictures" / (name + ".png")
                    file.parent.mkdir(exist_ok=True)
                    file.write_bytes(picture_bytes())
                else:
                    file = self.folder / "made" / (name + ".bin")
                    file.parent.mkdir(exist_ok=True)
                    file.write_bytes(b"made by the stand-in: " + name.encode())
                run.land(name, file=file, job={"task_id": "made-" + name})
        return False

    def words(self, run, item):
        name = item["id"]
        if name.startswith("prompt-clip-"):
            return clips.own_words(clips.facts(run, item))
        if name.startswith("prompt-pictures-"):
            return "face-01\nface-02\nplace-01\nproduct-01"
        if name == "bible":
            return STORY
        if name == "reference-plan":
            return "no extra pictures"
        if name.startswith("script-") and self.script:
            return json.dumps(self.script)
        return "Words for " + name

    # reading a run back
    def lines_of(self, run=None):
        return [json.loads(x) for x in (self.folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines() if x]

    def sends(self, model=None):
        return [s for s in self.kie.sends if s["code"] == 200 and (model is None or s["model"] == model)]

    def clip(self, run, piece=1):
        """The clip of this piece that is in the film now."""
        names = (run.items.get("join") or {}).get("waits_for") or []
        return next(i for n in names for i in [run.items[n]] if i["kind"] == "clip"
                    and re.search(r"clip-%02d(?!\d)" % piece, i["id"]) and not i.get("retired"))

    def close(self):
        self.kie.close()
        self.writer.close()


ALL_PARTS = ledger._workers
MADE = []


@pytest.fixture
def studio(tmp_path, monkeypatch):
    MADE.clear()

    def build(name="run", **how):
        folder = tmp_path / name
        if folder.exists():
            folder = tmp_path / ("%s-%d" % (name, len(MADE)))
        folder.mkdir()
        MADE.append(Run(folder, monkeypatch, **how))
        return MADE[-1]
    yield build
    for one in MADE:
        one.close()
    MADE.clear()


# ── U36-A1  R-LIP-1: the video model hears the sound ────────────────────────

@needs_ffmpeg
def test_u36_a1_r_lip_1_every_piece_with_lines_carries_one_voice_audio_and_audio1(studio):
    run = studio()
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    clips_sent = run.sends("happywan/video")
    assert len(clips_sent) == 1
    asks = clips_sent[0]["input"]
    assert len(asks["reference_audio_urls"]) == 1
    assert asks["reference_audio_urls"][0].rsplit("/", 1)[-1].endswith("voice-piece-01.wav")
    assert "Audio1 is the voice for this clip." in asks["prompt"]
    assert "sings" in asks["prompt"] and "speaks" in asks["prompt"]
    clip = run.clip(end)
    assert [l["name"] for l in clip["lines"]] == ["MAYA", "TASHA", "MAYA", "TASHA"]
    assert [l["says"] for l in clip["lines"]] == ["sings", "sings", "sings", "speaks"]


@needs_ffmpeg
def test_u36_a1_r_lip_1_a_piece_with_lines_and_no_audio_is_refused_before_sending(studio):
    run = studio()
    played = []

    def strip_sound(book):
        clip = book.items.get("clip-01") or {}
        if clip.get("status") == "ready" and clip.get("request") and not played:
            played.append(1)
            bad = json.loads(json.dumps(clip["request"]))
            bad["input"].pop("reference_audio_urls", None)
            book.note("clip-01", request=bad)
        return False
    run.before_beat = strip_sound
    end = run.engine()
    assert end.finished()
    assert played
    for send in run.sends("happywan/video"):       # every one that reached KIE had the sound
        assert len(send["input"]["reference_audio_urls"]) == 1
        assert "Audio1" in send["input"]["prompt"]
    # and the gate itself can say no: a request with lines and no sound is cleared
    clip = run.clip(end)
    plain = json.loads(json.dumps(clip["request"]))
    plain["input"].pop("reference_audio_urls", None)
    run.book.items["clip-01"]["request"] = plain
    run.book.items["clip-01"]["lip_sync"] = None
    run.book.items["clip-01"]["status"] = "ready"
    lipsync._silent(run.book, run.book.items["clip-01"])
    assert run.book.items["clip-01"]["request"] is None
    assert "one sound" in run.book.items["clip-01"]["error"]


@needs_ffmpeg
def test_u36_a1_r_lip_1_a_tv_drama_is_checked_and_repaired_the_same_way(studio):
    script = {"title": "The Class", "scenes": [{"heading": "INT. KITCHEN - DAY", "act": 1, "lines": [
        {"id": "L001", "speaker": "MAYA", "words": "line one is said right here", "feeling": "quiet",
         "gap_s": 0.4},
        {"id": "L002", "speaker": "TASHA", "words": "line two is said right here", "feeling": "bright",
         "gap_s": 0.4},
        {"id": "L003", "speaker": "MAYA", "words": "line three is said right here", "feeling": "quiet",
         "gap_s": 0.4}]}]}
    run = studio(name="tv", script=script, length=7.5, bad=[2])
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    clips_sent = run.sends("happywan/video")
    assert clips_sent
    for send in clips_sent:
        assert "Audio1 is the voice for this clip." in send["input"]["prompt"]
        assert 'speaks "' in send["input"]["prompt"] and ' sings "' not in send["input"]["prompt"]
        assert len(send["input"]["reference_audio_urls"]) == 1
    clip = run.clip(end)
    assert [l["says"] for l in clip["lines"]] == ["speaks", "speaks", "speaks"]
    assert [l["name"] for l in clip["lines"]] == ["MAYA", "TASHA", "MAYA"]
    repairs = [i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")]
    assert len(repairs) == 1 and repairs[0]["mouth_line"]["name"] == "TASHA"
    assert clip["mouth_lines_passed"] == 2
    assert "Video piece" in clip["note"]


@pytest.mark.skipif(not (SKILL.parent / "68-kie-audio" / "models.json").is_file(),
                    reason="skipped: the voice model list is not beside this copy")
@needs_ffmpeg
def test_u36_a1_a_piece_with_no_lines_needs_no_voice(studio):
    """A music-only piece has no mouth to check and no repair: `_lines` is empty."""
    run = studio(lines=[])
    end = run.engine()
    assert end.finished()
    clip = run.clip(end)
    assert clip["lines"] == [] and clip["inserts"] == []
    assert [i for i in end.items.values() if i["kind"] == "repair"] == []
    assert not [c for c in run.writer.calls if "MOUTH:" in json.dumps(c["body"])]


@needs_ffmpeg
def test_u36_no_vision_model_skips_the_looks_and_the_run_still_finishes(studio):
    """R-QC-4: with no vision model the mouths are not looked at, nothing is repaired, and it ends."""
    run = studio(vision={"url": "http://127.0.0.1:9/v1",
                         "models": [{"id": "text-only", "modalities": ["text"]}]})
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    clip = run.clip(end)
    assert run.sends(OH) == [] and not [i for i in end.items.values() if i["kind"] == "repair"]
    assert clip["mouth_lines_passed"] is None and clip["inserts"] == []
    marks = [l for l in run.lines_of() if l.get("event") == "eyes"]
    assert marks and marks[-1]["eyes"] == "none"
    assert not [c for c in run.writer.calls if "MOUTH:" in json.dumps(c["body"])]


# ── U36-A2  R-LIP-2: every mouth is checked ─────────────────────────────────

@needs_ffmpeg
def test_u36_a2_r_lip_2_every_line_sends_6_frames_a_second_plus_3_and_one_no_fails_it(studio):
    run = studio(bad=[1])
    end = run.engine()
    assert end.finished()
    clip = run.clip(end)
    assert len(clip["lines"]) == 4
    calls = run.writer.calls
    mouths = {}
    for call in calls:
        text = json.dumps(call["body"])
        found = re.search(r"MOUTH: ([a-z0-9-]+) line (\d+)\.", text)
        if found:
            mouths.setdefault(int(found[2]), []).append(call)
    assert sorted(mouths) == [1, 2, 3, 4]              # every mouth was checked, once
    for call in mouths[1]:
        images = [p for p in call["body"]["messages"][-1]["content"] if p.get("type") == "image_url"]
        assert len(images) == 15                        # 2.0 s: 6 x 2 + 3
    assert len([p for p in mouths[2][0]["body"]["messages"][-1]["content"]
                if p.get("type") == "image_url"]) == 10  # 1.2 s: round(6 x 1.2) + 3
    assert "Is the mouth of MAYA moving through these frames?" in json.dumps(mouths[1][0]["body"])
    # the line's own frames: 6 frames a second from 0.5 s for 2.5 s, 15 at most
    plan = eyes.mouth_plan(clip["lines"][0])
    assert (plan["start_s"], plan["frames"], plan["window_s"]) == (0.5, 15, 2.5)
    # one "no" fails the line: MAYA's other line passed, TASHA's both passed
    assert clip["mouth_lines_passed"] == 3
    notes = [l for l in run.lines_of() if l.get("item") == clip["id"] and "mouth_lines_passed" in l]
    assert notes and notes[-1]["mouth_lines_passed"] == 3
    repairs = [i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")]
    assert [r["mouth_line"]["line"] for r in repairs] == [1]
    assert clip["mouths_failed"][0]["moving"] is True and clip["mouths_failed"][0]["still"] is False


@needs_ffmpeg
def test_u36_a2_r_lip_2_a_planted_clip_where_the_wrong_character_sings_is_flagged(studio):
    """The words say TASHA sings; the checker says TASHA's mouth is still -> TASHA's line fails."""
    run = studio(bad_names=["TASHA"])
    end = run.engine()
    assert end.finished()
    clip = run.clip(end)
    assert [l["name"] for l in clip["lines"]] == ["MAYA", "TASHA", "MAYA", "TASHA"]
    checked = [c for c in run.writer.calls if "MOUTH: " in json.dumps(c["body"])]
    assert any("mouth of TASHA" in json.dumps(c["body"]) for c in checked)
    repairs = [i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")]
    assert sorted(r["mouth_line"]["line"] for r in repairs) == [2, 4]
    assert {r["mouth_line"]["name"] for r in repairs} == {"TASHA"}
    assert clip["mouth_lines_passed"] == 2
    assert clip["mouths_failed"][0]["moving"] is False


# ── U36-A3  R-LIP-3: repair only what failed, with OmniHuman 2.0 ────────────

@needs_ffmpeg
def test_u36_a3_r_lip_3_one_bad_line_is_one_omnihuman_job_and_the_join_shows_it(studio):
    run = studio(bad=[2])
    master_before = (run.folder / "sound" / "master.wav").read_bytes()
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    jobs = [s for s in run.sends(OH)]
    assert len(jobs) == 1                               # exactly one OmniHuman job
    asks = jobs[0]["input"]
    assert len(asks["image_urls"]) == 1 and isinstance(asks["image_urls"][0], str)
    assert isinstance(asks["audio_url"], str) and len(asks["prompt"]) <= 300
    maker = lipsync._maker()
    assert maker["model"] == OH and len(asks["prompt"]) <= maker["prompt"]
    repairs = [i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")]
    assert [r["id"] for r in repairs] == ["repair-clip-01-02"]
    repair = repairs[0]
    file = Path(repair["request"]["input"]["audio_url"]["file"])
    with wave.open(str(file), "rb") as w:               # OmniHuman needs 4 seconds: padded
        long = w.getnframes() / w.getframerate()
    assert long >= 4.0 and abs(long - 4.0) < 0.05
    assert repair["duration_s"] == pytest.approx(1.2, abs=0.05)   # the line itself is 1.2 s
    clip = run.clip(end)
    assert clip["inserts"] == [{"repair": "repair-clip-01-02", "start_s": 3.0,
                                "length_s": round((lipsync._frame(4.2) - lipsync._frame(3.0)) / 24, 3)}]
    # the join shows the insert on the frames of the line, and the first video before and after
    video_file = end.items["join"]["file"]
    colours = frame_colours(video_file)
    first, last = lipsync._frame(3.0), lipsync._frame(4.2)
    assert colours[first - 1] == "red" and colours[last] == "red"
    wrong = [n for n in range(first, last) if n >= len(colours) or colours[n] != "blue"]
    assert not wrong, "frames %s inside the line (frames %d-%d) are not the repaired mouth" % (
        wrong, first, last - 1)
    assert set(colours[:first]) == {"red"} and set(colours[last:]) == {"red"}
    # the master sound is never touched, and the video maker's own file is kept beside the copy
    assert (run.folder / "sound" / "master.wav").read_bytes() == master_before
    assert "working" in end.items["join"] and end.items["join"]["status"] == "done"
    assert clip["file"].endswith("with-lines.mp4") and clip["first_file"].endswith(".mp4")
    assert clip["first_file"] != clip["file"] and Path(clip["first_file"]).is_file()
    # a second turn of the engine asks nothing more of KIE and the request does not change
    plan = json.loads((run.folder / "cut-plan.json").read_text(encoding="utf-8"))
    before = json.dumps(end.items[repair["id"]]["request"], sort_keys=True)
    assert lipsync._prepare(end, clip, plan, end.items[repair["id"]]) is False
    assert json.dumps(end.items[repair["id"]]["request"], sort_keys=True) == before
    # the copy is the video's size (the size comes from the clip, never a typed number)
    joined = subprocess.run(eyes.FFPROBE + ["-v", "error", "-select_streams", "v:0", "-show_entries",
                                             "stream=width,height", "-of", "csv=p=0", video_file],
                            check=True, capture_output=True, text=True).stdout.strip()
    assert joined == "320,320"


def _exact_video(path, frames, colour):
    """A clip of exactly `frames` frames of one colour, as bytes on disk."""
    subprocess.run(eyes.FFMPEG + ["-v", "error", "-y", "-f", "lavfi", "-i",
                                  "color=c=%s:s=%dx%d:r=24" % (colour, W, H), "-frames:v", str(frames),
                                  "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                                  "-crf", "30", str(path)], check=True)
    return path


def _on_frame(second):
    """The frame a second is on, worked out with whole fractions (as test_ds_u37 counts)."""
    return math.floor(Fraction(str(second)) * 24 + Fraction(1, 2))


@needs_ffmpeg
@pytest.mark.parametrize("base,first,count,repair", [
    (120, 72, 29, 144),     # the line of the test above: 3.0-4.2 s, a long repair trimmed to it
    (120, 0, 29, 29),       # a line at the very start of the piece
    (120, 91, 29, 29),      # a line at the very end of the piece
    (120, 8, 4, 4),         # thirds of a second: 1/3 s for 1/6 s
    (120, 16, 8, 7),        # two thirds, and the repair one frame shorter than the line
    (120, 72, 29, 28),      # the repaired clip one frame shorter than the line
    (120, 10, 1, 1),        # a one-frame line
    (120, 119, 1, 1),       # a one-frame line on the last frame
])
def test_u36_a3_the_insert_covers_exactly_the_line_frames(tmp_path, monkeypatch, base, first, count, repair):
    """R-LIP-3 on frame borders: _insert puts the repair on every frame of the line and the first
    video on every other frame, whatever the repair's own length. Line times are the 3-decimal
    seconds _lines writes; the frame they mean is counted here with fractions, not lipsync._frame."""
    monkeypatch.setattr(meter.METER, "program", lambda pid: None)
    start_s, end_s = round(first / 24, 3), round((first + count) / 24, 3)
    assert (_on_frame(start_s), _on_frame(end_s)) == (first, first + count)
    clip = {"id": "clip-01", "kind": "clip", "waits_for": ["prompt-clip-01"],
            "file": str(_exact_video(tmp_path / "base.mp4", base, "red"))}
    item = {"id": "repair-clip-01-02", "kind": "repair", "clip": "clip-01",
            "file": str(_exact_video(tmp_path / "blue.mp4", repair, "blue")),
            "mouth_line": {"line": 2, "name": "TASHA", "start_s": start_s, "end_s": end_s}}
    folder = tmp_path / "run"

    class Run:
        def __init__(self):
            self.folder = folder
            self.items = {"clip-01": clip, item["id"]: item,
                          "prompt-clip-01": {"id": "prompt-clip-01", "kind": "prompt"}}

        def _write(self, rows):
            for row in rows:
                if row.get("event") == "note" and row.get("item") == "clip-01":
                    clip.update({k: v for k, v in row.items() if k not in ("event", "item")})

        def note(self, name, **facts):
            self.items[name].update(facts)

        def clock(self):
            return 0.0

    run = Run()
    lipsync._insert(run, "clip-01", {"pieces": [{"start": 0.0, "ask_s": 0.0, "end": base / 24}]})
    assert clip["file"].endswith("with-lines.mp4"), "the insert was not made: %s" % clip.get("error")
    assert clip["inserts"] == [{"repair": item["id"], "start_s": round(first / 24, 3),
                                "length_s": round(count / 24, 3)}]
    colours = frame_colours(clip["file"])
    last = first + count
    wrong = [n for n in range(base) if n >= len(colours)
             or colours[n] != ("blue" if first <= n < last else "red")]
    assert len(colours) == base, "the copy has %d frames, not %d" % (len(colours), base)
    assert not wrong, "frames %s are wrong: blue wanted on frames %d-%d, red elsewhere" % (
        wrong, first, last - 1)


@needs_ffmpeg
def test_u36_a3_two_inserts_stay_on_their_own_line_frames_in_order(tmp_path, monkeypatch):
    """Two repairs in one clip: each sits on its line's frames in order (the first short, padded
    with its own last frame; the second shorter still), and the first video is everywhere else.
    The repairs are blue and yellow so the two orders cannot be confused."""
    monkeypatch.setattr(meter.METER, "program", lambda pid: None)
    base = 120
    clip = {"id": "clip-01", "kind": "clip", "waits_for": ["prompt-clip-01"],
            "file": str(_exact_video(tmp_path / "base.mp4", base, "red"))}
    items = {}
    for rid, colour, made, first, count in (("repair-clip-01-01", "blue", 5, 10, 8),
                                            ("repair-clip-01-02", "yellow", 3, 50, 7)):
        items[rid] = {"id": rid, "kind": "repair", "clip": "clip-01",
                      "file": str(_exact_video(tmp_path / ("%s.mp4" % colour), made, colour)),
                      "mouth_line": {"line": int(rid[-2:]), "name": "TASHA",
                                     "start_s": round(first / 24, 3), "end_s": round((first + count) / 24, 3)}}
    folder = tmp_path / "run"

    class Run:
        def __init__(self):
            self.folder = folder
            self.items = {"clip-01": clip, **items,
                          "prompt-clip-01": {"id": "prompt-clip-01", "kind": "prompt"}}

        def _write(self, rows):
            for row in rows:
                if row.get("event") == "note" and row.get("item") == "clip-01":
                    clip.update({k: v for k, v in row.items() if k not in ("event", "item")})

        def note(self, name, **facts):
            self.items[name].update(facts)

        def clock(self):
            return 0.0

    lipsync._insert(Run(), "clip-01", {"pieces": [{"start": 0.0, "ask_s": 0.0, "end": base / 24}]})
    assert clip["file"].endswith("with-lines.mp4"), "the inserts were not made: %s" % clip.get("error")
    assert clip["inserts"] == [{"repair": "repair-clip-01-01", "start_s": round(10 / 24, 3),
                                "length_s": round(8 / 24, 3)},
                               {"repair": "repair-clip-01-02", "start_s": round(50 / 24, 3),
                                "length_s": round(7 / 24, 3)}]
    raw = subprocess.run(eyes.FFMPEG + ["-v", "error", "-i", clip["file"], "-vf",
                                        "crop=2:2:%d:%d,scale=1:1,format=rgb24" % (W // 2, H // 2),
                                        "-f", "rawvideo", "-"], check=True, capture_output=True).stdout

    def kind(n):
        r, g, b = raw[3 * n:3 * n + 3]
        return "blue" if b > 128 else "yellow" if g > 128 else "red"

    wrong = [n for n in range(base) if n >= len(raw) // 3 or kind(n) != (
        "blue" if 10 <= n < 18 else "yellow" if 50 <= n < 57 else "red")]
    assert len(raw) // 3 == base, "the copy has %d frames, not %d" % (len(raw) // 3, base)
    assert not wrong, "frames %s are wrong, in order: blue on 10-17, yellow on 50-56, red elsewhere" % wrong


def test_u36_a3_r_lip_3_the_insert_takes_the_video_size_and_no_720_is_typed():
    """R-LIP-3: OmniHuman makes 720P; the insert is scaled to the video's own size."""
    source = Path(lipsync.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\b720\b", source)
    stream = lipsync._stream(1, 10, (1920, 1080), "")
    assert "scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos," in stream
    assert "crop=w=1920:h=1080" in stream and "format=yuv420p" in stream
    assert "settb=1/24,setpts=N" in stream      # frames by number, not by a timebase's seconds
    # the join is by frame count (trim start_frame/end_frame, then concat in order), never by
    # matching two inputs up on their timestamps: that is what an older FFmpeg got wrong
    insert = source[source.index("def _insert"):]
    assert "trim=start_frame=" in insert and "concat=n=" in insert and "overlay" not in insert
    small = lipsync._stream(1, 10, (320, 240), "")
    assert "scale=320:240:force_original_aspect_ratio=increase" in small
    # the maker's own numbers come from the model list, never typed in
    maker = lipsync._maker()
    assert maker["model"] == OH and maker["prompt"] == 300
    assert maker["seconds"] == [4.0, 300.0]
    assert maker["pixels"] == [300.0, 6000.0]
    assert maker["shape"] == [0.4, 2.5] and maker["price"] == 14.0


def test_u36_a3_the_repair_is_sent_as_an_omnihuman_job():
    maker = lipsync._maker()
    assert maker["model"] == OH
    assert set(maker["fields"]) >= {"image_urls", "audio_url", "prompt"}
    assert lipsync._takes(maker, Path(__file__)) is False       # not a picture


@needs_ffmpeg
def test_u36_a3_a_repair_that_fails_every_step_leaves_the_first_video_and_finishes(studio):
    run = studio(bad=[2])
    run.kie.on('"model": "%s"' % OH, fail=True)
    run.kie.rules.insert(0, run.kie.rules.pop())
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    clip = run.clip(end)
    assert clip["inserts"] == [] and Path(clip["file"]).name != "with-lines.mp4"
    assert "first video stays" in json.dumps([i.get("operator_note") for i in end.items.values()])
    assert len([s for s in run.sends(OH)]) == 6             # ladder: 3 same, face, then two halves
    assert "lip sync repairs could not be put" not in json.dumps(clip)


@needs_ffmpeg
@pytest.mark.parametrize("reply, sent", [(None, 0), ("Yes", 1), ("No", 0)])
def test_u36_a3_a_limit_and_an_unknown_price_is_a_question_and_nothing_is_sent(
        studio, monkeypatch, reply, sent):
    run = studio(bad=[2], spend_limit_usd=50.0)
    known = lipsync._maker()
    monkeypatch.setattr(lipsync, "_maker", lambda: dict(known, price=None))
    run.clock.start = run.clock.now

    def ten():
        return run.clock.now >= run.clock.start + 600

    end = run.engine(dead=ten)
    cards = [d for d in end.decisions.values() if d.get("kind") == "money"]
    assert cards and cards[0]["status"] == "open" and run.sends(OH) == []
    assert end.items["repair-clip-01-02"]["status"] == "ready"
    if reply is None:
        return
    run.replies = {cards[0]["id"]: reply}
    run.clock.start = run.clock.now
    end = run.engine(dead=ten)
    if reply == "Yes":
        assert len(run.sends(OH)) == sent and end.finished()
    else:
        assert sent == 0 and run.sends(OH) == []       # a No to the price: the first video stays


# ── U36-A4  R-LIP-4: when most of a piece fails ─────────────────────────────

@needs_ffmpeg
def test_u36_a4_r_lip_4_3_of_4_bad_is_remade_once_then_repaired(studio):
    run = studio(bad=[1, 2, 3])
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    clips_sent = run.sends("happywan/video")
    assert len(clips_sent) == 2                        # the first take and one remake
    assert len([s for s in run.sends(OH)]) == 3
    assert clips_sent[1]["at"] < min(s["at"] for s in run.sends(OH))     # remake before repairs
    assert clips_sent[0]["input"]["prompt"] != clips_sent[1]["input"]["prompt"]
    assert "Audio1 is the voice for this clip." in clips_sent[1]["input"]["prompt"]
    clip = run.clip(end)
    assert "remake-1" in clip["id"] and clip["remade_for"] == "clip-01"
    assert sorted(i["mouth_line"]["line"] for i in end.items.values()
                  if i["kind"] == "repair" and not i.get("unused")) == [1, 2, 3]
    assert clip["inserts"] and len(clip["inserts"]) == 3
    rewrites = [l for l in run.lines_of() if l.get("event") == "add" for i in l.get("items") or ()
                if str(i.get("id", "")).startswith("rewrite-clip-01-remake")]
    assert rewrites, "the remake went through the ladder's rewrite"


@needs_ffmpeg
def test_u36_a4_r_lip_4_3_of_4_bad_once_then_good_needs_no_insert(studio):
    run = studio()
    for n in (1, 2, 3):                                     # bad on the first take only
        run.writer.on(" line %d." % n, text=BAD_STILL, times=1)
        run.writer.rules.insert(0, run.writer.rules.pop())
    end = run.engine()
    assert end.finished()
    assert len(run.sends("happywan/video")) == 2
    assert run.sends(OH) == []
    clip = run.clip(end)
    assert clip["inserts"] == [] and clip["mouth_lines_passed"] == 4


@needs_ffmpeg
def test_u36_a4_r_lip_4_1_of_4_bad_gets_one_insert_and_no_remake(studio):
    run = studio(bad=[2])
    end = run.engine()
    assert end.finished()
    assert len(run.sends("happywan/video")) == 1
    assert len(run.sends(OH)) == 1
    assert not [i for i in end.items if i.startswith("rewrite-")]
    clip = run.clip(end)
    assert clip["id"].startswith("clip-01") and "remake" not in clip["id"]
    assert len(clip["inserts"]) == 1


@needs_ffmpeg
def test_u36_a4_r_lip_4_a_piece_that_always_fails_still_ends_with_inserts(studio):
    run = studio(bad=[1, 2, 3, 4])
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    assert len(run.sends("happywan/video")) == 2        # remade once, and never again
    assert len(run.sends(OH)) == 4
    clip = run.clip(end)
    assert len(clip["inserts"]) == 4 and end.items["join"]["status"] == "done"
    assert Path(end.items["join"]["file"]).is_file()


# ── U36-A5  R-LIP-5: the cheaper road ───────────────────────────────────────

@needs_ffmpeg
def test_u36_a5_r_lip_5_the_cheaper_road_plans_an_omnihuman_job_for_each_close_up_line(studio):
    run = studio(name="h3", quality="lower-cost", longest_clip_s=15, length=12, close_up=(1, 3))
    seen = {}

    def before_sent(book):
        if any(i["kind"] == "clip" and i.get("lines") is not None for i in book.items.values()) and (
                "planned" not in seen):
            seen["planned"] = sorted(i["id"] for i in book.items.values()
                                     if i["kind"] == "repair" and not i.get("unused"))
        return False
    run.before_beat = before_sent
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    assert seen.get("planned") == ["repair-clip-01-01", "repair-clip-01-03"]   # before any mouth failed
    assert len([s for s in run.sends("minimax-h3/reference-to-video")]) == 1
    jobs = run.sends(OH)
    assert len(jobs) == 2                                # one job for each close-up line, none for the rest
    repairs = [i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")]
    assert sorted(r["mouth_line"]["line"] for r in repairs) == [1, 3]
    assert all(r["request"]["model"] == OH for r in repairs)
    clip = run.clip(end)
    assert len(clip["inserts"]) == 2
    assert [l["close_up"] for l in clip["lines"]] == [True, False, True, False]


def test_u36_a5_an_own_plan_goes_the_cheaper_road_unless_its_entry_takes_sound(monkeypatch, tmp_path):
    doc = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    row = next(m for m in doc["models"] if m["canonical_model_id"] == "agnes-video-3.0-preview")
    run = SimpleNamespace(order={"video_model": row["canonical_model_id"], "quality": "own-plan"})

    def with_audio(value):
        row["max_reference_audios"] = value
        path = tmp_path / ("video-%s.json" % value)
        path.write_text(json.dumps(doc), encoding="utf-8")
        monkeypatch.setitem(ladder.LISTS, "video", path)
        return lipsync._cheaper(run)

    assert with_audio(0) is True and with_audio(1) is False
    assert with_audio(None) is True
    for quality in ("best", "ultra"):
        assert lipsync._cheaper(SimpleNamespace(order={"quality": quality})) is False
    assert lipsync._cheaper(SimpleNamespace(order={"quality": "lower-cost"})) is True


# ── U36-A6  R-LIP-6: the default is set, not tested for ─────────────────────

@needs_ffmpeg
def test_u36_a6_r_lip_6_a_fresh_best_plan_has_no_omnihuman_and_one_bad_line_adds_one(studio):
    clean = studio(name="clean")
    seen = {}

    def before_sent(book):
        if any(i["kind"] == "clip" and i.get("lines") is not None for i in book.items.values()) and (
                "planned" not in seen):
            seen["planned"] = [i["id"] for i in book.items.values() if i["kind"] == "repair"]
        return False
    clean.before_beat = before_sent
    end = clean.engine()
    assert end.finished()
    assert seen["planned"] == [] and clean.sends(OH) == []
    assert [i for i in end.items.values() if i["kind"] == "repair"] == []
    assert clean.clip(end)["mouth_lines_passed"] == 4

    bad = studio(name="bad", bad=[3])
    end2 = bad.engine()
    assert end2.finished()
    assert len(bad.sends(OH)) == 1
    assert [i["id"] for i in end2.items.values() if i["kind"] == "repair" and not i.get("unused")] == [
        "repair-clip-01-03"]


def test_u36_a6_the_take_with_more_passed_lines_is_kept(tmp_path, monkeypatch):
    """R-VID-6 with R-LIP-6: with two takes only the take with more mouth lines passed is repaired."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    lines = [dict(one, close_up=False) for one in LINES]
    folder = tmp_path / "run"
    run = ledger.start(folder, {"vision": None}, [
        {"id": "clip-01", "kind": "clip", "note": "Video piece 1", "waits_for": []},
        {"id": "clip-01-take-2", "kind": "clip", "note": "Video piece 1", "waits_for": []},
        {"id": "join", "kind": "join", "counted": False, "note": "The finished video",
         "waits_for": ["clip-01", "clip-01-take-2"]}], time.time)
    for name, passed, landed in (("clip-01", 3, 10.0), ("clip-01-take-2", 2, 5.0)):
        run.note(name, file="made/%s/a.mp4" % name, lines=lines, reference_pictures=[],
                 landed_at=landed, mouths_in="x", mouth_lines_passed=passed, mouths_failed=[])
    run._write([{"event": "add", "items": [dict(run.items[n], status="done", inserted=None)
                                           for n in ("clip-01", "clip-01-take-2")]}])
    kept = lipsync._choose(run, [run.items["clip-01"], run.items["clip-01-take-2"]])
    assert [c["id"] for c in kept] == ["clip-01"]


def test_u36_a6_an_ultra_take_is_not_on_the_cheaper_road():
    for quality in ("best", "ultra"):
        run = SimpleNamespace(order={"quality": quality})
        assert lipsync._planned(run, {"lines": [{"close_up": True}]}) == []
    h3 = SimpleNamespace(order={"quality": "lower-cost"})
    assert lipsync._planned(h3, {"lines": [{"close_up": True}, {"close_up": False}]}) == [1]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-rs"]))
