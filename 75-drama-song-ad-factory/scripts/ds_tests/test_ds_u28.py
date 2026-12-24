#!/usr/bin/env python3
"""U28: the new song sheet and the delivery map (scripts/core/engine/song.py, suno-v6.json).

Covers R-SONG-1 to R-SONG-7, the tests written under each rule:
  R-SONG-1  style box = sound words only: full stop, never/must/should/the lead, over 200 chars
  R-SONG-2  what to keep out ("no rap") goes in negative_tags by the builder
  R-SONG-3  tags are short and plain: no colon, no round bracket, 16 characters or fewer
  R-SONG-4  lines read as delivered: no word with two or more inner hyphens, no spoken line
            over 20 words, sung lines 6-12 syllables, chorus written out in full each time
  R-SONG-5  word budget (2 words/s sung, 2.5 words/s spoken) and chorus count at
            60, 90, 180 and 300 seconds, with and without spoken parts
  R-SONG-6  the delivery map (sound/delivery.json): one delivery per part, Spoken tags for
            spoken parts and plain tags for sung parts, a mixed part is refused, a spoken
            chorus is refused
  R-SONG-7  V6_1 and variety 1: with takes_per_request 2 two requests leave in one 10-second
            window; with it set to 1 three leave; exactly 3 takes reach the client; a planted
            variety 0 fails the check

Free: the real engine, the real Skill 74 door, the real sender and the song part talk to the
fake KIE on this computer. Nothing is spent and the network is never touched.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u28.py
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
import json
import sys
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from engine import delivery_check, ledger, meter, sender, song, timings  # noqa: E402
from engine.testing.fake_kie import FakeKie                          # noqa: E402

GB = 1024 ** 3
SHEET = song.sheet()

#: One clean song sheet: a spoken opener, a sung body with two full choruses, a spoken close.
LYRICS = """[Spoken Intro]
The phone rang at midnight and I almost let it go.

[Verse 1]
I packed my bag and left the town
The rain was falling on my face
I did not turn to look behind
I found a quieter, kinder place

[Chorus]
We rise above the noise tonight
We hold the line and burn the light
No storm can take what we have found
We rise together, safe and sound

[Verse 2]
The morning came in silver light
I heard a new song in the air
The fear went out with each small step
I stood up tall and walked away

[Chorus]
We rise above the noise tonight
We hold the line and burn the light
No storm can take what we have found
We rise together, safe and sound

[Spoken Outro]
And that is where the story starts for us.

[End]"""

#: Sound words only: kind of music, feel, speed, instruments, kind of voice. No spoken phrase.
STYLE = "soul ballad, warm, slow, felt piano, soft drums, gentle female vocal"
STYLE_SPOKEN = STYLE + ", spoken word intro"


def room_to_work(monkeypatch):
    """The meter on a computer with plenty of room: a test never reads this Mac's memory."""
    m = meter.Meter(memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0,
                    files=lambda: 4096, disk=lambda folder: 10 ** 12)
    monkeypatch.setattr(meter, "METER", m)
    return m


# ── R-SONG-1: style box = sound words only ──────────────────────────────────

def test_r_song_1_style_box_is_sound_words_only():
    assert song.check_style(STYLE) == []
    assert song.check_style(STYLE_SPOKEN) == []
    assert SHEET["style_rules"]["max_chars"] == 200

    planted = [
        ("a full stop", STYLE + "."),
        ("never", "soul ballad, warm, never use rap"),
        ("must", "soul ballad, the vocal must be soft"),
        ("should", "soul ballad, should feel slow and warm"),
        ("the lead", "the lead sings, soul ballad, slow"),
        ("over 200", "soul ballad, " + "warm piano, " * 18),
    ]
    for word, text in planted:
        problems = song.check_style(text)
        assert problems, (word, "the check did not refuse it")
        assert any(word.lower() in p.lower() for p in problems), (word, problems)

    # the builder refuses a style that still carries an instruction
    with pytest.raises(song.SongError):
        song.build_song(LYRICS, "soul ballad, the vocal must be soft", "Rise", 60)


# ── R-SONG-2: what to keep out goes in negative_tags ────────────────────────

def test_r_song_2_what_to_keep_out_goes_in_negative_tags():
    style, negatives = song.move_negatives(
        "soul ballad, warm, slow, felt piano, female vocal, no rap", "choir, reverb")
    assert "no rap" not in style.lower()
    assert "rap" not in style.lower()
    tags = [t.strip() for t in negatives.split(",")]
    assert "rap" in tags and "choir" in tags and "reverb" in tags
    assert song.check_style(style) == []

    style, negatives = song.move_negatives("slow ballad, no drums, no rap", "")
    assert style == "slow ballad" and negatives == "drums, rap"

    # the builder moves it too: the request's style has no "no rap" and its negative_tags has rap
    built = song.build_song(
        LYRICS, STYLE + ", no rap", "Rise", 60, negative_tags="choir, reverb")
    assert "no rap" not in built["style"].lower()
    assert "rap" in [t.strip() for t in built["negative_tags"].split(",")]
    assert built["request"]["input"]["negative_tags"] == built["negative_tags"]
    assert "no rap" not in built["request"]["input"]["style"]


# ── R-SONG-3: short plain tags that say how the part is delivered ───────────

def test_r_song_3_tags_are_short_plain_and_name_delivery():
    assert song.check_tags(LYRICS) == []
    for name in ("Intro", "Verse 1", "Pre-Chorus", "Chorus", "Bridge", "Outro", "End",
                 "Spoken Intro", "Spoken Verse", "Spoken Bridge", "Spoken Outro"):
        assert song.check_tag(name) == [], name

    planted = [
        ("':'", "[Verse 1: slow]"),
        ("'('", "[Verse 1 (sung)]"),
        ("over 16", "[Spoken Pre-Chorus]"),
        ("over 16", "[Instrumental Break]"),
        ("plain section", "[Vocalise]"),
        ("plain section", "[Spoken Chorus]"),
    ]
    for word, text in planted:
        problems = song.check_tags(text)
        assert problems, (word, text)
        assert any(word.lower() in p.lower() for p in problems), (word, problems)

    # the same refusal bites the parser and the map builder
    for bad in ("[Verse 1: slow]\nline one", "[Verse 1 (sung)]\nline one"):
        with pytest.raises(song.SongError):
            song.parse_sheet(bad)
    with pytest.raises(song.SongError):
        song.make_map("[Verse 1 (sung)]\nI packed my bag and left the town")


# ── R-SONG-4: lines read the way they will be delivered ─────────────────────

def test_r_song_4_lines_read_the_way_they_are_delivered():
    assert song.check_lines(song.parse_sheet(LYRICS)) == []

    stretched = [{"name": "Verse 1", "delivery": "sung",
                  "lines": ["We ri-i-ise up to the light"]}]
    problems = song.check_lines(stretched)
    assert any("inner hyphens" in p or "stretched" in p for p in problems), problems

    one_hyphen = [{"name": "Verse 1", "delivery": "sung",
                   "lines": ["We rise up, well-known and bright"]}]
    assert song.check_lines(one_hyphen) == []

    twenty = " ".join(["word"] * 20)
    twenty_one = " ".join(["word"] * 21)
    assert song.check_lines([{"name": "Spoken Outro", "delivery": "spoken",
                              "lines": [twenty]}]) == []
    spoken_bad = song.check_lines([{"name": "Spoken Outro", "delivery": "spoken",
                                     "lines": [twenty_one]}])
    assert any("over 20" in p or "21 words" in p for p in spoken_bad), spoken_bad

    short_sung = [{"name": "Verse 1", "delivery": "sung", "lines": ["I packed my bag"]}]
    assert any("syllables" in p for p in song.check_lines(short_sung))

    two_different_choruses = [
        {"name": "Chorus", "delivery": "sung", "lines": ["We rise above the noise tonight"]},
        {"name": "Chorus", "delivery": "sung", "lines": ["We hold the line and burn the light"]}]
    assert any("chorus" in p.lower() for p in song.check_lines(two_different_choruses))


# ── R-SONG-5: word budget and chorus count ──────────────────────────────────

def test_r_song_5_word_budget_and_chorus_count_at_60_90_180_300():
    for seconds, chorus in ((60, 2), (90, 2), (180, 3), (300, 4)):
        assert song.chorus_count(seconds) == chorus, seconds
        assert song.word_budget(seconds) == 2.0 * seconds                 # sung only
        assert song.word_budget(seconds, seconds) == 2.5 * seconds        # spoken only
        spoke = seconds * 0.2
        want = 2.0 * (seconds - spoke) + 2.5 * spoke                      # mixed
        assert song.word_budget(seconds, spoke) == pytest.approx(want, abs=1e-6)

    # chorus count at each length, with and without spoken parts
    def parts(choruses, spoken=False):
        rows = [{"name": "Verse 1", "delivery": "sung",
                 "lines": ["I packed my bag and left the town"]}]
        rows += [{"name": "Chorus", "delivery": "sung",
                  "lines": ["We rise above the noise tonight"]}] * choruses
        if spoken:
            rows.append({"name": "Outro", "delivery": "spoken",
                         "lines": ["And that is where the story starts for us."]})
        return rows

    for seconds, want in ((60, 2), (90, 2), (180, 3), (300, 4)):
        for spoken in (False, True):
            assert song.check_chorus_count(parts(want, spoken), seconds) == []
            assert song.check_chorus_count(parts(want - 1, spoken), seconds), (seconds, spoken)


# ── R-SONG-6: the delivery map and the three places that agree ───────────────

def test_r_song_6_delivery_map_and_the_three_places_that_agree(tmp_path):
    doc = song.make_map(LYRICS)
    assert [p["name"] for p in doc["parts"]] == [
        "Intro", "Verse 1", "Chorus", "Verse 2", "Chorus", "Outro"]
    assert [p["delivery"] for p in doc["parts"]] == [
        "spoken", "sung", "sung", "sung", "sung", "spoken"]
    for part in doc["parts"]:
        assert {"name", "delivery", "lines", "planned_seconds"} <= set(part)
        assert part["planned_seconds"] >= 0

    # saved as sound/delivery.json on a clean run folder and read back the same
    folder = tmp_path / "run"
    folder.mkdir()
    path = song.save_map(folder, doc)
    assert path == folder / "sound" / "delivery.json" and path.is_file()
    assert json.loads(path.read_text(encoding="utf-8")) == doc
    assert song.load_map(folder) == doc

    built = song.build_song(LYRICS, STYLE, "Rise", 60, negative_tags="")
    assert built["style"] == STYLE_SPOKEN
    assert song.check_map(doc) == []
    assert song.check_map_matches(LYRICS, doc) == []
    assert song.check_agreement(LYRICS, built["style"], doc) == []

    # a part planted with both a sung and a spoken line is refused
    mixed = {"parts": copy.deepcopy(doc["parts"])}
    mixed["parts"][1] = {
        "name": "Verse 1", "delivery": "sung", "planned_seconds": 6,
        "lines": [{"text": "I packed my bag and left the town", "delivery": "sung"},
                  {"text": "The rain was falling on my face", "delivery": "spoken"}]}
    assert any("mixes" in p for p in song.check_map(mixed)), song.check_map(mixed)
    assert song.check_map_matches(LYRICS, mixed)

    # a map with a spoken chorus is refused (the Spoken tag and a plain-named Chorus)
    spoken_chorus = {"parts": copy.deepcopy(doc["parts"])}
    spoken_chorus["parts"][2] = {
        "name": "Spoken Chorus", "delivery": "spoken", "planned_seconds": 4,
        "lines": ["We rise above the noise tonight"]}
    assert any("chorus is always sung" in p for p in song.check_map(spoken_chorus))
    plain_spoken = {"parts": copy.deepcopy(doc["parts"])}
    plain_spoken["parts"][2]["delivery"] = "spoken"
    assert any("chorus is always sung" in p for p in song.check_map(plain_spoken))

    # every part in the request has exactly one delivery in the map
    missing = {"parts": copy.deepcopy(doc["parts"])[:-1]}
    assert any("exactly one delivery" in p for p in song.check_map_matches(LYRICS, missing))

    # a spoken part needs its Spoken tag and a sung part its plain tag
    wrong_tag = LYRICS.replace("[Verse 1]\nI packed", "[Spoken Verse 1]\nI packed")
    assert any("map says sung" in p or "delivery" in p
               for p in song.check_map_matches(wrong_tag, doc)), \
        song.check_map_matches(wrong_tag, doc)

    # the style box's one spoken sound phrase must agree with the map
    assert any("spoken" in p for p in song.check_agreement(LYRICS, STYLE, doc))
    sung_only = LYRICS.replace("[Spoken Intro]\nThe phone rang at midnight and I almost let "
                               "it go.\n\n", "").replace(
        "\n\n[Spoken Outro]\nAnd that is where the story starts for us.", "")
    assert any("no spoken part" in p
               for p in song.check_agreement(sung_only, STYLE_SPOKEN, song.make_map(sung_only)))


# ── R-SONG-7: three takes at once, not three copies ─────────────────────────

def test_r_song_7_v6_1_variety_1_and_three_takes_kept():
    assert song.takes_per_request() == 2            # the start value in the model list
    assert song.requests_needed() == 2
    assert song.requests_needed(1) == 3
    assert song.requests_needed(2) == 2

    built = song.build_song(LYRICS, STYLE, "Rise", 60, negative_tags="choir, reverb",
                            vocal_gender="f")
    req = built["request"]
    assert req["model"] == "ai-music-api/generate"
    inp = req["input"]
    assert inp["model"] == "V6_1" and inp["variety"] == 1
    assert inp["style_weight"] == 0.75 and inp["max_mode"] is False
    assert inp["custom_mode"] is True and inp["instrumental"] is False
    assert inp["duration"] == 60
    for never in ("weirdness_constraint", "audio_weight", "persona_id", "persona_model"):
        assert never not in inp, never
    assert song.check_request(req, 60) == []

    # a planted variety 0 (and the other wrong fields) fails the check
    planted = copy.deepcopy(req)
    planted["input"]["variety"] = 0
    assert any("variety" in p for p in song.check_request(planted, 60))
    planted = copy.deepcopy(req)
    planted["input"]["max_mode"] = True
    assert any("max_mode" in p for p in song.check_request(planted, 60))
    planted = copy.deepcopy(req)
    planted["input"]["weirdness_constraint"] = 0.3
    assert any("weirdness_constraint" in p for p in song.check_request(planted, 60))

    # the first three takes that land are kept, in landing order
    rows = [{"at": 3.0, "item": "song-02", "index": 1, "file": "f4"},
            {"at": 1.0, "item": "song-01", "index": 1, "file": "f1"},
            {"at": 1.0, "item": "song-01", "index": 2, "file": "f2"},
            {"at": 2.0, "item": "song-01", "index": 3, "file": "f3"}]
    kept = song.select_takes(rows)
    assert [k["file"] for k in kept] == ["f1", "f2", "f3"]
    assert [k["n"] for k in kept] == [1, 2, 3]


def song_order(takes=2):
    return {"video": "music", "length_s": 60, "takes_per_request": takes,
            "song": {"lyrics": LYRICS, "style": STYLE, "title": "Rise",
                     "negative_tags": "", "vocal_gender": "f"}}


def song_items(count):
    return [{"id": "song-%02d" % n, "kind": "sound", "counted": True,
             "note": "Song request %d" % n, "waits_for": []}
            for n in range(1, count + 1)]


def start_song_run(folder, monkeypatch, kie, order, items):
    """A clean run on the real engine: song part first, then the real sender, to the fake KIE."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "data").mkdir(exist_ok=True)
    for name, value in {
            "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
            "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
            "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
            "KIE_LIVE_API_BASE": kie.url, "KIE_LIVE_UPLOAD_BASE": kie.url,
            "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.setattr(sender, "LOOK_GAPS_S", ((float("inf"), 0.01),))
    ledger.start(folder.resolve(), order, items, time.time)
    return folder.resolve()


def drive(run_folder, monkeypatch):
    """Run the engine until nothing can move by itself; gives back the run read from disk."""
    part = sender.Sender(sleep=time.sleep)
    monkeypatch.setattr(ledger, "_workers", lambda: [meter.work, song.work, part.work])
    told = ledger.engine(sleep=lambda seconds: time.sleep(0.05))
    assert "error" not in told[str(run_folder)], told
    return ledger.Ledger(run_folder)


def sends_ok(kie):
    sends = [s for s in kie.sends if s["code"] == 200]
    ats = sorted(s["at"] for s in sends)
    assert ats and ats[-1] - ats[0] < 10, "the requests did not leave in one 10-second window"
    for sent in sends:
        assert sent["model"] == "ai-music-api/generate"
        assert sent["input"]["model"] == "V6_1"
        assert sent["input"]["variety"] == 1
        assert sent["input"]["duration"] == 60
        assert song.check_request({"model": sent["model"], "input": sent["input"]}, 60) == []
    return sends


def test_r_song_7_two_requests_leave_in_one_window_and_three_takes_reach_the_client(
        tmp_path, monkeypatch):
    room_to_work(monkeypatch)
    folder = tmp_path / "run-two"
    with FakeKie(seconds=0.0) as kie:
        kie.on("ai-music-api/generate", songs=2, ext=".mp3", data=b"la la la")
        run_folder = start_song_run(folder, monkeypatch, kie, song_order(2), song_items(2))
        end = drive(run_folder, monkeypatch)
        sends = sends_ok(kie)

    assert len(sends) == 2                                   # 2 requests at takes_per_request 2
    assert song.load_map(run_folder)["parts"]                 # delivery map written
    landed = [i for i in end.items.values() if i["id"].startswith("song-")]
    assert sum(len(i.get("files") or ()) for i in landed) == 4   # 2 requests x 2 takes landed
    takes = json.loads((run_folder / "sound" / "takes.json").read_text(encoding="utf-8"))
    assert len(takes["takes"]) == 3, takes                   # exactly 3 takes reach the client
    assert len({t["file"] for t in takes["takes"]}) == 3
    for take in takes["takes"]:
        assert Path(take["file"]).is_file()

    # the check can fail: a planted variety 0 on a real sent request goes red
    planted = copy.deepcopy({"model": sends[0]["model"], "input": sends[0]["input"]})
    planted["input"]["variety"] = 0
    assert any("variety" in p for p in song.check_request(planted, 60))


def test_r_song_7_with_one_take_per_request_three_requests_leave(tmp_path, monkeypatch):
    room_to_work(monkeypatch)
    monkeypatch.setattr(song, "takes_per_request", lambda models_path=None: 1)
    folder = tmp_path / "run-one"
    with FakeKie(seconds=0.0) as kie:
        kie.on("ai-music-api/generate", songs=1, ext=".mp3", data=b"la la la")
        # only one song request is in the plan; the song part adds the other two it needs
        run_folder = start_song_run(folder, monkeypatch, kie, song_order(1), song_items(1))
        end = drive(run_folder, monkeypatch)
        sends = sends_ok(kie)

    assert len(sends) == 3                                   # 3 requests at takes_per_request 1
    assert sorted(end.items) == ["song-01", "song-02", "song-03"]
    takes = json.loads((run_folder / "sound" / "takes.json").read_text(encoding="utf-8"))
    assert len(takes["takes"]) == 3 and len({t["file"] for t in takes["takes"]}) == 3


# ── Wave-4 walk D1/D2: a map for every sheet, a brief for every sheet ───────

#: Three distinct valid sheets: the same sung body, a different spoken opener and close each.
SHEETS = [
    LYRICS,
    LYRICS.replace("The phone rang at midnight and I almost let it go.",
                   "My brother called at midnight and I picked up fast.")
          .replace("And that is where the story starts for us.",
                   "And by sunrise the whole street smells of cinnamon."),
    LYRICS.replace("The phone rang at midnight and I almost let it go.",
                   "The oven clicked at midnight and the kitchen woke.")
          .replace("And that is where the story starts for us.",
                   "And every neighbour knocks before the coffee brews."),
]


class _AllSungDetector:
    """The fake singing detector: every part comes back sung, planted misses included."""

    def score_stem_window(self, file, start, end):
        return {"sung": True, "appendix_a_sung": True, "pcr": 0.9, "notes": 9}


def test_walk_three_sheets_each_mapped_and_briefed_and_sheet3_miss_counted(
        tmp_path, monkeypatch):
    room_to_work(monkeypatch)
    assert "Your change: sing lower." in song.lyrics_brief(
        60, "Song words. Your change: sing lower.")
    folder = tmp_path / "run-sheets"
    order = {"video": "music", "length_s": 60, "takes_per_request": 2,
             "song": {"style": STYLE, "title": "Rise", "negative_tags": "",
                      "vocal_gender": "f"}}
    items = [{"id": "lyrics-%02d" % n, "kind": "text", "counted": True,
              "note": "The song words, version %d" % n, "waits_for": []}
             for n in (1, 2, 3)] + song_items(1)
    with FakeKie(seconds=0.0) as kie:
        kie.on("ai-music-api/generate", songs=2, ext=".mp3", data=b"la la la")
        run_folder = start_song_run(folder, monkeypatch, kie, order, items)
        run = ledger.Ledger(run_folder)
        # D2: the briefs land on the waiting sheets before any sheet is written
        song.Song().work(run)
        for n in (1, 2, 3):
            brief = run.items["lyrics-%02d" % n].get("brief") or ""
            assert "Spoken Intro" in brief and "2 choruses" in brief \
                and "120 sung words" in brief, brief
        for n, text in enumerate(SHEETS, 1):
            path = run_folder / "words" / ("lyrics-%02d.txt" % n)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            run.move("lyrics-%02d" % n, "writing")
            run.land("lyrics-%02d" % n, file=str(path))
        end = drive(run_folder, monkeypatch)
        sends = sends_ok(kie)

    assert len(sends) == 2
    assert sends[0]["input"]["lyrics"] == SHEETS[0]      # the sheet in use, as today
    # D1: every landed sheet has its map, and delivery.json is still the sheet in use
    for n, text in enumerate(SHEETS, 1):
        path = run_folder / "sound" / ("delivery-%02d.json" % n)
        assert json.loads(path.read_text(encoding="utf-8")) == song.make_map(text), n
    assert song.load_map(run_folder) == song.make_map(SHEETS[0])
    assert song.load_map(run_folder, "sound/delivery-03.json") == song.make_map(SHEETS[2])

    # A planted miss on sheet 3 (its spoken opener and ending sung) is caught and counted
    monkeypatch.setitem(sys.modules, "singing_detector", _AllSungDetector())
    lines = [ln for ln in SHEETS[2].splitlines() if ln and not ln.startswith("[")]
    flat = [w for ln in lines for w in ln.split()]
    step = 60.0 / len(flat)
    words = [{"word": w, "start": round(i * step, 3), "end": round((i + 1) * step, 3)}
             for i, w in enumerate(flat)]
    got = delivery_check.verdict(delivery_check.listen(
        "take.wav", song.load_map(run_folder, "sound/delivery-03.json"), words))
    assert got["off"] == 2 and "opening" in got["line"] and "ending" in got["line"], got

    # ...and the remake count for a landed request stops at two
    end.add([{"id": "song-99", "kind": "sound", "counted": True,
              "note": "Song request 99", "waits_for": []}])
    take_file = end.items["song-01"]["files"][0]
    for want in (1, 2):
        end.move("song-99", "ready")
        end.land("song-99", file=take_file, job={"task_id": "again-%d" % want})
        assert timings.remake(end, "song-99", "delivery: planted miss") is True, \
            end.items["song-99"]["status"]
        assert end.items["song-99"]["remade"] == want
    end.move("song-99", "ready")
    end.land("song-99", file=take_file, job={"task_id": "again-3"})
    assert timings.remake(end, "song-99", "delivery: planted miss") is False
    assert end.items["song-99"]["remade"] == 2


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
