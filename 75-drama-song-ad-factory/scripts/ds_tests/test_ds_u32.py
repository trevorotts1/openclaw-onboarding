#!/usr/bin/env python3
"""U32: the clip prompt (scripts/core/engine/clips.py and templates/clip.md).

R-CLIP-1  one prompt per piece: legend, sound line, beats timed from words.json that say "sings" or
          "speaks" as the delivery map has it, camera and look; 2,400 to 4,500 characters for 45 seconds
          and 6 beats; never over 90 percent of what the model list says
R-CLIP-2  12 prompts on the fake writer are done in the time of one call plus 5 seconds, each by one
          writer call and checked by another model

Every run is the real engine on a clean install: a fresh scratch folder with the skill and the model
lists copied from the branch under test, a scratch home and no old run folders. The words come from the
fake writer; no network, no key, no model and no spend. Pictures, sounds and clips are other units'
work: a small stand-in lands them.

What this cannot prove: that a real model writes a good scene, or how fast it is. In the time test a
write takes 20 seconds and a check 3 on a planted clock.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u32.py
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
import itertools
import json
import random
import re
import shutil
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
HAPPYWAN, H3 = "happywan/video", "minimax-h3/reference-to-video"
PARTS = ("clips", "cut_plan", "decisions", "meter", "reference_planner", "story", "writers")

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
ORDER = {"video": "music", "length_s": 45, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 2, "places": 1, "products": 1, "see": [],
         "quality": "best"}
WORDS = ("I counted every dollar", "nobody knew my name", "the oven stayed cold", "I'd wait by the door",
         "rain on the window", "flour on my hands", "you taught me to rise", "we open at six")


# ── sounds and words made here ──────────────────────────────────────────────

def sheet(count, spoken=2):
    """The parts of a song of so many lines: a spoken opener, then sung ones."""
    lines = ["%s %s" % (WORDS[n % len(WORDS)], "again " * (n // len(WORDS))) for n in range(count)]
    lines = [line.strip() for line in lines]
    return [{"name": "Intro", "delivery": "spoken", "lines": lines[:spoken]},
            {"name": "Verse 1", "delivery": "sung", "lines": lines[spoken:]}]


def timed(texts, length, quiet=0.4):
    """Suno's words for these lines, each line in its own equal part of the song, `quiet` between two."""
    each, words = length / len(texts), []
    for n, text in enumerate(texts):
        some = text.split()
        step = (each - quiet) / len(some)
        words += [{"word": word, "start": round(n * each + quiet / 2 + k * step, 3),
                   "end": round(n * each + quiet / 2 + (k + 1) * step, 3)} for k, word in enumerate(some)]
    return words


# ── a clean install, and a run on it ────────────────────────────────────────

@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skills = tmp_path_factory.mktemp("u32-clean-install") / "skills"
    junk = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(SKILL, skills / SKILL.name, ignore=junk)
    for name in LISTS:
        (skills / name).mkdir()
        shutil.copy(SKILLS / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (SKILLS / "shared-utils").glob("*.py"):
        shutil.copy(path, skills / "shared-utils")
    sys.path[:0] = [str(skills / SKILL.name / "scripts" / "core"), str(skills / "shared-utils")]
    from engine import (clips, decisions, ladder, ledger, meter, planner, reference_planner, song, story,
                        timings, tv_drama, writers)
    from engine.testing.fake_kie import FakeClock
    from engine.testing.fake_writer import FakeWriter
    assert Path(clips.__file__).resolve().is_relative_to(skills.resolve())
    return SimpleNamespace(
        skills=skills, clips=clips, decisions=decisions, ladder=ladder, ledger=ledger, meter=meter,
        planner=planner, refs=reference_planner, song=song, story=story, timings=timings,
        tv=tv_drama, writers=writers, FakeClock=FakeClock, FakeWriter=FakeWriter,
        workers=ledger._workers)


class Studio:
    """Whole runs on the real engine: the ledger, the bible, the pictures of each piece, the cut plan,
    the clip prompts and the writer pool."""

    def __init__(self, install, folder, monkeypatch, writer):
        self.at, self.folder, self.patch, self.writer = install, folder, monkeypatch, writer
        self.spoil, self.times = None, 0                   # a writer that gets it wrong, so often
        self.clock, self.pause = install.FakeClock(), None
        writer.words = self.words
        writer.on("WRITE bible", text=STORY)
        writer.on("WRITE reference-plan", text="no extra pictures")

    def run(self, length, name="run", **order):
        road = {"url": self.writer.url + "/v1", "model": "fake-writer", "checker": "fake-checker"}
        run = self.at.planner.plan(self.folder / name, dict(
            ORDER, length_s=length, writer=road, **order), self.clock.time)
        run.decision("song-choice", status="answered", answer="Song 1")
        (run.folder / "sound").mkdir()
        with wave.open(str(run.folder / "sound" / "master.wav"), "wb") as f:
            f.setparams((1, 2, 1000, 0, "NONE", None))
            f.writeframes(bytes(2 * round(length * 1000)))
        return run.folder

    def song(self, length, count, words=True, **order):
        """A run whose song is picked and timed, with the real files of song.py and timings.py."""
        folder, a = self.run(length, **order), self.at
        delivery = a.song.make_map(sheet(count))
        a.song.save_map(folder, delivery)
        heard = timed(sum((p["lines"] for p in delivery["parts"]), []), length) if words else []
        lines, heard, silent = a.timings.lines_of(delivery, heard)
        assert not words or (len(lines), silent) == (count, [])
        return self.put(folder, "words.json", {"words": heard, "lines": lines})

    def tv(self):
        """A TV drama of four spoken lines, in the files tv_drama.py writes."""
        folder = self.run(20, video="tv", music=False)
        self.put(folder, "words.json", self.at.tv.words_document({"placements": [
            dict(line=n, scene=1, act=1, speaker=who, feeling="quiet", gap_s=1, words=text,
                 start=5.0 * (n - 1), end=5.0 * n - 1) for n, (who, text, _) in enumerate(SAID, 1)]}))
        return self.put(folder, "voicing.json", {"lines": [
            {"line": n, "heading": "INT. %s - NIGHT" % place} for n, (_, _, place) in enumerate(SAID, 1)]})

    def photo(self):
        """A song whose star is on a photo of the client's own."""
        folder = self.song(45, 12, star_photos=["maya.png"])
        (folder / "maya.png").write_bytes(b"the client's own photo")
        return folder

    def change(self, folder, words, card="delivery", clip="clip-01"):
        """The client sees this clip on a card and wants it changed. Was the answer taken?"""
        run = self.at.ledger.Ledger(folder, self.clock.time)
        if card not in run.decisions:
            self.at.decisions.ask(run, card, show=[{"item": clip, "file": run.items[clip]["file"]}])
        return self.at.decisions.answer(folder, card, "Change something: " + words, "question box")["saved"]

    @staticmethod
    def put(folder, name, doc):
        (folder / "sound" / name).write_text(json.dumps(doc), encoding="utf-8")
        return folder

    def engine(self, folder, *front):
        """Work the run until nothing moves by itself; gives back the run read from the disk."""
        until = time.monotonic() + 60

        def in_time(run):
            assert time.monotonic() < until, "the run never came to rest"
            return False
        found = {w.__module__.split(".")[-1]: w for w in self.at.workers()}
        self.patch.setattr(self.at.ledger, "_workers", lambda: [
            *front, rest, *(found[name] for name in PARTS), in_time])
        told = self.at.ledger.engine(clock=self.clock.time, sleep=lambda seconds: time.sleep(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        return self.at.ledger.Ledger(folder, self.clock.time)

    def words(self, body):
        """The fake writer does what its brief says; the fake checker says yes."""
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if self.pause and " prompt-clip-" in head:
            self.pause(head)
        if head.startswith("CHECK "):
            return "PASS"
        if not head.startswith("WRITE prompt-clip-"):
            return "Fake words for: %s" % head
        text = written(said.split("Guidance:")[0])
        if self.spoil and self.times:
            self.times -= 1
            return self.spoil(text)
        return text


SAID = [("MAYA", "I counted it twice.", "KITCHEN"), ("Tasha", "And it is not enough?", "KITCHEN"),
        ("MAYA", "It never is.", "KITCHEN"), ("Tasha", "Then teach the class.", "STREET")]
FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 9


def written(brief):
    """A prompt that follows its brief to the letter, with 420 characters in each beat."""
    said = [found[1] for found in (
        re.search(r"in the beats:\n(.*)", brief), re.search(r"word for word:\n(.*)", brief)) if found]
    said += [(line + " " + FILLER)[:420].rstrip() for line in re.findall(r"(?m)^[\d.]+-[\d.]+ s: .*$", brief)]
    text = "\n".join(said + ["Camera and look: slow push in, warm amber light, soft shadows."])
    least = int(re.search(r"whole prompt is (\d+)", brief)[1])
    return text + (" " + FILLER)[:max(0, least - len(text) + 5)].rstrip()


def rest(run):
    """The stand-in for the units that make the pictures, the sounds, the clips and the film."""
    for name, item in list(run.items.items()):
        if item["status"] != "ready" or name in ("library", "cut-plan") or (
                run.items.get(item.get("checks")) or {}).get("kind") == "text":
            continue
        run.land(name, file=run.folder / "made" / name, job={"task_id": "job-" + name})
    return False


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(install.decisions, "FACES", {})    # no chat and no board in this test
    monkeypatch.setattr(install.decisions, "AWAKE_S", 0)
    monkeypatch.setattr(install.meter, "METER", install.meter.Meter(
        memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
        disk=lambda folder: 10 ** 12))
    install.writers._POOLS.clear()
    with install.FakeWriter() as writer:
        yield Studio(install, tmp_path / "openclaw" / "drama-runs", monkeypatch, writer)


def video_list(install, folder, monkeypatch, **caps):
    """This install's list of video makers with another longest prompt in it."""
    doc = json.loads((install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))
    for row in doc["models"]:
        row["vendor_hard_cap_chars"] = caps.get(
            row["canonical_model_id"].split("/")[0], row["vendor_hard_cap_chars"])
    (folder / "video.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(install.ladder.LISTS, "video", folder / "video.json")


# ── reading a run back ──────────────────────────────────────────────────────

def prompts(run):
    return [(run.folder / "words" / ("%s.txt" % name)).read_text(encoding="utf-8")
            for name in sorted(run.items) if re.fullmatch(r"prompt-clip-\d+", name)
            and run.items[name]["file"]]


def calls(writer, verb, name):
    return [call for call in writer.calls
            if call["body"]["messages"][-1]["content"].startswith("%s %s\n" % (verb, name))]


def strangers(item):
    """The names story.py did not find in the bible. It takes the I of "I'd" for one."""
    return [line for line in item["story_problems"] if not line.startswith("I'")]


def said_in(prompt):
    """[(from, to, [(who, verb, the words)])] of every beat of a prompt."""
    return [(float(a), float(b), re.findall(r'(\w+) (sings|speaks) "([^"]*)"', text))
            for a, b, text in re.findall(r"(?m)^([\d.]+)-([\d.]+) s: (.*)$", prompt)]


def plan_of(run):
    return json.loads((run.folder / "cut-plan.json").read_text(encoding="utf-8"))["pieces"]


def clip_problems(run, number, prompt, spoken, limit):
    """Every way this prompt breaks R-CLIP-1, worked out from words.json, the cut plan and the delivery
    map alone. `spoken`: the lines the map calls spoken."""
    piece, item, bad = plan_of(run)[number - 1], run.items["prompt-clip-%02d" % number], []
    lines = json.loads((run.folder / "sound" / "words.json").read_text(encoding="utf-8"))["lines"]
    beats = said_in(prompt)
    if not prompt.startswith(item["legend"] + "\nAudio1 is the voice for this clip.\n"):
        bad.append("no legend and sound line in front")
    if not re.search(r"(?m)^Camera and look: \w.*\Z", prompt):
        bad.append("no camera and look at the end")
    if len(prompt) > 0.9 * limit:
        bad.append("over 90 percent")
    if [b for _, b, _ in beats[:-1]] != [a for a, _, _ in beats[1:]] or not beats or beats[0][0] != 0:
        bad.append("a hole between two beats")
    if any(not 0 <= a < b <= piece["length_s"] for a, b, _ in beats):
        bad.append("a time outside the piece")
    for line in lines:
        if piece["start"] <= line["start"] and line["end"] <= piece["end"]:
            middle = (line["start"] + line["end"]) / 2 - piece["start"]
            want = ("speaks" if line["text"] in spoken else "sings", line["text"])
            if want not in [(verb, text) for a, b, all_ in beats if a <= middle <= b
                            for _, verb, text in all_]:
                bad.append("%s %r is not there in its time" % want)
    return bad


def model_cap(install, model):
    return next(m["vendor_hard_cap_chars"] for m in json.loads(
        (install.skills / "67-kie-video" / "models.json").read_text(encoding="utf-8"))["models"]
        if m["canonical_model_id"] == model)


# ── U32-A1  R-CLIP-1: one prompt per piece, with timed beats ────────────────

def test_u32_a1_r_clip_1_a_45_second_prompt_of_6_beats(studio):
    run = studio.engine(studio.song(45, 12))
    assert run.finished(), [i["id"] for i in run.items.values() if i["status"] != "done"]
    (prompt,), spoken = prompts(run), sheet(12)[0]["lines"]
    beats = said_in(prompt)
    assert len(beats) == 6 and 2400 <= len(prompt) <= 4500
    assert [(a, b) for a, b, _ in beats][::5] == [(0, 7.5), (37.5, 45)]
    cap = model_cap(studio.at, HAPPYWAN)
    assert clip_problems(run, 1, prompt, spoken, cap) == []
    assert [verb for _, _, all_ in beats for _, verb, _ in all_] == ["speaks"] * 2 + ["sings"] * 10
    item = run.items["prompt-clip-01"]
    assert (item["min_chars"], item["max_chars"]) == (2400, 4500)
    assert item["legend_problems"] == [] and strangers(item) == []
    assert not item.get("sent_back") and not item.get("own_words")

    # the check goes red on every planted mistake
    first, sung = spoken[0], sheet(12)[1]["lines"][0]
    for planted, why in {
            prompt.replace('speaks "%s"' % first, 'sings "%s"' % first): "speaks",
            prompt.replace('sings "%s"' % sung, 'speaks "%s"' % sung): "sings",
            prompt.replace('"%s"' % sung, '"la la"'): "is not there",
            prompt.replace("37.5-45 s:", "37.5-52 s:"): "outside",
            prompt.replace("7.5-15 s:", "8-15 s:"): "a hole",
            prompt.replace("Image1", "Image2", 1): "no legend",
            prompt.replace("Audio1 is the voice", "Audio1 is a voice"): "sound line",
            prompt.replace("Camera and look:", "The end:"): "camera",
            prompt + "x" * cap: "over 90"}.items():
        assert planted != prompt and why in " ".join(clip_problems(run, 1, planted, spoken, cap)), why


def test_u32_a1_r_clip_1_the_brief_has_everything_and_the_writer_is_never_without_it(studio):
    run = studio.engine(studio.song(90, 24))
    spoken = sheet(24)[0]["lines"]
    assert [p["length_s"] for p in plan_of(run)] == [45, 45]
    for number, prompt in enumerate(prompts(run), 1):
        name = "prompt-clip-%02d" % number
        assert clip_problems(run, number, prompt, spoken, model_cap(studio.at, HAPPYWAN)) == []
        (asked,) = calls(studio.writer, "WRITE", name)     # one call, and it had the brief
        said = asked["body"]["messages"][-1]["content"]
        assert run.items[name]["brief"] in said and STORY.strip() in said
        for words in (run.items["clip-%02d" % number]["legend"], "Audio1 is the voice for this clip.",
                      "300 to 500 characters for each beat", "2400 to 4500", "Warm amber light",
                      "one clip of 45 seconds", "0-7.5 s: MAYA s"):
            assert words in said, words
        assert not re.search(r"\{\w*\}", said)
    # each piece tells its own part of the story, and its times start at 0 again
    one, two = (run.items["prompt-clip-%02d" % n]["brief"] for n in (1, 2))
    assert "counts every dollar" in one and "hands the COOKIE KIT" not in one
    assert "hands the COOKIE KIT" in two and "counts every dollar" not in two
    names = [w.__module__.split(".")[-1] for w in studio.at.workers()]
    assert names.index("clips") < names.index("writers")


def test_u32_a1_r_clip_1_a_tv_drama_gets_the_same_prompt(studio):
    """Scenes and spoken lines in place of a song."""
    run = studio.engine(studio.tv())
    assert run.finished()
    (prompt,) = prompts(run)
    assert clip_problems(run, 1, prompt, [text for _, text, _ in SAID], model_cap(studio.at, HAPPYWAN)) == []
    assert [who for _, _, all_ in said_in(prompt) for who, _, _ in all_] == ["MAYA", "TASHA"] * 2
    brief = run.items["prompt-clip-01"]["brief"]
    assert "The script calls it: INT. KITCHEN - NIGHT; INT. STREET - NIGHT." in brief
    assert '"I counted it twice.", quiet.' in brief


def test_u32_a1_r_clip_1_a_song_without_word_times_still_gets_its_lines(studio):
    run = studio.engine(studio.song(60, 16, words=False))
    assert run.finished() and [p["length_s"] for p in plan_of(run)] == [45, 15]
    beats = [beat for prompt in prompts(run) for beat in said_in(prompt)]
    parts = sheet(16)
    told = [(verb, word) for _, _, all_ in beats for _, verb, text in all_ for word in text.split()]
    assert told == [(verb, word) for verb, part in zip(("speaks", "sings"), parts)
                    for line in part["lines"] for word in line.split()]
    assert all(all_ for _, _, all_ in beats)               # they are spread over every beat
    for piece, prompt in zip(plan_of(run), prompts(run)):
        assert all(0 <= a < b <= piece["length_s"] for a, b, _ in said_in(prompt))


def test_u32_a1_a_line_that_is_cut_is_in_both_pieces_with_the_words_heard_there(studio):
    folder = studio.run(60)
    words = [{"word": "w%d" % n, "start": n * 0.7, "end": (n + 1) * 0.7, "line": 1} for n in range(85)]
    studio.put(folder, "words.json", {"words": words, "lines": [
        {"line": 1, "delivery": "sung", "text": " ".join(w["word"] for w in words), "start": 0,
         "end": 59.5, "words": words}]})
    run = studio.engine(folder)
    assert run.finished() and [p["tight"] for p in plan_of(run)] == [True, False]
    heard = [text.split() for prompt in prompts(run) for _, _, all_ in said_in(prompt)
             for _, _, text in all_]
    assert len(heard) == 2 and heard[0] + heard[1] == [w["word"] for w in words]
    assert len(heard[0]) == sum(w["end"] <= plan_of(run)[0]["end"] for w in words)


def test_u32_a1_a_piece_with_no_voice_says_so(studio):
    folder = studio.song(60, 4)
    timed_ = json.loads((folder / "sound" / "words.json").read_text(encoding="utf-8"))
    keep = [line for line in timed_["lines"] if line["end"] < 40]
    studio.put(folder, "words.json", {"lines": keep, "words": sum((x["words"] for x in keep), [])})
    run = studio.engine(folder)
    assert run.finished()
    first, last = prompts(run)
    assert "Audio1 is the voice for this clip.\n" in first
    assert "\nAudio1 is the music. Nobody sings or speaks.\n" in last
    assert [all_ for _, _, all_ in said_in(last)] == [[], []]


def test_u32_a1_a_maker_with_no_pictures_and_no_sound_is_told_of_neither(studio):
    """The client's own plan of today's list: text only."""
    run = studio.engine(studio.song(20, 4, quality="own-plan", longest_clip_s=10,
                                    video_model="agnes-video-3.0-preview"))
    assert run.finished() and len(prompts(run)) == 2
    for prompt in prompts(run):
        assert prompt.startswith("0-") and "Audio1" not in prompt
    assert "Image" not in run.items["prompt-clip-01"]["brief"]


@pytest.mark.parametrize("cap, most", [(4000, 3600), (None, 4500), (20000, 4500)])
def test_u32_a1_r_clip_1_never_over_90_percent_of_the_model_lists_limit(
        studio, tmp_path, monkeypatch, cap, most):
    video_list(studio.at, tmp_path, monkeypatch, happywan=cap)
    studio.spoil, studio.times = lambda text: text + " x" * most, 1        # the first draft is too long
    run = studio.engine(studio.song(45, 12))
    assert run.finished()
    item = run.items["prompt-clip-01"]
    assert item["max_chars"] == most and "2400 to %d" % most in item["brief"]
    assert len(prompts(run)[0]) <= most and item["rewrites"] == 1


def test_u32_a1_r_clip_1_the_range_goes_with_the_beats(install):
    room, row = install.clips.room, {"vendor_hard_cap_chars": 20000}
    assert room(6, "", HAPPYWAN, row) == (2400, 4500)
    assert room(1, "", HAPPYWAN, row) == (900, 2000)               # a 6-second clip needs no 900 words
    assert room(2, "", H3, {"vendor_hard_cap_chars": 7000}) == (1500, 2500)        # R-VID-5
    # 50 pictures in the legend: there is still room for 300 characters a beat
    legend = "x" * 3000
    least, most = room(6, legend, HAPPYWAN, row)
    assert most - len(legend) >= 6 * 300 + 600 and most <= 0.9 * 20000
    assert room(6, legend, H3, {"vendor_hard_cap_chars": 2000}) == (1800, 1800)


def test_u32_a1_no_beat_changes_inside_a_line(install):
    chance = random.Random(32)
    for _ in range(300):
        length, at, lines = round(chance.uniform(5, 45), 3), 0.0, []
        while at < length:
            end = min(length, at + chance.uniform(0.3, 9))
            lines.append({"start": at, "end": end})
            at = end + chance.choice([0, chance.uniform(0, 1), chance.uniform(0, 12)])
        beats = install.clips.beats(lines, length)
        assert sum((all_ for _, _, all_ in beats), []) == lines
        assert beats[0][0] == 0 and length - 0.11 < beats[-1][1] <= length
        for (_, end, _), (start, _, _) in zip(beats, beats[1:]):
            assert end == start and not any(x["start"] + 0.06 < end < x["end"] - 0.06 for x in lines)
        assert all(b - a > 2 for a, b, _ in beats)


# a writer that gets it wrong

def swapped(text):
    return text.replace(' sings "', ' SINGS "').replace(' speaks "', ' sings "').replace(
        ' SINGS "', ' speaks "')


WRONG = {"the other word": (swapped, "does not have this: MAYA speaks"),
         "a line left out": (lambda t: t.replace(sheet(12)[1]["lines"][3], "la la"), "does not have this"),
         "somebody else": (lambda t: t.replace("MAYA s", "TASHA s"), "does not have this: MAYA"),
         "another time": (lambda t: t.replace("7.5-15 s:", "7.5-16 s:"), "7.5-16 s is not one of the beats"),
         "no legend": (lambda t: t.split("\n", 1)[1], "legend"),
         "no sound line": (lambda t: t.replace("Audio1 is the voice for this clip.", ""), "Audio1"),
         "no camera": (lambda t: t.replace("Camera and look:", "And then"), "Camera and look")}


@pytest.mark.parametrize("wrong", WRONG)
def test_u32_a1_r_clip_1_a_prompt_that_lost_something_goes_back_with_the_reason(studio, wrong):
    spoil, why = WRONG[wrong]
    studio.spoil, studio.times = spoil, 1
    run = studio.engine(studio.song(45, 12))
    assert run.finished()
    asked = [call["body"]["messages"][-1]["content"].split("Guidance:")[0]
             for call in calls(studio.writer, "WRITE", "prompt-clip-01")]
    assert len(asked) == 2 and "The last try was not right" not in asked[0]
    assert why in asked[1].split("The last try was not right:")[1]
    item = run.items["prompt-clip-01"]
    assert item["sent_back"] == 1 and item["error"] is None and not item.get("own_words")
    assert clip_problems(run, 1, prompts(run)[0], sheet(12)[0]["lines"], model_cap(studio.at, HAPPYWAN)) == []


@pytest.mark.parametrize("wrong", ["the other word", "no legend"])
def test_u32_a1_r_clip_1_a_writer_that_is_always_wrong_does_not_stop_the_run(studio, wrong):
    studio.spoil, studio.times = WRONG[wrong][0], 99
    run = studio.engine(studio.song(90, 24))
    assert run.finished()
    for number, prompt in enumerate(prompts(run), 1):
        name = "prompt-clip-%02d" % number
        assert len(calls(studio.writer, "WRITE", name)) == 3 and run.items[name]["own_words"]
        assert clip_problems(run, number, prompt, sheet(24)[0]["lines"], model_cap(studio.at, HAPPYWAN)) == []
        assert 2400 <= len(prompt) <= 4500 and "freckles" in prompt
        assert run.items[name]["legend_problems"] == [] == strangers(run.items[name])


def test_u32_a1_other_ways_to_write_the_same_are_fine(studio):
    """What a real writer does with dashes, bold type and curly quotes is no mistake."""
    def other(text):
        text = re.sub(r"(?m)^([\d.]+)-([\d.]+) s:", "**\\1 – \\2 s:**", text)
        text = re.sub(r' (sings|speaks) "([^"]*)"', " at the sink \\1 softly, “\\2,”", text)
        return text.replace("Camera and look:", "**Camera and look:**").replace("I'd", "I’d")
    studio.spoil, studio.times = other, 99
    run = studio.engine(studio.song(45, 12))
    assert run.finished() and len(calls(studio.writer, "WRITE", "prompt-clip-01")) == 1
    assert "– 7.5 s:**" in prompts(run)[0]


# a clip the client wants changed (R-DEC-2): decisions.py copies its prompt after clips.py had its turn

def asked_for(writer, name):
    """What the writer was told, each time this item was written."""
    return [call["body"]["messages"][-1]["content"] for call in calls(writer, "WRITE", name)]


def sends(run):
    """{clip: how many paid jobs it had}, from the ledger."""
    moves = [json.loads(line) for line in run.path.read_text(encoding="utf-8").splitlines()]
    names = [m["item"] for m in moves if m["event"] == "move" and m["to"] == "sending"]
    return {name: names.count(name) for name in names if name.startswith("clip-")}


def held_back(studio, run):
    """The prompts that had to be written again and could not start: roads.py and pauses.py ask
    can_start() of them. The ledger is read again, a line at a time."""
    again, found = studio.at.ledger.Ledger(run.folder.with_name("read-again")), []
    for line in run.path.read_text(encoding="utf-8").splitlines():
        again._apply(json.loads(line))
        found += [i["id"] for i in again.items.values() if i["status"] == "retry" and not again.can_start(i)]
    return found


@pytest.mark.parametrize("kind", ["song", "tv", "photo"])
def test_u32_a1_the_clients_change_of_a_piece_is_in_its_new_prompt(studio, kind):
    folder = studio.song(45, 12) if kind == "song" else getattr(studio, kind)()
    studio.engine(folder)
    assert studio.change(folder, "let it rain")
    studio.spoil, studio.times = WRONG["the other word"][0], 1     # the first try goes back once
    turn, turns = threading.Condition(), [0]

    def counts(run):
        with turn:
            turns[0] += 1
            turn.notify_all()

    def slow(head):
        """The engine has two more turns while this is being written."""
        with turn:
            goal = turns[0] + 2
            assert turn.wait_for(lambda: turns[0] >= goal, timeout=30)
    studio.pause = slow
    run = studio.engine(folder, counts)
    # the engine's own order, or this shows nothing
    names = [w.__module__.split(".")[-1] for w in studio.at.workers()]
    assert [name for name in names if name in PARTS] == list(PARTS)
    old, new = run.items["prompt-clip-01"], run.items["prompt-clip-01-v2"]
    assert new["status"] == run.items["clip-01-v2"]["status"] == "done"
    assert held_back(studio, run) == []
    told = asked_for(studio.writer, "prompt-clip-01-v2")
    assert len(told) == 2 and new["sent_back"] == 1
    assert all("The client asked for this change, do it: let it rain" in one for one in told)
    # nothing else in it is new: the same pictures, sound and lines
    assert told[0].split("The client asked")[0].split("\n", 1)[1] == asked_for(
        studio.writer, "prompt-clip-01")[0].split("Call everybody")[0].split("\n", 1)[1]
    assert (new["min_chars"], new["max_chars"]) == (old["min_chars"], old["max_chars"])
    pictures = run.items["clip-01-v2"]["reference_pictures"]
    assert pictures == run.items["clip-01"]["reference_pictures"]
    assert (pictures[0]["file"] == str(folder / "maya.png")) == (kind == "photo")
    assert said_in(Path(new["file"]).read_text(encoding="utf-8")) == said_in(prompts(run)[0])


def test_u32_a1_a_change_that_is_asked_for_twice_is_one_job_each_and_no_other_clip_moves(studio):
    folder = studio.song(90, 24)
    run = studio.engine(folder)
    before = {name: (Path(run.items[name]["file"]).read_bytes(), run.items[name]["brief"])
              for name in ("prompt-clip-01", "prompt-clip-02")}
    assert studio.change(folder, "let it rain")
    assert not studio.change(folder, "let it rain")                # the same card, tapped twice
    studio.engine(folder)
    assert studio.change(folder, "make it snow", "delivery-2")     # it came back, and they want more
    run = studio.engine(folder)
    assert [["let it rain" in one, "make it snow" in one] for n in (2, 3) for one in asked_for(
        studio.writer, "prompt-clip-01-v%d" % n)] == [[True, False], [True, True]]
    assert sends(run) == {"clip-01": 1, "clip-02": 1, "clip-01-v2": 1, "clip-01-v3": 1}
    for name, (words, brief) in before.items():
        assert Path(run.items[name]["file"]).read_bytes() == words and run.items[name]["brief"] == brief
        assert len(asked_for(studio.writer, name)) == 1


def test_u32_a1_a_change_that_comes_while_the_clip_is_being_made_is_one_more_job(studio):
    folder, slow = studio.song(45, 12), ["clip-01", "clip-01-v2"]

    def at_kie(run):
        for name in slow:
            if run.items.get(name, {}).get("status") == "ready":
                run.move(name, "sending")
                run.move(name, "sent", job={"task_id": "slow-" + name})

    def lands(run):
        for name in slow:
            if run.items.get(name, {}).get("status") == "sent":
                run.land(name, file=run.folder / "made" / name)
    assert studio.engine(folder, at_kie).items["clip-01"]["status"] == "sent"
    assert studio.change(folder, "let it rain")
    run = studio.engine(folder, at_kie)                            # both are being made now
    assert [run.items[name]["status"] for name in slow] == ["sent", "sent"]
    assert not studio.change(folder, "let it rain")
    run = studio.engine(folder, lands)
    assert run.items["clip-01-v2"]["status"] == "done" and run.items["join"]["waits_for"] == ["clip-01-v2"]
    assert all("let it rain" in one for one in asked_for(studio.writer, "prompt-clip-01-v2"))
    assert sends(run) == {"clip-01": 1, "clip-01-v2": 1}


@pytest.mark.parametrize("told", [True, False])
def test_u32_a1_a_kill_at_any_moment_loses_no_change(studio, told):
    """The power goes at the first line the engine writes after the change, at the second, and so on to
    the last one: right after that line is on the disk (`told`), or right before."""
    ledger, first = studio.at.ledger, studio.song(45, 12)
    studio.engine(first)
    assert studio.change(first, "let it rain")
    ledger._list_run(first, False)                                 # every moment starts from a copy of it
    write, dead = ledger.Ledger._write, []
    for moment in itertools.count(1):
        folder, left = first.with_name("moment-%d" % moment), [moment]
        shutil.copytree(first, folder)
        ledger.open_run(folder)

        def until_the_power_goes(run, lines, show=True):
            engine = threading.current_thread() is threading.main_thread()
            with run._lock:                                        # nobody is half way through a line
                if any(run is one for one in dead):
                    raise OSError("the power is off")              # a writer that was still going
                left[0] -= engine
                if told or left[0] or not engine:
                    write(run, lines, show)
                if engine and not left[0]:
                    dead.append(run)
                    raise KeyboardInterrupt
        whole = False
        with studio.patch.context() as power:
            power.setattr(ledger.Ledger, "_write", until_the_power_goes)
            try:
                studio.engine(folder)
                whole = True
            except KeyboardInterrupt:
                for writer in list(studio.at.meter.METER.open):    # it died too
                    writer.join(30)
        run = ledger.Ledger(folder, studio.clock.time) if whole else studio.engine(folder)
        new = run.items["prompt-clip-01-v2"]
        assert new["status"] == run.items["clip-01-v2"]["status"] == "done", moment
        assert "let it rain" in new["brief"] and sends(run) == {"clip-01": 1, "clip-01-v2": 1}, moment
        if whole:
            break
    assert moment > 10                                             # it was a kill at many moments
    asked = asked_for(studio.writer, "prompt-clip-01-v2")
    assert len(asked) >= moment and all("let it rain" in one for one in asked)
    assert len(asked_for(studio.writer, "prompt-clip-01")) == 1


# ── U32-A2  R-CLIP-2: all clip prompts are written at once ──────────────────

WRITE_S, CHECK_S = 20, 3


def at_once(studio, count, seconds):
    """A write takes WRITE_S and a check CHECK_S on the planted clock. Calls that are open at one moment
    share that time; a call that is alone for `seconds` real seconds takes it for itself."""
    lock, bars = threading.Lock(), {}
    for verb, takes in (("WRITE", WRITE_S), ("CHECK", CHECK_S)):
        bars[verb] = takes, threading.Barrier(count, lambda s=takes: studio.clock.sleep(s), timeout=seconds)

    def pause(head):
        takes, bar = bars[head.split()[0]]
        try:
            bar.wait()
        except threading.BrokenBarrierError:
            with lock:
                studio.clock.sleep(takes)
    studio.pause = pause


def took(run):
    """From the first of the clip prompts that is begun to the last one that is there."""
    moves = [json.loads(line) for line in run.path.read_text(encoding="utf-8").splitlines()]
    at = {to: [m["at"] for m in moves if m["event"] == "move" and m["to"] == to
               and m["item"].startswith("prompt-clip-")] for to in ("writing", "landed")}
    return len(at["landed"]), max(at["landed"]) - min(at["writing"])


def one_by_one(run):
    """Planted: each clip prompt waits for the one before it."""
    names = sorted(name for name in run.items if name.startswith("prompt-clip-"))
    for before, name in zip(names, names[1:]):
        if run.items[name]["status"] == "todo" and before not in run.items[name]["waits_for"]:
            run.note(name, waits_for=run.items[name]["waits_for"] + [before])
    return False


def test_u32_a2_r_clip_2_twelve_prompts_take_as_long_as_one(studio):
    at_once(studio, 12, 30)
    run = studio.engine(studio.song(180, 48, quality="lower-cost", longest_clip_s=15))
    assert run.finished() and len(plan_of(run)) == 12
    count, seconds = took(run)
    assert count == 12 and seconds <= WRITE_S + 5
    for n in range(1, 13):
        name = "prompt-clip-%02d" % n
        wrote, checked = (calls(studio.writer, verb, name) for verb in ("WRITE", "CHECK"))
        assert len(wrote) == len(checked) == 1 and wrote[0]["model"] != checked[0]["model"]
        assert run.items[name]["writer_model"] != run.items[name]["checker_model"]
        assert clip_problems(run, n, prompts(run)[n - 1], sheet(48)[0]["lines"], model_cap(studio.at, H3)) == []
        assert 1500 <= len(prompts(run)[n - 1]) <= 5000            # R-VID-5


def test_u32_a2_r_clip_2_the_time_test_goes_red_when_they_are_written_in_a_line(studio):
    at_once(studio, 12, 0.1)
    run = studio.engine(studio.song(180, 48, quality="lower-cost", longest_clip_s=15), one_by_one)
    count, seconds = took(run)
    assert count == 12 and seconds >= 12 * WRITE_S > WRITE_S + 5


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
