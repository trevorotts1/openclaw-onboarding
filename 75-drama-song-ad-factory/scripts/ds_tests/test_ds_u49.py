#!/usr/bin/env python3
"""U49: the quick test (scripts/core/engine/quick_test.py).

R-VID-8  the switch under question 14 and 15 or 30 seconds; the start of the real video, cut by
         cut_plan.py at the last gap at or before 15 or 30 seconds; per road: Best 1 piece at 480P,
         Lower cost 1 piece at 15 s and 2 at 30 s at 768P, Ultra 1 piece on standard HappyWan at 480P,
         Own plan 3 of 10 s at the smallest size of its entry; the price from the model list first;
         joined, checked and shown with one question; nothing at full size before Yes; Yes makes the
         full video at full size and does not reuse the test clip; Stop here ends the run with no
         more spend; the test's cost counts against the spending limit
T04-21   the test is made and shown; nothing at full size before a yes; "Stop here" ends the run
         with no more spend; "Change something" reopens the plan screen

Clean install: the skill, Skill 74 and the model lists are copied to a fresh scratch folder and
imported from there. The fake KIE and the planted clock are on this computer; nothing leaves it and
nothing is spent. What this cannot prove: that a real video maker takes a 480P or 768P request, that
the test clip looks right, or that the mini app's premiere screen shows a video decision card (it does
not: decisions._page sends only image and audio files; studio.js needs the quick-test card).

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
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = ("66-kie-image", "67-kie-video", "68-kie-audio")
GB = 1024 ** 3
PARTS = ("clips", "cut_plan", "decisions", "join", "ladder", "pauses", "quick_test",
         "reference_planner", "sender", "video_generic", "video_h3", "video_happywan")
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
ORDER = {"video": "music", "takes_per_clip": 1, "takes_per_request": 2, "characters": 2, "places": 1,
         "products": 1, "see": [], "quality": "best", "longest_clip_s": 45}
FAKE_PLAN = "fake-plan/video-1"
FAKE_PAGE = "https://example.com/fake-plan"
FAKE_ENTRY = {"provider": "kie", "display_name": "Fake Plan Video", "canonical_model_id": FAKE_PLAN,
              "modality": "video", "auth_env": "FAKE_PLAN_KEY", "duration_window_seconds": [4, 10],
              "resolutions": ["576P", "720P"], "vendor_hard_cap_chars": 3000,
              "max_reference_images": 5, "max_reference_audios": 0, "native_audio": True,
              "own_plan": True, "active": True,
              "pricing": {"usd_per_second": {"720P": 0.03}, "source_url": FAKE_PAGE},
              "sources": dict.fromkeys(("model_id", "longest_clip", "sizes", "prompt_limit",
                                        "picture_inputs", "sound_inputs", "price_or_plan_rule"),
                                       FAKE_PAGE)}


# ── a clean install ─────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u49-clean-install") / "skills"
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(SKILL, skills / SKILL.name, ignore=junk)
    shutil.copytree(SKILLS / "74-kie-live-adapter", skills / "74-kie-live-adapter", ignore=junk)
    for name in LISTS:
        (skills / name).mkdir()
        shutil.copy(SKILLS / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (SKILLS / "shared-utils").iterdir():
        if path.suffix in (".py", ".sh"):
            shutil.copy(path, skills / "shared-utils")
    sys.path[:0] = [str(skills / SKILL.name / "scripts" / "core"), str(skills / "shared-utils")]
    from engine import (clips, cut_plan, decisions, join, ladder, ledger, meter, pauses, planner,
                        quick_test, reference_planner, sender, video_generic, video_h3,
                        video_happywan)
    from engine.testing.fake_kie import FakeClock, FakeKie
    assert Path(quick_test.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(
        skills=skills, clips=clips, cut_plan=cut_plan, decisions=decisions, join=join,
        ladder=ladder, ledger=ledger, meter=meter, pauses=pauses, planner=planner,
        quick=quick_test, reference_planner=reference_planner, sender=sender,
        video_generic=video_generic, video_h3=video_h3, video_happywan=video_happywan,
        FakeClock=FakeClock, FakeKie=FakeKie, workers=ledger._workers)


# ── sounds and a planted clock ──────────────────────────────────────────────

@functools.lru_cache(maxsize=None)
def sound(length_s):
    with tempfile.TemporaryFile() as f:
        with wave.open(f, "wb") as w:
            w.setparams((1, 2, 1000, 0, "NONE", None))
            w.writeframes((1).to_bytes(2, "little") * round(length_s * 1000))
        f.seek(0)
        return f.read()


def words_doc(length, *gaps, delivery="sung"):
    """words.json with a half second of quiet at each gap and a line between two."""
    edges = [0.0] + [at + side for at in gaps for side in (-0.25, 0.25)] + [length]
    lines = []
    for n, (start, end) in enumerate(zip(edges[::2], edges[1::2]), 1):
        words = [{"word": "la%d" % n, "start": round(start + k * (end - start) / 20, 6), "line": n,
                  "end": round(start + (k + 1) * (end - start) / 20, 6)} for k in range(20)]
        lines.append({"line": n, "speaker": "MAYA", "delivery": delivery, "start": start,
                      "end": end, "text": " ".join(w["word"] for w in words), "words": words})
    return {"lines": lines, "words": [w for line in lines for w in line["words"]]}


@functools.lru_cache(maxsize=None)
def video_bytes(seconds=45):
    """A real little video file the fake KIE hands back."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "clip.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=red:s=64x64:r=24:d=%g" % seconds, "-pix_fmt", "yuv420p", str(file)],
                       check=True)
        return file.read_bytes()


class Clock:
    """A planted clock: it moves a second when the engine rests, never during a call."""
    calls, killed = (lambda self: 0), (lambda self: False)

    def __init__(self, install):
        self.at = install.FakeClock()

    def time(self):
        return self.at.now

    def sleep_a_call(self, seconds):
        raise AssertionError("a call waited %g seconds for something" % seconds)

    def all_calls_over(self):
        patience = time.monotonic() + 60
        while self.calls():
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)

    def sleep(self, seconds):
        self.all_calls_over()
        if self.killed():
            raise Killed
        self.at.now += 1


class Killed(BaseException):
    """The engine died here."""


# ── one run on the real engine ──────────────────────────────────────────────

class Run:
    def __init__(self, studio, folder, monkeypatch, length, **order):
        self.studio, self.patch, self.length = studio, monkeypatch, length
        self.clock = Clock(studio)
        self.kie = studio.FakeKie(self.clock.time, seconds=0)
        self.kie.on("", data=video_bytes(), ext=".mp4")
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(studio.decisions, "FACES", {})
        monkeypatch.setattr(studio.decisions, "AWAKE_S", 0)
        monkeypatch.setattr(studio.pauses, "SLEEP", self.clock.sleep_a_call)
        monkeypatch.setattr(studio.meter, "METER", studio.meter.Meter(
            memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
            disk=lambda folder: 10 ** 12))
        self.replies, self.plan_words, self.picks = {}, "no extra pictures", None
        self.before_beat = lambda run: None
        self.book = studio.planner.plan(self.folder, dict(ORDER, length_s=length, **order),
                                        self.clock.time)

    # the sound, as U33's runs set it up
    def song(self, length, *gaps, delivery="sung"):
        sound_dir = self.folder / "sound"
        sound_dir.mkdir(exist_ok=True)
        (sound_dir / "master.wav").write_bytes(sound(length))
        voice = "voice-track.wav" if self.book.order.get("video") == "tv" else "voice.wav"
        (sound_dir / voice).write_bytes(sound(length))
        (sound_dir / "words.json").write_text(json.dumps(words_doc(length, *gaps, delivery=delivery)),
                                              encoding="utf-8")
        if self.book.order.get("video") != "tv":
            self.book.decision("song-choice", status="answered", answer="Song 1")
        else:                                           # a TV drama's voice track is made already
            self.book._write([{"event": "add", "items": [
                dict(self.book.items["voice-track"], status="done",
                     file=str(sound_dir / "voice-track.wav"))]}])
        return self

    def engine(self, *front, dead=None):
        a, end = self.studio, time.monotonic() + 180
        send, pausing = a.sender.Sender(), a.pauses.Pauses()

        def in_time(run):
            if dead is not None and dead(run):
                raise Killed
            assert time.monotonic() < end, "the run never came to rest: %s" % [
                (i["id"], i["status"], i.get("error")) for i in run.items.values() if i["status"] != "done"]
            self.before_beat(run)

        found = {w.__module__.split(".")[-1]: w for w in a.workers()}
        assert [name for name in sorted(found) if name in PARTS] == list(PARTS)
        found.update(sender=send.work, pauses=pausing.work)
        self.patch.setattr(a.ledger, "_workers", lambda: [
            in_time, self.stand_in, *front, *(found[name] for name in PARTS)])
        self.clock.calls = lambda: len(send.busy) + pausing.looking
        try:
            told = a.ledger.engine(self.clock.time, self.clock.sleep)
        except Killed:
            self.clock.all_calls_over()
        else:
            assert "error" not in (told.get(str(self.folder)) or {}), told
        self.book = a.ledger.Ledger(self.folder, self.clock.time)
        return self.book

    def stand_in(self, run):
        """Writes the words, makes the pictures, lands the looks; the clips are real."""
        for name, reply in list(self.replies.items()):
            if run.decisions.get(name, {}).get("status") == "open":
                self.studio.decisions.answer(self.folder, name, reply, "question box")
        for item in list(run.items.values()):
            name, kind = item["id"], item["kind"]
            if kind == "text" and item["status"] == "todo" and run.can_start(item):
                run.move(name, "writing")
                (self.folder / "words").mkdir(exist_ok=True)
                file = self.folder / "words" / (name + ".txt")
                file.write_text(self.words(run, item), encoding="utf-8")
                run.land(name, file=file)
            elif kind == "check" and item["status"] == "ready":
                file = self.folder / "pictures" / (name + ".png")
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"a look at " + name.encode())
                run.land(name, file=file)
            elif (item["status"] == "ready" and kind not in ("clip", "check", "cut")
                  and not item.get("request")
                  and name not in ("library", "voice-track", "cut-plan")
                  and not name.startswith("sound-piece-")):
                file = self.folder / "pictures" / (name + ".png")
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"a picture of " + name.encode())
                run.land(name, file=file, job={"task_id": "made-" + name})
        return False

    def words(self, run, item):
        name = item["id"]
        if name.startswith("prompt-clip-"):
            return self.studio.clips.own_words(self.studio.clips.facts(run, item))
        if name.startswith("prompt-pictures-"):
            return self.picks or "face-01\nface-02\nplace-01\nproduct-01"
        return {"bible": STORY, "reference-plan": self.plan_words}.get(name) or "Words for " + name

    # reading the run back
    def lines(self):
        return [json.loads(line) for line in (self.folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines()]

    def logs(self, action=None):
        return [line for line in self.lines() if line.get("event") == "quick-test"
                and (action is None or line.get("action") == action)]

    def sends(self, resolution=None):
        return [s for s in self.kie.sends if s["code"] == 200 and (
            resolution is None or s["input"].get("resolution") == resolution)]

    def answer(self, reply, who="question box"):
        return self.studio.decisions.answer(self.folder, "quick-test", reply, who)


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    made = []

    def build(length, **order):
        folder = tmp_path / ("run-%d" % len(made))
        folder.mkdir()
        made.append(Run(install, folder, monkeypatch, length, **order))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def with_entry(install, tmp_path, monkeypatch, entry=FAKE_ENTRY):
    """This install's list of video makers with the fake own-plan entry added."""
    doc = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))
    doc["models"].append(dict(entry))
    path = tmp_path / "video-list.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(install.ladder.LISTS, "video", path)
    return {"quality": "own-plan", "video_model": FAKE_PLAN, "longest_clip_s": 10}


# ── U49-A1  R-VID-8: per road, the request before any full-size request ─────

def quick_problems(sends, model, size, longest, most):
    """Every way these quick-test requests break R-VID-8 ([] = none)."""
    bad = []
    if not sends:
        return ["no quick-test request"]
    for send in sends:
        asks = send["input"]
        if send["model"] != model:
            bad.append("another model: %s" % send["model"])
        if asks.get("resolution") != size:
            bad.append("wrong size: %s" % asks.get("resolution"))
        if not (0 < asks.get("duration") <= longest):
            bad.append("wrong length: %s" % asks.get("duration"))
    if len(sends) != most:
        bad.append("%d requests, not %d" % (len(sends), most))
    return bad


def test_u49_a1_r_vid_8_best_one_request_of_30s_at_480P_then_full_at_720P(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    # nothing at full size before the answer, and the test is 480P at 30 seconds or less
    end = run.engine()
    quick = run.sends()
    assert quick_problems(quick, "happywan/video", "480P", 30, 1) == []
    assert [s["input"]["duration"] for s in quick] == [30]
    assert not run.sends("720P")                       # nothing at full size yet
    assert "quick-test" in end.decisions, [(l.get("action"), l.get("error")) for l in run.logs()]
    rec = end.decisions["quick-test"]
    assert rec["status"] == "open" and rec["kind"] == "quick-test"
    assert rec["ask"] == "Here is your quick test. Make the full video?"
    assert [o["label"] for o in rec["options"]] == ["Yes", "Change something", "Stop here"]
    assert rec["recommended"] == "Yes"
    # the price was written down first, from the model list ($0.05 a second at 480P)
    price_line = run.logs("price")[0]
    assert price_line["price_usd"] == 1.5 and price_line["size"] == "480P"
    lines = run.lines()
    first_request = next(n for n, l in enumerate(lines)
                         if l.get("item") == "quick-clip-01" and "request" in l)
    assert next(n for n, l in enumerate(lines) if l.get("event") == "quick-test"
                and l.get("action") == "price") < first_request
    # joined and checked like a small delivery, and shown on the one question
    joined = Path(rec["show"][0]["file"])
    assert joined.is_file() and "quick-join" in str(joined)
    made = run.logs("joined")[0]
    assert abs(made["length_s"] - 30) <= 1 / 24.0
    assert all(end.items["quick-check-%02d" % n]["status"] == "done" for n in (1,))
    # a planted wrong request turns the same check red
    for planted in ([dict(quick[0], input=dict(quick[0]["input"], resolution="720P"))],
                    [dict(quick[0], input=dict(quick[0]["input"], duration=31))],
                    [dict(quick[0], model="minimax-h3/reference-to-video")],
                    quick + quick):
        assert quick_problems(planted, "happywan/video", "480P", 30, 1), planted


def test_u49_a1_r_vid_8_the_switch_off_leaves_everything_alone(studio):
    run = studio(60).song(60, 15, 30, 45)
    run.engine()
    assert run.logs() == [] and not [s for s in run.sends() if s["input"].get("resolution") == "480P"]
    assert "quick-test" not in run.book.decisions


def test_u49_a1_r_vid_8_lower_cost_two_requests_of_15s_at_768P(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}, quality="lower-cost",
                 longest_clip_s=15).song(60, 15, 30, 45)
    end = run.engine()
    quick = run.sends()
    assert quick_problems(quick, "minimax-h3/reference-to-video", "768P", 15, 2) == []
    assert sorted(s["input"]["duration"] for s in quick) == [15, 15]
    assert not run.sends("2K")
    assert end.decisions["quick-test"]["status"] == "open"
    # 15 seconds is one piece
    other = studio(60, quick_test={"on": True, "seconds": 15}, quality="lower-cost",
                   longest_clip_s=15).song(60, 15, 30, 45)
    other.engine()
    assert quick_problems(other.sends(), "minimax-h3/reference-to-video", "768P", 15, 1) == []


def test_u49_a1_r_vid_8_own_plan_three_of_10s_at_the_smallest_size(studio, install, tmp_path,
                                                                  monkeypatch):
    facts = with_entry(install, tmp_path, monkeypatch)
    run = studio(60, quick_test={"on": True, "seconds": 30}, **facts).song(60, 10, 20, 30, 40, 50)
    end = run.engine()
    quick = run.sends()
    assert quick_problems(quick, FAKE_PLAN, "576P", 10, 3) == []
    assert [s["input"]["duration"] for s in quick] == [10, 10, 10]
    assert end.decisions["quick-test"]["status"] == "open"
    assert not run.sends("720P")
    # planted: the biggest size of the entry is the wrong quick-test size
    assert quick_problems([dict(quick[0], input=dict(quick[0]["input"], resolution="720P"))] + quick[1:],
                          FAKE_PLAN, "576P", 10, 3)


def test_u49_a1_r_vid_8_ultra_is_one_piece_on_standard_happywan_at_480P(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}, quality="ultra",
                 takes_per_clip=2).song(60, 15, 30, 45)
    end = run.engine()
    quick = run.sends()
    assert quick_problems(quick, "happywan/video", "480P", 30, 1) == []
    assert not [s for s in quick if "prime" in s["model"]]
    assert not run.sends("4K") and not run.sends("1080P")
    assert end.decisions["quick-test"]["status"] == "open"


# ── T04-21: stop here, change something, yes ────────────────────────────────

def test_u49_a2_t04_21_stop_here_ends_the_run_with_no_more_spend(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    run.engine()
    before = len(run.kie.sends)
    out = run.answer("Stop here")
    assert out["saved"]
    end = run.engine()
    assert end.finished() and len(run.kie.sends) == before
    assert not run.sends("720P") and not run.sends("1080P")
    assert run.logs("stop") and run.logs("stop")[0]["answer"] == "Stop here"
    assert str(run.folder) not in json.loads((run.folder.parent / "open-runs.json").read_text(
        encoding="utf-8"))


def test_u49_a2_t04_21_stop_here_works_from_the_mini_app_number(studio):
    run = studio(60, quick_test={"on": True, "seconds": 15}).song(60, 15, 30, 45)
    run.engine()
    before = len(run.kie.sends)
    assert run.answer("3", who="mini app")["saved"]        # Stop here is choice 3
    end = run.engine()
    assert end.finished() and len(run.kie.sends) == before
    assert run.logs("stop")


def test_u49_a2_t04_21_change_something_reopens_the_plan_screen(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    run.engine()
    before = len(run.kie.sends)
    # chat: "Change something" asks what, then the words are kept
    first = run.answer("Change something")
    assert not first["saved"] and "change" in first["say"].lower()
    second = run.answer("make the ending happier")
    assert second["saved"]
    end = run.engine()
    assert end.finished() and len(run.kie.sends) == before     # no full video, no more spend
    log = run.logs("reopen-plan")[0]
    assert log["change_words"] == "make the ending happier"
    assert log["answer"] == "Change something"
    assert end.decisions["quick-test"].get("reopen_plan") is True
    reopen = json.loads((run.folder / "control" / "plan-reopen.json").read_text(encoding="utf-8"))
    assert reopen["reopen"] == "plan" and reopen["change_words"] == "make the ending happier"
    assert not run.sends("720P")


def test_u49_a2_t04_21_change_something_from_the_mini_app(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    run.engine()
    before = len(run.kie.sends)
    assert run.answer("Change something: she should be outside", who="mini app")["saved"]
    end = run.engine()
    assert end.finished() and len(run.kie.sends) == before
    assert run.logs("reopen-plan")[0]["change_words"] == "she should be outside"
    assert (run.folder / "control" / "plan-reopen.json").is_file()


def test_u49_a2_t04_21_yes_makes_the_full_video_at_full_size_and_not_the_test_clip(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    run.engine()
    quick = run.sends()
    assert quick_problems(quick, "happywan/video", "480P", 30, 1) == []
    assert run.answer("1", who="mini app")["saved"]            # Yes is choice 1
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    full = [s for s in run.kie.sends[len(quick):]]
    assert full and all(s["input"]["resolution"] == "720P" for s in full)
    assert sorted(s["input"]["duration"] for s in full) == [15, 45]
    # the test clip is not reused by the full join
    assert [w for w in end.items["join"]["waits_for"] if str(w).startswith("quick-")] == []
    assert sorted(n for n in end.items["join"]["waits_for"] if str(n).startswith("clip-")) == [
        "clip-01", "clip-02"]
    assert Path(end.items["join"]["file"]).is_file()
    assert run.logs("yes")


def test_u49_a1_r_vid_8_a_late_sound_still_keeps_the_switch_first(studio):
    """A sound that lands after the first beat: cut-plan never makes the full plan before the question."""
    run = studio(60, quick_test={"on": True, "seconds": 30})
    written = []

    def late(book):
        if not written:
            written.append(True)
            sound_dir = run.folder / "sound"
            sound_dir.mkdir(exist_ok=True)
            (sound_dir / "master.wav").write_bytes(sound(60))
            (sound_dir / "voice.wav").write_bytes(sound(60))
            (sound_dir / "words.json").write_text(json.dumps(words_doc(60, 15, 30, 45)),
                                                  encoding="utf-8")
            book.decision("song-choice", status="answered", answer="Song 1")
        return False

    run.before_beat = late
    end = run.engine()
    assert quick_problems(run.sends(), "happywan/video", "480P", 30, 1) == []
    assert end.decisions["quick-test"]["status"] == "open"
    assert not run.sends("720P")
    assert run.answer("Yes")["saved"]
    end = run.engine()
    assert end.finished()
    assert sorted(s["input"]["duration"] for s in run.kie.sends[len(run.sends("480P")):]) == [15, 45]


# ── the money rules ─────────────────────────────────────────────────────────

def test_u49_a1_r_vid_8_the_test_cost_counts_against_the_clients_limit(studio, install):
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 30, 45)
    run.kie.price = 300                       # what a 480P 30 s clip really costs: 300 credits

    def limit_late(book):
        if (book.items.get("quick-clip-01", {}).get("status") == "done"
                and "spend_limit_usd" not in book.order):
            book._write([{"event": "add", "items": [],
                          "order": dict(book.order, spend_limit_usd=4.6)}])
        return False

    def money_open(run):
        return any(d.get("kind") == "money" and d["status"] == "open" for d in run.decisions.values())

    run.before_beat = limit_late
    end = run.engine()
    assert run.logs("joined")
    assert run.answer("Yes")["saved"]
    end = run.engine(dead=money_open)         # a money card holds the engine awake; stop on it
    # $1.50 quick test + $4.50 full piece 1 is over $4.60, so the money question opens and the full
    # piece is not sent; without the test's cost counted, the first full piece would fit and go out
    money = [d for d in end.decisions.values() if d.get("kind") == "money"]
    assert money and money[0]["status"] == "open"
    assert not run.sends("720P")
    run.replies = {"money-more": "Yes"}
    end = run.engine()
    assert end.finished()
    assert sorted(s["input"]["duration"] for s in run.sends("720P")) == [15, 45]
    assert install.ladder.spent_usd(end) >= 2.9


def test_u49_a1_r_vid_8_with_a_limit_and_no_known_price_nothing_is_sent_before_yes(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}, quality="lower-cost",
                 longest_clip_s=15, spend_limit_usd=10).song(60, 15, 30, 45)
    end = run.engine()
    asked = [d for d in end.decisions.values() if d.get("kind") == "money"]
    assert asked and asked[0]["status"] == "open"      # the H3 price is not in the model list
    assert run.kie.sends == []
    run.replies = {asked[0]["id"]: "Yes"}
    end = run.engine()
    assert quick_problems(run.sends(), "minimax-h3/reference-to-video", "768P", 15, 2) == []


def test_u49_a1_r_vid_8_a_tv_drama_goes_the_same_way(studio):
    run = studio(60, quick_test={"on": True, "seconds": 30}, video="tv", music=False,
                 longest_clip_s=45).song(60, 15, 30, 45, delivery="spoken")
    end = run.engine()
    quick = run.sends()
    assert quick_problems(quick, "happywan/video", "480P", 30, 1) == []
    assert end.decisions["quick-test"]["status"] == "open"
    assert not run.sends("720P")
    assert "quick-voice-piece-01" in json.dumps(quick[0]["input"].get("reference_audio_urls") or [])


# ── the engine's part, and the guard ────────────────────────────────────────

def test_u49_a1_the_engine_runs_this_part_before_the_video_builders(install):
    turns = [work.__module__.split(".")[-1] for work in install.workers()]
    assert turns.index("cut_plan") < turns.index("quick_test")
    assert turns.index("pauses") < turns.index("quick_test") < turns.index("sender")
    assert turns.index("quick_test") < turns.index("video_happywan")


def test_u49_a1_the_plan_of_the_test_ends_at_the_last_gap_at_or_before_30(studio, install):
    """cut_plan.py's own gaps: a gap a little before 30 ends the test there; never past 30."""
    run = studio(60, quick_test={"on": True, "seconds": 30}).song(60, 15, 29.6, 45)
    run.engine()
    state = json.loads((run.folder / "quick-test.json").read_text(encoding="utf-8"))
    assert state["end_s"] == 29.6 and state["end_s"] <= 30
    pieces = state["plan"]["pieces"]
    assert len(pieces) == 1 and pieces[0]["ask_s"] == 30 and pieces[0]["length_s"] == 29.6
    assert pieces[-1]["end"] == state["plan"]["length_s"]
    assert [s["input"]["duration"] for s in run.sends()] == [30]
    # planted: a gap after the second asked never ends the test (the 45 s gap is ignored)
    doc = words_doc(60, 15, 45)
    end, _ = install.quick._end_at(doc["words"], doc["lines"], 60, 30)
    assert abs(end - 15) < 1e-6 and end <= 30
    # planted: a cut past the longest clip is refused by the plan
    state_bad = json.loads(json.dumps(state))
    state_bad["plan"]["pieces"][0]["length_s"] += 20
    assert any(p["length_s"] > state["plan"]["longest_s"] + 1e-9
               for p in state_bad["plan"]["pieces"])


def test_u49_a1_a_planted_missing_switch_never_blocks_the_full_video(studio):
    """Without the quick-test switch the engine's new part does nothing at all; a planted switch
    that holds the full video would leave the run unfinished."""
    plain = studio(20).song(20, 10)
    assert plain.engine().finished()
    assert not plain.logs()
    planted = studio(20, quick_test={"on": True, "seconds": 15}).song(20, 10)
    ends = planted.engine()
    assert ends.decisions["quick-test"]["status"] == "open" and not planted.sends("720P")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
