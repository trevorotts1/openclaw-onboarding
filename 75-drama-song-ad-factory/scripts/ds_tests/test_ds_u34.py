#!/usr/bin/env python3
"""U34: the cheaper road, MiniMax H3 (scripts/core/engine/video_h3.py).

R-VID-5  a 60-second H3 plan is 4 requests, each with audio of 15 seconds or less: the voice alone of its
         own piece, never without a picture, up to 9 pictures, a prompt of 1,500 to 5,000 characters.

Every run is the real engine on a clean install: a fresh scratch folder with the skill, the model lists
and Skill 74 copied from the branch under test, a scratch home and no old run folders. The words come from
the fake writer and the clips from the fake KIE, both on this computer; no network, no key, no model and no
spend. The sounds are made here and cut by the real FFmpeg. Pictures and songs are other units' work: a
small stand-in lands them. Time is the fake KIE's planted clock.

What this cannot prove: that the real H3 takes these requests (they are held against KIE's own form as
Skill 74 has it on file), or how a clip looks.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u34.py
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
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = ("66-kie-image", "67-kie-video", "68-kie-audio")
GB = 1024 ** 3
H3 = "minimax-h3/reference-to-video"
PARTS = ("clips", "cut_plan", "decisions", "ladder", "meter", "reference_planner", "sender", "story",
         "video_h3", "writers")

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
#: With these two the library has 11 pictures, and every piece asks for all of them.
PLAN = """MAYA | crying, close on the face | scene 1 | she counts the till and it is not enough
COOKIE KIT | held in a hand | scene 3 | it is what she gives away"""
ORDER = {"video": "music", "length_s": 60, "longest_clip_s": 15, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 1, "products": 1, "see": [],
         "quality": "lower-cost"}
LINES = ["line %d of the song is sung right here" % n for n in range(1, 17)]
RATE = 1000


# ── a clean install, and a run on it ────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u34-clean-install") / "skills"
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
    from engine import (decisions, ladder, ledger, meter, planner, reference_planner, sender, song,
                        timings, tv_drama, video_h3, writers)
    from engine.testing.fake_kie import FakeClock, FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(video_h3.__file__).resolve().is_relative_to(skills.resolve())
    spec = importlib.util.spec_from_file_location(
        "u34_skill_74", skills / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py")
    skill_74 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(skill_74)
    registry = json.loads((skills / "74-kie-live-adapter" / "references" / "kie-model-registry.json"
                           ).read_text(encoding="utf-8"))["models"]
    form = skill_74.registry_input_schema(next(m for m in registry if m["id"] == H3))
    return SimpleNamespace(
        skills=skills, skill=skills / SKILL.name, decisions=decisions, h3=video_h3, ladder=ladder,
        ledger=ledger, meter=meter, planner=planner, refs=reference_planner, sender=sender, song=song,
        timings=timings, tv=tv_drama, writers=writers, FakeClock=FakeClock, FakeKie=FakeKie,
        FakeWriter=FakeWriter, workers=ledger._workers,
        against_the_form=lambda asks: skill_74.check(form, asks, "input"))


class Studio:
    """Whole runs on the real engine, with every part a clip goes through."""

    def __init__(self, install, folder, monkeypatch, clock, kie, writer):
        self.at, self.folder, self.patch, self.clock, self.kie, self.writer = (
            install, folder, monkeypatch, clock, kie, writer)
        self.spoil = None                                  # a writer that gets every clip prompt wrong
        writer.words = self.words
        writer.on("WRITE bible", text=STORY)
        writer.on("WRITE reference-plan", text=PLAN)
        kie.on("", ext=".mp4")                             # planted rules go in front of this one

    def bad(self, text, **rule):
        self.kie.on(text, **rule)
        self.kie.rules.insert(0, self.kie.rules.pop())

    def run(self, name="run", length=60, lines=LINES, sung_to=None, **order):
        """A run with its finished sound: `lines` in equal parts of it, those after `sung_to` left out."""
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        a, tv = self.at, order.get("video") == "tv"
        run = a.planner.plan(self.folder / name, dict(ORDER, length_s=length, writer=road, **order),
                             self.clock.time)
        run.decision("song-choice", status="answered", answer="Song 1")
        each = length / len(lines)
        said = [(text, n * each + 0.2, (n + 1) * each - 0.2) for n, text in enumerate(lines)
                if sung_to is None or (n + 1) * each <= sung_to]
        if tv:
            timed = a.tv.words_document({"placements": [
                dict(line=n, scene=1, act=1, speaker="MAYA" if n % 2 else "TASHA", feeling="quiet",
                     gap_s=0.4, words=text, start=start, end=end)
                for n, (text, start, end) in enumerate(said, 1)]})
        else:
            delivery = a.song.make_map([{"name": "Verse 1", "delivery": "sung", "lines": lines}])
            a.song.save_map(run.folder, delivery)
            heard, words, _ = a.timings.lines_of(delivery, sum(
                (a.tv.spread_words(*one) for one in said), []))
            timed = {"lines": heard, "words": words}
        (run.folder / "sound").mkdir(exist_ok=True)
        (run.folder / "sound" / "words.json").write_text(json.dumps(timed), encoding="utf-8")
        for file, level in (("master.wav", 7), ("voice-track.wav" if tv else "voice.wav", -7)):
            with wave.open(str(run.folder / "sound" / file), "wb") as f:
                f.setparams((1, 2, RATE, 0, "NONE", None))
                f.writeframes(level.to_bytes(2, "little", signed=True) * round(length * RATE))
        return run.folder

    def engine(self, folder, *front, sending=True):
        """Work the run until nothing moves by itself; gives back the run read from the disk."""
        self.patch.setenv("DSAF_GOVERNOR_DIR", str(folder / "counter"))    # its own 20 in 10 s
        until, door = time.monotonic() + 120, self.at.sender.Sender(sleep=self.clock.sleep)

        def in_time(run):
            assert time.monotonic() < until, "the run never came to rest"
            return False

        def nap(seconds):
            self.clock.sleep(seconds)
            time.sleep(0.002)                              # let the threads work; nothing counts on it
        found = {w.__module__.split(".")[-1]: w for w in self.at.workers()}
        parts = [door.work if name == "sender" else found[name] for name in PARTS
                 if sending or name != "sender"]
        self.patch.setattr(self.at.ledger, "_workers", lambda: [*front, rest, *parts, in_time])
        told = self.at.ledger.engine(clock=self.clock.time, sleep=nap)
        assert "error" not in told.get(str(folder), {}), told      # a finished run is not in it
        return self.at.ledger.Ledger(folder, self.clock.time)

    def words(self, body):
        """The fake writer does what its brief says; the fake checker says yes."""
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        if head.startswith("WRITE prompt-pictures-"):      # every picture of the library
            return "\n".join(re.findall(r"(?m)^([a-z]+-\d+\S*): ", said.split("The pictures:")[1]))
        if head.startswith("WRITE rewrite-"):              # too short until it is told so
            return "Another way. " + (FILLER[:1600] if "shorter than 1500" in said else "")
        if not head.startswith("WRITE prompt-clip-"):
            return "Fake words for: %s" % head
        return (self.spoil or str)(written(said.split("Guidance:")[0]))


FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 25


def written(brief):
    """A clip prompt that follows its brief to the letter, and is as short as it may be."""
    said = [found[1] for found in (
        re.search(r"in the beats:\n(.*)", brief), re.search(r"word for word:\n(.*)", brief)) if found]
    said += re.findall(r"(?m)^[\d.]+-[\d.]+ s: .*$", brief)
    text = "\n".join(said + ["Camera and look: slow push in, warm amber light."])
    least = int(re.search(r"whole prompt is (\d+)", brief)[1])
    return (text + (" " + FILLER)[:max(0, least + 40 - len(text))].rstrip() + ". ...")[:least + 60]


def rest(run):
    """The stand-in for the units that make the pictures, the songs, the looks at them and the film."""
    for name, item in list(run.items.items()):
        about = run.items.get(item.get("checks")) or {}
        if (item["status"] != "ready" or item["kind"] == "clip" or about.get("kind") == "text"
                or name in ("library", "cut-plan") or name.startswith("sound-piece-")):
            continue
        file = run.folder / "made" / (name + ".png")
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(name.encode())
        run.land(name, file=file, job={"task_id": "job-" + name})
    return False


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    a, clock = install, install.FakeClock()
    with a.FakeKie(clock.time, seconds=30) as kie, a.FakeWriter() as writer:
        (tmp_path / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": tmp_path / "openclaw", "OPENCLAW_DATA_ROOT": tmp_path / "data",
                "KIE_LIVE_CACHE_DIR": tmp_path / "cache", "KIE_API_KEY": "not-a-real-key",
                "KIE_LIVE_ADAPTER_MODE": "active", "KIE_LIVE_API_BASE": kie.url,
                "KIE_LIVE_UPLOAD_BASE": kie.url, "KIE_LIVE_MIN_SPACING": "0"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(a.decisions, "FACES", {})      # no chat and no board in this test
        monkeypatch.setattr(a.decisions, "AWAKE_S", 0)     # and the engine does not sit and wait
        monkeypatch.setattr(a.meter, "METER", a.meter.Meter(
            memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
            disk=lambda folder: 10 ** 12))
        a.writers._POOLS.clear()
        yield Studio(a, tmp_path / "openclaw" / "drama-runs", monkeypatch, clock, kie, writer)


def video_list(install, folder, name="video", **facts):
    """This install's list of video makers with other facts about H3, in a file of its own."""
    doc = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))
    next(m for m in doc["models"] if m["canonical_model_id"] == H3).update(facts)
    path = folder / (name + ".json")
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


PRICED = {"pricing": {"usd_per_second": {"768P": 0.04, "2K": 0.065},
                      "credits_per_second": {"768P": 8, "2K": 13}, "source_url": "https://kie.ai/minimax-h3"}}


# ── reading a run back ──────────────────────────────────────────────────────

def pieces_of(run):
    return json.loads((run.folder / "cut-plan.json").read_text(encoding="utf-8"))["pieces"]


def names(links):
    return [link.rsplit("/", 1)[1] for link in links]


def landed(run, number):
    return (run.folder / "words" / ("prompt-clip-%02d.txt" % number)).read_text(encoding="utf-8").strip()


def by_piece(kie):
    """{piece: [what KIE was sent for it]}; the sound says which piece it is."""
    found = {}
    for send in kie.sends:
        (sound,) = names(send["input"]["reference_audio_urls"])
        found.setdefault(int(re.search(r"\d+", sound)[0]), []).append(send)
    return found


def h3_problems(install, run, sends, takes=1):
    """Every way these requests break R-VID-5, worked out from the cut plan and the files alone."""
    pieces, bad = pieces_of(run), []
    if len(sends) != takes * len(pieces):
        bad.append("%d requests for %d pieces" % (len(sends), len(pieces)))
    for send in sends:
        asks, number = send["input"], 0
        sounds, shown = names(asks.get("reference_audio_urls") or []), names(asks["reference_image_urls"])
        if send["model"] != H3:
            bad.append("another maker")
        if len(sounds) != 1:
            bad.append("%d sounds" % len(sounds))
        for sound in sounds:
            number = int(re.search(r"\d+", sound)[0])
            with wave.open(str(run.folder / "sound" / sound)) as f:
                long = f.getnframes() / f.getframerate()
            piece = pieces[number - 1]
            if long > 15 or abs(long - piece["length_s"]) > 0.02:
                bad.append("a sound of %g seconds" % long)
            if not piece["length_s"] <= asks["duration"] < max(piece["length_s"] + 1, 4.1):
                bad.append("asks for %s seconds" % asks["duration"])
            if sound != ("voice-" if "Audio1 is the voice" in asks["prompt"] else "") + "piece-%02d.wav" % number:
                bad.append("not its own voice: " + sound)
        if not 1 <= len(shown) <= 9:
            bad.append("%d pictures" % len(shown))
        clip = run.items.get("clip-%02d" % number) or {"reference_pictures": []}
        if shown != [p["id"] + ".png" for p in clip["reference_pictures"]] or not asks["prompt"].startswith(
                " ".join("Image%d = %s." % (n, p["label"]) for n, p in enumerate(clip["reference_pictures"], 1))):
            bad.append("the pictures are not the legend's")
        if not 1500 <= len(asks["prompt"]) <= 5000:
            bad.append("a prompt of %d characters" % len(asks["prompt"]))
        bad += install.against_the_form(asks)
    return bad


def all_made(run):
    left = {n: (i["status"], i.get("error")) for n, i in run.items.items() if i["status"] != "done"}
    assert not left, left


# ── U34-A1  R-VID-5: the cheaper road ───────────────────────────────────────

def test_u34_a1_r_vid_5_a_60_second_plan_is_4_requests_with_15_seconds_of_sound_each(studio):
    run, kie = studio.engine(studio.run()), studio.kie
    all_made(run)
    assert len(kie.sends) == 4 and h3_problems(studio.at, run, kie.sends) == []
    assert {n: len(sends) for n, sends in by_piece(kie).items()} == {1: 1, 2: 1, 3: 1, 4: 1}
    for number, (send,) in by_piece(kie).items():
        asks = send["input"]
        assert set(asks) == {"prompt", "reference_image_urls", "reference_audio_urls", "duration",
                             "resolution", "aspect_ratio"}
        assert (asks["duration"], asks["resolution"], asks["aspect_ratio"]) == (15, "768P", "9:16")
        assert names(asks["reference_audio_urls"]) == ["voice-piece-%02d.wav" % number]
        assert len(asks["reference_image_urls"]) == 9      # the library has 11 and the piece wants them all
        assert asks["prompt"] == landed(run, number)       # a written prompt goes out as it is
    with wave.open(str(run.folder / "sound" / "voice-piece-01.wav")) as f:
        assert set(f.readframes(15 * RATE)) == set((-7).to_bytes(2, "little", signed=True))    # the voice

    # the check goes red on every planted mistake
    good, whole = kie.sends[0], str(run.folder / "sound" / "master.wav")
    shutil.copy(whole, run.folder / "sound" / "voice-piece-09.wav")
    n = next(n for n, sends in by_piece(kie).items() if sends == [good])
    shutil.copy(whole, run.folder / "sound" / ("long-voice-piece-%02d.wav" % n))
    for changes, why in (
            ({"reference_audio_urls": ["x/long-voice-piece-%02d.wav" % n]}, "a sound of 60 seconds"),
            ({"reference_audio_urls": ["x/piece-%02d.wav" % n]}, "not its own voice"),
            ({"reference_audio_urls": []}, "0 sounds"),
            ({"reference_image_urls": []}, "0 pictures"),
            ({"reference_image_urls": good["input"]["reference_image_urls"][:1] * 10}, "10 pictures"),
            ({"reference_image_urls": good["input"]["reference_image_urls"][::-1]}, "legend"),
            ({"duration": 16}, "not in enum"), ({"duration": 14}, "asks for 14"),
            ({"resolution": "768p"}, "not in enum"),
            ({"prompt": good["input"]["prompt"][:1499]}, "1499 characters"),
            ({"prompt": good["input"]["prompt"] + "x" * 5000}, "a prompt of")):
        planted = dict(good, input=dict(good["input"], **changes))
        assert why in " ".join(h3_problems(studio.at, run, kie.sends[1:] + [planted])), why
    assert "3 requests" in h3_problems(studio.at, run, kie.sends[1:])[0]
    assert "another maker" in h3_problems(studio.at, run, kie.sends[1:] + [dict(good, model="other")])


def test_u34_a1_r_vid_5_a_tv_drama_goes_the_same_way(studio):
    run = studio.engine(studio.run(video="tv", music=False))
    all_made(run)
    assert len(studio.kie.sends) == 4 and h3_problems(studio.at, run, studio.kie.sends) == []
    for number, (send,) in by_piece(studio.kie).items():
        assert names(send["input"]["reference_audio_urls"]) == ["voice-piece-%02d.wav" % number]
        assert ' speaks "' in send["input"]["prompt"] and ' sings "' not in send["input"]["prompt"]


def test_u34_a1_a_piece_with_no_voice_hears_the_music(studio):
    run = studio.engine(studio.run(sung_to=40))
    all_made(run)
    assert h3_problems(studio.at, run, studio.kie.sends) == []
    sounds = {n: names(send["input"]["reference_audio_urls"]) for n, (send,) in by_piece(studio.kie).items()}
    assert sounds == {1: ["voice-piece-01.wav"], 2: ["voice-piece-02.wav"], 3: ["voice-piece-03.wav"],
                      4: ["piece-04.wav"]}
    assert "Audio1 is the music. Nobody sings or speaks." in by_piece(studio.kie)[4][0]["input"]["prompt"]


@pytest.mark.parametrize("order, size, shape, takes", [
    ({"resolution": "2K", "shape": "16:9", "takes_per_clip": 2}, "2K", "16:9", 2),
    ({"resolution": "1080P", "shape": "both"}, "768P", "9:16", 1),          # a size of another maker
    ({"quality": "best", "video_model": H3}, "768P", "9:16", 1)])           # picked under "Which tools?"
def test_u34_a1_the_size_the_shape_and_the_takes_of_the_order(studio, order, size, shape, takes):
    run = studio.engine(studio.run(**order))
    all_made(run)
    assert h3_problems(studio.at, run, studio.kie.sends, takes) == []
    assert {(s["input"]["resolution"], s["input"]["aspect_ratio"]) for s in studio.kie.sends} == {(size, shape)}
    assert [len(sends) for sends in by_piece(studio.kie).values()] == [takes] * 4


def test_u34_a1_a_video_shorter_than_h3_makes_asks_for_the_least_it_makes(studio):
    run = studio.engine(studio.run(length=3, lines=LINES[:1]))
    all_made(run)
    assert [send["input"]["duration"] for send in studio.kie.sends] == [4]
    assert h3_problems(studio.at, run, studio.kie.sends) == []


def test_u34_a1_the_limits_are_the_model_lists_own(studio, tmp_path, monkeypatch):
    monkeypatch.setitem(studio.at.ladder.LISTS, "video", video_list(
        studio.at, tmp_path, duration_window_seconds=[5, 10], max_reference_images=2,
        resolutions=["1K", "2K"]))
    run = studio.engine(studio.run(lines=["one line of this song " + "abcdef"[n] for n in range(6)]))
    all_made(run)
    asks = [send["input"] for send in studio.kie.sends]
    assert [a["duration"] for a in asks] == [10] * 6 and {a["resolution"] for a in asks} == {"1K"}
    assert {len(a["reference_image_urls"]) for a in asks} == {2}


def typed_limits(source):
    """What today's list says about H3 and is written into this code."""
    return [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant)
            and n.value in (3, 4, 6, 9, 15, 7000, "768P", "2K")]


def test_u34_a1_no_limit_is_typed_into_the_code(install):
    source = Path(install.h3.__file__).read_text(encoding="utf-8")
    assert typed_limits(source) == []
    assert typed_limits(source + "\nPICTURES, SIZE = 9, '768P'\n") == [9, "768P"]


def test_u34_a1_what_h3_can_not_make_is_not_sent(studio):
    """A sound with no picture beside it, and more than the list allows."""
    def no_pictures(run):
        if run.items["clip-02"].get("reference_pictures"):
            run.note("clip-02", reference_pictures=[])
        return False
    folder = studio.run()
    for _ in range(2):
        run = studio.engine(folder, no_pictures)
    assert sorted(by_piece(studio.kie)) == [1, 3, 4]
    assert run.items["clip-02"]["status"] == "ready" and "can not make" in run.items["clip-02"]["error"]
    assert (folder / "ledger.jsonl").read_text(encoding="utf-8").count("can not make") == 1

    lists, clip = studio.at.ladder._catalogs(), run.items["clip-01"]
    row = studio.at.ladder._row(lists, "video", H3)
    assert studio.at.h3._request(run, clip, lists) == clip["request"]
    ten = dict(clip, reference_pictures=(clip["reference_pictures"] * 2)[:10])
    assert studio.at.h3._request(run, ten, lists) is None
    words = Path(run.items["prompt-clip-01"]["file"])      # no words: never a paid job without them
    kept = words.read_bytes()
    for gone in (lambda: words.write_bytes(b""), words.unlink):
        gone()
        assert studio.at.h3._request(run, clip, lists) is None
    words.write_bytes(kept)
    row["duration_window_seconds"] = "4-14s"               # a plan made for a longer clip
    assert studio.at.h3._request(run, clip, lists) is None
    assert studio.at.h3._request(run, clip, {"video": {"models": []}}) is None


def test_u34_a1_a_damaged_entry_is_a_plain_refusal_not_a_raise(studio):
    run = studio.engine(studio.run())
    lists, clip = studio.at.ladder._catalogs(), run.items["clip-01"]
    row = studio.at.ladder._row(lists, "video", H3)
    kept = {k: row.get(k) for k in ("duration_window_seconds", "resolutions", "max_reference_images")}
    try:
        for damaged in ({"duration_window_seconds": None}, {"resolutions": []},
                        {"max_reference_images": None}, {"duration_window_seconds": "none"}):
            row.update(damaged)
            assert studio.at.h3._request(run, clip, lists) is None, damaged
            row.update(kept)
        assert studio.at.h3._request(run, dict(clip, reference_pictures=None), lists) is None
        no_sound = [w for w in clip["waits_for"] if not w.startswith("sound-piece")]
        assert studio.at.h3._request(run, dict(clip, waits_for=no_sound), lists) is None
    finally:
        row.update(kept)


# ── the prompt: 1,500 to 5,000 characters ───────────────────────────────────

def old_rule(text):
    return re.findall(r"6[,. ]?800|5[,. ]?000 (?:to|-) ", text)


def test_u34_a1_r_vid_5_a_short_prompt_goes_through_and_the_old_rule_is_gone(studio, tmp_path, monkeypatch):
    run = studio.engine(studio.run())
    all_made(run)
    # Skill 74's last gate before a paid send, with KIE's own facts about H3 as it has them on file
    studio.kie.down = True
    monkeypatch.setenv("KIE_LIVE_CACHE_DIR", str(tmp_path / "empty-cache"))
    door = studio.at.sender._skill_74()(sleep=studio.clock.sleep, now=studio.clock.time)
    asks = run.items["clip-01"]["request"]["input"]
    assert len(asks["prompt"]) < 2000 and door._limits(H3)["max"] == 7000
    assert door._prompt_gate(H3, dict(asks))["state"] == "validated"
    assert door._prompt_gate(H3, dict(asks, prompt="x" * 7001))["state"] == "fail"
    text = (studio.at.skill / "references" / "stage-runbook.md").read_text(encoding="utf-8")
    assert old_rule(text) == [] and old_rule(text + "5,000 to 6,800 characters")


def test_u34_a1_r_vid_5_the_prompt_is_long_enough_when_no_writer_gets_it_right(studio):
    studio.spoil = lambda text: text.replace("Camera and look:", "And then")
    run = studio.engine(studio.run())
    all_made(run)
    assert run.items["prompt-clip-01"]["own_words"]
    for number, (send,) in by_piece(studio.kie).items():   # too short on its own, and nothing is lost
        assert len(landed(run, number)) < 1500 and send["input"]["prompt"].startswith(landed(run, number))
        assert "short and strong" in send["input"]["prompt"][len(landed(run, number)):]
    assert h3_problems(studio.at, run, studio.kie.sends) == []


# ── money, failures and kills ───────────────────────────────────────────────

def cards(run):
    """Every money question of this run, and where it stands."""
    return [d["status"] for d in run.decisions.values() if d.get("kind") == "money"]


@pytest.mark.parametrize("reply, sent", [("Yes", 4), ("No", 0)])
def test_u34_a1_a_limit_and_an_unknown_price_is_a_question_and_nothing_is_sent_before_a_yes(
        studio, reply, sent):
    folder = studio.run(spend_limit_usd=50.0)              # today's list has no price for H3
    for _ in range(2):
        run = studio.engine(folder)
        assert studio.kie.sends == [] and cards(run) == ["open"]
    (card,) = [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert studio.at.decisions.answer(folder, card["id"], reply, "question box")["saved"]
    for _ in range(2):
        run = studio.engine(folder)
        assert len(studio.kie.sends) == sent and cards(run) == ["answered"]


@pytest.mark.parametrize("reply, sent", [("Yes", 4), ("No", 0)])
def test_u34_a1_a_price_that_is_gone_when_the_clips_are_due_is_asked_about_too(
        studio, tmp_path, monkeypatch, reply, sent):
    """The planner's own card knew every price. This part looks again before it hands a clip on."""
    lists = studio.at.ladder.LISTS
    monkeypatch.setitem(lists, "video", video_list(studio.at, tmp_path, "priced", **PRICED))
    without = video_list(studio.at, tmp_path)

    def price_gone(run):
        if run.items.get("library", {}).get("status") == "done":
            monkeypatch.setitem(lists, "video", without)
        return False
    folder = studio.run(spend_limit_usd=50.0)
    for _ in range(2):
        run = studio.engine(folder, price_gone)
        assert studio.kie.sends == [] and cards(run) == ["open"]
    assert run.items["clip-01"]["status"] == "ready" and not run.items["clip-01"].get("request")
    (card,) = [d for d in run.decisions.values() if d.get("kind") == "money"]
    assert studio.at.decisions.answer(folder, card["id"], reply, "question box")["saved"]
    for _ in range(2):
        run = studio.engine(folder)
        assert len(studio.kie.sends) == sent and cards(run) == ["answered"]


def test_u34_a1_a_known_price_asks_nothing(studio, tmp_path, monkeypatch):
    monkeypatch.setitem(studio.at.ladder.LISTS, "video", video_list(studio.at, tmp_path, **PRICED))
    run = studio.engine(studio.run(spend_limit_usd=50.0))
    all_made(run)
    assert len(studio.kie.sends) == 4 and cards(run) == []


def test_u34_a1_a_piece_that_fails_is_the_ladders_and_nothing_else_is_made_again(studio):
    studio.bad("voice-piece-02.wav", fail=True, times=3)
    run = studio.engine(studio.run())
    all_made(run)
    sends = by_piece(studio.kie)
    assert {n: len(found) for n, found in sends.items()} == {1: 1, 2: 4, 3: 1, 4: 1}
    first, *same, other = [dict(send["input"], reference_image_urls=names(      # a file can have two links
        send["input"]["reference_image_urls"])) for send in sends[2]]
    assert same == [first, first] and other["prompt"].startswith("Another way. ")      # its step 2
    assert run.items["clip-02"]["request"]["input"]["prompt"].strip() == other["prompt"]
    assert 1500 <= len(other["prompt"]) <= 5000 and run.items["rewrite-clip-02-1"]["rewrites"] == 1


@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_u34_a1_an_engine_that_is_killed_sends_every_piece_once(studio, monkeypatch, count):
    """The power goes right after the request of so many pieces is on the disk. Nothing else is going
    then: this part gets its turn when all four clips are ready, and the sender's never comes."""
    a, folder = studio.at, studio.run()
    note, work, written_down = a.ledger.Ledger.note, a.h3.work, []

    def dying(run, name, **facts):
        note(run, name, **facts)
        if facts.get("request"):
            written_down.append(name)
            if len(written_down) == count:
                raise KeyboardInterrupt

    def all_at_once(run):
        return all(i["status"] == "ready" for i in run.items.values() if i["kind"] == "clip") and work(run)
    with monkeypatch.context() as power_cut:
        power_cut.setattr(a.ledger.Ledger, "note", dying)
        all_at_once.__module__ = work.__module__
        power_cut.setattr(a.h3, "work", all_at_once)
        with pytest.raises(KeyboardInterrupt):
            studio.engine(folder, sending=False)
    assert len(written_down) == count and studio.kie.sends == []
    for _ in range(2):                                     # and a finished run sends nothing more
        run = studio.engine(folder)
        all_made(run)
        assert len(studio.kie.sends) == 4 and h3_problems(a, run, studio.kie.sends) == []


def test_u34_a1_a_piece_the_client_wants_changed_is_the_only_one_made_again(studio):
    a, folder = studio.at, studio.run()
    run = studio.engine(folder)
    a.decisions.ask(run, "delivery", show=[{"item": "clip-03", "file": run.items["clip-03"]["file"]}])
    assert a.decisions.answer(folder, "delivery", "Change something: let it rain", "question box")["saved"]
    # decisions.py goes first here, as in test_ds_u32.py. In the engine's own order clips.py has had its
    # turn by then, and the new prompt goes to the writer without its brief: not this part's to mend.
    run = studio.engine(folder, a.decisions.work)
    assert run.items["clip-03-v2"]["status"] == "done" and len(studio.kie.sends) == 5
    old, new = by_piece(studio.kie)[3]
    assert new["input"]["prompt"] == (run.folder / "words" / "prompt-clip-03-v2.txt").read_text(
        encoding="utf-8").strip()
    assert "let it rain" in run.items["prompt-clip-03-v2"]["brief"]
    assert names(new["input"]["reference_audio_urls"]) == names(old["input"]["reference_audio_urls"])


def test_u34_a1_the_other_roads_are_not_this_parts(studio):
    run = studio.engine(studio.run(quality="best", longest_clip_s=45))
    waiting = [i for i in run.items.values() if i["kind"] == "clip"]
    assert [i["status"] for i in waiting] == ["ready", "ready"] and studio.kie.sends == []
    assert not any(i.get("request") or i.get("error") for i in waiting)


def test_u34_the_engine_finds_this_part_after_the_ones_it_reads(install):
    order = [w.__module__.split(".")[-1] for w in install.workers()]
    assert max(map(order.index, ("clips", "cut_plan", "reference_planner"))) < order.index("video_h3")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
