#!/usr/bin/env python3
"""U49: the quick test (scripts/core/engine/quick_test.py).

U49-A1  R-VID-8  the switch under question 14 makes the start of the real video first, at the size and
                 pieces of its road (the table), cut at the last gap at or before 15 or 30 seconds; the
                 price is shown first; the test is joined, checked and shown with one question; nothing
                 at full size is sent before a Yes; on Yes the full video is made at full size and the
                 test clip is not reused; the test's cost counts against the spending limit
U49-A2  T04-21   with the switch on the test is made and shown, and nothing at full size is sent before
                 a yes; "Stop here" ends the run with no more spend; "Change something" reopens the plan
                 screen

Every run is the real engine on a clean install: a fresh scratch folder with the skill, the model lists
and Skill 74 copied from the branch under test, a scratch home and no old run folders. Clips come from
the fake KIE, words from the fake writer, both on this computer: no network, no key, no spend. Real
FFmpeg cuts the sound and joins the test and the full video. Pictures, songs and looks at the clips are
other units' work: a small stand-in lands them. Time is a planted clock that moves only when no call is
open.

What this cannot prove: that a real maker takes these requests or looks like this; that a real
browser plays the test video (the page check and test_ds_u21.py drive the shipped page code over
the shipped service with a video shim, and the chat carries the file too); that a real studio page
accepted the needs_you post over the network (a local server takes it here, and the page's own code
opens the plan).

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u49.py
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
import copy
import hashlib
import http.server
import itertools
import json
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = ("66-kie-image", "67-kie-video", "68-kie-audio")
GB = 1024 ** 3
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node is not on this computer")
RATE = 1000
H3 = "minimax-h3/reference-to-video"
STANDARD = "happywan/video"
PRIME = "happywan/video-prime"

#: The turns of one beat, in the engine's own order (by file name).
PARTS = ("clips", "cut_plan", "decisions", "join", "ladder", "meter", "pauses", "quick_test",
         "reference_planner", "sender", "story", "video_generic", "video_h3", "video_happywan",
         "writers")

STORY = """## STORY
1. MAYA counts every dollar in the KITCHEN before dawn.
2. TASHA walks into the KITCHEN with a box and asks MAYA to teach the class.
3. MAYA hands the COOKIE KIT to TASHA.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face, freckles
Hair: dark braids tied back with a red scarf
Build: short and strong
Voice: low, warm and steady
Outfits:
- denim apron over a cream sweater

### TASHA
Age: 41
Face: olive skin, sharp cheekbones
Hair: short black curls
Build: tall and slim
Voice: bright and quick
Outfits:
- mustard cardigan and black trousers

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter

## KEY PROPS
### RED APRON
What it is: a worn denim apron with a pocket full of wooden spoons

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin of cookie cutters; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera, hopeful mood.
"""
ORDER = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 1, "products": 1, "see": [],
         "quality": "best"}
SWITCH = {"on": True, "seconds": 30}

#: An own plan whose entry is whole. Not one of its numbers is one the code could have by itself.
PLAN = "fake-plan/video-1"
PAGE = "https://example.com/fake-plan"
FACTS = ("model_id", "longest_clip", "sizes", "prompt_limit", "picture_inputs", "sound_inputs",
         "price_or_plan_rule")
ENTRY = {"provider": "kie", "display_name": "Fake Plan Video", "canonical_model_id": PLAN,
         "modality": "video", "auth_env": "FAKE_PLAN_KEY", "duration_window_seconds": [4, 10],
         "resolutions": ["576P", "720P"], "vendor_hard_cap_chars": 3000, "max_reference_images": 5,
         "max_reference_audios": 0, "native_audio": True, "own_plan": True, "active": True,
         "pricing": {"usd_per_second": {"720P": 0.03}, "source_url": PAGE},
         "sources": dict.fromkeys(FACTS, PAGE)}
KEY = {"FAKE_PLAN_KEY": "there"}

FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 25


# ── a clean install ─────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u49-clean-install") / "skills"
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    for name in (SKILL.name, "74-kie-live-adapter"):
        shutil.copytree(SKILLS / name, skills / name, ignore=junk)
    for name in LISTS:
        (skills / name).mkdir()
        shutil.copy(SKILLS / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (SKILLS / "shared-utils").iterdir():
        if path.suffix in (".py", ".sh"):
            shutil.copy(path, skills / "shared-utils")
    sys.path[:0] = [str(skills / SKILL.name / "scripts" / "core"), str(skills / "shared-utils")]
    from choice_card.intake_card import channel_send, delivery_outbox
    from intake_preflight import factory
    from engine import (cut_plan, decisions, eyes, join, ladder, ledger, meter, pauses, planner,
                        quick_test, reference_planner, sender, song, story, timings, tv_drama,
                        video_generic, video_h3, video_happywan, writers)
    from engine.testing.fake_kie import FakeClock, FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(quick_test.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(
        skills=skills, skill=skills / SKILL.name, card=channel_send, outbox=delivery_outbox,
        factory=factory, cut_plan=cut_plan, decisions=decisions, eyes=eyes, join=join, ladder=ladder,
        ledger=ledger, meter=meter, pauses=pauses, planner=planner, quick=quick_test,
        refs=reference_planner, sender=sender, song=song, story=story, timings=timings,
        tv=tv_drama, generic=video_generic, h3=video_h3, happy=video_happywan, writers=writers,
        FakeClock=FakeClock, FakeKie=FakeKie, FakeWriter=FakeWriter, workers=ledger._workers)


def with_entry(install, folder, monkeypatch, entry=ENTRY, **facts):
    """This install's list of video makers with one more entry in it, put where the engine reads it."""
    doc = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))
    if entry:
        doc["models"].append(dict(copy.deepcopy(entry), **facts))
    path = folder / ("video-list-%d.json" % len(list(folder.glob("video-list-*.json"))))
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(install.ladder.LISTS, "video", path)
    return path


def rate_of(install, model=STANDARD, size="480P"):
    """The dollars a second the model list gives this maker at this size (None when unpriced)."""
    row = install.ladder._row(install.ladder._catalogs(), "video", model) or {}
    return ((row.get("pricing") or {}).get("usd_per_second") or {}).get(size)


# ── sounds, words and a clip made here ──────────────────────────────────────

def sung(length, *gaps, wide=0.5, word=0.5, delivery="sung"):
    """words.json of a song with quiet gaps (wide total, centred on each moment) and a line between."""
    edges = [0.0] + [at + side * wide / 2 for at in gaps for side in (-1, 1)] + [float(length)]
    words, lines = [], []
    for n, (start, end) in enumerate(zip(edges[::2], edges[1::2]), 1):
        count = max(1, round((end - start) / word))
        times = [round(start + k * (end - start) / count, 3) for k in range(count + 1)]
        mine = [{"word": "la", "start": a, "end": b, "line": n} for a, b in zip(times, times[1:])]
        lines.append({"line": n, "speaker": "MAYA", "delivery": delivery, "text": "la " * count,
                      "start": mine[0]["start"], "end": mine[-1]["end"], "words": mine})
        words += mine
    return {"words": words, "lines": lines}


def drama(install, length, *gaps):
    """words.json as tv_drama.words_document writes it, with the same quiet gaps."""
    edges = [0.0] + [at + side * 0.25 for at in gaps for side in (-1, 1)] + [float(length)]
    return install.tv.words_document({"placements": [
        dict(line=n, scene=1, act=1, speaker="MAYA" if n % 2 else "TASHA", feeling="quiet",
             gap_s=0.5, words="Line %d is spoken right here in the kitchen now" % n, start=a, end=b)
        for n, (a, b) in enumerate(zip(edges[::2], edges[1::2]), 1)]})


def write_sound(folder, length, timed, tv=False):
    sound = folder / "sound"
    sound.mkdir(exist_ok=True)
    (sound / "words.json").write_text(json.dumps(timed), encoding="utf-8")
    for file, level in (("master.wav", 7), ("voice-track.wav" if tv else "voice.wav", -7)):
        with wave.open(str(sound / file), "wb") as f:
            f.setparams((1, 2, RATE, 0, "NONE", None))
            f.writeframes(level.to_bytes(2, "little", signed=True) * round(length * RATE))


def clip_file(path):
    """A tiny real clip: video and sound, so FFmpeg joins it."""
    if not path.is_file():
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=olive:s=64x64:r=24:d=1", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=1", "-shortest", "-t", "1",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast",
                        "-c:a", "aac", str(path)], check=True, capture_output=True)
    return path.read_bytes()


# ── the engine on a clean install, with every call on this computer ─────────

class Killed(BaseException):
    """The engine died here."""


class Clock:
    """A planted clock. Time stands still while a call is open, and the engine's own rest moves it."""

    def __init__(self, install):
        self.at, self.others = install.FakeClock(), set(threading.enumerate())
        self.time, self.nap, self.start = self.at.time, self.at.sleep, None
        self.calls, self.killed = (lambda: 0), (lambda: False)

    def sleep(self, seconds):
        until = time.monotonic() + 90
        while self.calls():
            assert time.monotonic() < until, "a call never came back"
            time.sleep(0.0005)
        if self.killed():
            raise Killed
        while set(threading.enumerate()) - self.others:
            assert time.monotonic() < until, "a thread never came back"
            time.sleep(0.0005)
        if self.killed():
            raise Killed
        self.at.sleep(seconds)
        assert self.time() - self.start < 2400, "the run never came to rest"


class Studio:
    """Whole runs on the real engine."""

    def __init__(self, install, tmp, monkeypatch, kie, writer, clock):
        self.at, self.tmp, self.patch, self.kie, self.writer, self.clock = (
            install, tmp, monkeypatch, kie, writer, clock)
        writer.words = self.words
        self.clip = clip_file(tmp / "tiny-clip.mp4")
        kie.on("", data=self.clip, ext=".mp4")

    def run(self, name="run", length=60, gaps=(), tv=False, **order):
        a = self.at
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        facts = dict(ORDER, length_s=length, writer=road, **order)
        if tv:
            facts = dict(facts, video="tv", music=False, see=[])
        folder = self.tmp / "openclaw" / "drama-runs" / name
        run = a.planner.plan(folder, facts, self.clock.time)
        if not tv:
            run.decision("song-choice", status="answered", answer="Song 1")
        timed = drama(a, length, *gaps) if tv else sung(length, *gaps)
        write_sound(folder, length, timed, tv)
        return folder

    def engine(self, folder, front=(), dead=lambda: False):
        """Work the run until nothing moves by itself; gives back the run read from the disk."""
        a = self.at
        found = {w.__module__.split(".")[-1]: w for w in a.workers()}
        assert [n for n in PARTS if n not in found] == [], sorted(found)
        door, pausing = a.sender.Sender(sleep=self.clock.nap), a.pauses.Pauses()
        parts = [door.work if n == "sender" else pausing.work if n == "pauses" else found[n]
                 for n in sorted(PARTS)]
        turns = []                                         # the beats since the clock last moved

        def goes_on(run):
            turns[:] = [t for t in turns if t == self.clock.time()] + [self.clock.time()]
            assert len(turns) < 4000, "something changes in every beat, so the engine never rests"
            return False

        self.patch.setattr(a.ledger, "_workers", lambda: [goes_on, *front, rest, *parts])
        self.clock.calls = lambda: len(door.busy) + pausing.looking
        self.clock.killed = dead
        self.clock.start = self.clock.time()
        try:
            told = a.ledger.engine(clock=self.clock.time, sleep=self.clock.sleep)
        except Killed:
            until = time.monotonic() + 60
            while self.clock.calls() or (set(threading.enumerate()) - self.clock.others):
                assert time.monotonic() < until, "a call never came back after the kill"
                time.sleep(0.0005)
            told = {}
        else:
            assert "error" not in (told.get(str(folder)) or {}), told.get(str(folder))
        finally:
            self.clock.killed = lambda: False
        return a.ledger.Ledger(folder, self.clock.time)

    def words(self, body):
        """The fake writer does what its brief says; the fake checker says yes."""
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        if head.startswith("WRITE bible"):
            return STORY
        if head.startswith("WRITE reference-plan"):
            return "no extra pictures"
        if head.startswith("WRITE prompt-pictures-"):
            given = said.split("The pictures:")[1] if "The pictures:" in said else ""
            return "\n".join(re.findall(r"(?m)^([a-z]+-\d+\S*): ", given)) or "face-01"
        if head.startswith("WRITE prompt-clip-"):
            return written(said.split("Guidance:")[0])
        return "Fake words for: %s" % head


def written(brief):
    """A clip prompt that follows its brief, and is as short as it may be."""
    said = [found[1] for found in (
        re.search(r"in the beats:\n(.*)", brief), re.search(r"word for word:\n(Audio1.*)", brief))
        if found]
    said += re.findall(r"(?m)^[\d.]+-[\d.]+ s: .*$", brief)
    text = "\n".join(said + ["Camera and look: slow push in, warm amber light."])
    least = int(re.search(r"whole prompt is (\d+)", brief)[1])
    return (text + (" " + FILLER)[:max(0, least + 40 - len(text))].rstrip() + ". ...")[:least + 60]


def rest(run):
    """The stand-in for the units that make the pictures, the songs, the looks at the clips and the
    voice track (a TV drama's script work still comes from the fake writer)."""
    for name, item in list(run.items.items()):
        target = run.items.get(item.get("checks")) or {}
        if (item["status"] != "ready" or item["kind"] in ("clip", "join", "quick-test")
                or target.get("kind") == "text" or name in ("library", "cut-plan")
                or name.startswith("sound-piece-")):
            continue
        file = run.folder / "made" / (name + ".png")
        if name == "voice-track":
            file = run.folder / "sound" / "voice-track.wav"
        file.parent.mkdir(parents=True, exist_ok=True)
        if not file.exists():
            file.write_bytes(name.encode())
        run.land(name, file=file, job={"task_id": "job-" + name})
    return False


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    a, clock = install, Clock(install)
    with a.FakeKie(clock.time) as kie, a.FakeWriter(clock.time) as writer:
        kie.credits = 10 ** 6
        (tmp_path / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
                "DSAF_GOVERNOR_DIR": tmp_path / "counter", "KIE_LIVE_CACHE_DIR": tmp_path / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
                "KIE_LIVE_MIN_SPACING": "0"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(a.ledger, "BEAT_S", 1.0)
        monkeypatch.setattr(a.pauses, "SLEEP", clock.nap)
        monkeypatch.setattr(a.ladder, "SLEEP", clock.nap)
        monkeypatch.setattr(a.decisions, "FACES", {})
        monkeypatch.setattr(a.decisions, "AWAKE_S", 0)
        monkeypatch.setattr(a.decisions, "_calls", {})
        monkeypatch.setattr(a.meter, "METER", a.meter.Meter(
            memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
            disk=lambda folder: 10 ** 12))
        a.writers._POOLS.clear()
        clock.others = set(threading.enumerate())
        yield Studio(a, tmp_path, monkeypatch, kie, writer, clock)


# ── reading a run back ──────────────────────────────────────────────────────

def lines_of(run):
    return [json.loads(line) for line in (run.folder / "ledger.jsonl").read_text(
        encoding="utf-8").splitlines()]


def qtest_lines(run, step=None):
    return [line for line in lines_of(run) if line.get("event") == "quick-test"
            and (step is None or line.get("step") == step)]


def made_sends(studio):
    """Every job the fake KIE accepted (a createTask that came back yes)."""
    return [s for s in studio.kie.sends if s.get("code") == 200]


def clip_sends(sends):
    return [s for s in sends if "duration" in (s.get("input") or {})]


def card(run):
    return run.decisions.get("quick-test")


def shown_video(run):
    rec = card(run) or {}
    return next((s["file"] for s in rec.get("show") or () if s.get("file")), None)


def plan_of(run):
    return json.loads((run.folder / "quick-test" / "cuts.json").read_text(encoding="utf-8"))


def run_choices(run):
    return sys.modules["engine.decisions"].labels(card(run))


def request_problems(sends, model, size, longest, most_pieces, seconds):
    """Every way these clip requests break R-VID-8 for one road ([] = none)."""
    bad = []
    if not 1 <= len(sends) <= most_pieces:
        bad.append("the number of requests")
    for send in sends:
        asks = send.get("input") or {}
        if send.get("model") != model:
            bad.append("the model")
        if asks.get("resolution") != size:
            bad.append("the size")
        dur = asks.get("duration")
        if not isinstance(dur, int) or not 1 <= dur <= min(longest, seconds):
            bad.append("the length")
    return bad


def test_request_problems_go_red_on_planted_mistakes():
    good = [{"model": STANDARD, "input": {"resolution": "480P", "duration": 30}}]
    assert request_problems(good, STANDARD, "480P", 45, 1, 30) == []
    assert "model" in " ".join(request_problems(
        [dict(good[0], model=PRIME)], STANDARD, "480P", 45, 1, 30))
    assert "size" in " ".join(request_problems(
        [{"model": STANDARD, "input": {"resolution": "720P", "duration": 30}}],
        STANDARD, "480P", 45, 1, 30))
    assert "length" in " ".join(request_problems(
        [{"model": STANDARD, "input": {"resolution": "480P", "duration": 31}}],
        STANDARD, "480P", 45, 1, 30))
    assert "number" in " ".join(request_problems(good * 2, STANDARD, "480P", 45, 1, 30))
    assert "number" in " ".join(request_problems([], STANDARD, "480P", 45, 1, 30))


def turn_places(folder, places):
    a = sys.modules["engine.decisions"]
    saved, book = dict(a.FACES), sys.modules["engine.ledger"].Ledger(folder)
    a.FACES.clear()
    a.FACES.update(places)
    try:
        for _ in range(2):
            a.work(book)
            for call in list(a._calls.values()):
                if "thread" in call:
                    call["thread"].join(60)
        a.work(book)
    finally:
        a.FACES.clear()
        a.FACES.update(saved)
    return sys.modules["engine.ledger"].Ledger(folder)


def stop_at_card(folder, name):
    """Stops the engine on its next rest while this question is open (a held piece keeps it awake)."""
    def dead():
        book = sys.modules["engine.ledger"].Ledger(folder)
        return any(d.get("id") == name and d.get("status") == "open" for d in book.decisions.values())
    return dead


# ── U49-A1  R-VID-8: the table, price, join, Yes, Stop here, limit, TV ──────

def test_u49_a1_r_vid_8_best_30_is_one_request_at_480p_and_the_price_is_shown_first(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    rate = rate_of(studio.at)
    assert rate and len(sends) == 1, (sends, card(run), qtest_lines(run))
    assert request_problems(sends, STANDARD, "480P", 45, 1, 30) == []
    assert sends[0]["input"]["duration"] == 30                 # end 29.4 s, asked as 30

    # the price, from the model list, written before any request existed
    price, = qtest_lines(run, "plan")
    assert (price["price_usd"], price["rate_usd"], price["ask_s"], price["size"]) == (
        round(rate * 30, 6), rate, [30], "480P")
    ledger_lines = lines_of(run)
    at_price = next(n for n, line in enumerate(ledger_lines)
                    if line.get("event") == "quick-test" and line.get("step") == "plan")
    at_clip = next(n for n, line in enumerate(ledger_lines) if line.get("item") == "clip-01-test")
    assert at_price < at_clip
    stage = run.items["quick-test-stage"]
    assert (stage["phase"], stage["price_usd"], stage["rate_usd"], stage["seconds"]) == (
        "testing", round(rate * 30, 6), rate, 30)

    # the test's cut plan: the start of the real video, ending in the last gap at or before 30 s
    plan = plan_of(run)
    assert plan["length_s"] == 29.4 and len(plan["pieces"]) == 1
    assert (plan["pieces"][0]["start"], plan["pieces"][0]["ask_s"]) == (0.0, 30)
    assert Path(run.items["cut-plan"]["file"]) == folder / "quick-test" / "cuts.json"

    # joined and checked
    joined = run.items["quick-test-join"]
    assert joined["status"] == "done" and Path(joined["file"]).is_file(), (
        joined["status"], joined.get("error"), joined.get("again_at"))
    assert abs(joined["length_s"] - 29.4) <= 1 / 24 + 1e-6
    assert run.items["clip-01-test"]["status"] == "done"
    assert run.items["check-clip-01-test"]["status"] == "done"
    assert run.items["check-prompt-clip-test-01"]["status"] == "done"

    # the one question, with the joined test on it
    rec = card(run)
    assert rec["status"] == "open" and rec["kind"] == "quick-test"
    assert rec["ask"] == "Here is your quick test. Make the full video?"
    assert run_choices(run) == ["Yes (recommended)", "Change something", "Stop here"]
    assert rec["recommended"] == "Yes" and rec["step"] is None
    assert rec["show"] == [{"label": "Your quick test", "file": joined["file"]}]
    assert rec["options"][0].get("note") is None

    # nothing at full size was cut, asked or sent
    for name in ("clip-01", "clip-02"):
        item = run.items[name]
        assert item["status"] == "todo" and not item.get("request") and not item.get("jobs")
        assert "quick-test-hold" in run.items["prompt-clip-" + name[-2:]]["waits_for"]
    assert "quick-test-hold" in run.items["sound-piece-01"]["waits_for"]
    assert "quick-test-hold" in run.items["prompt-pictures-01"]["waits_for"]


def test_u49_a1_r_vid_8_yes_makes_the_full_video_at_full_size_and_reuses_no_test_clip(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    test_video = shown_video(run)
    test_clip = run.items["clip-01-test"]["file"]
    assert test_video == run.items["quick-test-join"]["file"]
    before = len(clip_sends(made_sends(studio)))
    assert before == 1

    told = sys.modules["engine.decisions"].answer(folder, "quick-test", "yes", "Telegram")
    assert told["saved"] and told["say"] == "Thank you. Answered: Yes."

    run = studio.engine(folder)
    assert run.finished(), [(i["id"], i["status"], i.get("error")) for i in run.items.values()
                            if i["status"] != "done"]
    sends = clip_sends(made_sends(studio))
    test_part, full = sends[:before], sends[before:]
    assert request_problems(test_part, STANDARD, "480P", 45, 1, 30) == []
    assert len(full) == 2 and request_problems(full, STANDARD, "480P", 45, 2, 60) == []
    assert sorted(s["input"]["duration"] for s in full) == [15, 45]
    assert {s["input"]["prompt"] for s in full}.isdisjoint({test_part[0]["input"]["prompt"]})

    # the full video is joined from the full clips only, never the test clip
    joined = run.items["join"]
    assert joined["status"] == "done" and Path(joined["file"]).is_file()
    assert joined["file"] != test_video
    assert abs(joined["length_s"] - 60) <= 1 / 24 + 1e-6
    receipt = (folder / "made" / "join" / "working.json").read_text(encoding="utf-8")
    for name in ("clip-01", "clip-02"):
        assert run.items[name]["file"] != test_clip
        assert run.items[name]["file"] in receipt
    assert "clip-01-test" not in receipt and "quick-test" not in receipt
    assert run.items["quick-test-stage"]["phase"] == "full"
    yes, = qtest_lines(run, "yes")
    assert yes["full_pieces"] == 2


def test_u49_a1_r_vid_8_fifteen_seconds_on_best_is_one_request_of_15s_or_less(studio):
    folder = studio.run(gaps=(14.4, 45), quick_test={"on": True, "seconds": 15})
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 1 and request_problems(sends, STANDARD, "480P", 45, 1, 15) == []
    assert sends[0]["input"]["duration"] == 15
    plan = plan_of(run)
    assert plan["length_s"] == 14.4 and len(plan["pieces"]) == 1
    assert abs(run.items["quick-test-join"]["length_s"] - 14.4) <= 1 / 24 + 1e-6


@pytest.mark.parametrize("seconds, gaps, want, dur, end", [
    (15, (14.4, 45), 1, [15], 14.4),
    (30, (14.4, 29.4, 45), 2, [15, 15], 29.4),
])
def test_u49_a1_r_vid_8_lower_cost_makes_one_or_two_requests_of_15s_at_768p(
        studio, seconds, gaps, want, dur, end):
    folder = studio.run(gaps=gaps, quality="lower-cost", longest_clip_s=15,
                        quick_test={"on": True, "seconds": seconds})
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == want, sends
    assert request_problems(sends, H3, "768P", 15, 2, seconds) == []
    assert sorted(s["input"]["duration"] for s in sends) == sorted(dur)
    assert len(plan_of(run)["pieces"]) == want
    assert abs(run.items["quick-test-join"]["length_s"] - end) <= 1 / 24 + 1e-6


@pytest.mark.parametrize("seconds, gaps, want, expected, end", [
    (15, (5, 14.4), 2, [5, 10], 14.4),
    (30, (10, 20, 29.4), 3, [10, 10, 10], 29.4),
])
def test_u49_a1_r_vid_8_own_plan_makes_two_or_three_requests_of_its_longest_clip(
        studio, seconds, gaps, want, expected, end):
    with_entry(studio.at, studio.tmp, studio.patch)
    facts = studio.at.generic.order_facts("own-plan", env=KEY)
    assert (facts["video_model"], facts["longest_clip_s"]) == (PLAN, 10)
    folder = studio.run(gaps=gaps, quick_test={"on": True, "seconds": seconds}, **facts)
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    smallest = min(ENTRY["resolutions"], key=lambda w: int(re.search(r"(\d+)", w)[1]))
    assert len(sends) == want, sends
    assert request_problems(sends, PLAN, smallest, 10, 3, seconds) == []
    assert sorted(s["input"]["duration"] for s in sends) == sorted(expected)
    assert len(plan_of(run)["pieces"]) == want
    assert run.items["quick-test-stage"]["size"] == smallest
    assert abs(run.items["quick-test-join"]["length_s"] - end) <= 1 / 24 + 1e-6


def test_u49_a1_r_vid_8_ultra_tests_on_standard_happywan_at_480p_and_says_so(studio):
    modes = json.loads((studio.at.skill / "references" / "quality-modes-legacy.json").read_text())
    note = modes["ultra"]["quick_test"]["note"]
    folder = studio.run(gaps=(29.4, 45), quality="ultra", quality_card_version=2, video_model=PRIME, resolution="4K",
                        quick_test=SWITCH)
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 1 and sends[0]["model"] == STANDARD
    assert request_problems(sends, STANDARD, "480P", 45, 1, 30) == []
    assert card(run)["options"][0] == {"label": "Yes", "note": note}
    assert card(run)["options"][1:] == [{"label": "Change something"}, {"label": "Stop here"}]
    words = sys.modules["engine.decisions"].words(card(run))
    assert "Yes: " + note in words


def test_u49_a1_r_vid_8_a_tv_drama_uses_its_voice_pieces_instead_of_a_song(studio):
    folder = studio.run(tv=True, gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 1 and request_problems(sends, STANDARD, "480P", 45, 1, 30) == []
    names = [Path(p if isinstance(p, str) else (p.get("url") or p.get("file") or "")).name
             for p in sends[0]["input"].get("reference_audio_urls") or ()]
    assert names == ["voice-piece-test-01.wav"]                  # the voice alone, from voice-track
    prompt = sends[0]["input"]["prompt"]
    assert "speaks" in prompt and "sings" not in prompt
    assert card(run)["status"] == "open" and shown_video(run) == run.items["quick-test-join"]["file"]
    assert not any(i["id"].startswith("song-") for i in run.items.values())


def test_u49_a1_r_vid_8_the_test_ends_in_the_last_gap_at_or_before_the_time_asked(studio):
    a, tmp = studio.at, studio.tmp
    folder = tmp / "cuts"
    run = a.planner.plan(folder, dict(ORDER, length_s=60, quick_test=SWITCH), studio.clock.time)
    write_sound(folder, 60, sung(60, 12.7, 28.6, 45))
    doc = a.quick.plan_of_the_test(run, 30, 45)
    assert doc["length_s"] == 28.6 and len(doc["pieces"]) == 1
    assert (doc["pieces"][0]["start"], doc["pieces"][0]["end"], doc["pieces"][0]["ask_s"],
            doc["pieces"][0]["tight"]) == (0.0, 28.6, 29, False)
    # no gap within 12 seconds: between two words as late as it can be, marked tight
    other = tmp / "tight"
    run = a.planner.plan(other, dict(ORDER, length_s=60, quick_test=SWITCH), studio.clock.time)
    timed = sung(60, 12.7, 45)
    write_sound(other, 60, timed)
    tight = a.quick.plan_of_the_test(run, 30, 45)
    assert tight["pieces"][-1]["tight"] is True and 18 < tight["length_s"] <= 30
    assert not any(w["start"] < tight["length_s"] < w["end"] for w in timed["words"])


def test_u49_a1_r_vid_8_when_the_end_moves_back_the_test_keeps_its_pieces(studio):
    folder = studio.run(gaps=(14.4, 29.4, 45), quality="lower-cost", longest_clip_s=15,
                        quick_test=SWITCH)
    run = studio.engine(folder)
    plan = plan_of(run)
    assert plan["length_s"] == 29.4 and [p["end"] for p in plan["pieces"]] == [14.4, 29.4]
    assert [p["ask_s"] for p in plan["pieces"]] == [15, 15]
    assert [p["length_s"] for p in plan["pieces"]] == [14.4, 15.0]


def test_u49_a1_r_vid_8_the_engine_stays_awake_while_the_test_is_joined(studio):
    """An engine that starts with only the join left: nothing else moves in the beat that starts it."""
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    waiting = {"on": True}
    go = studio.at.join.make
    studio.patch.setattr(studio.at.join, "make", lambda *a: (time.sleep(0.3), go(*a))[1])
    room = studio.at.meter.METER.room
    studio.patch.setattr(studio.at.meter.METER, "room", lambda run, kind, want: 0 if (
        kind == "join" and waiting["on"]) else room(run, kind, want))
    run = studio.engine(folder)
    assert run.items["quick-test-join"]["status"] == "todo" and card(run) is None
    waiting["on"] = False
    run = studio.engine(folder)
    assert run.items["quick-test-join"]["status"] == "done" and card(run)["status"] == "open"


def test_u49_a1_r_vid_8_a_test_piece_the_ladder_split_twice_is_joined_in_order(studio):
    a, name = studio.at, "clip-01-test"
    run = studio.engine(studio.run(gaps=(29.4, 45), quick_test=SWITCH))
    run._write([{"event": "add", "items": [dict(run.items["quick-test-join"], status="todo")]}])
    clip = run.items[name]
    for length in (15, 7.5):                       # the second split cuts the first half again
        a.ladder._spawn_pieces(run, clip, name, [(length, clip["request"])] * 2, {}, 3)
    for piece in (name + "-2", name + "-3"):
        run.note(piece, file=str(run.folder / (piece + ".mp4")))
        (run.folder / (piece + ".mp4")).write_bytes(studio.clip)
    seen = []
    studio.patch.setattr(a.join, "make", lambda timeline, *rest: seen.extend(timeline) or {
        "file": clip["file"], "working": clip["file"], "length_s": 29.4})
    a.quick._make_test_video(run)
    assert [(at, Path(file).stem) for at, file in seen] == [
        (0.0, Path(clip["file"]).stem), (7.5, name + "-3"), (15, name + "-2")]
    assert run.items["quick-test-join"]["status"] == "landed"


def test_u49_a1_a_test_prompt_waits_for_its_brief_from_the_beat_it_exists(studio):
    """A prompt-clip-test-NN item is created with clips.HOLD in its waits_for and no brief, so a
    writer cannot start it in the beat it is added, before clips.py has briefed it."""
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    lines = lines_of(run)
    added = next(i for line in lines if line.get("event") == "add"
                 for i in (line.get("items") or ())
                 if isinstance(i, dict) and i.get("id") == "prompt-clip-test-01")
    assert added["waits_for"] == ["clip-words"] and "brief" not in added
    briefed = next(n for n, line in enumerate(lines)
                   if line.get("item") == "prompt-clip-test-01" and line.get("brief"))
    calling = next(n for n, line in enumerate(lines)
                   if line.get("item") == "prompt-clip-test-01" and line.get("stage") == "call")
    assert briefed < calling                                 # the writer is asked with a brief, never before


def test_u49_a1_r_vid_8_nothing_at_full_size_is_sent_before_a_yes(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    assert card(run)["status"] == "open"
    assert len(clip_sends(made_sends(studio))) == 1
    for name in ("clip-01", "clip-02"):
        item = run.items[name]
        assert (item["status"], item.get("request"), item.get("jobs")) == ("todo", None, [])
    # a second engine, with the question still open, sends nothing at all
    before = len(studio.kie.sends)
    run = studio.engine(folder)
    assert len(studio.kie.sends) == before and card(run)["status"] == "open"


def test_u49_a1_r_vid_8_stop_here_ends_the_run_with_no_more_spend(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    sent = len(clip_sends(made_sends(studio)))
    assert sent == 1 and card(run)["status"] == "open"
    told = sys.modules["engine.decisions"].answer(folder, "quick-test", "3", "mini app")
    assert told["saved"] and told["say"] == "Thank you. Answered: Stop here."
    run = studio.engine(folder)
    assert run.finished(), [(i["id"], i["status"]) for i in run.items.values() if i["status"] != "done"]
    assert run.items["quick-test-stage"]["phase"] == "stopped"
    assert len(studio.kie.sends) == sent                          # nothing more was sent or paid
    assert not any(i.get("request") or i.get("jobs") for i in run.items.values()
                   if i["id"] in ("clip-01", "clip-02", "sound-piece-01", "sound-piece-02",
                                  "prompt-clip-01", "prompt-clip-02"))
    assert Path(run.items["cut-plan"]["file"]) == folder / "quick-test" / "cuts.json"
    assert not (folder / "made" / "join").exists()
    assert str(folder.resolve()) not in studio.at.ledger.open_runs()
    after = len(lines_of(run))
    studio.engine(folder)
    assert len(lines_of(run)) == after and len(studio.kie.sends) == sent


def test_u49_a1_r_vid_8_with_a_spending_limit_the_run_asks_before_the_test_spends(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH, spend_limit_usd=1.0)
    run = studio.engine(folder)
    assert studio.kie.sends == [] and made_sends(studio) == []
    assert card(run) is None
    # the plan's own estimate is over the limit first: the test is not made and nothing is sent
    pictures, = [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert pictures["id"] == "money-pictures" and pictures["status"] == "open"
    assert not pictures["recommended"] and "1.00" in pictures["ask"]
    assert sys.modules["engine.decisions"].answer(folder, pictures["id"], "Yes", "Telegram")["saved"]
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 1 and request_problems(sends, STANDARD, "480P", 45, 1, 30) == []
    assert card(run)["status"] == "open"


def test_u49_a1_r_vid_8_the_test_spent_counts_against_the_spending_limit(studio):
    rate = rate_of(studio.at)
    studio.kie.price = 30 * rate / 0.005                            # the fake KIE bills 30 s at 480P
    # a 30-second video: the full one piece costs $1.50 at 480P, and the test the same. The limit fits
    # the full video alone and not the test on top of it.
    limit = round(2 * rate * 30 - 0.5, 2)
    folder = studio.run(length=30, gaps=(29.4,), quick_test=SWITCH, spend_limit_usd=limit)
    run = studio.engine(folder)
    assert not [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert len(clip_sends(made_sends(studio))) == 1
    before = len(clip_sends(made_sends(studio)))
    assert sys.modules["engine.decisions"].answer(folder, "quick-test", "1", "Telegram")["saved"]
    run = studio.engine(folder, dead=stop_at_card(folder, "money-more"))
    assert len(clip_sends(made_sends(studio))) == before == 1       # full size waits for money
    money, = [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert money["status"] == "open" and not money["recommended"]
    assert sys.modules["engine.decisions"].answer(folder, money["id"], "Yes", "Telegram")["saved"]
    run = studio.engine(folder)
    full = clip_sends(made_sends(studio))[before:]
    assert len(full) == 1 and request_problems(full, STANDARD, "480P", 45, 1, 30) == []
    assert full[0]["input"]["duration"] == 30
    assert run.finished()


def test_u49_a1_r_vid_8_an_unknown_price_is_asked_about_before_the_test_is_paid(studio):
    two = dict(ENTRY, pricing={
        "usd_per_second": {"720P": 0.03, "1080P": 0.06},
        "credits_per_second": {"720P": 6, "1080P": 12}, "source_url": PAGE})
    with_entry(studio.at, studio.tmp, studio.patch, entry=two)
    facts = studio.at.generic.order_facts("own-plan", env=KEY)
    folder = studio.run(gaps=(10, 20, 29.4), quick_test=SWITCH, spend_limit_usd=5.0, **facts)
    run = studio.engine(folder, dead=stop_at_card(folder, "money-price"))
    assert studio.kie.sends == []
    money, = [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert money["status"] == "open" and not money["recommended"], money
    assert money["id"] == "money-price"
    assert money["parts"][0] == studio.at.factory.client_message(
        "UNKNOWN_PRICE")["what_went_wrong"], money
    assert sys.modules["engine.decisions"].answer(folder, money["id"], "Yes", "Telegram")["saved"]
    run = studio.engine(folder)
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 3 and request_problems(sends, PLAN, "576P", 10, 3, 30) == []


# ── U49-A2  T04-21: shown in the chat and the mini app, Stop here, Change something ──

class Capture(http.server.ThreadingHTTPServer):
    """A little studio service: takes a card or a state event and writes it down."""

    daemon_threads = True

    def __init__(self):
        self.posts = []
        outer = self

        class Door(http.server.BaseHTTPRequestHandler):
            def reply(self, body, code=200):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}"
                body = json.loads(raw)
                outer.posts.append({"path": self.path, "body": body,
                                    "keyed": bool(self.headers.get("x-ds-key"))})
                self.reply({"ok": True, "ready": True, "item": {
                    "stage": body.get("stage"), "version": body.get("version")}})

            def do_GET(self):
                self.reply({"ok": True, "items": []})

            def log_message(self, *a):
                pass

        super().__init__(("127.0.0.1", 0), Door)
        threading.Thread(target=self.serve_forever, args=(0.05,), daemon=True).start()

    def __exit__(self, *exc):
        self.shutdown()
        self.server_close()
        return False

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.server_port


def studio_order(folder, url, order_id="r_u49"):
    (folder / "control").mkdir(exist_ok=True)
    (folder / "control" / "studio-order.json").write_text(json.dumps(
        {"order_id": order_id, "base_url": url}), encoding="utf-8")


def chat_calls(monkeypatch):
    """A chat that only writes down what it would send."""
    sent = []
    monkeypatch.setattr(sys.modules["choice_card.intake_card.channel_send"], "_run_send",
                        lambda argv: sent.append(argv) or {"ok": True, "message_id": "m%d" % len(sent)})
    return sent


def chat_origin(folder, channel="telegram"):
    sys.modules["choice_card.intake_card.delivery_outbox"].save_origin(
        str(folder), {"channel": channel, "conversation_id": "1001", "account_id": "main"})


def test_u49_a2_t04_21_the_test_is_made_and_shown_in_chat_and_mini_app_and_yes_works(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    video = run.items["quick-test-join"]["file"]
    assert card(run)["status"] == "open" and len(clip_sends(made_sends(studio))) == 1

    sent = chat_calls(studio.patch)
    chat_origin(folder)
    with Capture() as service:
        studio_order(folder, service.url)
        studio.patch.setenv("DS_KEY", "test-only-key")
        decisions = sys.modules["engine.decisions"]
        turn_places(folder, {"chat": (decisions._chat, None),
                             "mini app": (decisions._page, None)})
        published, = service.posts
        post = published["body"]
        assert published["path"] == "/api/studio/orders/r_u49/approvals" and published["keyed"]
        assert post["stage"] == "script" and post["version"] == 2 * card(run)["number"] - 1
        assert post["choices"] == [
            {"n": 1, "label": "Yes (recommended)"}, {"n": 2, "label": "Change something"},
            {"n": 3, "label": "Stop here"}]
        assert post["text"].startswith("Here is your quick test. Make the full video?")
        # the joined test itself rides the card, the way an audio file goes today
        assert post["files"] == [{
            "name": "1-Your-quick-test.mp4", "content_type": "video/mp4",
            "bytes": Path(video).stat().st_size,
            "sha256": hashlib.sha256(Path(video).read_bytes()).hexdigest()}]

    message, = [a for a in sent if "--media" in a]
    assert message[1:3] == ["message", "send"]
    assert message[message.index("--channel") + 1] == "telegram"
    assert "1001" in message
    assert message[message.index("--message") + 1].startswith(
        "Here is your quick test. Make the full video?")
    assert [Path(message[n + 1]).name for n, x in enumerate(message) if x == "--media"] == [
        Path(video).name]
    buttons = json.loads(message[message.index("--presentation") + 1])["blocks"][0]["buttons"]
    assert [b["label"] for b in buttons] == ["Yes (recommended)", "Change something", "Stop here"]
    tap = next(b["action"]["value"] for b in buttons if b["label"].startswith("Yes"))
    assert tap.startswith("ds:") and tap.endswith(":quick-test:1")

    told = sys.modules["engine.decisions"].hand_in("callback_data: " + tap, "Telegram")
    assert told["saved"] and told["say"] == "Thank you. Answered: Yes."
    run = studio.engine(folder)
    assert run.finished()
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 3 and [s["input"]["resolution"] for s in sends] == ["480P", "480P", "480P"]
    assert Path(run.items["join"]["file"]).is_file()


class Refused(Exception):
    """The bridge's refusal, stood in for here: a code and the service's words."""

    code = "APPROVAL_PUBLISH_REFUSED"


def page_card(install, tmp_path, monkeypatch, shown, send, number=4):
    """decisions._page for one card, with the studio send stood in here."""
    folder = tmp_path / ("run%d" % number)
    folder.mkdir(parents=True)
    studio_order(folder, "http://127.0.0.1:9")
    monkeypatch.setattr(install.card, "studio_send", send)
    d = {"id": "quick-test", "number": number, "status": "open",
         "ask": "Here is your quick test. Make the full video?",
         "options": [{"label": "Yes"}, {"label": "Change something"}, {"label": "Stop here"}],
         "recommended": "Yes", "round": 1, "parts": None, "show": shown}
    return install.decisions._page(folder, d, {})


def test_u49_a2_the_card_carries_a_small_mp4_and_leaves_a_big_or_other_video_off(install, tmp_path, monkeypatch):
    sent = []
    small = tmp_path / "joined.mp4"
    small.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 100)
    mark = page_card(install, tmp_path, monkeypatch,
                     [{"label": "Your quick test", "file": str(small)}],
                     lambda *a, **kw: sent.append((a, kw)) or {})
    assert sent[0][1]["files"][0]["name"] == "1-Your-quick-test.mp4"
    assert sent[0][1]["files"][0]["content_type"] == "video/mp4"
    assert len(sent[0][1]["choices"]) == 3 and mark == {}

    big = tmp_path / "big.mp4"
    with big.open("wb") as fh:
        fh.truncate(25 * 1024 * 1024 + 1)
    sent.clear()
    mark = page_card(install, tmp_path, monkeypatch,
                     [{"label": "Your quick test", "file": str(big)}],
                     lambda *a, **kw: sent.append((a, kw)) or {}, number=5)
    assert sent[0][1]["files"] == [] and len(sent[0][1]["choices"]) == 3
    assert mark == {"video_left_off": ["big.mp4"]}

    webm = tmp_path / "clip.webm"
    webm.write_bytes(b"webm" * 10)
    sent.clear()
    mark = page_card(install, tmp_path, monkeypatch,
                     [{"label": "Your quick test", "file": str(webm)}],
                     lambda *a, **kw: sent.append((a, kw)) or {}, number=6)
    assert sent[0][1]["files"] == [] and mark == {"video_left_off": ["clip.webm"]}

    # the delivery card's video goes the same way, under its own label
    sent.clear()
    mark = page_card(install, tmp_path, monkeypatch,
                     [{"label": "The video", "file": str(small)}],
                     lambda *a, **kw: sent.append((a, kw)) or {}, number=7)
    assert sent[0][1]["files"][0]["name"] == "1-The-video.mp4" and mark == {}


def test_u49_a2_an_older_service_refusing_video_gets_the_same_card_without_it(install, tmp_path, monkeypatch):
    small = tmp_path / "joined.mp4"
    small.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"v" * 8)
    calls = []

    def old_service(*a, **kw):
        calls.append((a, kw))
        if len(calls) == 1:
            raise Refused("approval files must be audio or image.")
        return {}

    mark = page_card(install, tmp_path, monkeypatch,
                     [{"label": "Your quick test", "file": str(small)}], old_service)
    assert len(calls) == 2
    assert calls[0][0][1:3] == calls[1][0][1:3]          # same stage and version: one card
    assert calls[0][1]["files"][0]["content_type"] == "video/mp4"
    assert calls[1][1]["files"] == [] and len(calls[1][1]["choices"]) == 3
    assert calls[0][1]["choices"] == calls[1][1]["choices"]
    assert mark == {"video_left_off": ["1-Your-quick-test.mp4"]}   # noted once, in the shown mark


def test_u49_a2_t04_21_change_something_ends_the_run_and_asks_the_page_to_open_the_plan(studio):
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH)
    run = studio.engine(folder)
    assert card(run)["status"] == "open"
    sent = chat_calls(studio.patch)
    chat_origin(folder)
    with Capture() as service:
        studio_order(folder, service.url)
        studio.patch.setenv("DS_KEY", "test-only-key")
        decisions = sys.modules["engine.decisions"]
        turn_places(folder, {"chat": (decisions._chat, None)})
        message, = [a for a in sent if "--presentation" in a]
        buttons = json.loads(message[message.index("--presentation") + 1])["blocks"][0]["buttons"]
        value = next(b["action"]["value"] for b in buttons if b["label"] == "Change something")
        first = decisions.hand_in("callback_data: " + value, "Telegram")
        assert first["saved"] is False and first["say"] == (
            "What should we change? Tell us in your own words.")
        second = decisions.hand_in("make it shorter", "Telegram", str(folder))
        assert second["saved"] and second["say"] == "Thank you. Answered: Change something."
        before = len(made_sends(studio))
        studio_order(folder, "http://127.0.0.1:1")                     # the studio does not answer
        run = studio.engine(folder)
        assert not run.finished() and run.items["quick-test-stage"]["needs_you"]["posted"] is False
        assert service.posts == [] and len(made_sends(studio)) == before
        studio_order(folder, service.url)                              # and a minute later it does
        studio.clock.at.sleep(60)
        run = studio.engine(folder)
        assert run.finished()
        assert len(made_sends(studio)) == before                       # no more spend
        state, = [p for p in service.posts if p["path"].endswith("/state")]
        reason = studio.at.factory.client_message("PRODUCTION_GO_INVALID")["getting_back_on_track"]
        assert state["body"] == {"event": "needs_you", "reason": reason} and state["keyed"]
        stage = run.items["quick-test-stage"]
        assert stage["phase"] == "change" and stage["change_words"] == "make it shorter"
        assert stage["needs_you"]["posted"] is True
        assert stage["reason_code"] == "PRODUCTION_GO_INVALID"
        assert run.decisions["quick-test"]["change_words"] == "make it shorter"
        assert all(i["status"] == "done" for i in run.items.values())


# ── T04-21 on the page itself: the plan screen, then needs_you -> Continue -> plan again ──

BROWSER = r"""
import { readFileSync, writeFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const load = (rel) => import(pathToFileURL(`${job.skill}/mini-app/${rel}`).href);
const world = JSON.parse(readFileSync(job.world, 'utf8'));
const ORIGIN = 'https://studio.example.com';
const env = {
  ...job.env,
  DS_STUDIO: {
    get: async (k) => world.kv[k] ?? null,
    put: async (k, v) => { world.kv[k] = v; },
    delete: async (k) => { delete world.kv[k]; },
    list: async ({ prefix }) => ({ keys: Object.keys(world.kv).filter((k) => k.startsWith(prefix)).map((name) => ({ name })), list_complete: true }),
  },
  DRAMA_STUDIO: {
    get: async (p) => (p in world.r2 ? { text: async () => world.r2[p] } : null),
    put: async (p, v) => { world.r2[p] = v; },
    delete: async (p) => { delete world.r2[p]; },
    list: async ({ prefix }) => ({ objects: Object.keys(world.r2).filter((key) => key.startsWith(prefix)).map((key) => ({ key })), truncated: false }),
  },
  DS_UPLOAD_ASSETS: {
    fetch: async (request) => {
      try { return new Response(readFileSync(`${job.skill}/mini-app/ui${new URL(request.url).pathname}`), { status: 200 }); }
      catch { return new Response('', { status: 404 }); }
    },
  },
};
const worker = (await load('service/src/index.js')).default;
const service = (path, init) => worker.fetch(new Request(ORIGIN + path, init), env);
const realFetch = globalThis.fetch;
const sent = [], refused = [];
let busy = 0;
globalThis.fetch = async (input, init = {}) => {
  const url = String(input);
  if (url.startsWith('/')) {
    sent.push(`${init.method || 'GET'} ${url}`);
    busy += 1;
    try { return await service(url, init); } finally { busy -= 1; }
  }
  refused.push(url);
  throw new TypeError('no such host');
};
const walk = (n, out = []) => { out.push(n); for (const c of n.children) walk(c, out); return out; };
class Node_ {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), attrs: {}, children: [], listeners: {}, style: {}, textContent: '', value: '', checked: false, disabled: false, hidden: false });
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  fire(type) { return Promise.all((this.listeners[type] || []).map((fn) => fn({ target: this }))); }
  querySelector(tag) { return walk(this).find((n) => n !== this && n.tagName === tag.toUpperCase()) || null; }
  get childNodes() { return this.children; }
  focus() { document.activeElement = this; }
}
const frame = Object.fromEntries(['main', 'steps-nav', 'rail', 'rail-fill', 'step-label', 'status'].map((id) => [id, new Node_('div')]));
const byIdNow = (id) => frame[id] || walk(frame.main).find((n) => n.attrs.id === id) || null;
globalThis.document = { activeElement: null, visibilityState: 'visible', createElement: (t) => new Node_(t), getElementById: byIdNow, addEventListener() {} };
globalThis.window = globalThis;
globalThis.addEventListener = () => {};
globalThis.location = { hash: new URL(job.link || `${ORIGIN}/`).hash, origin: ORIGIN, pathname: '/' };
globalThis.history = { replaceState(_, __, next) { location.hash = next; } };
const questions = JSON.parse(readFileSync(`${job.skill}/mini-app/ui/questions.json`, 'utf8')).questions;
const settle = async () => { for (let quiet = 0; quiet < 4;) { await new Promise((r) => setTimeout(r, 1)); quiet = busy ? 0 : quiet + 1; } };
const nodes = (tag) => walk(frame.main).filter((n) => n.tagName === tag);
const labelOf = (input) => walk(nodes('LABEL').find((n) => n.attrs.for === input.attrs.id));
const raw = (n) => (n.textContent || '') + (n.children || []).map(raw).join('');
const words = (n) => raw(n).replace(/\s+/g, ' ').trim();
function look() {
  const h1 = (nodes('H1')[0] || {}).textContent;
  const question = questions.find((q) => q.title === h1);
  return {
    h1, h2: (nodes('H2')[0] || {}).textContent || '', id: question ? question.id : h1,
    step: frame['step-label'].textContent, status: frame.status.textContent, text: words(frame.main),
    choices: nodes('INPUT').filter((n) => n.attrs.type === 'radio' || n.attrs.type === 'checkbox').map((n) => ({
      id: n.attrs.id, text: (labelOf(n).find((x) => (x.attrs.class || '').split(' ').includes('label')) || {}).textContent, picked: n.checked })),
    buttons: nodes('BUTTON').filter((n) => !n.disabled).map((n) => n.textContent),
    planLines: nodes('P').filter((n) => (n.attrs.class || '').split(' ').includes('plan-line')).map((n) => words(n)),
  };
}
function tapNow(text) {
  const all = [...walk(frame.main), ...walk(frame['steps-nav'])].filter((n) => n.tagName === 'BUTTON' && n.textContent === text);
  if (!all.length) throw new Error(`no "${text}" button on: ${look().text}`);
  if (all[0].disabled) throw new Error(`"${text}" is not lit on: ${look().text}`);
  return all[0].fire('click');
}
async function tap(text) { const done = tapNow(text); await done; await settle(); return look(); }
async function choose(text) {
  const c = look().choices.find((x) => x.text === text || x.id === text);
  if (!c) throw new Error(`no choice "${text}" on: ${look().text}`);
  const input = byIdNow(c.id);
  input.checked = input.attrs.type === 'checkbox' ? !input.checked : true;
  await input.fire('change');
  await settle();
  return look();
}
async function type(id, value) { const box = byIdNow(id); box.value = value; await box.fire('input'); return look(); }
const GREEN = 'Use the recommended answer';
const next = () => tap(look().buttons.includes('Next') || !look().buttons.includes('Read the recap') ? 'Next' : 'Read the recap');
async function goTo(stop, how = {}) {
  for (let k = 0; k < 40; k += 1) {
    const now = look();
    if (now.id === stop) return now;
    const answer = how[now.id];
    if (typeof answer === 'function') await answer(now);
    else if (answer && questions.find((q) => q.id === now.id).kind === 'text') { await type('q-answer', answer); await next(); }
    else if (answer) { await choose(answer); await next(); }
    else if (now.buttons.includes(GREEN)) await tap(GREEN);
    else if (now.id === 'offer') { await type('q-answer', job.offer); await next(); }
    else if (now.id === 'audience') { await type('q-answer', job.moms); await next(); }
    else if (now.id === 'permission') { await choose('Yes'); await next(); }
    else throw new Error(`stuck on: ${now.text}`);
  }
  throw new Error(`never came to ${stop}`);
}
const PLAN = 'Read this back, then lock it in';
const page = await load('ui/studio.js');
await settle();
const start = () => tap('Order a new video');
const answer = await (async () => { /*STEPS*/ })();
writeFileSync(job.world, JSON.stringify(world));
writeFileSync(job.out, JSON.stringify({ answer: answer ?? null, sent, refused }));
process.exit(0);
"""


class Page:
    """A clean install of the mini app's page and its service, with a world file between runs."""

    def __init__(self, folder):
        self.folder = folder
        skills = folder / "skills"
        self.skill = skills / "75-drama-song-ad-factory"
        for part in ("ui", "service/src"):
            shutil.copytree(SKILL / "mini-app" / part, self.skill / "mini-app" / part)
        for rel in ("66-kie-image/models.json", "67-kie-video/models.json", "68-kie-audio/models.json"):
            (skills / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(SKILL.parent / rel, skills / rel)
        (self.skill / "references").mkdir(parents=True, exist_ok=True)
        for card in ("quality-modes.json", "quality-modes-legacy.json"):
            shutil.copy(SKILL / "references" / card, self.skill / "references")
        self.world = folder / "world.json"
        self.world.write_text('{"kv": {}, "r2": {}}', encoding="utf-8")
        self.env = {"DS_ADMIN_KEY": "admin-value-for-tests"}
        self.count = itertools.count()
        self.link = None
        self.link = self.browse("""
          const res = await service('/api/studio/admin/link', { method: 'POST', body: JSON.stringify(
            { admin_key: env.DS_ADMIN_KEY, client_id: 'c-%s' }) });
          return (await res.json()).link;""" % ("a1" * 16))

    def browse(self, steps):
        name = "browser-%d" % next(self.count)
        script, job, out = (self.folder / (name + end) for end in (".mjs", ".job.json", ".out.json"))
        script.write_text(BROWSER.replace("/*STEPS*/", steps), encoding="utf-8")
        job.write_text(json.dumps({"skill": str(self.skill), "world": str(self.world), "out": str(out),
                                   "link": self.link, "env": self.env,
                                   "offer": "The cookie class, learn to decorate",
                                   "moms": "Moms who want a fun day out."}), encoding="utf-8")
        run = subprocess.run([NODE, str(script), str(job)], capture_output=True, text=True, timeout=120)
        assert run.returncode == 0 and out.exists(), run.stderr[-3000:]
        got = json.loads(out.read_text(encoding="utf-8"))
        assert got["refused"] == [], got["refused"]
        return got["answer"]

    def order(self):
        world = json.loads(self.world.read_text(encoding="utf-8"))
        key = next(k for k in world["kv"] if k.startswith("order:"))
        return key, json.loads(world["kv"][key])

    def set_state(self, key, **facts):
        world = json.loads(self.world.read_text(encoding="utf-8"))
        record = json.loads(world["kv"][key])
        record.update(facts)
        world["kv"][key] = json.dumps(record)
        self.world.write_text(json.dumps(world), encoding="utf-8")


@needs_node
def test_u49_a2_t04_21_the_plan_shows_the_test_price_first_and_reopens_after_needs_you(tmp_path):
    page = Page(tmp_path)
    lists = json.loads((tmp_path / "skills" / "67-kie-video" / "models.json").read_text())
    row = next(m for m in lists["models"] if m["canonical_model_id"] == STANDARD)
    rate = row["pricing"]["usd_per_second"]["480P"]
    price_line = "First we make a 30-second test for about $%.2f and show it to you." % (rate * 30)

    made = page.browse("""
      await start();
      await goTo(PLAN, { quality: async () => { await choose('quick-test'); await choose('30 seconds'); await next(); } });
      const plan = look();
      await tap('Lock it in');
      const locked = look();
      return { plan: { text: plan.text, planLines: plan.planLines },
               locked: locked.h1, received: locked.text };""")
    assert made["locked"] == "Order received"
    assert price_line in made["plan"]["text"], made["plan"]["text"]
    assert price_line in made["plan"]["planLines"]
    assert "We have started. You can close this page." in made["received"]

    key, order = page.order()
    assert order["state"] in ("waiting", "in_production")
    reason = (json.loads((SKILL / "references" / "client-messages.json").read_text())["messages"]
              ["PRODUCTION_GO_INVALID"]["getting_back_on_track"])
    page.set_state(key, state="needs_you", note=reason, paid_started=True)

    again = page.browse("""
      const home = look();
      const project = home.buttons.find((b) => b.includes('Needs you'));
      if (!project) return { error: 'no project on the home screen', home };
      await tap(project);
      const at = look();
      await tap('Continue');
      const plan = look();
      return { project: { h1: at.h1, text: at.text, buttons: at.buttons },
               plan: { h1: plan.h1, text: plan.text, planLines: plan.planLines, buttons: plan.buttons } };""")
    assert "error" not in again, again
    assert again["project"]["h1"] == "Your project"
    assert reason in again["project"]["text"]
    assert "Continue" in again["project"]["buttons"]
    assert again["plan"]["h1"] == "Read this back, then lock it in"
    assert price_line in again["plan"]["text"], again["plan"]["text"]
    assert price_line in again["plan"]["planLines"]
    assert "Lock it in" in again["plan"]["buttons"]


# ── a kill at any moment never sends a paid test piece twice, and never anything at full size ──

class Death:
    """Kills the engine at the `moment`-th line that is `about` the thing: an even moment just before
    the line is on the disk, an odd one just after. Nothing of a dead engine writes again.

    The line that gives a piece its pictures is left out: reference_planner._give writes the piece and
    its prompt in two lines, and an engine that dies between them leaves any piece, test or full,
    waiting for its legend. Nothing is sent then, and that file is not this unit's to change. The
    lines about uploaded files are left out too: uploads run side by side, so how many lines there are
    is luck, and without them each moment is one and the same line in every run."""

    def __init__(self, monkeypatch, moment, about):
        self.armed, self.died, count = True, False, itertools.count()
        write = sys.modules["engine.ledger"].Ledger._write

        def one_line(book, lines, show=True):
            if self.is_dead():
                raise Killed
            if self.armed and any(map(about, lines)) and next(count) == moment // 2:
                self.died = True
                if moment % 2:
                    write(book, lines, show)
                raise Killed
            write(book, lines, show)

        monkeypatch.setattr(sys.modules["engine.ledger"].Ledger, "_write", one_line)

    def is_dead(self):
        return self.armed and self.died


def stop_when_asked(run):
    """The client says Stop here the moment the test question is open."""
    rec = run.decisions.get("quick-test")
    if rec and rec.get("status") == "open":
        sys.modules["engine.decisions"].answer(run.folder, "quick-test", "Stop here", "Telegram")
    return False


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_u49_a1_r_vid_8_a_kill_at_any_moment_never_sends_the_test_piece_twice(studio):
    """The one doubt left is ledger.py's own: KIE said yes and the engine died before the line about
    it was on the disk. It waits, marks the item possible_double_send and sends again."""
    twice = []
    for moment in itertools.count():
        folder = studio.run(name="kill-%d" % moment, gaps=(29.4, 45), quick_test=SWITCH)
        base = len(studio.kie.sends)
        with studio.patch.context() as patch:
            death = Death(patch, moment, lambda line: line.get("item") == "clip-01-test"
                          and not {"reference_pictures", "links"} & set(line))
            studio.engine(folder, dead=death.is_dead)
            death.armed = False
            end = studio.engine(folder, front=[stop_when_asked])
        assert end.finished(), (moment, [(i["id"], i["status"]) for i in end.items.values()
                                         if i["status"] != "done"])
        mine = studio.kie.sends[base:]
        accepted = [s for s in mine if s.get("code") == 200]
        if len(accepted) != 1:
            assert end.items["clip-01-test"].get("possible_double_send"), (moment, len(accepted))
            twice.append((moment, len(accepted)))
        assert all(s["model"] == STANDARD and s["input"]["resolution"] == "480P"
                   and s["input"]["duration"] <= 30 for s in mine), moment
        assert not [i for i in end.items.values() if i["id"] in ("clip-01", "clip-02")
                    and (i.get("jobs") or i.get("request"))], moment
        assert end.items["quick-test-stage"]["phase"] == "stopped", moment
        if not death.died:
            break
    assert moment > 10 and [n for _, n in twice] == [2], (moment, twice)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_u49_a1_r_vid_8_a_kill_while_the_yes_is_carried_out_makes_the_full_video_once(studio):
    for moment in itertools.count():
        folder = studio.run(name="yes-%d" % moment, gaps=(29.4, 45), quick_test=SWITCH)
        base = len(studio.kie.sends)
        studio.engine(folder)
        assert sys.modules["engine.decisions"].answer(folder, "quick-test", "Yes", "Telegram")["saved"]
        with studio.patch.context() as patch:
            death = Death(patch, moment, lambda line: line["event"] == "add")
            studio.engine(folder, dead=death.is_dead)
            death.armed = False
            end = studio.engine(folder)
        assert end.finished(), (moment, [(i["id"], i["status"]) for i in end.items.values()
                                         if i["status"] != "done"])
        sends = [s for s in studio.kie.sends[base:] if s.get("code") == 200]
        assert sorted((s["input"]["resolution"], s["input"]["duration"]) for s in sends) == [
            ("480P", 15), ("480P", 30), ("480P", 45)], moment
        assert (end.order["resolution"] if "resolution" in end.order else None) != "480P", moment
        if not death.died:
            break
    assert moment >= 4, moment


# ── the default, and a maker the test cannot be made on ─────────────────────

def test_u49_a1_quick_test_off_changes_nothing(studio):
    folder = studio.run(name="off", length=30, gaps=(15,), quick_test={"on": False, "seconds": 30})
    run = studio.engine(folder)
    assert run.finished()
    assert "quick-test-stage" not in run.items and card(run) is None
    sends = clip_sends(made_sends(studio))
    assert len(sends) == 1 and sends[0]["input"]["resolution"] == "480P"
    assert sends[0]["input"]["duration"] == 30


def test_u49_a1_a_kling_or_unknown_maker_stops_the_quick_test_with_no_spend(studio):
    entry = dict(ENTRY, canonical_model_id="kling-3.0/video", display_name="Kling Test")
    with_entry(studio.at, studio.tmp, studio.patch, entry=entry)
    folder = studio.run(gaps=(29.4, 45), quick_test=SWITCH, quality="own-plan",
                        video_model="kling-3.0/video", longest_clip_s=10, resolution="720P")
    run = studio.engine(folder)
    assert studio.kie.sends == []
    assert run.finished() and run.items["quick-test-stage"]["phase"] == "off"
    assert "Kling" in run.items["quick-test-stage"]["why"]
    refused, = qtest_lines(run, "refused")
    assert "Kling" in refused["why"]
    assert not any(i.get("request") or i.get("jobs") for i in run.items.values()
                   if i["kind"] == "clip")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


