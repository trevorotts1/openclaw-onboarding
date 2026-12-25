#!/usr/bin/env python3
"""U51: the video road that is driven by the model list (scripts/core/engine/video_generic.py).

R-VID-9  with a fake own-plan entry of 10 seconds a 60-second plan is 6 requests to that model, and what
         is in them comes from the entry; with no entry the choice does not show; lip sync goes the
         cheaper road unless the entry takes a sound; the plan screen gets the one "slower" line; the
         other video makers of today's card go the same way
T04-23   "My own plan" shows only on a profile where one is set up and its entry is complete

Every run is the real engine on a clean install: a fresh scratch folder with the skill, the model lists
and Skill 74 copied from the branch under test, a scratch home and no old run folders. The jobs go to the
fake KIE and the words come from the fake writer, both on this computer: no network, no key, no spend.
The clock is a planted one that moves only when no call is open. Songs, pictures and the cutting of the
sound are other units' work: a small stand-in lands them.

What this cannot prove: that a real maker takes these requests. The fake KIE hands out the forms Skill 74
has of the card's makers, so its own checks run on them. Its form for Veo names no longest prompt: Skill 74
takes the longest from the veo3_fast row's owner cap in the model list (ours, 5,000), with nothing planted
here. No real page of an own plan is complete yet, so that entry is made up.

Also: the shipped mini app and service, driven by a fake studio on loopback, for the owner's plan reaching
the card: the check-in carries the own plan only when it may be picked, the session keeps it, the card
shows and hides the choice, and the plan screen draws the one slower line only for a client who picked it.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u51.py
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
import ast
import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = ("66-kie-image", "67-kie-video", "68-kie-audio")
GB = 1024 ** 3
#: The turns of one beat, in the engine's own order (by file name).
PARTS = ("clips", "cut_plan", "decisions", "ladder", "meter", "pauses", "reference_planner", "sender",
         "story", "video_generic", "writers")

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
ORDER = {"video": "music", "takes_per_clip": 1, "takes_per_request": 2, "characters": 2, "places": 1,
         "products": 1, "see": []}
WORDS = ("I counted every dollar", "nobody knew my name", "the oven stayed cold", "rain on the window",
         "flour on my hands", "we open at six")

#: An own plan whose entry is whole. Not one of its numbers is one that the code could have by itself.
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


# ── a clean install, and a run on it ────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u51-clean-install") / "skills"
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
    from choice_card.intake_card import questionnaire
    from engine import (decisions, ladder, ledger, meter, pauses, planner, sender, song, story, timings,
                        tv_drama, video_generic, writers)
    from engine.testing.fake_kie import FakeClock, FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(video_generic.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(
        skills=skills, card=questionnaire, decisions=decisions, ladder=ladder, ledger=ledger, meter=meter,
        pauses=pauses, planner=planner, sender=sender, song=song, story=story, timings=timings,
        tv=tv_drama, road=video_generic, writers=writers, FakeClock=FakeClock, FakeKie=FakeKie,
        FakeWriter=FakeWriter, workers=ledger._workers)


def with_entry(install, folder, monkeypatch, entry=ENTRY, edit=lambda rows: None, **facts):
    """This install's list of video makers with one more entry in it, put where the engine reads it."""
    doc = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))
    if entry:
        doc["models"].append(dict(copy.deepcopy(entry), **facts))
    edit({row["canonical_model_id"]: row for row in doc["models"]})
    path = folder / "video-list.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(install.ladder.LISTS, "video", path)
    return path


class Clock:
    """A planted clock. The engine's own rest moves it, and only when no call is on its way."""

    def __init__(self, install):
        self.at, self.others = install.FakeClock(), set(threading.enumerate())
        self.time, self.nap, self.start = self.at.time, self.at.sleep, None

    def rest(self, seconds):
        until = time.monotonic() + 60
        while set(threading.enumerate()) - self.others:
            assert time.monotonic() < until, "a call never came back"
            time.sleep(0.0005)
        self.at.sleep(seconds)
        # the ladder's own long wait is 15 minutes: no run here is meant to get that far
        assert self.time() - self.start < 800, "the run never came to rest"


def forms_of(install):
    """(Skill 74's own checker, its form of every model of today's card)."""
    spec = importlib.util.spec_from_file_location(
        "u51_skill_74", install.skills / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py")
    skill = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(skill)
    rows = json.loads((install.skills / "74-kie-live-adapter" / "references" / "kie-model-registry.json")
                      .read_text(encoding="utf-8"))["models"]
    forms = {row["id"]: skill.registry_input_schema(row) for row in rows if row["id"] in (
        "bytedance/seedance-2-5", "bytedance/seedance-2-mini", "veo-3-1")}
    return skill.check, forms


def hands_out(kie, forms):
    """The fake KIE answers with these forms where it is asked for one of them."""
    usual = kie.answer

    def answer(method, path, body):
        model = urllib.parse.unquote(path).replace("/api/v1/models/", "").replace("/schema", "")
        if model not in forms:
            return usual(method, path, body)
        return 200, {"code": 200, "msg": "success", "data": {"openapi": {"paths": {
            "/api/v1/jobs/createTask": {"post": {"requestBody": {"content": {"application/json": {"schema": {
                "properties": {"input": forms[model]}}}}}}}}}}}
    kie.answer = answer


class Dies(BaseException):
    """The engine is gone, in the middle of a beat."""


class Studio:
    """Whole runs on the real engine."""

    def __init__(self, install, tmp, monkeypatch, kie, writer, clock):
        self.at, self.tmp, self.patch, self.kie, self.writer, self.clock = (
            install, tmp, monkeypatch, kie, writer, clock)
        writer.words = self.words
        writer.on("WRITE bible", text=STORY)
        writer.on("WRITE reference-plan", text="no extra pictures")

    def run(self, length, facts, name="run", **order):
        """A run whose sound is ready; `facts` is what the pick on the card put in its order."""
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        run = self.at.planner.plan(self.tmp / "openclaw" / "drama-runs" / name, dict(
            ORDER, length_s=length, writer=road, **dict(facts, **order)), self.clock.time)
        run.decision("song-choice", status="answered", answer="Song 1")
        (run.folder / "sound").mkdir()
        with wave.open(str(run.folder / "sound" / "master.wav"), "wb") as f:
            f.setparams((1, 2, 1000, 0, "NONE", None))
            f.writeframes(bytes(2 * round(length * 1000)))
        return run.folder

    def song(self, length, facts, each=5, keep=None, **order):
        """A song with a line every `each` seconds and a gap between two; `keep` lines are sung."""
        folder, count = self.run(length, facts, **order), length // each
        lines = [("%s %s" % (WORDS[n % len(WORDS)], "again " * (n // len(WORDS)))).strip()
                 for n in range(count)][:keep]
        delivery = self.at.song.make_map([{"name": "Verse 1", "delivery": "sung", "lines": lines}])
        self.at.song.save_map(folder, delivery)
        heard = []
        for n, line in enumerate(lines):
            step = (each - 0.4) / len(line.split())
            heard += [{"word": word, "start": round(n * each + 0.2 + k * step, 3),
                       "end": round(n * each + 0.2 + (k + 1) * step, 3)}
                      for k, word in enumerate(line.split())]
        lines, heard, silent = self.at.timings.lines_of(delivery, heard)
        assert silent == []
        (folder / "sound" / "words.json").write_text(
            json.dumps({"words": heard, "lines": lines}), encoding="utf-8")
        return folder

    def engine(self, folder, *front):
        """Work the run until nothing moves by itself; gives back the run read from the disk. Every
        call is a new engine: its sender and its pauses know nothing of the last one."""
        a = self.at
        found = {w.__module__.split(".")[-1]: w for w in a.workers()}
        assert [name for name in sorted(found) if name in PARTS] == list(PARTS)
        found["sender"] = a.sender.Sender(sleep=self.clock.nap).work
        found["pauses"] = a.pauses.Pauses().work
        turns = []                                         # the beats since the clock last moved

        def goes_on(run):
            turns[:] = [t for t in turns if t == self.clock.time()] + [self.clock.time()]
            assert len(turns) < 2000, "something changes in every beat, so the engine never rests"
            return False

        self.patch.setattr(a.ledger, "_workers", lambda: [
            goes_on, *front, rest, *(found[n] for n in PARTS)])
        self.clock.start = self.clock.time()
        told = a.ledger.engine(clock=self.clock.time, sleep=self.clock.rest)
        assert "error" not in told[str(folder)], told[str(folder)]
        return a.ledger.Ledger(folder, self.clock.time)

    def words(self, body):
        """The fake writer does what its brief says; the fake checker says yes."""
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        if head.startswith("WRITE rewrite-"):
            return "[%s] The same scene in other words." % re.search(r"clip-\d+", head)[0]
        if not head.startswith("WRITE prompt-clip-"):
            return "Fake words for: %s" % head
        return written(said.split("Guidance:")[0], re.search(r"clip-\d+", head)[0])


FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 9


def written(brief, name):
    """A clip prompt that follows its brief, and names its clip at the end."""
    said = [found[1] for found in (
        re.search(r"in the beats:\n(.*)", brief), re.search(r"word for word:\n(Audio1.*)", brief)) if found]
    said += [(line + " " + FILLER)[:420].rstrip() for line in re.findall(r"(?m)^[\d.]+-[\d.]+ s: .*$", brief)]
    text = "\n".join(said + ["Camera and look: slow push in, warm amber light. [%s]" % name])
    least = int(re.search(r"whole prompt is (\d+)", brief)[1])
    return text + (" " + FILLER)[:max(0, least - len(text) + 5)].rstrip()


def rest(run):
    """The stand-in for the units that make the songs, the pictures, the sound pieces and the film."""
    for name, item in list(run.items.items()):
        if (item["status"] != "ready" or item["kind"] == "clip" or name in ("library", "cut-plan")
                or (run.items.get(item.get("checks")) or {}).get("kind") == "text"):
            continue
        path, facts = run.folder / "made" / (name + ".png"), {}
        path.parent.mkdir(exist_ok=True)
        if name.startswith("sound-piece-"):
            path = run.folder / "sound" / ("piece-%s.wav" % name[-2:])
            voice = path.with_name("voice-" + path.name)
            voice.write_bytes(b"the voice alone")
            facts = {"voice_file": str(voice)}
        path.write_text(name, encoding="utf-8")
        run.land(name, file=path, job={"task_id": "job-" + name}, **facts)
    return False


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    a, clock = install, Clock(install)
    with a.FakeKie(clock.time) as kie, a.FakeWriter(clock.time) as writer:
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
        monkeypatch.setattr(a.decisions, "FACES", {})      # no chat and no board in this test
        monkeypatch.setattr(a.decisions, "AWAKE_S", 0)     # and the engine does not sit and wait
        monkeypatch.setattr(a.meter, "METER", a.meter.Meter(
            memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
            disk=lambda folder: 10 ** 12))
        a.writers._POOLS.clear()
        clock.others = set(threading.enumerate())          # the two fakes themselves
        yield Studio(a, tmp_path, monkeypatch, kie, writer, clock)


# ── reading a run back ──────────────────────────────────────────────────────

def pieces_of(run):
    return json.loads((run.folder / "cut-plan.json").read_text(encoding="utf-8"))["pieces"]


def names(links):
    return [link.rsplit("/", 1)[1] for link in links or ()]


def clip_of(send):
    return re.search(r"\[(clip-\d+)\]", send["input"]["prompt"])[1]


def request_problems(run, sends, entry, wide=False):
    """Every way these requests break R-VID-9 for this entry, worked out from the entry, the cut plan and
    the pictures of each piece alone ([] = none)."""
    bad, pieces, longest = [], pieces_of(run), entry["duration_window_seconds"][-1]
    if sorted(map(clip_of, sends)) != ["clip-%02d" % p["piece"] for p in pieces]:
        bad.append("not one request for each piece")
    for send in sends:
        asks, clip = send["input"], run.items[clip_of(send)]
        piece = pieces[int(clip["id"][-2:]) - 1]
        given = [Path(p["file"]).name for p in clip["reference_pictures"]]
        if send["model"] != entry["canonical_model_id"]:
            bad.append("another model")
        if not (piece["length_s"] <= asks["duration"] <= longest and type(asks["duration"]) is int):
            bad.append("a wrong length")
        if asks["resolution"] not in entry["resolutions"]:
            bad.append("a size it does not make")
        if names(asks.get("reference_image_urls")) != given or len(given) > entry["max_reference_images"]:
            bad.append("not the pictures of the legend")
        if len(asks["prompt"]) > entry["vendor_hard_cap_chars"] or not asks["prompt"].startswith(
                clip["legend"]):
            bad.append("not its prompt")
        sound = ["voice-piece-%02d.wav" % piece["piece"]] if entry["max_reference_audios"] else []
        if names(asks.get("reference_audio_urls")) != sound or ("Audio1" in asks["prompt"]) != bool(sound):
            bad.append("not its sound")
        if asks["aspect_ratio"] != ("16:9" if wide else "9:16"):
            bad.append("the wrong shape")
    return bad


def changed(sends, **input_):
    """The same requests with something planted in the first one."""
    return [dict(sends[0], input=dict(sends[0]["input"], **input_))] + sends[1:]


# ── U51-A1  R-VID-9: the client's own plan as a video maker ─────────────────

def test_u51_a1_r_vid_9_a_60_second_plan_is_6_requests_to_that_model(studio, tmp_path, monkeypatch):
    with_entry(studio.at, tmp_path, monkeypatch)
    facts = studio.at.road.order_facts("own-plan", env=KEY)
    assert (facts["video_model"], facts["longest_clip_s"]) == (PLAN, 10)
    run = studio.engine(studio.song(60, facts))
    assert run.finished(), [(i["id"], i["status"], i.get("error")) for i in run.items.values()
                            if i["status"] != "done"]
    sends = studio.kie.sends
    assert [p["length_s"] for p in pieces_of(run)] == [10] * 6
    assert len(sends) == 6 == len(studio.kie.jobs) and {s["model"] for s in sends} == {PLAN}
    assert request_problems(run, sends, ENTRY) == []
    assert max(s["at"] for s in sends) - min(s["at"] for s in sends) < 10          # all at once
    assert {s["input"]["resolution"] for s in sends} == {"720P"}                   # the usual size
    assert all(names(s["input"]["reference_image_urls"]) for s in sends)
    clips = [i for i in run.items.values() if i["kind"] == "clip"]
    assert {i["lip_sync"] for i in clips} == {"close-ups"}         # it takes no sound: R-LIP-5
    assert {i["length_s"] for i in clips} == {10}

    # the check goes red on every planted mistake
    first = sends[0]["input"]
    for planted, why in ((sends[1:], "one request"), (sends + sends[:1], "one request"),
                         ([dict(sends[0], model="fake-plan/video-2")] + sends[1:], "another model"),
                         (changed(sends, duration=9), "length"), (changed(sends, duration=11), "length"),
                         (changed(sends, duration=10.0), "length"),
                         (changed(sends, resolution="1080P"), "size"),
                         (changed(sends, reference_image_urls=first["reference_image_urls"][::-1]), "legend"),
                         (changed(sends, reference_audio_urls=["x/voice-piece-01.wav"]), "sound"),
                         (changed(sends, prompt=first["prompt"] + "x" * 3000), "prompt"),
                         (changed(sends, aspect_ratio="16:9"), "shape")):
        assert why in " ".join(request_problems(run, planted, ENTRY)), why


def test_u51_a1_r_vid_9_a_maker_that_hears_moves_the_mouths_itself(studio, tmp_path, monkeypatch):
    with_entry(studio.at, tmp_path, monkeypatch, max_reference_audios=1)
    hears = dict(ENTRY, max_reference_audios=1)
    run = studio.engine(studio.song(30, studio.at.road.order_facts("own-plan", env=KEY), shape="16:9"))
    assert run.finished() and request_problems(run, studio.kie.sends, hears, wide=True) == []
    assert {i["lip_sync"] for i in run.items.values() if i["kind"] == "clip"} == {"sound"}
    # planted: the full song where only the voice belongs, and no sound at all
    for links in (["x/piece-01.wav"], []):
        assert "not its sound" in request_problems(
            run, changed(sorted(studio.kie.sends, key=clip_of), reference_audio_urls=links), hears, True)


def test_u51_a1_a_piece_where_nobody_sings_gets_the_music(studio, tmp_path, monkeypatch):
    with_entry(studio.at, tmp_path, monkeypatch, max_reference_audios=1)
    run = studio.engine(studio.song(20, studio.at.road.order_facts("own-plan", env=KEY), keep=2))
    assert run.finished()
    sends, sung = sorted(studio.kie.sends, key=clip_of), [bool(p["lines"]) for p in pieces_of(run)]
    assert len(sends) == len(sung) and set(sung) == {True, False}
    for number, (send, voice) in enumerate(zip(sends, sung), 1):
        assert names(send["input"]["reference_audio_urls"]) == [
            "%spiece-%02d.wav" % ("voice-" if voice else "", number)]
        assert ("Audio1 is the music" in send["input"]["prompt"]) == (not voice)


def test_u51_a1_a_tv_drama_goes_the_same_way(studio, tmp_path, monkeypatch):
    with_entry(studio.at, tmp_path, monkeypatch, max_reference_audios=1)
    folder = studio.run(20, studio.at.road.order_facts("own-plan", env=KEY), video="tv", music=False)
    said = [("MAYA", "I counted it twice."), ("Tasha", "And it is not enough?"), ("MAYA", "It never is."),
            ("Tasha", "Then teach the class.")]
    (folder / "sound" / "words.json").write_text(json.dumps(studio.at.tv.words_document({"placements": [
        dict(line=n, scene=1, act=1, speaker=who, feeling="quiet", gap_s=1, words=text, start=5.0 * (n - 1),
             end=5.0 * n - 1) for n, (who, text) in enumerate(said, 1)]})), encoding="utf-8")
    run = studio.engine(folder)
    assert run.finished() and all(piece["lines"] for piece in pieces_of(run))
    assert request_problems(run, studio.kie.sends, dict(ENTRY, max_reference_audios=1)) == []


def test_u51_a1_text_only_makers_get_words_and_nothing_else(studio, tmp_path, monkeypatch):
    """The plan of today's list, as it will be once its page says how long a clip and a prompt may be."""
    whole = {"duration_window_seconds": 10, "vendor_hard_cap_chars": 4000}
    with_entry(studio.at, tmp_path, monkeypatch, entry=None, edit=lambda rows: rows[
        "agnes-video-3.0-preview"].update(whole))
    facts = studio.at.road.order_facts("own-plan", env={"AGNES_AI_API_KEY": "a-fake-one"})
    run = studio.engine(studio.song(20, facts))
    assert run.finished() and len(studio.kie.sends) == 2
    for send in studio.kie.sends:
        assert send["model"] == "agnes-video-3.0-preview"
        assert set(send["input"]) == {"prompt", "duration", "resolution", "aspect_ratio"}
        assert (send["input"]["duration"], send["input"]["resolution"]) == (10, "1080P")


# what the entry says is what is asked for

def test_u51_a1_the_length_comes_from_the_entry(install):
    def asks(window, *needed):
        return [install.road._seconds({"duration_window_seconds": window}, n) for n in needed]

    for window in ([4, 15], "4-15s", "4–15 seconds", "4-15s (default 6)", "4-15s (or -1 auto)"):
        assert asks(window, 2, 4, 9, 15) == [4, 4, 9, 15], window
    for window in ("4, 6, 8s (default 8)", [4, 6, 8]):
        assert asks(window, 2, 5, 7, 8) == [4, 6, 8, 8], window
    assert asks("5s or 10s", 3, 6) == [5, 10] and asks(10, 3, 10) == [10, 10] == asks("10", 3, 10)


def test_u51_a1_the_size_comes_from_the_entry(install):
    def size(sizes, **order):
        return install.road._size(order, {"resolutions": sizes})

    seedance, veo = ["480p", "720p", "1080p"], ["720p (base)", "1080p upgrade", "4K upgrade"]
    assert [size(s) for s in (seedance, veo, ["1080P"], ["540P", "576P"])] == ["720p", "720p", "1080P", "576P"]
    assert size(seedance, resolution="1080P") == size(veo, resolution="1080P") == "1080p"
    assert size(veo, quality="ultra") == "4K" and size(seedance, quality="ultra") == "1080p"
    assert size(seedance, quality="own-plan") == "720p" == size(seedance, quality="lower-cost")


def typed_limits(source, known):
    """Numbers and size words of the entries that are written into this code."""
    return [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and (
        type(n.value) in (int, float) and n.value in known
        or isinstance(n.value, str) and re.fullmatch(r"(?i)\d+[pk]", n.value))]


def test_u51_a1_no_limit_is_typed_into_the_code(install):
    rows = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))["models"]
    known = {n for row in rows for n in install.road._lengths(row)[0][-1:]} | {
        row.get(k) for row in rows for k in ("vendor_hard_cap_chars", "max_reference_images")} - {None, 0, 1, 2}
    assert {10, 30, 8, 15} <= known
    source = Path(install.road.__file__).read_text(encoding="utf-8")
    assert typed_limits(source, known) == []
    assert typed_limits(source + "\nLONGEST, SIZE = 10, '720P'\n", known) == [10, "720P"]


# the other video makers of today's card

@pytest.mark.parametrize("choice, model, sent_as, seconds, most, sound, picked, size", [
    ("seedance-2-5", "bytedance/seedance-2-5", "bytedance/seedance-2-5", [30, 30], 30, True, "1080P", "1080p"),
    ("seedance-2-0-mini", "bytedance/seedance-2-mini", "bytedance/seedance-2-mini", [15] * 4, 9, True,
     "1080P", "720p"),                                     # the biggest it makes
    ("veo-3-1", "veo3_fast", "veo-3-1", [6] * 12, 3, False, "4K", "4k")])
def test_u51_a1_r_vid_9_the_other_makers_of_the_card_go_the_same_way(
        studio, choice, model, sent_as, seconds, most, sound, picked, size):
    facts = studio.at.road.order_facts(choice, env={})
    assert facts["video_model"] == model
    check, forms = forms_of(studio.at)
    hands_out(studio.kie, forms)
    run, form = studio.engine(studio.song(60, facts, resolution=picked)), forms[sent_as]
    assert run.finished(), [(i["id"], i["status"], i.get("error")) for i in run.items.values()
                            if i["status"] != "done"]
    sends = sorted(studio.kie.sends, key=clip_of)
    assert [s["input"]["duration"] for s in sends] == seconds and {s["model"] for s in sends} == {sent_as}
    for send in sends:
        asks = send["input"]
        assert check(form, asks) == [] and set(asks) <= set(form["properties"]) | {"model"}
        given = asks.get("image_urls") or asks.get("reference_image_urls")
        assert 0 < len(given) <= most and asks["resolution"] == size
        assert names(given) == [Path(p["file"]).name for p in run.items[clip_of(send)]["reference_pictures"]]
        assert bool(asks.get("reference_audio_urls")) == sound == ("Audio1" in asks["prompt"])
        if choice == "veo-3-1":
            assert (asks["model"], asks["generation_type"]) == ("veo3_fast", "REFERENCE_2_VIDEO")
    assert check(form, dict(sends[0]["input"], resolution="720P", duration=7.5))   # the form can say no
    assert studio.at.road.plan_line(choice, env={}) is None        # nobody said that these are slower


def test_u51_a1_the_roads_of_happywan_and_h3_are_not_touched(studio):
    for quality in ("best", "lower-cost", "ultra"):
        assert studio.at.road.order_facts(quality, env={}) is None
    run = studio.engine(studio.song(20, {"longest_clip_s": 45, "quality": "best"}))
    clip = run.items["clip-01"]
    assert (clip["status"], clip.get("request"), clip.get("error")) == ("ready", None, None)


# no Kling, whatever a list holds

@pytest.mark.parametrize("facts", [
    {"canonical_model_id": "kling-9/video"}, {"display_name": "Kling 9"}, {"family": "kling"},
    {"model_enum": ["kling-9.0"]}, {"aliases": ["KLING 9"]}])
def test_u51_a1_no_kling_is_offered_or_sent(studio, tmp_path, monkeypatch, facts):
    with_entry(studio.at, tmp_path, monkeypatch, **facts)
    assert studio.at.road.own_plan({"own_plan_ready": True}, KEY) is None
    assert studio.at.road.order_facts("own-plan", env=KEY) is None
    run = studio.engine(studio.song(20, {      # and an order that came with one all the same
        "video_model": facts.get("canonical_model_id", PLAN), "longest_clip_s": 10, "quality": "own-plan"}))
    assert studio.kie.sends == []
    assert run.items["clip-01"]["error"] == "no Kling model is sent"


def test_u51_a1_no_kling_behind_the_name_of_a_family(install, monkeypatch):
    from choice_card.video_models import video_models
    monkeypatch.setattr(video_models, "MODELS", [
        dict(m, kie_model="kling-9/video") if m.get("kie_tier") else m for m in video_models.MODELS])
    assert install.road.order_facts("veo-3-1", env={}) is None
    assert install.road.order_facts("seedance-2-5", env={})


@pytest.mark.parametrize("hole, left", [
    ({"duration_window_seconds": None}, "longest_clip"), ({"resolutions": []}, "sizes")])
def test_u51_a1_a_maker_of_the_card_without_a_length_or_a_size_is_not_used(
        install, tmp_path, monkeypatch, hole, left):
    with_entry(install, tmp_path, monkeypatch, entry=None, edit=lambda rows: rows[
        "bytedance/seedance-2-5"].update(hole))
    assert install.road.order_facts("seedance-2-5", env={}) is None
    row = install.ladder._row(install.ladder._catalogs(), "video", "bytedance/seedance-2-5")
    assert install.road.problem(row).endswith("does not hold: " + left)


def test_u51_a1_a_damaged_entry_is_a_plain_refusal_not_a_raise(install):
    for row in ({}, {"canonical_model_id": "fake/video"},
                {"duration_window_seconds": "not seconds", "resolutions": []}):
        assert install.road.problem(row).endswith("does not hold: longest_clip, sizes")
    assert install.road._family({}) == {}
    assert install.road._seconds({}, 7) == 7


# an entry with a hole

def test_u51_a1_r_reg_4_nothing_is_sent_while_the_entry_has_a_hole(studio, tmp_path, monkeypatch):
    """The entry in today's list. The run goes on by itself once the entry is whole."""
    folder = studio.song(20, {"video_model": "agnes-video-3.0-preview", "longest_clip_s": 10})
    run = studio.engine(folder)
    assert studio.kie.sends == [] and {run.items["clip-0%d" % n]["error"] for n in (1, 2)} == {
        "its entry in the model list does not hold: longest_clip, prompt_limit"}
    told = run.path.read_text(encoding="utf-8")
    assert studio.engine(folder).path.read_text(encoding="utf-8").count("does not hold") == (
        told.count("does not hold")) == 2                          # said once for each piece
    with_entry(studio.at, tmp_path, monkeypatch, entry=None, edit=lambda rows: rows[
        "agnes-video-3.0-preview"].update(duration_window_seconds=[4, 10], vendor_hard_cap_chars=4000))
    run = studio.engine(folder)
    assert run.finished() and len(studio.kie.sends) == 2 and run.items["clip-01"]["error"] is None


# money

def limit_comes_late(run):
    """The client sets a spending limit when the pictures are paid for."""
    if run.items.get("library", {}).get("status") == "done" and "spend_limit_usd" not in run.order:
        run.order = dict(run.order, spend_limit_usd=5)
    return False


def until_asked(studio, folder, *front):
    """Work the run until a money question has been open for a minute. While a clip waits for its answer
    the engine stays awake, so it is stopped here. Gives back the run and the open question."""
    def asked(run):
        if any(d["status"] == "open" and studio.clock.time() - max(d["opened_at"], studio.clock.start) > 60
               for d in run.decisions.values()):
            raise Dies
        return False

    try:
        studio.engine(folder, *front, asked)
    except Dies:
        pass
    run = studio.at.ledger.Ledger(folder, studio.clock.time)
    (question,) = [d for d in run.decisions.values() if d["status"] == "open"]
    assert question["kind"] == "money" and not run.finished()
    return question


@pytest.mark.parametrize("pricing, order, late", [
    ({}, {"spend_limit_usd": 5}, ()),                      # no price, asked before the first picture
    ({}, {}, (limit_comes_late,)),                         # no price, asked before the first clip
    ({"usd_per_second": {"720P": 2}}, {}, (limit_comes_late,))])                   # $40, over the limit
def test_u51_a1_nothing_is_paid_before_the_client_says_yes(
        studio, tmp_path, monkeypatch, pricing, order, late):
    with_entry(studio.at, tmp_path, monkeypatch, pricing=pricing, plan_rule={"agent_plan": "In the plan."})
    folder = studio.song(20, studio.at.road.order_facts("own-plan", env=KEY), **order)
    for reply in ("No", "Yes"):                            # a No can be taken back
        question = until_asked(studio, folder, *late)
        assert studio.kie.sends == [] and len(question["options"]) == 2
        assert studio.at.decisions.answer(folder, question["id"], reply, "question box")["saved"]
    run = studio.engine(folder, *late)
    assert run.finished() and len(studio.kie.sends) == len(pieces_of(run)) == 2


def test_u51_a1_a_known_price_within_the_limit_asks_nothing(studio, tmp_path, monkeypatch):
    with_entry(studio.at, tmp_path, monkeypatch, pricing={
        "usd_per_second": {"576P": 0.02, "720P": 0.03}, "credits_per_second": {"576P": 4, "720P": 6},
        "source_url": PAGE})
    run = studio.engine(studio.song(20, studio.at.road.order_facts("own-plan", env=KEY), spend_limit_usd=5))
    assert run.finished() and not [d for d in run.decisions.values() if d.get("kind") == "money"]


# the engine dies

@pytest.mark.parametrize("when", ["the first request is written", "every clip is sent"])
def test_u51_a1_an_engine_that_dies_never_sends_a_piece_twice(studio, tmp_path, monkeypatch, when):
    with_entry(studio.at, tmp_path, monkeypatch)
    studio.kie.seconds = 60
    folder = studio.song(60, studio.at.road.order_facts("own-plan", env=KEY))

    def dies(run):
        clips = [i for i in run.items.values() if i["kind"] == "clip"]
        if any(i.get("request") for i in clips) if when.startswith("the first") else all(
                i["status"] == "sent" for i in clips):
            raise Dies
        return False

    with pytest.raises(Dies):
        studio.engine(folder, dies)
    assert len(studio.kie.jobs) == (0 if when.startswith("the first") else 6)
    run = studio.engine(folder)
    assert run.finished() and len(studio.kie.jobs) == 6 == len(studio.kie.sends)
    assert request_problems(run, studio.kie.sends, ENTRY) == []


# after the ladder

def test_u51_a1_what_the_ladder_makes_of_a_piece_still_fits_the_maker(studio, tmp_path, monkeypatch):
    """A piece that fails 5 times is cut in two. This maker makes 8 or 10 seconds and nothing shorter, and
    its prompts are short: the halves are asked for as 8, and the new words are told the limit."""
    entry = dict(ENTRY, duration_window_seconds="8s or 10s", vendor_hard_cap_chars=2000)
    with_entry(studio.at, tmp_path, monkeypatch, entry)
    studio.kie.on("[clip-01]", fail=True, times=5)
    run = studio.engine(studio.song(20, studio.at.road.order_facts("own-plan", env=KEY)))
    assert run.finished(), [(i["id"], i["status"], i.get("error")) for i in run.items.values()
                            if i["status"] != "done"]
    sends = [s["input"] for s in studio.kie.sends if clip_of(s) == "clip-01"]
    assert [s["duration"] for s in sends] == [10] * 5 + [8, 8]
    halves = [run.items[name] for name in ("clip-01", "clip-01-2")]
    assert [i["length_s"] for i in halves] == [8, 8] and halves[1]["duration_s"] == 5  # the join's number
    assert run.items["rewrite-clip-01-1"]["max_chars"] == 1800
    assert len(studio.kie.sends) == 8


def test_u51_a1_the_engine_runs_this_part_before_the_writers(install):
    turns = [work.__module__.split(".")[-1] for work in install.workers()]
    assert turns.index("pauses") < turns.index("sender") < turns.index("video_generic") < turns.index("writers")


# ── U51-A2  T04-23: "My own plan" shows only where it is set up and complete ─

def shown(install, profile, env=()):
    """Is "My own plan" one of the video makers on the card of this computer? The card gets what the road
    says, as profile["own_plan_ready"]."""
    ready = bool(install.road.own_plan(profile, dict(env)))
    tools = install.card.Questionnaire(install.card.load_questions()).which_tools(
        dict(profile, own_plan_ready=ready))
    return "own-plan" in [choice["id"] for choice in tools["video_maker"]["choices"]]


def test_u51_a2_t04_23_only_where_a_plan_is_set_up_and_its_entry_is_complete(install, tmp_path, monkeypatch):
    today = {"models_list": str(install.skills / "67-kie-video" / "models.json")}
    key = {"AGNES_AI_API_KEY": "a-fake-one"}
    assert not shown(install, {}, key) and not shown(install, today, key)          # today's list: a hole
    assert not shown(install, dict(today, own_plan_ready=True))
    whole = {"models_list": str(with_entry(install, tmp_path, monkeypatch))}
    for profile in ({}, whole):                            # the engine's own list, and the profile's
        assert shown(install, profile, KEY) and shown(install, dict(profile, own_plan_ready=True))
        assert not shown(install, profile) and not shown(install, profile, {"FAKE_PLAN_KEY": ""})
        assert not shown(install, dict(profile, own_plan_ready=False), KEY)
        assert not shown(install, profile, key)            # the key of another plan
    with_entry(install, tmp_path, monkeypatch, entry=None, edit=lambda rows: rows.pop("agnes-video-3.0-preview"))
    (tmp_path / "none.json").write_text(json.dumps({"models": []}), encoding="utf-8")
    assert not shown(install, {"models_list": str(tmp_path / "none.json")}, KEY)   # no entry at all
    # planted: a card that asks only one half of the question shows it too soon
    half = install.card.Questionnaire(install.card.load_questions()).which_tools(dict(today, own_plan_ready=True))
    assert "own-plan" in [choice["id"] for choice in half["video_maker"]["choices"]]


HOLES = {"model_id": {"canonical_model_id": ""}, "longest_clip": {"duration_window_seconds": None},
         "sizes": {"resolutions": []}, "prompt_limit": {"vendor_hard_cap_chars": None},
         "picture_inputs": {"max_reference_images": None}, "sound_inputs": {"max_reference_audios": None},
         "price_or_plan_rule": {"pricing": {}}}


@pytest.mark.parametrize("fact", FACTS)
def test_u51_a2_t04_23_any_hole_in_the_entry_hides_it(install, tmp_path, monkeypatch, fact):
    for hole in (HOLES[fact], {"sources": dict(ENTRY["sources"], **{fact: None})}):
        with_entry(install, tmp_path, monkeypatch, **hole)
        assert not shown(install, {}, KEY) and not shown(install, {"own_plan_ready": True})
        assert install.road.order_facts("own-plan", env=KEY) is None
        assert install.road.plan_line("own-plan", env=KEY) is None
    with_entry(install, tmp_path, monkeypatch)
    assert shown(install, {}, KEY)


def test_u51_a1_r_vid_9_the_plan_screen_says_in_one_line_that_it_is_slower_and_why(
        install, tmp_path, monkeypatch):
    with_entry(install, tmp_path, monkeypatch)
    card = next(c["text"] for q in install.card.load_questions()["questions"] if q["id"] == "quality"
                for c in q["which_tools"]["video_maker"]["choices"] if c["id"] == "own-plan")
    line = install.road.plan_line("own-plan", env=KEY)
    assert line == card and "\n" not in line and "Slower." in line and "10-second pieces" in line
    with_entry(install, tmp_path, monkeypatch, duration_window_seconds=[4, 12])
    assert "12-second pieces" in install.road.plan_line("own-plan", env=KEY)       # the entry's number
    assert install.road.plan_line("best", env=KEY) is None and install.road.plan_line("own-plan", env={}) is None


# ── U51-A3  T04-23 in the shipped mini app: the own plan reaches the card and the plan screen ──
# The real box (shared-bridge/studio_bridge.py), the real service (mini-app/service) and the real page
# (mini-app/ui/studio.js), on a fresh copy with the real model lists and Skill 74 beside them. The box
# talks to a fake studio on this computer; the page loads the shipped studio.js with a small stand-in
# for the screen and sends its calls to the real service. A fresh copy, an empty home and no keys:
# what a clean install shows.

BOX = r"""
import io, json, os, pathlib, sys
from contextlib import redirect_stdout, redirect_stderr

job = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
sys.path.insert(0, str(pathlib.Path(job["skill"]) / "shared-bridge"))
import studio_bridge as SB

seen = []


def http(method, url, *, key=None, body=None, timeout=20):
    seen.append({"method": method, "url": url, "key": key, "body": body or {}})
    if url.endswith("/checkin"):
        return 200, {"ok": True, "line": None}
    return 404, {"ok": False}


SB._http = http
pathlib.Path(job["runs"]).mkdir(parents=True, exist_ok=True)
out, err = io.StringIO(), io.StringIO()
rc = 0
with redirect_stdout(out), redirect_stderr(err):
    try:
        rc = SB.main(["poll", "--base-url", job["base_url"], "--skill-root", job["skill"],
                      "--runs", job["runs"], "--client-dir", job["client_dir"], "--db", job["db"]])
    except SystemExit as exc:
        rc = exc.code or 0
pathlib.Path(job["out"]).write_text(json.dumps(
    {"rc": rc, "seen": seen, "stdout": out.getvalue(), "stderr": err.getvalue()}), encoding="utf-8")
"""

PAGE = r"""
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
      try {
        return new Response(readFileSync(`${job.skill}/mini-app/ui${new URL(request.url).pathname}`), { status: 200 });
      } catch { return new Response('', { status: 404 }); }
    },
  },
};
const worker = (await load('service/src/index.js')).default;
const service = (path, init) => worker.fetch(new Request(ORIGIN + path, init), env);
const sent = [];
const refused = [];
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
globalThis.location = { hash: job.link ? new URL(job.link).hash : '', origin: ORIGIN, pathname: '/' };
globalThis.history = { replaceState(_, __, next) { location.hash = next; } };

const questions = JSON.parse(readFileSync(`${job.skill}/mini-app/ui/questions.json`, 'utf8')).questions;
const settle = async () => { for (let quiet = 0; quiet < 4;) { await new Promise((r) => setTimeout(r, 1)); quiet = busy ? 0 : quiet + 1; } };
const nodes = (tag) => walk(frame.main).filter((n) => n.tagName === tag);
const labelOf = (input) => walk(nodes('LABEL').find((n) => n.attrs.for === input.attrs.id));
const words = (n) => walk(n).map((x) => x.textContent).filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
const raw = (n) => (n.textContent || '') + (n.children || []).map(raw).join('');

/** What the client sees now. */
function look() {
  const h1 = (nodes('H1')[0] || {}).textContent;
  const question = questions.find((q) => q.title === h1);
  return {
    h1, id: question ? question.id : h1, text: words(frame.main),
    running: (nodes('P').find((n) => n.attrs.class === 'running') || {}).textContent || '',
    choices: nodes('INPUT').filter((n) => n.attrs.type === 'radio' || n.attrs.type === 'checkbox').map((n) => {
      const label = labelOf(n);
      const of = (name) => (label.find((x) => (x.attrs.class || '').split(' ').includes(name)) || {}).textContent;
      return { id: n.attrs.id, text: (of('label') || '').trim(), picked: n.checked };
    }),
    buttons: nodes('BUTTON').filter((n) => !n.disabled).map((n) => n.textContent),
    actionButtons: nodes('DIV').filter((n) => (n.attrs.class || '').split(' ').includes('actions'))
      .flatMap((n) => walk(n).filter((x) => x.tagName === 'BUTTON' && !x.disabled).map((x) => x.textContent)),
    planLines: nodes('P').filter((n) => (n.attrs.class || '').split(' ').includes('plan-line')).map((n) => ({
      text: words(n),
      qids: walk(n).filter((x) => x.tagName === 'BUTTON').map((x) => x.attrs['data-change'] || ''),
    })),
  };
}
const makers = () => look().choices.filter((c) => c.id.startsWith('q-video-maker-')).map((c) => c.text);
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
async function tapPlan(qid) {
  const b = walk(frame.main).find((n) => n.tagName === 'BUTTON' && n.attrs['data-change'] === qid);
  if (!b) throw new Error(`no plan line for ${qid} on: ${look().text}`);
  await b.fire('click');
  await settle();
  return look();
}
const GREEN = 'Use the recommended answer';
const next = () => tap(look().buttons.includes('Next') || !look().buttons.includes('Read the recap') ? 'Next' : 'Read the recap');
/** Go through the card, one tap or one sentence at a time, to `stop`. */
async function goTo(stop, how = {}) {
  for (let k = 0; k < 40; k += 1) {
    const now = look();
    if (now.id === stop) return;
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
const linkKey = () => new URLSearchParams(location.hash.slice(1)).get('k');

const page = await load('ui/studio.js');   // the page starts itself
await settle();
const start = () => tap('Order a new video');

const answer = await (async () => { /*STEPS*/ })();
writeFileSync(job.world, JSON.stringify(world));
writeFileSync(job.out, JSON.stringify({ answer: answer ?? null, sent, refused }));
process.exit(0);
"""

MINE = "agnes-video-3.0-preview"                          # the real own-plan row of today's list
PLAN_KEY_ENV = "AGNES_AI_API_KEY"
PLAN_KEY = "sk-stand-in-plan-key-for-one-test-0001"
MACHINE_KEY = "ds-stand-in-machine-key-0001"
PLAN_LINE_10 = "Use my own plan. Slower. Scenes are cut into 10-second pieces."
CLIENT_ID = "c-" + "a1" * 16


def build_master(folder):
    """One clean copy of the skill beside the model lists, taken from the branch under test."""
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    skills = folder / "skills"
    skill = skills / SKILL.name
    for part in ("shared-bridge", "mini-app/ui", "mini-app/service/src", "scripts/core"):
        shutil.copytree(SKILL / part, skill / part, ignore=junk)
    (skill / "references").mkdir(parents=True)
    shutil.copy(SKILL / "references" / "quality-modes.json", skill / "references" / "quality-modes.json")
    for name in LISTS:
        (skills / name).mkdir(parents=True)
        shutil.copy(SKILLS / name / "models.json", skills / name / "models.json")
    shutil.copytree(SKILLS / "74-kie-live-adapter", skills / "74-kie-live-adapter", ignore=junk)
    return folder


@pytest.fixture(scope="module")
def master(tmp_path_factory):
    return build_master(tmp_path_factory.mktemp("u51-app-master"))


class App:
    """One clean install for one scenario, with its own fresh client."""

    def __init__(self, folder, master):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.skills = self.folder / "skills"
        shutil.copytree(master / "skills", self.skills)
        self.skill = self.skills / SKILL.name
        for name in ("client", "runs", "openclaw", "data", "browsers"):
            (self.folder / name).mkdir()
        self.client = self.folder / "client"
        self.world = self.folder / "browsers" / "world.json"
        self.world.write_text('{"kv": {}, "r2": {}}', encoding="utf-8")
        self.count = 0
        self.env = {"DS_ADMIN_KEY": "admin-value-for-tests"}
        self.link = ""
        self.machine = ""
        self.link = self.browse("""
          const res = await service('/api/studio/admin/link', { method: 'POST', body: JSON.stringify(
            { admin_key: env.DS_ADMIN_KEY, client_id: %s }) });
          return (await res.json()).link;""" % json.dumps(CLIENT_ID))
        self.machine = self.browse("""
          const c = await (await service('/api/studio/admin/pairing-code', { method: 'POST', body: JSON.stringify(
            { admin_key: env.DS_ADMIN_KEY, client_id: %s }) })).json();
          const p = await service('/api/studio/pair', { method: 'POST', body: JSON.stringify(
            { code: c.code, computer_name: 'test-box' }) });
          return (await p.json()).key;""" % json.dumps(CLIENT_ID))

    def name(self, prefix):
        self.count += 1
        return "%s-%d" % (prefix, self.count)

    def change_list(self, edit):
        path = self.skills / "67-kie-video" / "models.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        edit(next(r for r in doc["models"] if r["canonical_model_id"] == MINE))
        path.write_text(json.dumps(doc), encoding="utf-8")

    def make_complete(self, longest=(4, 10)):
        """A planted complete own-plan entry; its numbers are none the code could know by itself."""
        self.change_list(lambda row: row.update(duration_window_seconds=list(longest),
                                                vendor_hard_cap_chars=2500, max_reference_images=3))

    def box(self, env=None, docs=None):
        """One real poll on the real bridge against the fake studio on this computer."""
        name = self.name("box")
        here = self.folder / "browsers" / name
        home = here / "home"
        home.mkdir(parents=True)
        machine = home / ".drama-studio" / "machine.key"
        machine.parent.mkdir()
        machine.write_text(MACHINE_KEY + "\n", encoding="utf-8")
        for rel, text in (docs or {}).items():
            path = home / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        job = {"skill": str(self.skill), "runs": str(self.folder / "runs"), "client_dir": str(self.client),
               "base_url": "http://127.0.0.1:9", "db": str(here / "studio.db"), "out": str(here / "out.json")}
        job_path, script = here / "job.json", here / "box.py"
        job_path.write_text(json.dumps(job), encoding="utf-8")
        script.write_text(BOX, encoding="utf-8")
        child = {"HOME": str(home), "PATH": os.environ["PATH"], "TMPDIR": str(here), "LANG": "en_US.UTF-8",
                 "PYTHONDONTWRITEBYTECODE": "1", "OPENCLAW_HOME": str(self.folder / "openclaw"),
                 "OPENCLAW_DATA_ROOT": str(self.folder / "data"), "DS_ENDPOINTS": "127.0.0.1"}
        child.update(env or {})
        proc = subprocess.run([sys.executable, str(script), str(job_path)], capture_output=True, text=True,
                              timeout=120, env=child)
        assert proc.returncode == 0, proc.stderr[-2000:]
        got = json.loads((here / "out.json").read_text(encoding="utf-8"))
        assert got["rc"] == 0 and got["stderr"].strip() == "", (got["rc"], got["stderr"][-2000:])
        assert all(s["url"].startswith("http://127.0.0.1:9/api/studio/checkin") for s in got["seen"]), got["seen"]
        assert got["seen"], "the box sent no check-in"
        return got

    def browse(self, steps):
        name = self.name("browser")
        script, job, out = (self.folder / "browsers" / (name + end) for end in (".mjs", ".job.json", ".out.json"))
        script.write_text(PAGE.replace("/*STEPS*/", steps), encoding="utf-8")
        job.write_text(json.dumps({"skill": str(self.skill), "world": str(self.world), "out": str(out),
                                   "link": self.link, "env": self.env, "offer": "The cookie class, learn to decorate",
                                   "moms": "Moms who want a fun day out."}), encoding="utf-8")
        proc = subprocess.run(["node", str(script), str(job)], capture_output=True, text=True, timeout=90)
        assert proc.returncode == 0 and out.exists(), proc.stderr[-3000:]
        got = json.loads(out.read_text(encoding="utf-8"))
        assert got["refused"] == [], "an outside address was asked for"
        return got["answer"]

    def say(self, bodies):
        """The bodies a real box sent, posted to the real service with the paired computer's key."""
        got = self.browse("""
          const m = %s;
          const out = [];
          for (const body of %s) {
            const res = await service('/api/studio/checkin', { method: 'POST',
              headers: { 'x-ds-key': m, 'content-type': 'application/json' }, body: JSON.stringify(body) });
            out.push([res.status, (await res.json()).ok]);
          }
          return out;""" % (json.dumps(self.machine), json.dumps(bodies)))
        assert all(status == 200 and ok for status, ok in got), got
        return got

    def session(self):
        """GET /api/studio/session through the real service, with the client's own link key."""
        return self.browse("""
          const res = await service('/api/studio/session', { headers: { 'x-ds-key': linkKey() } });
          return { status: res.status, body: await res.json() };""")

    def forget_draft(self):
        world = json.loads(self.world.read_text(encoding="utf-8"))
        world["r2"] = {k: v for k, v in world["r2"].items() if not k.endswith("/draft.json")}
        self.world.write_text(json.dumps(world), encoding="utf-8")

    def break_code(self, rel, old, new):
        path = self.skill / rel
        code = path.read_text(encoding="utf-8")
        assert code.count(old) == 1, "the planted fault no longer fits %s: %r" % (rel, old)
        path.write_text(code.replace(old, new), encoding="utf-8")


def own_choice(app):
    doc = json.loads((app.skill / "mini-app/ui/questions.json").read_text(encoding="utf-8"))
    return next(c for q in doc["questions"] if q["id"] == "quality"
                for c in q["which_tools"]["video_maker"]["choices"] if c["id"] == "own-plan")


def card_line(app, seconds):
    """The card's own line for the own plan with the entry's longest clip put in."""
    return re.sub(r"\d+(?=-second)", str(seconds), own_choice(app)["text"])


def post_bodies(got):
    bodies = [s["body"] for s in got["seen"] if s["method"] == "POST"]
    assert len(bodies) == 1
    return bodies[0]


def no_plan(body):
    return "own_plan_ready" not in body and "own_plan_line" not in body


def no_secret_found(texts):
    """Every way a client's plan key, its name or its address could have been written down ([] = none)."""
    bad = []
    for n, text in enumerate(texts):
        if PLAN_KEY in text:
            bad.append("%d: the plan key was written down" % n)
        if "apihub.agnes-ai.com" in text:
            bad.append("%d: the plan's address was written down" % n)
        if PLAN_KEY_ENV in text or "AGNES_API_KEY" in text:
            bad.append("%d: the plan key's name was written down" % n)
    return bad


def assert_no_secret(app, got, session, page=None):
    texts = [json.dumps([s["body"] for s in got["seen"]]), got["stdout"], got["stderr"],
             app.world.read_text(encoding="utf-8"), json.dumps(session), json.dumps(page or {})]
    assert no_secret_found(texts) == []
    planted = ["planted " + PLAN_KEY, "planted https://apihub.agnes-ai.com/v1/videos", "planted " + PLAN_KEY_ENV]
    assert [bool(no_secret_found([text])) for text in planted] == [True, True, True]  # the scan can go red
    assert MACHINE_KEY not in texts[0] and MACHINE_KEY not in texts[4]


def plan_lines_named(seen, line):
    return [l for l in seen["lines"] if l["text"] == line]


def slower_lines(seen):
    return [l for l in seen["lines"] if "Slower." in l["text"]]


def check_today_hidden(app):
    """The shipped list (the own-plan entry still has a hole): a box with the plan's key hides the choice,
    in its check-in, in the session and on the card."""
    got = app.box(env={PLAN_KEY_ENV: PLAN_KEY})
    body = post_bodies(got)
    assert no_plan(body), body
    assert body == {"agnes_remembered": "unknown"}
    app.say([body])
    session = app.session()
    assert session["status"] == 200
    assert (session["body"]["own_plan_ready"], session["body"]["own_plan_line"]) == (False, "")
    seen = app.browse("""
      await start(); await goTo('quality');
      return { makers: makers(), text: look().text };""")
    assert own_choice(app)["text"] not in seen["makers"]
    assert "Use my own plan" not in seen["text"]
    assert_no_secret(app, got, session, seen)
    return seen


def check_shown_when_complete(app, longest=10):
    """A planted complete entry and the plan's key: the box says yes with the one line, the session keeps
    it, the card offers the choice, and the plan screen draws the line for the client who picked it."""
    app.make_complete((4, longest))
    app.forget_draft()
    got = app.box(env={PLAN_KEY_ENV: PLAN_KEY})
    body = post_bodies(got)
    want = card_line(app, longest)
    assert body.get("own_plan_ready") is True and body.get("own_plan_line") == want, body
    assert set(body) == {"agnes_remembered", "own_plan_ready", "own_plan_line"}
    app.say([body])
    session = app.session()
    assert (session["body"]["own_plan_ready"], session["body"]["own_plan_line"]) == (True, want)
    seen = app.browse("""
      await start(); await goTo('quality');
      const offered = makers();
      await choose(%s);
      const picked = look().choices.filter((c) => c.picked).map((c) => c.text);
      const quality = await tap('Next');
      await goTo(PLAN);
      const plan = look();
      return { offered, picked, quality: quality.text, plan: plan.text, lines: plan.planLines };""" % json.dumps(own_choice(app)["text"]))
    assert own_choice(app)["text"] in seen["offered"]
    assert own_choice(app)["text"] in seen["picked"]
    assert slower_lines(seen) == plan_lines_named(seen, want) and len(plan_lines_named(seen, want)) == 1
    assert "quality" in plan_lines_named(seen, want)[0]["qids"]
    if longest != 10:
        assert PLAN_LINE_10 not in seen["plan"]
    assert_no_secret(app, got, session, seen)
    return seen


def check_best_no_line(app):
    """A client whose own plan may be picked, who picks another video maker: the card offers the choice,
    and the plan screen has no slower line."""
    app.make_complete((4, 10))
    app.say([post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))])
    assert app.session()["body"]["own_plan_ready"] is True
    app.forget_draft()
    seen = app.browse("""
      await start(); await goTo('quality');
      const offered = makers();
      const picked = look().choices.filter((c) => c.id.startsWith('q-quality-') && c.picked).map((c) => c.text);
      await tap('Next');
      await goTo(PLAN);
      const first = { plan: look().text, lines: look().planLines, running: '' };
      await tapPlan('quality');
      await choose('Lower cost');
      await next();
      const lower = { plan: look().text, lines: look().planLines };
      await tapPlan('quality');
      await choose('Seedance 2.5');
      await next();
      const other = { plan: look().text, lines: look().planLines };
      return { offered, picked, first, lower, other };""")
    assert own_choice(app)["text"] in seen["offered"]
    assert seen["picked"] == ["Best"]
    for name in ("first", "lower", "other"):
        assert "Slower." not in seen[name]["plan"], name
        assert slower_lines(seen[name]) == [], name
    return seen


def check_older_computer_hides(app):
    """A box that does not send the new fact (an older computer): the choice hides and nothing breaks."""
    app.make_complete((4, 10))
    body = post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))
    app.say([body])
    assert app.session()["body"]["own_plan_ready"] is True
    app.say([{"agnes_remembered": "unknown"}])                 # an older box's check-in body
    session = app.session()
    assert (session["body"]["own_plan_ready"], session["body"]["own_plan_line"]) == (False, "")
    app.forget_draft()
    seen = app.browse("""
      await start(); await goTo('quality');
      const offered = makers();
      await tap('Next');
      await goTo(PLAN);
      const plan = look();
      return { offered, plan: plan.text, lines: plan.planLines };""")
    assert own_choice(app)["text"] not in seen["offered"]
    assert "Slower." not in seen["plan"] and slower_lines(seen) == []
    app.say([body])                                            # the box with the plan comes back
    assert app.session()["body"]["own_plan_ready"] is True
    return seen


# ── U51-A1  R-VID-9: the client's own plan as a video maker ─────────────────
# ── U51-A3 tests: T04-23 in the shipped mini app ─────────────────────────────

REAL_HOLES = dict(HOLES, price_or_plan_rule={"pricing": {}, "plan_rule": {}})


def test_u51_a3_t04_23_hidden_on_todays_list_and_shown_only_when_set_up_and_complete(tmp_path, master):
    app = App(tmp_path / "app", master)
    today = check_today_hidden(app)
    assert "Best (recommended)" in today["makers"]         # the card itself drew
    check_shown_when_complete(app, 10)
    twelve = check_shown_when_complete(app, 12)            # the entry's own number, not a typed one
    assert card_line(app, 12).endswith("12-second pieces.")
    assert twelve["plan"].count("Slower.") == 1
    check_best_no_line(app)


@pytest.mark.parametrize("fact", FACTS)
def test_u51_a3_t04_23_any_hole_in_the_entry_keeps_the_choice_hidden(tmp_path, master, fact):
    app = App(tmp_path / fact, master)
    app.make_complete((4, 10))
    app.change_list(lambda row: row.update(REAL_HOLES[fact]))
    body = post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))
    assert no_plan(body) and body == {"agnes_remembered": "unknown"}


@pytest.mark.parametrize("fact", ["longest_clip", "prompt_limit"])
def test_u51_a3_t04_23_a_fact_without_its_source_link_keeps_the_choice_hidden(tmp_path, master, fact):
    app = App(tmp_path / fact, master)
    app.make_complete((4, 10))
    app.change_list(lambda row: row["sources"].update({fact: None}))
    body = post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))
    assert no_plan(body) and body == {"agnes_remembered": "unknown"}


def test_u51_a3_only_the_plans_own_key_counts(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    app.change_list(lambda row: row.update(auth_env="FAKE_PLAN_KEY"))
    other = post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))
    assert no_plan(other) and other == {"agnes_remembered": "unknown"}     # another plan's key
    mine = post_bodies(app.box(env={"FAKE_PLAN_KEY": "stand-in-other-plan-key-0001"}))
    assert mine.get("own_plan_ready") is True and mine.get("own_plan_line") == PLAN_LINE_10


def test_u51_a3_the_key_in_the_api_docs_file_counts_the_same(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    ready = post_bodies(app.box(env={}, docs={"Documents/API docs.md": "# the box's own notes\nAGNES_API_KEY=%s\n" % PLAN_KEY}))
    assert ready.get("own_plan_ready") is True and ready.get("own_plan_line") == PLAN_LINE_10
    without = post_bodies(app.box(env={}, docs={"Documents/API docs.md": "# nothing here\n"}))
    assert no_plan(without) and without == {"agnes_remembered": "unknown"}


def test_u51_a3_an_older_skill_copy_without_the_video_road_still_checks_in(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    got = app.box(env={PLAN_KEY_ENV: PLAN_KEY})
    assert post_bodies(got).get("own_plan_ready") is True
    (app.skill / "scripts" / "core" / "engine" / "video_generic.py").unlink()
    old = app.box(env={PLAN_KEY_ENV: PLAN_KEY})
    assert post_bodies(old) == {"agnes_remembered": "unknown"}
    assert PLAN_KEY not in json.dumps(old) and PLAN_KEY not in old["stdout"] + old["stderr"]


def test_u51_a3_an_older_computer_and_a_bad_report_keep_the_choice_hidden(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    body = post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))
    app.say([body])
    bads = [{"agnes_remembered": "unknown", "own_plan_ready": True},
            {"agnes_remembered": "unknown", "own_plan_ready": "yes", "own_plan_line": PLAN_LINE_10},
            {"agnes_remembered": "unknown", "own_plan_ready": True, "own_plan_line": 7},
            {"agnes_remembered": "unknown", "own_plan_ready": True, "own_plan_line": ""},
            {"agnes_remembered": "unknown", "own_plan_ready": True, "own_plan_line": "x" * 201},
            {"agnes_remembered": "unknown", "own_plan_ready": False, "own_plan_line": PLAN_LINE_10},
            {"agnes_remembered": "unknown"}]
    got = app.browse("""
      const m = %s;
      const out = [];
      for (const bad of %s) {
        const r = await service('/api/studio/checkin', { method: 'POST',
          headers: { 'x-ds-key': m, 'content-type': 'application/json' }, body: JSON.stringify(bad) });
        const s = await (await service('/api/studio/session', { headers: { 'x-ds-key': linkKey() } })).json();
        out.push([r.status, (await r.json()).ok, s.own_plan_ready, s.own_plan_line]);
      }
      return out;""" % (json.dumps(app.machine), json.dumps(bads)))
    assert got == [[200, True, False, ""] for _ in bads], got
    assert app.session()["body"]["own_plan_ready"] is False
    check_older_computer_hides(app)


def test_u51_a3_an_older_page_that_gets_the_new_fact_ignores_it(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    app.say([post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))])
    assert app.session()["body"]["own_plan_ready"] is True
    # an older page: the old unconditional hide, and it never reads the new session field
    app.break_code("mini-app/ui/studio.js", "(!c.shown_when_own_plan || state.ownPlanLine) &&",
                   "!c.shown_when_own_plan &&")
    app.break_code("mini-app/ui/studio.js",
                   "state.ownPlanLine = (session.own_plan_ready === true && session.own_plan_line) || \"\";",
                   "state.ownPlanLine = \"\";")
    seen = app.browse("""
      await start(); await goTo('quality');
      const offered = makers();
      await choose('Lower cost');
      await tap('Next');
      await goTo(PLAN);
      const plan = look();
      await tap('Lock it in');
      return { offered, plan: plan.text, lines: plan.planLines, after: look().h1 };""")
    assert own_choice(app)["text"] not in seen["offered"]
    assert "Slower." not in seen["plan"] and slower_lines(seen) == []
    assert seen["after"] == "Order received"


def test_u51_a3_a_saved_own_plan_pick_is_not_shown_once_the_plan_is_gone(tmp_path, master):
    app = App(tmp_path / "app", master)
    app.make_complete((4, 10))
    app.say([post_bodies(app.box(env={PLAN_KEY_ENV: PLAN_KEY}))])
    first = app.browse("""
      await start(); await goTo('quality');
      await choose(%s);
      await tap('Next');
      return page.state.given.quality.more.tools.video_maker;""" % json.dumps(PLAN_LINE_10))
    assert first == "own-plan"
    app.say([{"agnes_remembered": "unknown"}])                  # an older box's report: the plan is gone
    assert app.session()["body"]["own_plan_ready"] is False
    seen = app.browse("""
      while (look().id !== 'quality') await tap('Back');
      const tools = (page.state.given.quality || {}).more || {};
      return { tools: (tools.tools || {}).video_maker || null, offered: makers(), id: look().id };""")
    assert seen["id"] == "quality"
    assert seen["tools"] is None and own_choice(app)["text"] not in seen["offered"]


def code(rel, old, new):
    return lambda app: app.break_code(rel, old, new)


FAULTS = {
    "the box check-in never names the own plan": (
        code("shared-bridge/studio_bridge.py",
             "    if line:\n        body.update(own_plan_ready=True, own_plan_line=line)\n", ""),
        check_shown_when_complete),
    "the box says the plan is ready from the real list alone": (
        code("shared-bridge/studio_bridge.py", "return video_generic.plan_line(video_generic.OWN)",
             "return %s" % json.dumps(PLAN_LINE_10)),
        check_today_hidden),
    "the service always says the own plan is ready": (
        code("mini-app/service/src/page-api.js",
             "    own_plan_ready: Boolean(ownPlanLine(record)),\n    own_plan_line: ownPlanLine(record) || '',\n",
             "    own_plan_ready: true,\n    own_plan_line: ownPlanLine(record) || %s,\n" % json.dumps(PLAN_LINE_10)),
        check_today_hidden),
    "the service forgets the own plan it stored": (
        code("mini-app/service/src/page-api.js",
             "    own_plan_ready: Boolean(ownPlanLine(record)),\n    own_plan_line: ownPlanLine(record) || '',",
             "    own_plan_ready: false,\n    own_plan_line: '',"),
        check_shown_when_complete),
    "the page hides the choice always": (
        code("mini-app/ui/studio.js", "(!c.shown_when_own_plan || state.ownPlanLine) &&",
             "!c.shown_when_own_plan &&"),
        check_shown_when_complete),
    "the page draws the slower line for every pick": (
        code("mini-app/ui/studio.js",
             'if (planNow().quality === "own-plan") add(btn("quality", state.ownPlanLine));',
             'if (state.ownPlanLine) add(btn("quality", state.ownPlanLine));'),
        check_best_no_line),
    "the page drops the slower line": (
        code("mini-app/ui/studio.js",
             'if (planNow().quality === "own-plan") add(btn("quality", state.ownPlanLine));',
             'if (false) add(btn("quality", state.ownPlanLine));'),
        check_shown_when_complete),
}


@pytest.mark.parametrize("name", FAULTS)
def test_u51_a3_a_planted_fault_turns_the_t04_23_check_red(tmp_path, master, name):
    app = App(tmp_path / "app", master)
    plant, check = FAULTS[name]
    plant(app)
    with pytest.raises(AssertionError):
        check(app)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
