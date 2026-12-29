#!/usr/bin/env python3
"""U59: "Make the next episode" (engine/planner.py and the delivery screen of the mini app).

R-SER-1  a second episode from a finished fake run sends no picture job for the people and places the
         library has, and its prompts name the same picture ids of the same people. Somebody or some
         place new is made, and nobody else. The voices of a TV drama stay with their people.
and      the run before is only read; a double press is one run and one order; a kill at any moment
         sends nothing twice; the money is asked about for this episode alone, and a price nobody knows
         is asked about first
page     the button on the delivery screen asks question 6, question 10 and shows the last screen

Free: the real ledger, planner, writer pool, reference planner, pictures, sender, join, delivery and
the mini app's own page and service, with the fake KIE, the fake writer and Node on this computer.

What this cannot prove: that a real writer carries the story on well, or that a real picture library
keeps the faces the same in new clips. Nobody hands the page's answers to the engine yet (U40).

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u59.py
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
import itertools
import json
import os
import shutil
import sys
import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILL / "scripts" / "core"), str(SKILL.parent / "shared-utils"),
                str(Path(__file__).resolve().parent)]

import test_ds_u20 as u20                                            # noqa: E402
import test_ds_u26 as u26                                            # noqa: E402
import test_ds_u33 as u33                                            # noqa: E402
import test_ds_u39 as u39                                            # noqa: E402
from choice_card.intake_card import delivery_outbox                  # noqa: E402
from engine import (decisions, ladder, ledger, meter, pictures, planner,   # noqa: E402
                    reference_planner, sender, story, timings, tv_drama, writers)
from engine.testing.fake_writer import FakeWriter                    # noqa: E402
from test_ds_u38 import needs_ffmpeg                                 # noqa: E402

LENA = """### LENA
Age: 12
Face: freckles
Hair: one long plait
Build: small and quick
Voice: high and clear
Outfits:
- yellow raincoat
"""
GARDEN = """### GARDEN
What it looks like: a small sunny garden behind the house
"""
#: Both people again, in the same place, and a new picture of one of them is asked for: nothing is new.
TALE = """## STORY
1. MAYA opens the KITCHEN to her first class.
2. TASHA brings the COOKIE KIT and MAYA laughs.
"""
#: One person and one place that the library does not have.
NEWS = """## STORY
1. MAYA finds LENA in the GARDEN.
2. TASHA shows LENA the COOKIE KIT.

## CHARACTERS
%s
## PLACES
%s""" % (LENA, GARDEN)
CRYING = "MAYA | crying, close on the face | scene 1 | she is moved"


def tree(folder):
    """Every file of a run, to the byte."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def library(run):
    return {r["id"]: (r["who"], r["label"]) for r in reference_planner._pictures(run)}


def made_since(pool, count):
    """What was paid for after that. The song is picked in this harness, so its voice goes at once."""
    return [name for name in pool.made[count:] if name != "voice-split"]


def money(run):
    return [d for d in run.decisions.values() if d.get("kind") == "money"]


# ── R-SER-1 on the whole engine: a delivered video, and the one after it ────

class Series(u39.Run):
    """One episode after the other on the same fake KIE and clock. Every picture is KIE's."""

    def __init__(self, folder, monkeypatch, **order):
        super().__init__(folder, monkeypatch, **order)
        monkeypatch.setattr(u33, "PARTS", tuple(sorted(set(u33.PARTS) | {"planner", "story"})))
        self.real_pictures, self.tale = True, u33.STORY
        self.finish()

    def finish(self):
        end = self.engine()
        assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                                if i["status"] != "done"]
        return end

    def words(self, run, item):
        return self.tale if item["id"] == story.BIBLE else super().words(run, item)

    def next(self, name, tale, **order):
        before, self.folder, self.tale = self.folder.name, self.folder.parent / name, tale
        self.book = planner.plan(self.folder, dict(
            u33.ORDER, video="music", length_s=80, episode_after=before, **order), self.clock.time)
        self.book.decision("song-choice", status="answered", answer="Song 1")
        self.song(80, u33.sung(80, 40))
        (self.folder / "control").mkdir()
        delivery_outbox.save_origin(str(self.folder), {
            "channel": "whatsapp", "conversation_id": "1001", "account_id": "main"})
        return self


@pytest.fixture
def series(tmp_path, monkeypatch):
    made = []

    def build(**order):
        folder = tmp_path / ("series-%d" % len(made))
        folder.mkdir()
        made.append(Series(folder, monkeypatch, **order))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def check_second_episode(run):
    """The acceptance row: everything a second episode of the same people and places must be."""
    first, had = run.book, u39.paid(run)
    assert had.count("picture") == len(library(first)) == 9 and had.count("video") == 2
    whole, clips = tree(first.folder), ("clip-01", "clip-02")
    legends = {c: first.items[c]["legend"] for c in clips}
    run.plan_words = CRYING                                  # the writer asks for more of MAYA
    end = run.next("two", TALE).finish()

    assert u39.paid(run)[len(had):] == ["video", "video"]    # not one picture job
    assert library(end) == library(first)                    # the same ids, of the same people
    for clip, send in zip(clips, run.kie.sends[-2:]):
        assert [p["id"] for p in end.items[clip]["reference_pictures"]] == [
            p["id"] for p in first.items[clip]["reference_pictures"]]
        assert end.items[clip]["legend"] == legends[clip] and "Image1 = MAYA, face." in legends[clip]
        assert send["input"]["prompt"].startswith(legends[clip])
        for picture in end.items[clip]["reference_pictures"]:
            file, was = Path(picture["file"]), Path(first.items[picture["id"]]["file"])
            assert file.is_relative_to(run.folder) and file.read_bytes() == was.read_bytes()
    assert "face-01: MAYA, face" in end.items["prompt-pictures-01"]["brief"]
    assert "crying" not in json.dumps(run.kie.sends[-2:]) + json.dumps(list(library(end).values()))

    # its own story, sound and clips; the page of the people and places word for word
    told, was = (story.parse(story._item_text(one.items["bible"])) for one in (end, first))
    assert told.pop("story") == ["MAYA opens the KITCHEN to her first class.",
                                 "TASHA brings the COOKIE KIT and MAYA laughs."]
    assert was.pop("story") != [] and told == was
    assert "MAYA counts every dollar" in end.items["bible"]["brief"]          # it goes on from there
    assert all(end.items[c]["file"] != first.items[c]["file"] and end.items[c]["jobs"] for c in clips)
    assert end.decisions["delivery"]["status"] == "open" and tree(first.folder) == whole
    return end


@needs_ffmpeg
def test_u59_a1_r_ser_1_a_second_episode_makes_no_picture_again(series):
    run = series()
    check_second_episode(run)
    # and a third goes on from the second
    jobs = len(run.kie.jobs)
    end = run.next("three", TALE).finish()
    assert u39.paid(run)[jobs:] == ["video", "video"] and "face-01" in library(end)


@needs_ffmpeg
def test_somebody_and_some_place_new_are_made_and_nobody_else(series):
    run = series()
    jobs, was = len(run.kie.jobs), library(run.book)
    run.plan_words = CRYING + "\nLENA | side view | scene 2 | she turns to the door"
    run.picks = "face-03\nbody-03\nplace-02\nface-01"
    end = run.next("two", NEWS).finish()
    new = {k: v for k, v in library(end).items() if k not in was}
    assert new == {"face-03": (["LENA"], "LENA, face"), "view-02": (["LENA"], "LENA, side view"),
                   "body-03": (["LENA"], "LENA, full body, yellow raincoat"),
                   "place-02": (["GARDEN"], "the GARDEN")}
    assert u39.paid(run)[jobs:] == ["picture"] * 4 + ["video"] * 2
    assert {k: v for k, v in library(end).items() if k in was} == was
    assert "LENA, face." in run.kie.sends[-1]["input"]["prompt"]
    assert end.items["library"]["pictures"] == 4
    # from now on they are in the library too; the plan's line about a scene 2 is refused now
    jobs = len(run.kie.jobs)
    end = run.next("three", "## STORY\n1. LENA waters the GARDEN.\n").finish()
    assert u39.paid(run)[jobs:] == ["video"] * 2 and set(new) < set(library(end))


def no_library(monkeypatch):
    monkeypatch.setattr(planner, "_library", lambda before, folder: [])


def everything_the_story_asks_for(monkeypatch):
    monkeypatch.setattr(planner, "_new_pictures", lambda run: None)


def the_writers_page_only(monkeypatch):
    monkeypatch.setattr(planner, "_page", lambda page, reply: reply)


@needs_ffmpeg
@pytest.mark.parametrize("fault", [no_library, everything_the_story_asks_for, the_writers_page_only])
def test_a_planted_fault_in_the_engine_turns_the_check_red(series, monkeypatch, fault):
    run = series()
    fault(monkeypatch)
    with pytest.raises(AssertionError):
        check_second_episode(run)


@needs_ffmpeg
@pytest.mark.parametrize("answer, jobs", [("Yes", ["picture", "video", "video"]), ("No", [])])
def test_a_new_picture_with_no_known_price_is_asked_about_before_it_is_paid(
        series, monkeypatch, answer, jobs):
    run = series()
    lists, had = copy.deepcopy(ladder._catalogs()), len(run.kie.jobs)
    ladder._row(lists, "image", pictures.model_for(None, "place", []))["pricing"] = {}
    monkeypatch.setattr(ladder, "_catalogs", lambda: lists)
    end = run.next("two", "## STORY\n1. MAYA rests in the GARDEN.\n\n## PLACES\n" + GARDEN,
                   spend_limit_usd=500).engine()
    paid = u39.paid(run)[had:]
    assert "picture" not in paid and [d["id"] for d in money(end)] == [pictures.PRICE]
    assert decisions.answer(run.folder, pictures.PRICE, answer, "whatsapp", run.clock.time)["saved"]
    end = run.engine()
    assert sorted(u39.paid(run)[had:]) == (jobs or paid) and end.finished() == bool(jobs)


# ── a TV drama: every voice stays with its person ───────────────────────────

class Drama(u33.Run):
    tale = u33.STORY

    def words(self, run, item):
        return self.tale if item["id"] == story.BIBLE else super().words(run, item)

    def next(self, script, tale):
        before, self.folder = self.folder.name, self.folder.parent / "two"
        self.script, self.tale = script, tale
        self.book = planner.plan(self.folder, dict(
            u33.ORDER, video="tv", length_s=40, episode_after=before), self.clock.time)
        return self.engine()


def script(*speakers):
    return {"title": "The Class", "scenes": [{"heading": "INT. KITCHEN - DAY", "act": 1, "lines": [
        {"id": "L%03d" % n, "speaker": who, "words": "again%02d is said here" % n, "feeling": "quiet",
         "gap_s": 0.5} for n, who in enumerate(speakers, 1)]}]}


def spoken(run, sends):
    """{who: the voices KIE was asked for}."""
    said = {item["request"]["input"]["dialogue"][0]["text"]: item["note"].rsplit(": ", 1)[1]
            for item in run.items.values() if item["id"].startswith("voice-0")}
    found = {}
    for send in sends:
        for line in send["input"].get("dialogue") or ():
            found.setdefault(said[line["text"]], set()).add(line["voice"])
    return found


def check_voices(monkeypatch, tmp_path):
    made = []

    def build(length, lines=None, **order):
        made.append(Drama(tmp_path, monkeypatch, length, lines, **order))
        monkeypatch.setattr(u33, "PARTS", tuple(sorted(set(u33.PARTS) | {"planner", "story"})))
        return made[-1]

    run = u33.tv(build, [12, 13])
    run.kie.on(u33.STANDARD, data=u33.video(41, 41, "red"), ext=".mp4")
    for n in range(1, 4):
        run.kie.on("again%02d is said here" % n, data=u33.sound(12, n), ext=".wav", seconds=5)
    try:
        first = run.engine()
        assert first.finished()
        before, sends = spoken(first, run.kie.sends), len(run.kie.sends)
        assert set(before) == {"MAYA", "TASHA"} and all(len(v) == 1 for v in before.values())
        whole = tree(first.folder)
        # the other one speaks first now: with no voices of its own the run would swap them
        order = [line["speaker"] for line in run.script["scenes"][0]["lines"]][::-1]
        end = run.next(script(*order, "LENA"), "## STORY\n1. LENA joins the class.\n\n## CHARACTERS\n" + LENA)
        assert end.finished()
        now = spoken(end, run.kie.sends[sends:])
        assert {who: now[who] for who in before} == before
        assert len(now["LENA"]) == 1 and now["LENA"].isdisjoint(set().union(*before.values()))
        assert not [i["id"] for i in end.items.values() if i["kind"] == "picture" and i["jobs"]
                    and i["who"] != ["LENA"]]
        assert tree(first.folder) == whole
    finally:
        run.kie.close()


@needs_ffmpeg
def test_a_tv_drama_keeps_every_voice(monkeypatch, tmp_path):
    check_voices(monkeypatch, tmp_path)


@needs_ffmpeg
def test_voices_that_stay_behind_turn_the_check_red(monkeypatch, tmp_path):
    copied = planner._copy
    monkeypatch.setattr(planner, "_copy", lambda source, target: (
        None if target.name == "voices.json" else copied(source, target)))
    with pytest.raises(AssertionError):
        check_voices(monkeypatch, tmp_path)


# ── the writers' own road, with a real writer pool and checker ──────────────

class Pool(u26.Studio):
    """U26's whole runs, with this unit's part in the engine and one tale for each episode."""

    def __init__(self, folder, monkeypatch, writer):
        self.at = SimpleNamespace(skills=SKILL.parent, planner=planner, refs=reference_planner,
                                  ledger=ledger, ladder=ladder, meter=meter, story=story, writers=writers)
        self.folder, self.patch, self.writer = folder, monkeypatch, writer
        self.pieces, self.made, self.count = [], [], 0
        self.tale, self.extra, writer.words = u26.STORY, u26.PLAN, self.say

    def say(self, body):
        said = body["messages"][-1]["content"]
        return (self.tale if said.startswith("WRITE bible") else self.extra if said.startswith(
            "WRITE reference-plan") else u26.clip_words(body))

    def engine(self, folder, *parts):
        self.patch.setattr(ledger, "_workers", lambda: [
            decisions.work, meter.work, planner.work, reference_planner.work, story.work,
            *(parts or (self.clips, self.rest)), writers.work])
        told = ledger.engine(sleep=lambda seconds: threading.Event().wait(0.005))
        assert "error" not in told[str(folder)], told[str(folder)]
        return ledger.Ledger(folder)


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    monkeypatch.setattr(meter, "METER", meter.Meter(
        memory=lambda: (64 * u26.GB, 60 * u26.GB), used_by=lambda pid: 0, files=lambda: 4096,
        disk=lambda folder: 10 ** 12))
    monkeypatch.setattr(decisions, "FACES", {})
    monkeypatch.setattr(decisions, "AWAKE_S", 0)
    writers._POOLS.clear()
    with FakeWriter() as writer:
        yield Pool((tmp_path / "openclaw" / "drama-runs").resolve(), monkeypatch, writer)


def test_the_writer_is_asked_for_the_story_alone_and_its_checker_sees_the_same(pool):
    first = pool.engine(pool.plan(name="one", idea="how it began"))
    assert first.finished()
    made, calls, pool.tale = len(pool.made), len(pool.writer.calls), TALE
    end = pool.engine(pool.plan(name="two", episode_after="one", idea="the first class"))
    assert end.finished() and not [n for n in pool.made[made:] if end.items[n]["kind"] == "picture"]
    assert library(end) == library(first) and len(library(end)) == 16
    write, check = [c["body"]["messages"][-1]["content"] for c in pool.writer.calls[calls:]
                    if c["body"]["messages"][-1]["content"].split("\n")[0].endswith(" bible")]
    for asked in (write, check):
        assert "the first class" in asked and "### MAYA" in asked and "how it began" not in asked
    # every later writer reads the whole new page, never the writer's half of it
    for call in pool.writer.calls[calls:]:
        said = call["body"]["messages"][-1]["content"]
        if said.startswith("WRITE lyrics-"):
            assert "MAYA opens the KITCHEN" in said and "### STREET" in said
    assert len(story._item_text(end.items["bible"])) <= story.BIBLE_CHARS
    assert end.items["bible"]["bible_problems"] == []
    assert end.state()["total"] < first.state()["total"]     # the bar counts this episode's own work


def test_what_the_client_changed_is_what_goes_over(pool):
    """A face that was made again, and a place that came with "Change something" after the delivery."""
    first = pool.engine(pool.plan(name="one"))
    changed = first.folder / "made" / "face-01-v2.png"
    changed.write_bytes(b"the face the client wanted")
    face, place = first.items["face-01"], reference_planner._row(
        "place-03", "place", ["GARDEN"], "the GARDEN, small and sunny")
    late = first.folder / "made" / "place-03.png"
    late.write_bytes(b"the garden")
    first._write([{"event": "add", "items": [
        dict(face, id="face-01-v2", remakes="face-01", file=str(changed), status="done"), *(
            dict(i, status="done", file=str(late) if i["kind"] == "picture" else None)
            for i in reference_planner._listed(place, [place]))]}])
    made, pool.tale = len(pool.made), (
        "## STORY\n1. MAYA walks from the GARDEN to the PORCH.\n\n## PLACES\n" + GARDEN
        + "### PORCH\nWhat it looks like: white boards\n")
    end = pool.engine(pool.plan(name="two", episode_after="one"))
    assert end.finished() and Path(end.items["face-01"]["file"]).read_bytes() == changed.read_bytes()
    assert Path(end.items["place-03"]["file"]).read_bytes() == b"the garden"
    # PORCH would be place-04 or place-03 by its place on the page: it gets a number nobody has
    assert [n for n in pool.made[made:] if end.items[n]["kind"] == "picture"] == ["place-04"]
    assert end.items["place-04"]["who"] == ["PORCH"]


# ── the money of this episode, and of no other ──────────────────────────────

def test_the_old_limit_does_not_count_and_kept_pictures_cost_nothing(pool, tmp_path, monkeypatch):
    u26.lists(pool.at, tmp_path, monkeypatch, image=u26.fake_prices)
    first = pool.engine(pool.plan(name="one", spend_limit_usd=1000, star_photos=[]))
    assert first.finished() and ladder.spend_limit_usd(first) == 1000
    pool.tale = TALE
    end = pool.engine(pool.plan(name="two", episode_after="one"))
    assert end.finished() and ladder.spend_limit_usd(end) is None and money(end) == []
    assert set(end.order) == set(u26.ORDER) | {"writer", "episode_after", "kept"}

    # with exactly what this episode costs as the limit there is nothing to ask about
    cost = reference_planner.price(end, [])["usd"]
    assert cost == timings.price(end, u26.ORDER["length_s"])["usd"] < timings.price(
        first, u26.ORDER["length_s"])["usd"]
    end = pool.engine(pool.plan(name="three", episode_after="one", spend_limit_usd=cost))
    assert end.finished() and money(end) == []
    assert ladder.spent_usd(end) == 0                        # nothing of the first one is on its bill
    made = len(pool.made)
    end = pool.engine(pool.plan(name="four", episode_after="one", spend_limit_usd=cost - 0.01))
    assert [d["status"] for d in money(end)] == ["open"] and made_since(pool, made) == []


@pytest.mark.parametrize("answer", ["Yes", "No"])
def test_a_limit_and_a_price_nobody_knows_is_one_question_first(pool, tmp_path, monkeypatch, answer):
    assert pool.engine(pool.plan(name="one")).finished()
    u26.lists(pool.at, tmp_path, monkeypatch, video=lambda rows: rows[u26.HAPPYWAN].pop("pricing", None))
    made, pool.tale = len(pool.made), NEWS
    folder = pool.plan(name="two", episode_after="one", spend_limit_usd=500)
    for _ in range(3):
        end = pool.engine(folder)
        assert [d["status"] for d in money(end)] == ["open"] and made_since(pool, made) == []
    assert "video clips" in money(end)[0]["ask"] and end.items["library"]["status"] == "ready"
    assert decisions.answer(folder, money(end)[0]["id"], answer, "question box")["saved"]
    end = pool.engine(folder)
    assert len(money(end)) == 1 and end.finished() == (answer == "Yes")
    assert {n for n in pool.made[made:] if end.items[n]["kind"] == "picture"} == (
        {"face-03", "body-03", "place-03"} if answer == "Yes" else set())
    assert answer == "Yes" or made_since(pool, made) == []


# ── one run however often it is started, and a kill at any moment ───────────

def clock():
    return 1000.0


def by_hand(folder):
    """A finished first episode with no engine: everything done, a file for every picture."""
    run = planner.plan(folder, dict(u26.ORDER, spend_limit_usd=5), clock)
    rows = reference_planner.library(u26.STORY, u26.PLAN)[0]
    (folder / "made").mkdir()
    (folder / "sound").mkdir()
    (folder / tv_drama.VOICES_FILE).write_text('{"model": "m", "voices": {"MAYA": "v1"}}', encoding="utf-8")
    items = {i["id"]: i for i in planner.items(u26.ORDER)}
    for item in [i for row in rows for i in reference_planner._listed(row, rows)]:
        items[item["id"]] = item
        if item["kind"] == "picture":
            item["file"] = str(folder / "made" / (item["id"] + ".png"))
            Path(item["file"]).write_bytes(b"a picture: " + item["id"].encode())
    items["bible"]["file"] = writers._save(run, "bible", u26.STORY)
    run._write([{"event": "add", "items": [dict(i, status="done") for i in items.values()]}])
    return ledger.Ledger(folder, clock)


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    folder = (tmp_path / "openclaw" / "drama-runs").resolve()
    folder.mkdir(parents=True)
    by_hand(folder / "one")
    return folder


NEXT = dict(u26.ORDER, episode_after="one")


class Dead(BaseException):
    """The engine died here."""


class Deaths:
    """Dies once at the `moment`-th change of the disk: just before it when even, just after when odd.
    reference_planner._hold() is left in peace: it does not survive a kill between its two lines, in a
    first episode either, and that is not this unit's file."""

    def __init__(self, monkeypatch, moment):
        self.died, self.count, self.peace, hold = False, 0, False, reference_planner._hold

        def in_peace(run):
            self.peace = True
            hold(run)
            self.peace = False

        def deadly(real):
            def call(*args, **more):
                if self.died or self.peace:
                    return real(*args, **more)
                self.count += 1
                self.died = self.count - 1 == moment // 2
                if self.died and moment % 2 == 0:
                    raise Dead
                done = real(*args, **more)
                if self.died:
                    raise Dead
                return done
            return call

        for where, name in ((shutil, "copyfile"), (os, "replace"), (ledger.Ledger, "_write")):
            monkeypatch.setattr(where, name, deadly(getattr(where, name)))
        monkeypatch.setattr(reference_planner, "_hold", in_peace)


def bare(run):
    """What a run is, wherever its folder stands."""
    return json.loads(json.dumps([run.order, run.items]).replace(str(run.folder), "HERE"))


def step(run, reply):
    """One beat of the real ledger with this unit's part in it, after what the writers bring."""
    for name, words in (("bible", reply), (reference_planner.PLAN, u26.PLAN)):
        if run.items[name]["status"] == "todo" and run.can_start(run.items[name]):
            run.move(name, "writing")
        if run.items[name]["status"] == "writing":
            run.land(name, file=writers._save(run, name, words))
    run.beat([planner.work, reference_planner._hold, writers._land_text_checks])


def carried_on(folder, reply):
    """Start the episode and go through both turns; every call reads the run from the disk again."""
    planner.plan(folder, NEXT, clock)
    for _ in range(12):
        run = ledger.Ledger(folder, clock)
        if run.items.get("library", {}).get("status") == "done":
            return run
        step(run, reply)
    raise AssertionError("it never came to the end: %s" % run.items.get("library"))


def test_a_kill_at_any_moment_changes_nothing_in_the_end(root, monkeypatch):
    before, want = tree(root / "one"), bare(carried_on(root / "whole", NEWS))
    assert [i["id"] for i in want[1].values() if i["kind"] == "picture" and i["status"] != "done"] == [
        "face-03", "body-03", "place-03"]
    for moment in itertools.count():
        folder = root / ("two-%d" % moment)
        with monkeypatch.context() as patch:
            death = Deaths(patch, moment)
            for _ in range(2):
                try:
                    run = carried_on(folder, NEWS)
                    break
                except Dead:
                    assert tree(root / "one") == before, moment
        assert bare(run) == want and tree(root / "one") == before, moment
        assert len([line for line in (folder / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
                    if '"id": "place-03"' in line and '"event": "add"' in line]) == 1, moment
        if not death.died:
            break
    assert moment > 60                                       # every copy and every line, before and after


def test_a_double_press_is_one_run(root):
    gate, books, before = threading.Barrier(4), [], tree(root / "one")

    def press():
        gate.wait()
        books.append(planner.plan(root / "two", NEXT, clock))

    presses = [threading.Thread(target=press) for _ in range(4)]
    for one in presses:
        one.start()
    for one in presses:
        one.join()
    assert len(books) == 4 and all(b.items == books[0].items for b in books)
    lines = (root / "two" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and ledger.open_runs().count(str(root / "two")) == 1
    for picture in books[0].order["kept"]["pictures"]:
        assert Path(picture["file"]).read_bytes() == b"a picture: " + picture["id"].encode()
    assert json.loads((root / "two" / tv_drama.VOICES_FILE).read_text())["voices"] == {"MAYA": "v1"}
    # a press long after that touches no file of the run, and the first one may be gone by then
    assert tree(root / "one") == before
    shutil.rmtree(root / "one")
    whole = tree(root / "two")
    again = planner.plan(root / "two", dict(NEXT, spend_limit_usd=1), clock)
    assert again.items == books[0].items and tree(root / "two") == whole


@pytest.mark.parametrize("name", ["nothing-here", "two", ".", "..", "../drama-runs/none", "one/made", "/"])
def test_a_name_that_is_no_finished_episode_starts_nothing(root, name):
    with pytest.raises(ValueError, match="no finished episode"):
        planner.plan(root / "two", dict(NEXT, episode_after=name), clock)
    assert not (root / "two" / "ledger.jsonl").exists() and str(root / "two") not in ledger.open_runs()


def test_an_episode_that_is_not_written_yet_can_not_be_gone_on_from(root):
    planner.plan(root / "half", u26.ORDER, clock)
    with pytest.raises(ValueError, match="no finished episode"):
        planner.plan(root / "two", dict(NEXT, episode_after="half"), clock)


def test_a_first_episode_is_planned_as_it_was(root):
    run = planner.plan(root / "other", u26.ORDER, clock)
    assert run.order == dict(u26.ORDER, quality_card_version=3) and run.items["check-bible"]["waits_for"] == ["bible"]
    assert "brief" not in run.items["bible"]
    planner.work(run)
    assert ledger.Ledger(root / "other", clock).items == run.items


def test_a_longer_song_adds_no_picture(root):
    """timings.py and cut_plan.py read the plan again when they know the real length."""
    run = planner.plan(root / "two", NEXT, clock)
    was = {n for n, i in run.items.items() if i["kind"] == "picture" or n.startswith("prompt-face")}
    run._write([{"event": "add", "items": [dict(run.items["cut-plan"], id=timings.FILES)]}])
    timings.replan(run, 200)
    assert "clip-05" in run.items and "clip-05" in run.items["join"]["waits_for"]
    assert was == {n for n, i in run.items.items() if i["kind"] == "picture" or n.startswith("prompt-face")}
    assert set(run.items["clip-05"]["waits_for"]) >= {"face-01", "style-01"}


def test_the_new_page_is_the_old_one_with_a_new_story():
    page = "\n".join(line for head, lines in planner._parts(u26.STORY) if head not in (None, "story")
                     for line in lines).strip()
    was, reply = story.parse(u26.STORY), NEWS + "### Kitchen\nWhat it looks like: all glass now\n"
    new = planner._page(page, reply)
    now = story.parse(new)
    assert now["story"] == story.parse(NEWS)["story"] and planner._page(page, new) == new
    assert [c["name"] for c in now["characters"]] == ["MAYA", "TASHA", "LENA"]
    assert [p["name"] for p in now["places"]] == ["KITCHEN", "STREET", "GARDEN"]
    assert now["characters"][:2] == was["characters"] and now["places"][:2] == was["places"]
    assert (now["props"], now["product"], now["look"]) == (was["props"], was["product"], was["look"])
    assert story.bible_problems(new) == []
    ids = [r["id"] for r in reference_planner.floor(u26.STORY)]
    assert set(ids) < {r["id"] for r in reference_planner.floor(new)}
    # a writer that forgets the headings and the numbers has written a story all the same
    plain = story.parse(planner._page(page, "- MAYA rests.\n- TASHA sings."))
    assert plain["story"] == ["MAYA rests.", "TASHA sings."] and plain["places"] == was["places"]


# ── the page: the button on the delivery screen ─────────────────────────────

DELIVERED = """
  await start(); await goTo(PLAN, { who_stars: 'Me. I will upload 1 to 3 photos.', length: '3 minutes' });
  await tap('Lock it in'); await settle();
  const at = Object.keys(world.kv).find((k) => k.startsWith('order:'));
  const order = JSON.parse(world.kv[at]);
  const say = (id, more) => { const k = order.reply_ids.indexOf(id);
    order.replies[k] = order.replies[k].split('\\n')[0] + '\\n' + JSON.stringify(more); };
  // what a real first episode leaves on the order: photos that are gone by now, and a limit of its own
  say('who_stars', { star_photos: ['u_goneface'], product_photos: ['u_goneshoe'] });
  say('characters', { rows: [{ name: 'Ruth', about: 'the baker', photo: 'u_gonerow' }, { name: '', about: '' }] });
  say('deliverables', { items: ['The video', 'A trailer'], spend: 45 });
  Object.assign(order, { state: 'delivered', delivered_at: Date.now(), upload_ids: ['u_goneface'],
    delivery: { url: 'https://media.example.com/one.mp4', kind: 'ghl' } });
  world.kv[at] = JSON.stringify(order);
  return { id: order.order_id, record: world.kv[at] };"""

TO_THE_BUTTON = """
  const orders = () => Object.keys(world.kv).filter((k) => k.startsWith('order:')).map((k) => JSON.parse(world.kv[k]));
  await tap('Project'); await waitService(); await tap('Watch it now');
"""


def check_the_page(studio):
    """From the delivery screen to the locked order: what is asked, what it costs, what is sent."""
    old = studio.browse(DELIVERED)
    seen = studio.browse(TO_THE_BUTTON + """
      const film = look();
      await tap('Make the next episode');
      const six = look();
      await choose('It is a lesson I want to teach.');
      await type('story', 'Ruth opens a second shop.');
      await next();
      const ten = look();
      await tap('Back');
      const back = look();
      await next();
      await choose('90 seconds'); await next();
      const plan = look();
      const twice = [tapNow('Lock it in')];
      const button = walk(frame.main).find((n) => n.tagName === 'BUTTON' && n.textContent === 'Sending...');
      twice.push(button.fire('click'));
      await Promise.all(twice); await settle();
      return { film, six, ten, back, plan, after: look().h1, orders: orders(),
               posts: sent.filter((s) => s === 'POST /api/studio/orders').length };""")
    assert "Make the next episode" in seen["film"]["buttons"] and seen["film"]["h1"] == "Your finished video"
    six, ten = seen["six"], seen["ten"]
    assert six["h1"] == "What happens in this episode?" and six["step"] == "Question 1 of 2"
    assert "Where should the story come from for your video?" in six["text"]
    assert six["actionButtons"] == ["Use the recommended answer", "Next", "Home"]
    assert [c["text"] for c in six["choices"] if c["picked"]] == ["Write one for me from my offer."]
    assert ten["id"] == "length" and ten["step"] == "Question 2 of 2" and "2 of 2." in ten["text"]
    assert ten["actionButtons"] == ["Use the recommended answer", "Read the recap", "Back"]
    assert seen["back"]["h1"] == six["h1"] and "Ruth opens a second shop." not in seen["back"]["lines"]

    # the last screen: this episode's own price and limit, with no picture in it and nothing of the first
    plan, cost = seen["plan"], u20.by_the_formula(studio, 90, 0)[0]
    assert plan["id"] == u20.PLAN_TITLE and plan["actionButtons"] == ["Lock it in"]
    assert "It should cost about $%s." % cost in plan["text"]
    assert "Never over $%s without asking you." % u20.cents(cost * Decimal("1.25")) in plan["text"]
    assert "$45" not in plan["text"] and "You get: The video, a trailer." in plan["text"]
    assert "A 90 seconds music-video drama" in plan["text"] and u20.OFFER in plan["text"]

    # one order, however often it is tapped, and it knows which one it goes on from
    assert seen["after"] == "Order received" and seen["posts"] == 1 and len(seen["orders"]) == 2
    first, = [o for o in seen["orders"] if o["order_id"] == old["id"]]
    new, = [o for o in seen["orders"] if o["order_id"] != old["id"]]
    assert first == json.loads(old["record"])                # delivered as it was, and not cancelled
    said = dict(zip(new["reply_ids"], new["replies"]))
    more = {name: json.loads(reply.split("\n", 1)[1]) for name, reply in said.items() if "\n" in reply}
    assert more["story_source"] == {"story": "Ruth opens a second shop.", "episode_after": old["id"]}
    assert more["deliverables"]["spend"] == "recommended" and new["upload_ids"] == []
    assert more["characters"]["rows"][0] == {"name": "Ruth", "about": "the baker"}
    assert "u_gone" not in json.dumps(new) and said["length"] == "2. 90 seconds"
    kept = [n for n in new["reply_ids"] if n not in ("story_source", "length", "deliverables", "characters",
                                                     "who_stars")]
    assert {n: said[n] for n in kept} == {n: dict(zip(first["reply_ids"], first["replies"]))[n] for n in kept}
    return new, more["story_source"]["episode_after"]


@pytest.fixture
def studio(tmp_path):
    made = u20.Studio(tmp_path)
    u20.fake_prices(made)
    return made


def test_the_button_asks_two_questions_and_shows_the_last_screen(studio, root):
    order, before = check_the_page(studio)
    # and the engine takes the name the page sends: a run folder is called after its order
    shutil.copytree(root / "one", root / before)
    run = planner.plan(root / order["order_id"], dict(u26.ORDER, episode_after=before), clock)
    assert "face-01" in library(run) and run.items["face-01"]["status"] == "done"


def test_a_half_done_episode_opens_again_where_it_stopped_and_a_new_video_is_not_one(studio):
    old = studio.browse(DELIVERED)
    half = studio.browse(TO_THE_BUTTON + """
      await tap('Make the next episode'); await tap('Home'); await tap('Questions');
      const again = look();
      await tap('Use the recommended answer');
      return { again, draft: draft().replies.filter((r) => r.includes('episode_after')) };""")
    assert half["again"]["h1"] == "What happens in this episode?" and half["again"]["step"] == "Question 1 of 2"
    assert [json.loads(r.split("\n", 1)[1]) for r in half["draft"]] == [{"episode_after": old["id"]}]
    # the page is closed; the link opens on question 10 of the same episode
    late = studio.browse("""
      const opened = look(); await choose('2 minutes'); await next();
      const plan = look();
      await tapPlan('sound'); const opens = look(); await tap('Back');
      await tap('Home'); await tap('Order a new video');
      return { opened, plan, opens, fresh: look() };""")
    assert late["opened"]["id"] == "length" and late["opened"]["step"] == "Question 2 of 2"
    assert late["plan"]["actionButtons"] == ["Lock it in"] and late["opens"]["id"] == "sound"
    assert late["fresh"]["id"] == "video_kind" and late["fresh"]["step"] == "Question 1 of 16"


def test_an_ok_for_the_old_story_is_no_ok_for_the_new_one(studio):
    studio.browse(DELIVERED.replace("length: '3 minutes'", """length: '3 minutes',
        story_source: "It is a client's success story. I will tell it." """))
    seen = studio.browse(TO_THE_BUTTON + """
      await tap('Make the next episode');
      await choose("It is a client's success story. I will tell it."); await next();
      const asked = look(); await choose('Yes'); await next();
      return { asked, then: look().id };""")
    assert seen["asked"]["id"] == "permission" and seen["then"] == "length"


def test_there_is_no_button_without_an_order_of_this_card(studio):
    studio.browse(DELIVERED.replace("world.kv[at] = JSON.stringify(order);",
                                    "delete order.reply_ids; world.kv[at] = JSON.stringify(order);"))
    seen = studio.browse(TO_THE_BUTTON + "return look();")
    assert seen["h1"] == "Your finished video" and "Make the next episode" not in seen["buttons"]
    assert "Make the next episode" not in studio.browse("return await tap('Premiere');")["buttons"]


def test_an_old_link_still_has_the_button(studio):
    studio.browse(DELIVERED.replace("kind: 'ghl'", "kind: 'r2'").replace(
        "delivered_at: Date.now()", "delivered_at: Date.now() - 9 * 864e5"))
    seen = studio.browse(TO_THE_BUTTON + "return look();")
    assert "ended 7 days after delivery" in seen["text"] and "Make the next episode" in seen["buttons"]


FAULTS = {
    "the new order does not say which episode it goes on from": (
        '  if (q.id === "story_source") keep("episode_after", state.episodeAfter);\n', ""),
    "the first episode's limit is taken over": (
        '  if (deliverables) deliverables.more.spend = "recommended";\n', ""),
    "the kept pictures are in the price": ("pictures: state.episodeAfter ? 0 : ", "pictures: "),
    "every other question is asked too": (
        "const next = state.episodeAfter ? firstUnanswered() : ", "const next = "),
    "a photo that is gone is sent again": ("delete star.more.star_photos; ", ""),
    "the length of the first episode stays": (
        'const EPISODE_ASKS = ["story_source", "length"];', 'const EPISODE_ASKS = ["story_source"];'),
    "a second tap sends a second order": ("  if (state.sending) return;\n  state.sending = true;",
                                          "  state.orderId = newOrderId();\n  state.sending = true;"),
}


@pytest.mark.parametrize("name", FAULTS)
def test_a_planted_fault_on_the_page_turns_the_check_red(studio, name):
    studio.break_code("ui/studio.js", *FAULTS[name])
    with pytest.raises(AssertionError):
        check_the_page(studio)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
