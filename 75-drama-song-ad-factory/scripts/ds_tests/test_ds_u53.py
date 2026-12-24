#!/usr/bin/env python3
"""U53: the delivery check on song takes (scripts/core/engine/delivery_check.py).

R-SONG-10  a planted take whose spoken opener is sung is flagged and remade once; a planted take
           that always misses still reaches the client with its plain line; the run goes on
U28        one delivery map per sheet version: a late take of a remade sheet is judged by its own
           version's map, and words.json of the picked take follows its own version

Free: the real plan, ledger, meter, song part, timings, ladder, sender, decisions and Skill 74 talk
to the fake KIE on this computer. The fake writes into every song how its parts sound, and a
stand-in for the singing detector reads it back, because the real one needs numpy and FFmpeg. Where
both are installed, the last test runs the real detector on the skill's own recordings.

Which of the two song requests comes back first is up to two threads. Its two takes and the first
take of the other are the three the client gets, so what has to be seen is planted as a first take.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u53.py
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
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

import kie_counter                                                                 # noqa: E402
from engine import (decisions, delivery_check, ladder, ledger, meter, planner,    # noqa: E402
                    sender, song, timings)
from engine.testing.fake_kie import FakeKie                                        # noqa: E402

pytestmark = pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")

LYRICS = """[Spoken Intro]
The phone rang at midnight.

[Verse 1]
I packed my bag and left the town

[Chorus]
We rise above the noise tonight

[End]"""
SHEET = [line for line in LYRICS.splitlines() if line and not line.startswith("[")]
#: Where each part is in every song of the fake: a word every half second from 1.0 on.
PARTS = [(1.0, 3.4), (3.5, 7.4), (7.5, 10.4)]
GENERATE = "ai-music-api/generate"
ORDER = {"video": "music", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "see": ["sound"],
         "quality": "best", "song": {"lyrics": LYRICS, "title": "Rise", "style": "soul ballad, slow"}}

#: How a song sounds, a letter for each part: Sung, Talked, or "?" when the detector's two rules
#: do not agree. The map asks for TSS.
GOOD, OPENER_SUNG, ALL_TALK, WORST = "TSS", "SSS", "TTT", "STT"


def tone(length_s, sound="", number=0):
    """A real WAV of this length. Its first samples say how it sounds and which song it is."""
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(1000)
        f.writeframes((sound.encode() + b"|%05d" % number).ljust(int(length_s * 2000), b"\0"))
    return out.getvalue()


def words_of(lyrics):
    """Aligned words for one lyric sheet, the way Suno hands them back: a word every half second."""
    sheet = [line for line in lyrics.splitlines() if line and not line.startswith("[")]
    return [{"word": word, "success": True, "startS": 1.0 + n / 2, "endS": 1.4 + n / 2}
            for n, word in enumerate(" ".join(sheet).split())]


def written_lyrics(item):
    """What the fake writer writes for a lyric sheet: the sheet as it stands, its opening line
    in the client's words when the item's note carries them (the same number of words, so the
    parts keep their places)."""
    note = item.get("note") or ""
    if "Your change: " not in note:
        return LYRICS
    said = re.findall(r"[A-Za-z']+", note.rsplit("Your change: ", 1)[1])
    opener = "The phone rang at midnight."
    tokens = (said + opener.split())[:len(opener.split())]
    if not tokens:
        return LYRICS
    return LYRICS.replace(opener, " ".join([tokens[0].capitalize()] + tokens[1:]) + ".", 1)


def sound_of(path):
    with wave.open(str(path), "rb") as f:
        return f.readframes(20).split(b"|")[0].decode()


class Detector:
    """Stands in for the module singing_detector: the one call the check makes, and how often."""

    def __init__(self, fails=None):
        self.calls, self.fails = [], fails

    def score_stem_window(self, path, a, b):
        if self.fails:
            raise self.fails
        self.calls.append((str(path), a, b))
        got = sound_of(path)[PARTS.index((a, b))]
        return {"sung": got == "S", "appendix_a_sung": got in "S?"}


class Suno(FakeKie):
    """`songs` holds what each song request in turn brings back: two sounds, or (sound, seconds)."""

    def __init__(self, songs):
        super().__init__(seconds=0.0)
        self.songs, self.tracks, self.lyrics_by_task = list(songs), {}, {}
        # Planted clock for the kill tests: None, "both" (hold every remade song's job), or
        # "first" (hold them, then let the first accepted one land when the second is accepted).
        self.hold_remakes, self.held = None, []
        words = [{"word": word, "success": True, "startS": 1.0 + n / 2, "endS": 1.4 + n / 2}
                 for n, word in enumerate(" ".join(SHEET).split())]
        self.on(timings.TIMING, sync={"alignedWords": words})

    def _create(self, asked):
        told = super()._create(asked)
        task = (told.get("data") or {}).get("taskId")
        if asked["model"] == timings.TIMING:
            # word times for the song that was timed, in its own words (a remade sheet sings new
            # words); a planted empty answer stays empty
            inner = ((told.get("data") or {}).get("data") or {})
            lyrics = self.lyrics_by_task.get((asked.get("input") or {}).get("task_id"))
            if inner.get("alignedWords") and lyrics:
                told["data"]["data"] = {"alignedWords": words_of(lyrics)}
        if task and asked["model"] == GENERATE:
            self.lyrics_by_task[task] = (asked.get("input") or {}).get("lyrics") or ""
            made = self.songs.pop(0) if len(self.songs) > 1 else self.songs[0]
            for n, one in enumerate(made):
                sound, length = one if isinstance(one, tuple) else (one, 60)
                key = hashlib.sha256(("%s/%d" % (task, n)).encode()).hexdigest()[:32]
                self.tracks[key] = {"task": task, "data": tone(length, sound, len(self.tracks) + 1)}
            if self.hold_remakes and len(self.sent()) > 2:
                # Hold this remade job back (its send is not answered yet, so nobody can look
                # for it): a song already sent stays sent until the test lets it land.
                self.jobs[task]["ready_at"] = self.clock() + 3600
                self.held.append(task)
                if self.hold_remakes == "first" and len(self.sent()) == 4 and len(self.held) > 1:
                    self.jobs[self.held[0]]["ready_at"] = self.clock()
        return told

    def release_held(self):
        """Let every held remade job land now, as KIE would when its time comes."""
        self.hold_remakes = None
        for task in self.held:
            if task in self.jobs:
                self.jobs[task]["ready_at"] = self.clock()

    def _info(self, task):
        told = super()._info(task)
        job, data = self.jobs.get(task), told.get("data") or {}
        if data.get("state") == "success" and job["model"] == GENERATE:
            data["resultJson"] = json.dumps({"data": [
                {"id": key, "audio_url": "%s/files/%s/%s.wav" % (self.url, task, key)}
                for key, t in self.tracks.items() if t["task"] == task]})
        elif data.get("state") == "success" and job["model"] == timings.SPLIT:
            data["resultJson"] = json.dumps({"resultUrls": [
                "%s/files/%s/ab12_%s.wav" % (self.url, task, n) for n in ("Instrumental", "Vocals")]})
        return told

    def answer(self, method, path, body):
        name = path.rsplit("/", 1)[-1].split(".")[0]
        if path.startswith("/files/"):
            return 200, self.tracks[name]["data"] if name in self.tracks else tone(60)
        return super().answer(method, path, body)

    def sent(self, model=GENERATE):
        return [s["input"] for s in self.sends if s["model"] == model and s["code"] == 200]

    def id_of(self, path):
        return next(k for k, t in self.tracks.items() if t["data"] == Path(path).read_bytes())


def settings(folder, kie):
    return {"OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
            "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
            "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
            "KIE_LIVE_API_BASE": kie, "KIE_LIVE_UPLOAD_BASE": kie, "KIE_LIVE_MIN_SPACING": "0",
            "KIE_PROMPT_POLICY_TEST_OFF": "1"}


def pretend_computer():
    return meter.Meter(memory=lambda: (64 * meter.GB, 60 * meter.GB), used_by=lambda pid: 0,
                       files=lambda: 4096, disk=lambda folder: 10 ** 12)


def not_built_yet(run):
    """Writers, the eyes and the cut plan. None of them touches a song or a look at one."""
    for item in list(run.items.values()):
        if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
            run.move(item["id"], "writing")
            seen = getattr(run, "fake_writer_seen", None)
            if seen is not None:
                seen.append((item["id"], item.get("note") or ""))
            if item["id"].startswith("lyrics"):
                path = run.folder / "words" / (item["id"] + ".txt")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(written_lyrics(item), encoding="utf-8")
                run.land(item["id"], file=str(path))
            else:
                run.land(item["id"])
        elif item["status"] == "ready" and (item["id"] == "cut-plan" or item["id"].startswith(
                "check-") and not item["id"].startswith("check-take-")):
            run.land(item["id"])
    return False


def parts(*more):
    """The engine's own order, by file name. A check of its own: a new engine remembers nothing."""
    def decide(run):                               # it says True for as long as a card is open
        decisions.work(run)
    return [*more, not_built_yet, decide, delivery_check.DeliveryCheck().work, ladder.work,
            sender.Sender().work, song.Song().work, timings.Timings().work]


class Run:
    """A clean run folder on the real engine."""

    def __init__(self, folder, monkeypatch, songs, **order):
        self.patch, self.kie, self.home, self.first = monkeypatch, Suno(songs), folder, []
        self.writer_seen = []                        # (text item id, its note) the fake writer was given
        (folder / "data").mkdir()
        for name, value in settings(folder, self.kie.url).items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(sender, "LOOK_GAPS_S", ((float("inf"), 0.01),))
        monkeypatch.setattr(decisions, "FACES", {})        # no chat, page or board in this test
        monkeypatch.setattr(meter, "METER", pretend_computer())
        self.detector = Detector()
        self.hear_with(self.detector)
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()
        planner.plan(self.folder, dict(ORDER, **order))

    def limit(self, usd):
        run = ledger.Ledger(self.folder)           # the plan's own line, with the client's limit in it
        run._write([{"event": "add", "order": dict(run.order, spend_limit_usd=usd), "items": []}])
        return usd

    def hear_with(self, module):
        self.patch.setitem(sys.modules, "singing_detector", module)

    def engine(self, **answers):
        """Turn the engine until nothing moves; the client answers as told, once a card is open."""
        end = time.monotonic() + 90

        def client(run):
            run.fake_writer_seen = self.writer_seen
            for name, reply in answers.items():
                name = name.replace("_", "-")
                if run.decisions.get(name, {}).get("status") == "open":
                    decisions.answer(self.folder, name, reply, "question box")
            assert time.monotonic() < end, "the run never came to rest: %s" % [
                (i["id"], i["status"], i.get("error")) for i in run.items.values()
                if i["status"] not in ("done", "todo")]
            return False

        self.patch.setattr(ledger, "_workers", lambda: made)
        made = parts(client, *self.first)
        told = ledger.engine(sleep=lambda s: time.sleep(0.01))
        assert "error" not in told[str(self.folder)], told
        return ledger.Ledger(self.folder)

    def takes(self):
        return json.loads((self.folder / song.TAKES_FILE).read_text(encoding="utf-8"))["takes"]

    def sounds(self):
        return [sound_of(t["file"]) for t in self.takes()]


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(*songs, **order):
        folder = tmp_path / ("run-%d" % len(made))
        folder.mkdir()
        made.append(Run(folder, monkeypatch, songs, **order))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def remade(end):
    return sorted(i.get("remade", 0) for i in end.items.values() if i["id"].startswith("song-"))


def card(end):
    """The words of the song card, the same in every place the client can be."""
    return decisions.words(end.decisions["song-choice"]).split("\n")


def missed(run, end):
    """Every way this run breaks R-SONG-10 ([] = none): what each take really sounds like is held
    against what the client was told about it."""
    bad, takes = [], run.takes()
    looks = [end.items["check-take-%02d" % n] for n in (1, 2, 3)]
    if len(takes) != 3 or [o["label"] for o in end.decisions["song-choice"]["options"]] != [
            "Song 1", "Song 2", "Song 3", "Change it"]:
        bad.append("the client did not get three songs")
    for take, look in zip(takes, looks):
        off = sound_of(take["file"])[0] == "S"
        said = "In song %d the opening is sung, not spoken." % take["n"]
        if look["status"] != "done" or off != (look["says"] == said):
            bad.append("song %d: %s" % (take["n"], look["says"]))
        if off != ("Song %d: the opening is sung, not spoken." % take["n"] in card(end)):
            bad.append("the card is wrong about song %d" % take["n"])
        if off and end.items[take["item"]].get("remade", 0) < 2:
            bad.append("song %d was not made again" % take["n"])
    return bad


# ── R-SONG-10, the rule's own test ──────────────────────────────────────────

def test_r_song_10_a_sung_opener_is_flagged_and_made_again_once(studio):
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))
    end = run.engine(song_choice="Song 2")
    assert len(run.kie.sent()) == 3 and remade(end) == [0, 1]
    assert run.kie.sent()[0] == run.kie.sent()[2]                     # the same request, once more
    assert missed(run, end) == [] and run.sounds() == [GOOD] * 3
    assert card(end) == ["Three songs for your video. Which one?"]    # nothing left to say
    again = [line for line in map(json.loads, end.path.read_text().splitlines())
             if line.get("remade")]
    assert [line["error"] for line in again] == ["delivery: the opening is sung, not spoken"]
    # the run went on with the picked song, and a second engine asks and pays for nothing
    assert end.items["voice-split"]["status"] == end.items["cut-plan"]["status"] == "done"
    sends = len(run.kie.sends)
    run.engine()
    assert len(run.kie.sends) == sends


def test_r_song_10_a_take_that_always_misses_reaches_the_client_with_its_line(studio):
    run = studio((OPENER_SUNG, OPENER_SUNG))
    end = run.engine()
    assert len(run.kie.sent()) == 2 * 3 and remade(end) == [2, 2]     # 2 times each, never a third
    assert missed(run, end) == []
    assert card(end) == ["Three songs for your video. Which one?"] + [
        "Song %d: the opening is sung, not spoken." % n for n in (1, 2, 3)]
    assert [s["file"] for s in end.decisions["song-choice"]["show"]] == [
        t["file"] for t in run.takes()]
    assert end.decisions["song-choice"]["status"] == "open"
    assert end.decisions["song-choice"]["recommended"] == "Song 1"    # never "Change it"
    end = run.engine(song_choice="Song 2")                            # the run goes on
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 6


def test_r_song_10_the_check_goes_red_when_the_look_says_nothing(studio, monkeypatch):
    real = delivery_check.verdict
    monkeypatch.setattr(delivery_check, "verdict", lambda heard: dict(
        real(heard), off=0, line=None, score=1.0))
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))
    end = run.engine()
    assert len(run.kie.sent()) == 2
    n = next(t["n"] for t in run.takes() if sound_of(t["file"]) == OPENER_SUNG)
    assert missed(run, end) == ["song %d: None" % n, "the card is wrong about song %d" % n,
                                "song %d was not made again" % n]


def test_r_song_10_every_take_is_listened_to_part_by_part_once(studio):
    run = studio((GOOD, GOOD))
    end = run.engine()
    assert sorted(run.detector.calls) == sorted(
        (take["file"], a, b) for take in run.takes() for a, b in PARTS)
    looks = [end.items["check-take-%02d" % n] for n in (1, 2, 3)]
    assert [(i["right"], i["parts"], i["map_score"]) for i in looks] == [(3, 3, 1.0)] * 3


# ── every take against the map of its own sheet ─────────────────────────────
#: Three sheets, the same lines, three different maps: sheet 1 (the sheet in use) wants TSS,
#: sheet 2 wants STS, sheet 3 wants SSS. A take's letters say what the detector hears back.
OWN_SHEETS = {
    "lyrics-01": LYRICS,
    "lyrics-02": LYRICS.replace("[Spoken Intro]", "[Intro]").replace(
        "[Verse 1]", "[Spoken Verse 1]"),
    "lyrics-03": LYRICS.replace("[Spoken Intro]", "[Intro]"),
}


def own_sheet_run(studio, monkeypatch, sound, sheet):
    """A run through the engine on the fakes: the fake writer lands the three sheets above, so
    song.py saves three different maps beside delivery.json, and the song items are recorded
    as sung from `sheet` (None: no sheet recorded) before their takes are heard."""
    plain = written_lyrics
    monkeypatch.setattr(sys.modules[__name__], "written_lyrics",
                        lambda item: OWN_SHEETS.get(item["id"], plain(item)))
    run = studio((sound, sound), (sound, sound))

    def mark_sheet(end):
        for one in end.items.values():
            if (one["id"].startswith("song-") and one.get("request")
                    and one.get("sheet") != sheet):
                end.note(one["id"], sheet=sheet)
        return False

    run.first = [mark_sheet]
    return run


def own_maps(run):
    """The deliveries of delivery.json and delivery-01/02/03.json as T/S letters."""
    word = {"spoken": "T", "sung": "S"}

    def letters(name):
        doc = json.loads((run.folder / "sound" / name).read_text(encoding="utf-8"))
        return "".join(word[p["delivery"]] for p in doc["parts"])

    return {n: letters("delivery-%02d.json" % n) for n in (1, 2, 3)}, letters("delivery.json")


def test_a_take_from_sheet_3_that_matches_only_delivery_json_is_caught(studio, monkeypatch):
    run = own_sheet_run(studio, monkeypatch, "TSS", "lyrics-03")
    end = run.engine()
    assert own_maps(run) == ({1: "TSS", 2: "STS", 3: "SSS"}, "TSS")
    # TSS matches delivery.json exactly, but sheet 3 wants SSS: caught, remade twice (the cap)
    assert len(run.kie.sent()) == 6 and remade(end) == [2, 2]
    for take in run.takes():
        assert end.items[take["item"]]["sheet"] == "lyrics-03"
        heard = end.items[take["item"]]["heard"][take["file"]]
        assert heard["off"] == 1 and heard["score"] == 0.667
        assert heard["line"] == "the opening is spoken, not sung"
    assert all("Song %d: the opening is spoken, not sung." % n in card(end)
               for n in (1, 2, 3))


def test_a_take_from_sheet_3_that_matches_its_own_map_passes(studio, monkeypatch):
    run = own_sheet_run(studio, monkeypatch, "SSS", "lyrics-03")
    end = run.engine()
    assert own_maps(run) == ({1: "TSS", 2: "STS", 3: "SSS"}, "TSS")
    # SSS misses delivery.json (its opener is spoken there) but matches sheet 3: no remake
    assert len(run.kie.sent()) == 2 and remade(end) == [0, 0]
    for take in run.takes():
        heard = end.items[take["item"]]["heard"][take["file"]]
        assert (heard["off"], heard["line"], heard["score"]) == (0, None, 1.0)
    assert card(end) == ["Three songs for your video. Which one?"]


def test_a_take_with_no_sheet_still_reads_delivery_json(studio, monkeypatch):
    run = own_sheet_run(studio, monkeypatch, "TSS", None)
    end = run.engine()
    assert own_maps(run) == ({1: "TSS", 2: "STS", 3: "SSS"}, "TSS")
    # no sheet recorded: delivery.json (TSS) is read, not sheet 3's SSS, so TSS passes
    assert len(run.kie.sent()) == 2 and remade(end) == [0, 0]
    for take in run.takes():
        assert end.items[take["item"]].get("sheet") is None
        assert end.items[take["item"]]["heard"][take["file"]]["score"] == 1.0
    assert card(end) == ["Three songs for your video. Which one?"]


@pytest.mark.parametrize("made,best", [
    ((ALL_TALK, "T?S"), "T?S"), ((WORST, ALL_TALK), ALL_TALK), ((WORST, WORST), WORST)])
def test_a_client_who_did_not_want_to_see_the_songs_gets_the_one_that_follows_its_map(
        studio, made, best):
    """R-DEC-3: no card, the best score, and on a tie the first to land. Also when all three are bad."""
    run = studio(made, see=[])
    end = run.engine()
    picked = end.decisions["song-choice"]
    assert picked["answered_by"] == "question 15"
    first = next(t["n"] for t in run.takes() if sound_of(t["file"]) == best)
    assert picked["answer"] == "Song %d" % first and end.items["cut-plan"]["status"] == "done"


# ── a remake makes nothing worse, and costs nothing twice ───────────────────

def test_the_best_take_of_every_try_stays_in_its_place(studio):
    run = studio((GOOD, WORST), (GOOD, WORST), (WORST, GOOD))
    end = run.engine()
    off = [i for i in end.items.values() if i["id"].startswith("song-") and i.get("remade")]
    assert missed(run, end) == [] and run.sounds() == [GOOD] * 3
    # the request that came first had one bad take. The second try spoiled the first take and mended
    # the second: one of each stays, and there is no third try
    assert len(run.kie.sent()) == 3 and [i["remade"] for i in off] == [1]
    for take in run.takes():
        assert timings.take_words(run.folder, take)["file"] == take["file"]
    # a take of an older try is still asked for by the id KIE gave it
    old = next(t for t in run.takes() if t["item"] == off[0]["id"] and t["take_in_item"] == 1)
    end = run.engine(song_choice="Song %d" % old["n"])
    split, = run.kie.sent(timings.SPLIT)
    assert split["audio_id"] == run.kie.id_of(old["file"])
    assert run.kie.tracks[split["audio_id"]]["task"] == split["task_id"]
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(old["file"]).read_bytes()


def test_a_length_remake_and_a_delivery_remake_share_the_same_two(studio):
    wrong = ((OPENER_SUNG, 75), (OPENER_SUNG, 75))
    run = studio(wrong, wrong, (OPENER_SUNG, OPENER_SUNG))
    end = run.engine()
    assert remade(end) == [2, 2] and len(run.kie.sent()) == 6 and missed(run, end) == []


def test_on_a_tie_the_take_with_the_right_length_stays(studio):
    """Only a last try can be too long: after it nothing is made again."""
    same = (OPENER_SUNG, OPENER_SUNG)
    run = studio(same, same, same, same, ((OPENER_SUNG, 75), (OPENER_SUNG, 75)))
    end = run.engine()
    assert remade(end) == [2, 2] and len(run.kie.sent()) == 6 and missed(run, end) == []
    assert [timings.seconds(t["file"]) for t in run.takes()] == [60.0] * 3


def test_a_song_that_is_back_is_on_the_card_though_takes_json_does_not_name_it_yet(studio):
    """It landed after song.py's turn, or the power went before song.py wrote it down."""
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))

    def not_there_yet(end):
        path = run.folder / song.TAKES_FILE
        if path.is_file() and "song-choice" not in end.decisions:
            path.write_text(json.dumps({"takes": [
                t for t in run.takes() if not end.items[t["item"]].get("remade")]}))
        return False

    run.first = [not_there_yet]
    assert missed(run, run.engine()) == []


def price():
    """One more try of a request from the real model list: the song and the word times of its takes."""
    lists = ladder._catalogs()
    return (ladder._row(lists, "audio", "suno-generate")["pricing"]["usd"]
            + 2 * ladder._row(lists, "audio", timings.TIMING)["pricing"]["usd"])


def billed(run, tries):
    """The fake KIE bills a song what a whole try costs (the ledger never hears what word times
    cost). The limit: what the first 2 songs cost, and room for this many tries more."""
    run.kie.price = price() / ladder._credits_usd()
    return round(price() * (2 + tries), 4)


def money(end):
    return [d for d in end.decisions.values() if d["kind"] == "money"]


def test_money_a_remake_inside_the_limit_is_not_asked_about(studio):
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))
    run.limit(billed(run, 1.1))
    end = run.engine()
    assert len(run.kie.sent()) == 3 and money(end) == [] and run.sounds() == [GOOD] * 3


def test_money_over_the_limit_is_one_question_and_nothing_is_sent_before_a_yes(studio):
    for reply, sent in (("Yes", 6), ("No", 2)):
        run = studio((OPENER_SUNG, OPENER_SUNG))
        limit = run.limit(billed(run, 0.9))
        for _ in range(3):
            end = run.engine()
            assert len(run.kie.sent()) == 2 and "song-choice" not in end.decisions
            assert [(d["id"], d["status"], d["recommended"]) for d in money(end)] == [
                ("money-songs", "open", None)]
        assert "$%.2f" % (4 * price()) in money(end)[0]["ask"]        # all it can come to: 4 remakes
        assert "$%.2f" % limit in money(end)[0]["ask"]
        end = run.engine(money_songs=reply)
        assert len(run.kie.sent()) == sent and len(money(end)) == 1
        assert missed_but_not_remade(run, end) == []   # on a No the takes go on with their line
        end = run.engine(song_choice="Song 1", money_length="Yes")    # (U29 asks about the video)
        assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == sent


def missed_but_not_remade(run, end):
    return [why for why in missed(run, end) if "made again" not in why]


@pytest.mark.parametrize("row", ["suno-generate", timings.TIMING])
def test_money_a_price_nobody_knows_is_a_question_too(studio, tmp_path, monkeypatch, row):
    lists = {}
    for kind, path in ladder.LISTS.items():
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        for one in doc.get("entries") or ():
            if one["canonical_model_id"] == row:
                one["pricing"] = None
        lists[kind] = tmp_path / (kind + ".json")
        lists[kind].write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(ladder, "LISTS", lists)
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD), spend_limit_usd=50.0)
    end = run.engine()
    assert len(run.kie.sent()) == 2 and "no known price" in money(end)[0]["ask"]
    run.engine(money_songs="Yes")
    assert len(run.kie.sent()) == 3

    free = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))                  # no limit: nothing to ask
    assert money(free.engine()) == [] and len(free.kie.sent()) == 3


def test_two_remakes_at_once_are_counted_together(studio):
    """There is room for one more try and not for two, though the first one is not paid for yet."""
    run = studio((OPENER_SUNG, OPENER_SUNG))
    run.limit(billed(run, 1.5))
    end = run.engine()
    assert [d["status"] for d in money(end)] == ["open"] and len(run.kie.sent()) == 3


# ── "Change it" on the song card ─────────────────────────────────────────────

def shown_files(end, card="song-choice-2"):
    return {s["label"]: s["file"] for s in end.decisions[card]["show"]}


def test_change_it_remakes_the_songs_once_and_the_card_comes_back(studio):
    run = studio((GOOD, GOOD), (GOOD, GOOD))
    end = run.engine(song_choice="Change it: make the opening happier")
    assert len(run.kie.sent()) == 4                                   # each request once more, bounded
    assert sorted(i["id"] for i in end.items.values() if i["id"].startswith("song-")) == [
        "song-01", "song-01-v2", "song-02", "song-02-v2"]
    assert end.decisions["song-choice"]["status"] == "answered"
    second = end.decisions["song-choice-2"]
    assert second["status"] == "open"                                  # asked again, not stalled
    assert "You get the songs as they are." not in second["ask"]        # the new songs, not as-is
    assert [o["label"] for o in second["options"]] == ["Song 1", "Song 2", "Song 3", "Change it"]
    # the client's words reached the writer of the one sheet behind the songs shown
    sheet = end.items["lyrics-01-v2"]
    assert sheet["note"].endswith(". Your change: make the opening happier")
    assert ("lyrics-01-v2", sheet["note"]) in run.writer_seen
    assert "lyrics-02-v2" not in end.items and "lyrics-03-v2" not in end.items
    # and the new songs were made from that new sheet, not from the order as it stood
    new_lyrics = Path(sheet["file"]).read_text(encoding="utf-8")
    assert new_lyrics != LYRICS and "opening happier" in new_lyrics
    assert {s["lyrics"] for s in run.kie.sent()[:2]} == {LYRICS}
    assert {s["lyrics"] for s in run.kie.sent()[2:]} == {new_lyrics}
    assert [i["note"].endswith(". Your change: make the opening happier")
            for i in end.items.values()
            if i["id"].startswith("song-") and i.get("remakes")] == [True, True]
    # the next round shows the new takes, and every one of them was heard and settled
    assert [s["file"] for s in second["show"]] == [t["file"] for t in run.takes()]
    assert {t["item"] for t in run.takes()} == {"song-01-v2", "song-02-v2"}
    for take in run.takes():
        assert end.items[take["item"]]["heard"][take["file"]]["score"] == 1.0
    picked = shown_files(end)["Song 2"]
    end = run.engine(song_choice_2="Song 2")                           # the run goes on from the new card
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 4
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes()
    sends = len(run.kie.sends)
    run.engine()
    assert len(run.kie.sends) == sends                                 # and never sends again


def test_change_it_with_no_tries_left_asks_again_as_the_songs_are(studio):
    run = studio((OPENER_SUNG, OPENER_SUNG))
    end = run.engine(song_choice="Change it: make the opening happier")
    assert len(run.kie.sent()) == 6 and remade(end) == [2, 2]          # the 2 tries are already used up
    assert not any(i.get("remakes") for i in end.items.values())       # nothing made, nothing sent
    assert not any("Your change" in note for _, note in run.writer_seen)
    again = end.decisions["song-choice-2"]
    assert again["status"] == "open" and "You get the songs as they are." in again["ask"]
    assert [s["file"] for s in again["show"]] == [t["file"] for t in run.takes()]
    assert missed(run, end) == []
    picked = shown_files(end)["Song 1"]
    end = run.engine(song_choice_2="Song 1")                           # a picked song goes on
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 6
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes()


def test_change_it_over_the_limit_is_a_money_question_first(studio):
    run = studio((GOOD, GOOD), (GOOD, GOOD))
    run.limit(billed(run, 0.9))
    end = run.engine(song_choice="Change it: make the opening happier")
    for _ in range(2):
        end = run.engine()
        assert len(run.kie.sent()) == 2 and "song-choice-2" not in end.decisions, [
            (d["status"], d.get("answer")) for d in money(end)]
        assert [(d["id"], d["status"]) for d in money(end)] == [("money-songs", "open")], money(end)
        assert not any(i.get("remakes") for i in end.items.values())   # nothing made before a Yes
        assert not any("Your change" in note for _, note in run.writer_seen)
    end = run.engine(money_songs="Yes")
    assert len(run.kie.sent()) == 4 and sorted(
        i["id"] for i in end.items.values()
        if i["id"].startswith("song-") and i.get("remakes")) == ["song-01-v2", "song-02-v2"]
    assert "lyrics-01-v2" in end.items
    assert end.decisions["song-choice-2"]["status"] == "open"
    assert "You get the songs as they are." not in end.decisions["song-choice-2"]["ask"]
    assert [s["file"] for s in end.decisions["song-choice-2"]["show"]] == [
        t["file"] for t in run.takes()]
    picked = shown_files(end)["Song 3"]
    end = run.engine(song_choice_2="Song 3", money_length="Yes")       # (U29 asks about the picked song)
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 4
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes()


def test_change_it_over_the_limit_and_no_makes_nothing(studio):
    run = studio((GOOD, GOOD), (GOOD, GOOD))
    run.limit(billed(run, 0.9))
    end = run.engine(song_choice="Change it: make the opening happier")
    assert [(d["id"], d["status"]) for d in money(end)] == [("money-songs", "open")]
    end = run.engine(money_songs="No")
    assert len(run.kie.sent()) == 2                                    # nothing sent on a No
    assert not any(i.get("remakes") for i in end.items.values())
    assert not any("Your change" in note for _, note in run.writer_seen)
    again = end.decisions["song-choice-2"]
    assert again["status"] == "open" and "You get the songs as they are." in again["ask"]
    assert [s["file"] for s in again["show"]] == [t["file"] for t in run.takes()]
    picked = shown_files(end)["Song 1"]
    end = run.engine(song_choice_2="Song 1", money_length="Yes")       # (U29 asks about the picked song)
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 2
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes()


def test_change_it_twice_uses_the_new_words_each_time(studio):
    run = studio((GOOD, GOOD), (GOOD, GOOD))
    end = run.engine(song_choice="Change it: make the opening happier")
    assert len(run.kie.sent()) == 4 and end.decisions["song-choice-2"]["status"] == "open"
    end = run.engine(song_choice_2="Change it: make the ending happier")
    assert len(run.kie.sent()) == 6                                    # one more bounded round, no more
    sheet = end.items["lyrics-01-v3"]
    assert sheet["note"].endswith(". Your change: make the ending happier")
    assert ("lyrics-01-v3", sheet["note"]) in run.writer_seen
    new_lyrics = Path(sheet["file"]).read_text(encoding="utf-8")
    assert "ending happier" in new_lyrics
    assert {s["lyrics"] for s in run.kie.sent()[4:]} == {new_lyrics}
    third = end.decisions["song-choice-3"]
    assert third["status"] == "open" and "You get the songs as they are." not in third["ask"]
    assert [s["file"] for s in third["show"]] == [t["file"] for t in run.takes()]
    assert {t["item"] for t in run.takes()} == {"song-01-v3", "song-02-v3"}
    for take in run.takes():
        assert end.items[take["item"]]["heard"][take["file"]]["score"] == 1.0
    picked = shown_files(end, "song-choice-3")["Song 1"]
    end = run.engine(song_choice_3="Song 1")
    assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 6
    assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes()


def test_change_it_survives_kills_after_the_copy_and_after_the_sends(studio, monkeypatch):
    monkeypatch.setattr(ledger, "LOST_SEND_WAIT_S", 0.05)
    monkeypatch.setattr(timings, "AGAIN_S", 0.05)
    monkeypatch.setattr(kie_counter, "TICKET_DEAD_S", 0.05)
    for cut, sent_at_kill, hold in (("change lyrics copy", 2, None),
                                    ("change both sent", None, "both"),
                                    ("change one landed", None, "first")):
        run = studio((GOOD, GOOD), (GOOD, GOOD))
        run.engine()                                                   # the card is open
        decisions.answer(run.folder, "song-choice",
                         "Change it: make the opening happier", "question box")
        # The fake holds the remade jobs back, so the kill lands for certain: both sent and
        # neither landed, or the first landed while the second is held sent. Never a race
        # against the first landing taking the moment away.
        run.kie.hold_remakes = hold
        dead = subprocess.run([sys.executable, __file__, "--child", str(run.home), run.kie.url, cut],
                              capture_output=True, text=True, timeout=120)
        assert dead.returncode == 9, dead.stderr
        half = ledger.Ledger(run.folder)
        assert "lyrics-01-v2" in half.items, cut
        remade_songs = sorted(i["status"] for i in half.items.values()
                              if i["id"].startswith("song-") and i.get("remakes"))
        if sent_at_kill is not None:
            assert len(run.kie.sent()) == sent_at_kill, cut
            assert not any(i["id"].startswith("song-") and i.get("remakes")
                           for i in half.items.values()), cut
        elif cut == "change both sent":
            assert len(run.kie.sent()) == 4, cut
            assert remade_songs == ["sent", "sent"], cut
        else:
            assert len(run.kie.sent()) == 4, cut
            assert remade_songs == ["landed", "sent"], cut
        run.kie.release_held()
        end = run.engine()                                             # resumes where it died
        assert len(run.kie.sent()) == 4, cut                           # and never pays twice
        second = end.decisions["song-choice-2"]
        assert second["status"] == "open", cut
        assert [s["file"] for s in second["show"]] == [t["file"] for t in run.takes()], cut
        picked = shown_files(end)["Song 2"]
        end = run.engine(song_choice_2="Song 2")
        assert end.items["cut-plan"]["status"] == "done" and len(run.kie.sent()) == 4, cut
        assert (run.folder / "sound" / "master.wav").read_bytes() == Path(picked).read_bytes(), cut


@pytest.mark.parametrize("cut", ["heard", "sent back", "on its way"])
def test_a_remake_survives_a_kill_and_is_never_paid_for_twice(studio, monkeypatch, cut):
    # the word times the dead engine was asking for, and its place in the line for KIE
    monkeypatch.setattr(ledger, "LOST_SEND_WAIT_S", 0.05)
    monkeypatch.setattr(timings, "AGAIN_S", 0.05)
    monkeypatch.setattr(kie_counter, "TICKET_DEAD_S", 0.05)
    run = studio((OPENER_SUNG, GOOD), (GOOD, GOOD))
    dead = subprocess.run([sys.executable, __file__, "--child", str(run.home), run.kie.url, cut],
                          capture_output=True, text=True, timeout=120)
    assert dead.returncode == 9, dead.stderr
    half = ledger.Ledger(run.folder)
    assert "song-choice" not in half.decisions
    assert len(run.kie.sent()) == (3 if cut == "on its way" else 2)
    end = run.engine()
    assert len(run.kie.sent()) == 3 and remade(end) == [0, 1]
    assert missed(run, end) == [] and run.sounds() == [GOOD] * 3


def child(home, kie, cut):
    """An engine of its own that dies, the way a power cut does it, right after `cut` is noted."""
    for name, value in settings(Path(home), kie).items():
        os.environ[name] = str(value)
    both = threading.Event()                       # the songs are here: neither send is cut off

    class Waits(Detector):
        def score_stem_window(self, *part):
            assert both.wait(60)
            return super().score_stem_window(*part)

    sender.LOOK_GAPS_S, decisions.FACES = ((float("inf"), 0.01),), {}
    meter.METER = pretend_computer()
    sys.modules["singing_detector"] = Detector() if cut.startswith("change") else Waits()

    def dies_after(real):
        def noted(run, name, *steps, **facts):
            real(run, name, *steps, **facts)
            if all(i["status"] in timings.HERE for i in timings._songs(run)):
                both.set()
            if {"heard": any(h["off"] for h in (facts.get("heard") or {}).values()),
                    "sent back": "remade" in facts,
                    "on its way": steps[-1:] == ("sent",) and "remade" in run.items[name],
                    "change both sent": steps[-1:] == ("sent",)
                    and bool(run.items[name].get("remakes"))
                    and all(i["status"] == "sent" for i in run.items.values()
                            if i["kind"] == "sound" and i.get("remakes")),
                    "change one landed": "landed" in (
                        i["status"] for i in run.items.values()
                        if i["kind"] == "sound" and i.get("remakes"))
                    and "sent" in (
                        i["status"] for i in run.items.values()
                        if i["kind"] == "sound" and i.get("remakes")),
                    "change lyrics copy": False}[cut]:
                os._exit(9)
        return noted

    ledger.Ledger.note = dies_after(ledger.Ledger.note)
    ledger.Ledger.move = dies_after(ledger.Ledger.move)
    real_add = ledger.Ledger.add

    def dies_on_add(self, items):
        real_add(self, items)
        if cut == "change lyrics copy" and any(
                str(i.get("id", "")).startswith("lyrics-") and i.get("remakes") for i in items):
            os._exit(9)

    ledger.Ledger.add = dies_on_add
    made = parts()
    ledger._workers = lambda: made
    ledger.engine(sleep=lambda s: time.sleep(0.01))


# ── it never stops a run ────────────────────────────────────────────────────

@pytest.mark.parametrize("why", ["no numpy", "a full computer", "no word times"])
def test_a_check_that_can_not_be_done_lets_every_take_go_on(studio, why):
    run = studio((OPENER_SUNG, OPENER_SUNG))
    if why == "no numpy":
        run.hear_with(None)                        # what `import` finds when a module is not there
    elif why == "a full computer":
        run.hear_with(Detector(fails=RuntimeError("HEAVY_JOB_TIMEOUT")))
    else:
        run.kie.rules.clear()
        run.kie.on(timings.TIMING, sync={"alignedWords": []})
    end = run.engine(song_choice="Song 3")
    assert len(run.kie.sent()) == 2 and card(end) == ["Three songs for your video. Which one?"]
    assert end.items["cut-plan"]["status"] == "done"
    told = [h["why"] for i in end.items.values() for h in (i.get("heard") or {}).values()]
    assert len(told) == 3 and all(w.startswith("not checked: ") for w in told)


def test_a_tv_drama_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path))
    run = planner.plan(tmp_path / "tv", dict(ORDER, video="tv"))
    before = run.path.read_bytes()
    assert delivery_check.work(run) is False and run.path.read_bytes() == before


def test_the_engine_finds_this_part_by_itself():
    assert delivery_check.work in ledger._workers()


# ── one take, part by part ──────────────────────────────────────────────────

BIG = [("Intro", "spoken"), ("Verse 1", "sung"), ("Pre-Chorus", "sung"), ("Chorus", "sung"),
       ("Bridge", "spoken"), ("Chorus", "sung"), ("Outro", "spoken")]


def big_song(sound):
    """Seven parts of three words each, a second a word. A letter for each part; "-" is not there."""
    lines = ["%s one two" % word for word in "red blue green gold white gold black".split()]
    words = [{"word": w, "start": 3.0 * n + k, "end": 3.0 * n + k + 0.9}
             for n, line in enumerate(lines) for k, w in enumerate(line.split()) if sound[n] != "-"]
    rows = {3.0 * n: letter for n, letter in enumerate(sound)}
    told = SimpleNamespace(score_stem_window=lambda file, a, b: {
        "sung": rows[a] == "S", "appendix_a_sung": rows[a] in "S?"})
    return {"parts": [{"name": name, "delivery": how, "lines": [line]}
                      for (name, how), line in zip(BIG, lines)]}, words, told


@pytest.mark.parametrize("sound,right,line", [
    ("TSSSTST", 7, None),
    ("SSSSTST", 6, "the opening is sung, not spoken"),
    ("TTSSTTT", 5, "verse 1 and chorus 2 are spoken, not sung"),
    ("STTTTST", 3, "the opening is sung, not spoken, and verse 1, the pre-chorus and chorus 1 are "
                   "spoken, not sung"),
    ("TSSSSSS", 5, "the bridge and the ending are sung, not spoken"),
    ("TSSST-T", 6, "chorus 2 is left out"),
    ("?SS?TST", 5, None),                          # it can not tell: that is no miss, and not right
])
def test_the_line_names_every_part_that_is_off_and_no_other(monkeypatch, sound, right, line):
    delivery_map, words, told = big_song(sound)
    monkeypatch.setitem(sys.modules, "singing_detector", told)
    got = delivery_check.verdict(delivery_check.listen("take.wav", delivery_map, words))
    assert (got["parts"], got["right"], got["line"]) == (7, right, line)


def test_the_score_goes_from_one_to_zero_and_a_part_that_can_not_be_told_is_half(monkeypatch):
    def score(sound):
        delivery_map, words, told = big_song(sound)
        monkeypatch.setitem(sys.modules, "singing_detector", told)
        return delivery_check.verdict(delivery_check.listen("take.wav", delivery_map, words))["score"]

    ranked = ["TSSSTST", "?SSSTST", "SSSSTST", "S?SSTST", "SSSSSST", "???????", "STTTSTS"]
    assert sorted(ranked, key=score, reverse=True) == ranked
    assert (score("TSSSTST"), score("???????"), score("STTTSTS")) == (1.0, 0.5, 0.0)


HAS_BOTH = importlib.util.find_spec("numpy") and shutil.which("ffmpeg")


@pytest.mark.skipif(not HAS_BOTH, reason="the singing detector needs numpy and FFmpeg")
@pytest.mark.parametrize("opener,verse,line", [
    ("spoken", "sung", None),
    ("sung", "sung", "the opening is sung, not spoken"),
    ("spoken", "spoken", "verse 1 is spoken, not sung"),
    ("sung", "spoken", "the opening is sung, not spoken, and verse 1 is spoken, not sung")])
def test_the_real_detector_on_real_voices(tmp_path, monkeypatch, opener, verse, line):
    """The skill's own recordings, one after the other as the parts of a take."""
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(tmp_path))
    monkeypatch.delitem(sys.modules, "singing_detector", raising=False)
    import singing_detector
    from load_governor import load_governor
    monkeypatch.setattr(load_governor, "free_pct", lambda: 90.0)      # not this computer's memory
    voices = CORE / "singing_detector" / "fixtures"
    clips = {kind: sorted(voices.glob(kind + "-*.mp3")) for kind in ("spoken", "sung")}
    for first, second in zip(clips[opener][:4], clips[verse][-4:]):
        sounds = [singing_detector.decode_stem(clip) for clip in (first, second)]
        with wave.open(str(tmp_path / "take.wav"), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(singing_detector.SR)
            for x in sounds:
                f.writeframes((x * 32767).astype("<i2").tobytes())
        middle, end = (len(x) / singing_detector.SR for x in sounds)
        delivery_map = {"parts": [
            {"name": "Intro", "delivery": "spoken", "lines": ["the phone rang"]},
            {"name": "Verse 1", "delivery": "sung", "lines": ["I packed my bag"]}]}
        words = [{"word": "the", "start": 0.0, "end": 0.3}, {"word": "phone", "start": 1, "end": 2},
                 {"word": "rang", "start": 2, "end": middle},
                 {"word": "I", "start": middle, "end": middle + 0.2},
                 {"word": "bag", "start": middle + 2, "end": middle + end}]
        got = delivery_check.verdict(delivery_check.listen(
            tmp_path / "take.wav", delivery_map, words))
        assert got["line"] == line, (first.name, second.name)


def music_under(n, sr=16000):
    """Made-up music at unit RMS: a chord pad changing every 2 s with arpeggio notes over it."""
    import numpy as np
    t = np.arange(n) / sr
    x = np.zeros(n)
    roots = (110.0, 87.31, 98.0, 130.81)
    for start in range(0, n, sr // 2):
        end = min(n, start + sr // 2)
        seg = t[start:end] - t[start]
        root = roots[(start // (sr // 2)) % len(roots)]
        for f in root * np.array([1.0, 1.5, 2.0, 2.5]):
            if start % (2 * sr) < sr // 2:      # the pad holds for 2 s, then moves on
                x[start:end] += 0.5 * np.sin(2 * np.pi * f * seg)
        x[start:end] += 0.4 * np.sin(2 * np.pi * root * 3 * seg) * np.exp(-seg * 3)
    return x / (float(np.sqrt((x ** 2).mean())) or 1.0)


def mixed_take(tmp_path, monkeypatch, first, second, level):
    """The skill's own recordings, one after the other, with music under the whole take at
    `level` times the voice loudness (0.25, 0.5 and 1.0 in the tests below)."""
    import numpy as np
    import singing_detector
    from load_governor import load_governor
    monkeypatch.setenv("DSAF_GOVERNOR_DIR", str(tmp_path))
    monkeypatch.setattr(load_governor, "free_pct", lambda: 90.0)      # not this computer's memory
    folder = CORE / "singing_detector" / "fixtures"
    sounds = [singing_detector.decode_stem(folder / name) for name in (first, second)]
    voice = np.concatenate(sounds)
    rms = float(np.sqrt((voice ** 2).mean())) or 1.0
    mixed = np.clip(voice + level * rms * music_under(len(voice)), -1, 1)
    path = tmp_path / "take.wav"
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(singing_detector.SR)
        f.writeframes((mixed * 32767).astype("<i2").tobytes())
    middle, end = (len(x) / singing_detector.SR for x in sounds)
    delivery_map = {"parts": [
        {"name": "Intro", "delivery": "spoken", "lines": ["the phone rang"]},
        {"name": "Verse 1", "delivery": "sung", "lines": ["I packed my bag"]}]}
    words = [{"word": "the", "start": 0.0, "end": 0.3}, {"word": "phone", "start": 1, "end": 2},
             {"word": "rang", "start": 2, "end": middle},
             {"word": "I", "start": middle, "end": middle + 0.2},
             {"word": "bag", "start": middle + 2, "end": middle + end}]
    return delivery_check.verdict(delivery_check.listen(path, delivery_map, words))


def fixture_pairs(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, "singing_detector", raising=False)
    import singing_detector
    voices = CORE / "singing_detector" / "fixtures"
    clips = {kind: sorted(p.name for p in voices.glob(kind + "-*.mp3"))
             for kind in ("spoken", "sung")}
    return clips


@pytest.mark.skipif(not HAS_BOTH, reason="the singing detector needs numpy and FFmpeg")
@pytest.mark.parametrize("level", [0.25, 0.5, 1.0])
def test_the_real_detector_over_music_flags_no_correct_part(tmp_path, monkeypatch, level):
    """R-SONG-10 over a full mix: a correct spoken opener and a correct sung verse are never
    flagged, at a quarter, half or the full loudness of the music. At full loudness a part the
    detector can not tell rides on with no line; that is checked elsewhere through `why`."""
    clips = fixture_pairs(monkeypatch, tmp_path)
    for spoken, sung in zip(clips["spoken"][:4], clips["sung"][-4:]):
        got = mixed_take(tmp_path, monkeypatch, spoken, sung, level)
        assert got["line"] is None, (spoken, sung, level, got)


@pytest.mark.skipif(not HAS_BOTH, reason="the singing detector needs numpy and FFmpeg")
@pytest.mark.parametrize("opener,verse,line,at_quarter,at_half", [
    ("sung", "sung", "the opening is sung, not spoken", 4, 2),
    ("spoken", "spoken", "verse 1 is spoken, not sung", 3, 1)])
@pytest.mark.parametrize("level", [0.25, 0.5])
def test_the_real_detector_over_music_flags_planted_misses_it_can_tell(
        tmp_path, monkeypatch, level, opener, verse, line, at_quarter, at_half):
    """Planted misses over music: flagged as often as the detector can tell, never wrongly.

    Counts over the same four recording pairs as the dry test. A pair the music hides comes back
    with no line at all (could not tell), never with the wrong line. At full loudness the check
    may not tell a planted miss either; the paid song test (U46) notes what it hears there."""
    clips = fixture_pairs(monkeypatch, tmp_path)
    flagged = 0
    for first, second in zip(clips[opener][:4], clips[verse][-4:]):
        got = mixed_take(tmp_path, monkeypatch, first, second, level)
        assert got["line"] in (None, line), (first, second, level, got)   # no wrong line, ever
        flagged += got["line"] == line
    assert flagged >= (at_quarter if level == 0.25 else at_half), (opener, level, flagged)


# ── U28 point 2: one delivery map per sheet version ─────────────────────────
#: The first and second remade sheets: v2 sings the intro and speaks Verse 1 ("STS"); v3 sings
#: every part ("SSS"). The sheet in use is the base sheet 1, LYRICS ("TSS").
SHEET_V2, SHEET_V3 = OWN_SHEETS["lyrics-02"], OWN_SHEETS["lyrics-03"]


def test_words_json_of_the_picked_take_follows_its_own_sheet_map(studio, monkeypatch):
    """U28 D7: the picked take of sheet 3 writes its words.json with the deliveries of
    delivery-03.json (its own map), not of delivery.json (the sheet in use, sheet 1)."""
    run = own_sheet_run(studio, monkeypatch, "SSS", "lyrics-03")
    end = run.engine(song_choice="Song 1")
    assert own_maps(run) == ({1: "TSS", 2: "STS", 3: "SSS"}, "TSS")
    words = json.loads((run.folder / "sound" / "words.json").read_text(encoding="utf-8"))
    own = json.loads((run.folder / "sound" / "delivery-03.json").read_text(encoding="utf-8"))
    assert [p["delivery"] for p in own["parts"]] == ["sung", "sung", "sung"]
    assert [line["delivery"] for line in words["lines"]] == ["sung", "sung", "sung"]
    picked = run.takes()[0]                                     # Song 1, a take of lyrics-03
    assert end.items[picked["item"]]["sheet"] == "lyrics-03"
    assert end.items["cut-plan"]["status"] == "done"


def late_sheets(item, plain):
    """What the fake writer writes: three base sheets and both remade sheets, each with its map."""
    return {**OWN_SHEETS, "lyrics-01-v2": SHEET_V2, "lyrics-01-v3": SHEET_V3}.get(
        item["id"], plain(item))


def test_a_late_take_of_the_first_remade_sheet_is_judged_by_its_own_version_map(
        studio, monkeypatch, tmp_path):
    """U28 D6: two Change-it rounds make lyrics-01-v2 (STS) and lyrics-01-v3 (SSS) and rebuild
    delivery.json from v3, now the sheet in use. A late take made from lyrics-01-v2 that sounds
    like v2's map is judged by delivery-01-v2.json; the v3 map in use would flag its Verse 1."""
    plain = written_lyrics
    monkeypatch.setattr(sys.modules[__name__], "written_lyrics",
                        lambda item: late_sheets(item, plain))
    run = studio((GOOD, GOOD), (GOOD, GOOD), ("STS", "STS"), ("STS", "STS"),
                 ("SSS", "SSS"), ("SSS", "SSS"))
    end = run.engine(song_choice="Change it: make the opening happier",
                     song_choice_2="Change it: make the opening happier",
                     song_choice_3="Song 1")
    assert end.decisions["song-choice-3"]["status"] == "answered"
    assert end.items["cut-plan"]["status"] == "done"
    assert end.items["song-01-v2"]["sheet"] == "lyrics-01-v2"
    assert end.items["song-01-v3"]["sheet"] == "lyrics-01-v3"
    # one map per version: base, first remade and second remade sheets each have their own
    assert own_maps(run) == ({1: "TSS", 2: "STS", 3: "SSS"}, "SSS")
    assert json.loads((run.folder / "sound" / "delivery-01-v2.json").read_text(
        encoding="utf-8")) == song.make_map(SHEET_V2)
    assert json.loads((run.folder / "sound" / "delivery-01-v3.json").read_text(
        encoding="utf-8")) == song.make_map(SHEET_V3)
    assert [p["delivery"] for p in song.load_map(run.folder)["parts"]] == ["sung"] * 3   # v3
    # the late take: made from lyrics-01-v2, it lands after the sheet in use moved to v3
    take = tmp_path / "late-v2.wav"
    take.write_bytes(tone(60, "STS", 99))
    words = [{"word": w["word"], "start": w["startS"], "end": w["endS"]}
             for w in words_of(SHEET_V2)]
    sheet = end.items["song-01-v2"]["sheet"]
    map_name = delivery_check.sheet_map(sheet, run.folder)
    assert map_name == "sound/delivery-01-v2.json"
    assert song.load_map(run.folder, map_name) == song.make_map(SHEET_V2)
    check = delivery_check.DeliveryCheck()
    check._hear((str(run.folder), str(take)), run.folder, words, map_name)
    heard = check.told[(str(run.folder), str(take))]
    assert (heard["off"], heard["right"], heard["score"], heard["line"]) == (0, 3, 1.0, None)
    # planted: the map of the sheet in use (v3) flags the same take
    against_v3 = delivery_check.verdict(
        delivery_check.listen(str(take), song.load_map(run.folder), words))
    assert (against_v3["off"], against_v3["line"]) == (1, "verse 1 is spoken, not sung")
    # a sheet with no map file of its own still reads sound/delivery.json
    assert delivery_check.sheet_map("lyrics-02-v2", run.folder) is None


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(*sys.argv[2:])
        raise SystemExit(0)
    raise SystemExit(pytest.main([__file__, "-q"]))
