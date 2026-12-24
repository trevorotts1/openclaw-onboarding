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
import re
import shutil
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
