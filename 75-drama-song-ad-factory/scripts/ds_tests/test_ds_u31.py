#!/usr/bin/env python3
"""U31: the cut plan and the sound of each piece (scripts/core/engine/cut_plan.py).

R-CUT-1  the cut plan refuses to run with no sound/master.wav
R-CUT-2  with gaps on the plain cuts, 60 to 300 seconds with a longest piece of 45, 15 and 10 give
         the table of the spec; a word across second 45 gives 42.3 + 42.7 + 5.0; one 20-second line
         with no gap gives a cut between two words marked tight; no cut is ever inside a word
R-CUT-3  the sound pieces add up to the master within one frame, each is the planned length within
         0.02 second, and the voice alone is cut the same way

Free: the real plan, ledger, model lists and FFmpeg; sounds the test makes itself.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u31.py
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
import json
import random
import sys
import types
import wave
from array import array
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SKILL / "scripts" / "core"))

from engine import (cut_plan, ladder, ledger, planner, reference_planner, timings,   # noqa: E402
                    tv_drama)

FRAME = 1 / 24
ORDER = {"video": "music", "length_s": 90, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "quality": "best"}


# ── sounds and words made here ──────────────────────────────────────────────

def write_wav(path, frames, rate=1000, channels=1, sign=1):
    """A real WAV in which every sample says where it sits. `sign` tells the voice from the music."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(array("h", (sign * (n % 29989 + 1) for n in range(frames * channels))).tobytes())


def read_wav(path):
    with wave.open(str(path), "rb") as f:
        return f.readframes(f.getnframes()), f.getnframes() / f.getframerate()


def sung(length, *gaps, wide=0.25, word=0.5):
    """words.json of a song with no quiet in it but these gaps, given by their middle. The words
    between two gaps are one line."""
    edges = [0.0] + [at + side * wide / 2 for at in gaps for side in (-1, 1)] + [length]
    words, lines = [], []
    for n, (start, end) in enumerate(zip(edges[::2], edges[1::2]), 1):
        count = max(1, round((end - start) / word))
        times = [round(start + k * (end - start) / count, 3) for k in range(count + 1)]
        mine = [{"word": "la", "start": a, "end": b, "line": n} for a, b in zip(times, times[1:])]
        lines.append({"line": n, "speaker": "MAYA", "text": "la " * count, "start": mine[0]["start"],
                      "end": mine[-1]["end"], "words": mine})
        words += mine
    return {"words": words, "lines": lines}


def make_run(folder, length, timed, rate=1000):
    write_wav(folder / "sound" / "master.wav", round(length * rate), rate)
    (folder / "sound" / "words.json").write_text(json.dumps(timed), encoding="utf-8")
    return folder


def lengths(doc):
    return [p["length_s"] for p in doc["pieces"]]


def last_gap(start, doc, timed, longest):
    """The cut R-CUT-2 asks for after this second, or None when no gap is in reach."""
    at, gaps = 0, []
    for w in sorted(timed["words"], key=lambda w: w["start"]) + [dict.fromkeys(("start", "end"), doc["length_s"])]:
        if round(w["start"] - at, 6) >= 0.25 and not any(
                x["start"] < at and x["end"] > w["start"] for x in timed["lines"]):
            gaps.append(round((at + w["start"]) / 2, 3))
        at = max(at, w["end"])
    top = min(start + longest, doc["length_s"] - 5) + 1e-6
    return max((g for g in gaps if max(start + 5, top - 12) - 1e-5 <= g <= top), default=None)


def problems(doc, timed, longest, shortest=5):
    """Every way a plan breaks R-CUT-2 ([] = none), worked out from words.json alone."""
    pieces, bad = doc["pieces"], []
    if pieces[0]["start"] != 0 or pieces[-1]["end"] != doc["length_s"] or any(
            p["end"] != q["start"] for p, q in zip(pieces, pieces[1:])):
        bad.append("a hole")
    if abs(sum(lengths(doc)) - doc["length_s"]) > 1e-6:
        bad.append("does not add up")
    for p in pieces:
        if p["length_s"] > longest:
            bad.append("too long")
        if p["length_s"] < shortest:
            bad.append("too short")
        if not (0 <= p["ask_s"] - p["length_s"] < 1 and p["ask_s"] == int(p["ask_s"]) <= longest):
            bad.append("asks for the wrong length")
    for p in pieces[:-1]:
        at = p["end"]
        if any(w["start"] < at < w["end"] for w in timed["words"]):
            bad.append("inside a word")
        before = max([w["end"] for w in timed["words"] if w["end"] <= at], default=0)
        after = min([w["start"] for w in timed["words"] if w["start"] >= at], default=doc["length_s"])
        if not p["tight"] and (round(after - before, 6) < 0.25 or any(
                x["start"] < before and x["end"] > after for x in timed["lines"])):
            bad.append("not in a gap")
        if last_gap(p["start"], doc, timed, longest) not in (None, at):
            bad.append("not the last gap")
    return bad


def planned(folder, length, timed, longest):
    doc = cut_plan.plan(make_run(folder, length, timed), longest)
    assert problems(doc, timed, longest) == []
    return doc


# ── R-CUT-1 ─────────────────────────────────────────────────────────────────

def test_r_cut_1_no_plan_without_the_finished_sound(tmp_path):
    timed = sung(90, 45)
    make_run(tmp_path, 90, timed)
    assert lengths(cut_plan.plan(tmp_path, 45)) == [45, 45]
    (tmp_path / "sound" / "master.wav").rename(tmp_path / "sound" / "take-1.wav")
    with pytest.raises(cut_plan.NoSound, match="sound/master.wav"):
        cut_plan.plan(tmp_path, 45)
    (tmp_path / "sound" / "master.wav").write_bytes(b"")               # there, and no sound
    with pytest.raises(cut_plan.NoSound, match="sound/master.wav"):
        cut_plan.plan(tmp_path, 45)
    make_run(tmp_path, 90, timed)
    (tmp_path / "sound" / "words.json").unlink()                       # the sound without its words
    with pytest.raises(cut_plan.NoSound, match="sound/words.json"):
        cut_plan.plan(tmp_path, 45)


# ── R-CUT-2 ─────────────────────────────────────────────────────────────────

TABLE = {45: {60: [45, 15], 90: [45] * 2, 120: [45, 45, 30], 180: [45] * 4, 300: [45] * 6 + [30]},
         15: {60: [15] * 4, 90: [15] * 6, 120: [15] * 8, 180: [15] * 12, 300: [15] * 20},
         10: {60: [10] * 6, 90: [10] * 9, 120: [10] * 12, 180: [10] * 18, 300: [10] * 30}}


@pytest.mark.parametrize("longest", TABLE)
@pytest.mark.parametrize("length", [60, 90, 120, 180, 300])
def test_r_cut_2_gaps_on_the_plain_cuts_give_the_table(tmp_path, length, longest):
    timed = sung(length, *range(longest, length, longest))
    doc = planned(tmp_path, length, timed, longest)
    assert lengths(doc) == TABLE[longest][length]
    assert not any(p["tight"] for p in doc["pieces"])


def test_r_cut_2_the_example_of_the_spec(tmp_path):
    doc = planned(tmp_path, 90, sung(90, 20, 42.3, 60, 85), 45)       # sung across second 45
    assert lengths(doc) == [42.3, 42.7, 5.0]
    assert [p["ask_s"] for p in doc["pieces"]] == [43, 43, 5]
    assert not any(p["tight"] for p in doc["pieces"])


def test_r_cut_2_one_long_line_is_cut_between_two_words(tmp_path):
    timed = sung(20, word=0.7)
    first, last = planned(tmp_path, 20, timed, 15)["pieces"]
    assert (first["tight"], last["tight"]) == (True, False)
    assert first["end"] == max(w["end"] for w in timed["words"] if w["end"] <= 15)     # as late as it can


@pytest.mark.parametrize("gaps,first", [
    ((25, 40, 44), 44),                # the last one of the 6 seconds
    ((34, 39.5), 39.5),
    ((25, 33.5), 33.5),                # none in 6 seconds, one in 12
    ((25, 32.5), None),                # 12.5 seconds back is too far
    ((25, 45.2), None)])               # a cut never moves later
def test_r_cut_2_how_far_back_a_cut_moves(tmp_path, gaps, first):
    piece = planned(tmp_path, 120, sung(120, *gaps, 80, 100), 45)["pieces"][0]
    assert piece["tight"] == (first is None)
    assert piece["end"] == first if first else 44.4 < piece["end"] <= 45


@pytest.mark.parametrize("wide,tight", [(0.25, False), (0.24, True)])
def test_r_cut_2_a_gap_is_a_quarter_of_a_second(tmp_path, wide, tight):
    piece = planned(tmp_path, 80, sung(80, 41, wide=wide), 45)["pieces"][0]
    assert piece["tight"] == tight and (piece["end"] == 41) == (not tight)


def test_r_cut_2_the_middle_of_the_gap_to_the_thousandth(tmp_path):
    piece = planned(tmp_path, 80, sung(80, 41.4637, wide=0.6), 45)["pieces"][0]
    assert piece["end"] == pytest.approx(41.4637, abs=0.0011) and piece["end"] == round(piece["end"], 3)


def test_r_cut_2_a_breath_inside_a_line_is_not_a_gap(tmp_path):
    timed = sung(80, 38, 43)
    second, third = timed["lines"][1:]
    timed["lines"][1:] = [dict(second, end=third["end"], words=second["words"] + third["words"])]
    assert planned(tmp_path, 80, timed, 45)["pieces"][0]["end"] == 38


@pytest.mark.parametrize("length,gaps,want", [
    (92, (44, 60, 88.5), [44, 16, 32]),              # the last gap that leaves 5 seconds is far back
    (92, (44, 60, 86.5, 88.5), [44, 42.5, 5.5]),
    (47, (20, 41, 44), [41, 6]),
    (50.5, (44, 45.4), [44, 6.5])])
def test_r_cut_2_no_last_piece_under_5_seconds(tmp_path, length, gaps, want):
    assert lengths(planned(tmp_path, length, sung(length, *gaps), 45)) == want


def test_r_cut_2_an_earlier_cut_moves_when_the_end_does_not_fit(tmp_path):
    # after a cut at 10 there are 10.4 seconds left, and one long word covers 15.0 to 15.4
    timed = sung(20.4, 7, 10)
    keep = [w for w in timed["words"] if w["end"] <= 14.5 or w["start"] >= 16]
    timed["words"] = keep + [{"word": "laaa", "start": max(w["end"] for w in keep if w["end"] <= 14.5),
                              "end": min(w["start"] for w in keep if w["start"] >= 16), "line": 3}]
    doc = cut_plan.plan(make_run(tmp_path, 20.4, timed), 10)
    assert doc["pieces"][0]["end"] < 10 and problems(doc, timed, 10) == ["not the last gap"]


@pytest.mark.parametrize("length", [3, 12.5, 45])
def test_r_cut_2_a_sound_shorter_than_one_piece_is_one_piece(tmp_path, length):
    doc = cut_plan.plan(make_run(tmp_path, length, sung(length)), 45)
    assert problems(doc, sung(length), 45, shortest=0) == [] and lengths(doc) == [length]


def test_r_cut_2_reads_the_timings_of_a_song_and_of_a_tv_drama(tmp_path):
    """words.json as timings.py and tv_drama.py write it: three lines, half a second between them."""
    sheet, spans = ["I packed my bag", "and left the town", "for good tonight love"], [
        (0, 6), (6.5, 14), (14.5, 20)]
    sung_words = [{"word": word, "start": start, "end": end} for word, (start, end) in zip(
        " ".join(sheet).split(), [(0, 1), (1, 2), (2, 4), (4, 6), (6.5, 8), (8, 10), (10.5, 12), (12, 14),
                                  (14.5, 16), (16, 17), (17, 18), (18, 20)])]       # a breath at 10
    lines, words, _ = timings.lines_of(
        {"parts": [{"name": "Verse 1", "delivery": "sung", "lines": sheet}]}, sung_words)
    drama = tv_drama.words_document({"placements": [
        dict(line=n, scene=1, act=1, speaker="MAYA", feeling="quiet", gap_s=0.5, words=text, start=a, end=b)
        for n, (text, (a, b)) in enumerate(zip(sheet, spans), 1)]})
    for name, timed in (("song", {"lines": lines, "words": words}), ("tv", drama)):
        doc = planned(tmp_path / name, 20, timed, 13)
        assert lengths(doc) == [6.25, 8.0, 5.75]                      # 10.25 is inside a line
        assert [[x["text"] for x in p["lines"]] for p in doc["pieces"]] == [[text] for text in sheet]


def test_r_vid_4_only_a_piece_that_shares_a_scene_with_the_one_before_is_continuous(tmp_path):
    song = cut_plan.plan(make_run(tmp_path / "song", 18, sung(18, 6, 12.5)), 10)
    assert not any("continuous" in p for p in song["pieces"])        # a song's lines name no scene
    lines, at = [("MAYA", "I counted it twice."), ("Tasha", "And it is not enough?"),
                 ("MAYA", "Then teach the class.")], 0.0
    for scenes, want in (((1, 1, 2), [None, True, None]), ((1, 2, 2), [None, None, True]),
                         ((1, 2, 1), [None, None, None])):
        doc = cut_plan.plan(make_run(tmp_path / ("tv-%s" % "".join(map(str, scenes))), 18, tv_drama.words_document(
            {"placements": [dict(line=n, scene=scenes[n - 1], act=1, speaker=who, feeling="quiet",
                                 gap_s=0.5, words=text, start=6.0 * (n - 1), end=6.0 * n - 1)
                            for n, (who, text) in enumerate(lines, 1)]})), 10)
        assert [p.get("continuous") for p in doc["pieces"]] == want
        assert [len(p["lines"]) for p in doc["pieces"]] == [1, 1, 1]       # one line in each piece


def test_r_cut_2_long_quiet_stretches(tmp_path):
    assert lengths(planned(tmp_path / "a", 60, {"words": [], "lines": []}, 45)) == [45, 15]
    timed = sung(80, 31, wide=22)                                     # quiet from 20 to 42
    doc = planned(tmp_path / "b", 80, timed, 45)
    assert 41 < doc["pieces"][0]["end"] < 42 and not doc["pieces"][0]["tight"]


def test_r_cut_2_a_video_maker_with_8_second_clips(tmp_path):
    assert max(lengths(planned(tmp_path / "a", 17, sung(17), 8))) <= 8
    timed = sung(25.6)                                                # quiet, then sung from 18 on
    timed["words"] = [w for w in timed["words"] if w["start"] >= 18]
    timed["lines"][0]["start"] = timed["words"][0]["start"]
    assert min(lengths(planned(tmp_path / "c", 25.6, timed, 8))) >= 5
    doc = cut_plan.plan(make_run(tmp_path / "b", 9, sung(9)), 8)      # 9 is no two pieces of 5
    assert problems(doc, sung(9), 8, shortest=4) == [] and len(doc["pieces"]) == 2


def test_r_cut_2_a_word_longer_than_a_piece_does_not_stop_the_run():
    word = {"word": "laaa", "start": 2.0, "end": 58.0, "line": 1}
    assert cut_plan.cuts([word], [], 60, 45) == [(45, True)]


def song_by_chance(seed):
    """A song with words, breaths, gaps and long quiet stretches of any length."""
    chance = random.Random(seed)
    length, at, words, lines = round(chance.uniform(20, 300), 3), chance.uniform(0, 20), [], []
    while at < length - 2:
        mine = []
        for _ in range(chance.randint(2, 14)):
            end = at + chance.uniform(0.05, 1.2)
            if end < length:
                mine.append({"word": "la", "start": at, "end": end, "line": len(lines) + 1})
            at = end + chance.choice([0, 0, 0, chance.uniform(0, 0.6)])
        if mine:
            lines.append({"line": len(lines) + 1, "start": mine[0]["start"], "end": mine[-1]["end"]})
            words += mine
        at += chance.choice([0, chance.uniform(0, 2), chance.uniform(0, 2), chance.uniform(0, 25)])
    return length, {"words": words, "lines": lines}


@pytest.mark.parametrize("longest", [45, 30, 15, 10])
def test_r_cut_2_every_rule_holds_on_any_song(tmp_path, longest):
    # With 10-second clips 10.4 seconds at the end can only be cut in 0.4 of them, so a cut before
    # it may have to leave its own last gap (the test above). From 12 up there is always room.
    may = {"not the last gap"} if longest < 12 else set()
    for seed in range(40):
        length, timed = song_by_chance(seed)
        doc = cut_plan.plan(make_run(tmp_path, length, timed), longest)
        assert set(problems(doc, timed, longest)) <= may, "song %d" % seed


def test_the_check_goes_red_on_a_planted_bad_plan(tmp_path):
    timed = sung(90, 42.3, 85)
    good = planned(tmp_path, 90, timed, 45)

    def broken(n, **facts):
        doc = json.loads(json.dumps(good))
        doc["pieces"][n].update(facts)
        return problems(doc, timed, 45)

    assert "a hole" in broken(1, start=42.4)
    assert "does not add up" in broken(2, length_s=5.1)
    assert "too long" in broken(0, length_s=45.001)
    assert "too short" in broken(2, length_s=4.9)
    assert "asks for the wrong length" in broken(0, ask_s=42)
    assert "inside a word" in broken(0, end=42.0)
    assert "not in a gap" in broken(0, end=timed["words"][3]["end"])
    assert "not the last gap" in broken(0, end=timed["words"][3]["end"], tight=True)


def test_the_longest_piece_comes_from_the_model_list(tmp_path, monkeypatch):
    def longest(**order):
        return cut_plan.longest_piece(types.SimpleNamespace(order=dict(longest_clip_s=10, **order)))

    assert [longest(quality=q) for q in ("best", "ultra", "lower-cost")] == [45, 45, 15]
    assert longest(video_model="veo3_fast") == 8                       # "4, 6, 8s (default 8)"
    assert longest(video_model="agnes-video-3.0-preview") == 10        # its page gives no length
    assert longest(quality="own-plan") == 10

    doc = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    for row in doc["models"]:
        row["duration_window_seconds"] = {"happywan/video": "2-30s (or -1 auto)",
                                          "agnes-video-3.0-preview": [4, 12]}.get(
            row["canonical_model_id"], row["duration_window_seconds"])
    (tmp_path / "models.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", tmp_path / "models.json")
    assert (longest(quality="best"), longest(video_model="agnes-video-3.0-preview")) == (30, 12)


def typed_limits(source):
    """The longest clips of today's list that are written into this code as a number."""
    return [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant)
            and type(n.value) in (int, float) and n.value in (45, 30, 15, 10, 8)]


def test_no_clip_length_is_typed_into_the_code():
    source = Path(cut_plan.__file__).read_text(encoding="utf-8")
    assert typed_limits(source) == []
    assert typed_limits(source + "\nLONGEST_S = 45\n") == [45]


# ── R-CUT-3, with the real FFmpeg, on the real engine ───────────────────────

class Run:
    """A run whose sound is ready. Everything that is not the cut plan's is done at once."""

    def __init__(self, folder, monkeypatch, **order):
        monkeypatch.setenv("OPENCLAW_HOME", str(folder))
        self.patch, self.folder = monkeypatch, (folder / "drama-runs" / "run").resolve()
        self.run = planner.plan(self.folder, dict(ORDER, **order))
        self.run.decision("song-choice", status="answered", answer="Song 1")

    def sound(self, length, timed, voice="voice.wav", voice_s=None, rate=1000):
        make_run(self.folder, length, timed, rate)
        write_wav(self.folder / "sound" / voice, round((voice_s or length) * rate), rate, sign=-1)

    def engine(self):
        def everyone_else(run):
            for item in list(run.items.values()):
                name = item["id"]
                if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
                    run.move(name, "writing")
                    run.land(name)
                elif item["status"] == "ready" and not name.startswith(("cut-plan", "sound-piece-")):
                    run.land(name, job={"task_id": "job-" + name})
            return False

        self.patch.setattr(ledger, "_workers", lambda: [everyone_else, cut_plan.work])
        told = ledger.engine(sleep=lambda s: None)
        assert "error" not in told[str(self.folder)], told
        self.run = ledger.Ledger(self.folder)
        return self.run.items

    def plan(self):
        return json.loads((self.folder / "cut-plan.json").read_text(encoding="utf-8"))

    def clips(self):
        return sorted(i["id"] for i in self.run.items.values() if i["kind"] == "clip" and i["counted"])


@pytest.fixture
def studio(tmp_path, monkeypatch):
    return lambda **order: Run(tmp_path, monkeypatch, **order)


def sound_problems(run, voice="voice.wav"):
    """Every way the sound files break R-CUT-3 ([] = none)."""
    bad, folder, total = [], run.folder / "sound", 0
    for p in run.plan()["pieces"]:
        for name, source in (("piece-%02d.wav", "master.wav"), ("voice-piece-%02d.wav", voice)):
            data, length = read_wav(folder / (name % p["piece"]))
            if abs(length - p["length_s"]) > 0.02:
                bad.append("%s is %g seconds, not %g" % (name % p["piece"], length, p["length_s"]))
            first, last = (2 * round(at * 1000) for at in (p["start"], p["end"]))
            heard = read_wav(folder / source)[0][first:last]
            if data != heard + bytes(last - first - len(heard)):
                bad.append("%s is not its own part of %s" % (name % p["piece"], source))
            total += length if source == "master.wav" else 0
    if abs(total - read_wav(folder / "master.wav")[1]) > FRAME:
        bad.append("the pieces do not add up to the master")
    return bad


def test_r_cut_3_each_piece_gets_its_exact_sound(studio):
    run = studio()
    run.sound(90, sung(90, 42.3, 85), voice_s=89)                      # the voice file is a second short
    items = run.engine()
    folder = run.folder / "sound"
    made = [read_wav(folder / ("piece-%02d.wav" % n))[1] for n in (1, 2, 3)]
    assert made == [42.3, 42.7, 5.0] and abs(sum(made) - 90) <= FRAME
    assert sound_problems(run) == []
    assert items["sound-piece-02"]["file"] == str(folder / "piece-02.wav")
    assert items["sound-piece-02"]["voice_file"] == str(folder / "voice-piece-02.wav")
    assert (items["sound-piece-02"]["start_s"], items["sound-piece-02"]["length_s"]) == (42.3, 42.7)
    assert not list(folder.glob(".*"))

    # the check can fail: a piece that is a frame too long, and one cut out of the wrong sound
    write_wav(folder / "piece-01.wav", 42342)
    write_wav(folder / "voice-piece-01.wav", 42300)
    assert sound_problems(run) == [
        "piece-01.wav is 42.342 seconds, not 42.3", "piece-01.wav is not its own part of master.wav",
        "voice-piece-01.wav is not its own part of voice.wav", "the pieces do not add up to the master"]


def test_r_cut_3_not_one_sample_is_lost_between_the_pieces(tmp_path):
    frames, rate = 44100 * 9 + 17, 44100                              # no whole number of thousandths
    write_wav(tmp_path / "master.wav", frames, rate, channels=2)
    edges = [0.0, 2.3457, 5.1, None]
    whole = b"".join(read_wav(cut_plan.cut_sound(tmp_path / "master.wav", tmp_path / ("p%d.wav" % n), a, b))[0]
                     for n, (a, b) in enumerate(zip(edges, edges[1:])))
    assert whole == read_wav(tmp_path / "master.wav")[0]


def test_r_cut_3_a_voice_that_stops_early_is_made_up_with_silence(tmp_path):
    write_wav(tmp_path / "voice.wav", 6000)
    for start, heard in ((4, 2000), (7, 0)):
        data, length = read_wav(cut_plan.cut_sound(tmp_path / "voice.wav", tmp_path / "p.wav", start,
                                                   start + 5, fill=True))
        assert length == 5.0 and any(data[:heard * 2]) == bool(heard) and not any(data[heard * 2:])


# ── the run's list follows the plan ─────────────────────────────────────────

def test_the_engine_runs_this_part():
    assert "engine.cut_plan" in [work.__module__ for work in ledger._workers()]


def test_r_cut_1_the_run_waits_for_its_sound_and_goes_on_by_itself(studio):
    run = studio(longest_clip_s=90)                                   # the model list says 45
    for _ in range(2):                                                # a second look changes nothing
        items = run.engine()
        assert (items["cut-plan"]["status"], items["cut-plan"]["error"]) == (
            "ready", "the finished sound is not there yet: sound/master.wav")
        assert not (run.folder / "cut-plan.json").exists()
        assert all(i["status"] == "todo" for i in items.values() if cut_plan.PIECE.search(i["id"]))
    told = (run.folder / "ledger.jsonl").read_text(encoding="utf-8")
    assert told.count("the finished sound is not there yet") == 1

    run.sound(90, sung(90, 45))
    items = run.engine()
    assert items["cut-plan"]["error"] is None and items["cut-plan"]["file"].endswith("cut-plan.json")
    assert run.run.finished() and lengths(run.plan()) == [45, 45]


def test_one_piece_more_than_was_planned(studio):
    run = studio(takes_per_clip=2)
    assert run.clips() == ["clip-01", "clip-01-take-2", "clip-02", "clip-02-take-2"]
    run.sound(90, sung(90, 42.3, 85))
    items = run.engine()
    assert len(run.clips()) == 6 and items["join"]["waits_for"] == run.clips()
    for name in run.clips():
        assert {"prompt-clip-" + name[5:7], "sound-piece-" + name[5:7]} <= set(items[name]["waits_for"])
        assert "check-" + name in items
    assert run.run.finished()                                         # the join waited for all of them


def test_a_piece_that_was_crossed_out_comes_back(studio):
    run = studio(length_s=60, longest_clip_s=15, quality="lower-cost")
    run.run.add([{"id": timings.FILES, "kind": "cut", "counted": False, "waits_for": []}])
    reference_planner._hold(run.run)                                  # it adds the picks of each piece
    timings.replan(run.run, 45)                                       # the song came out at 45 seconds
    assert run.run.items["clip-04"]["status"] == "done" and len(run.clips()) == 3
    run.sound(45, sung(45, 13, 27, 40))
    items = run.engine()
    assert lengths(run.plan()) == [13, 14, 13, 5]
    assert run.clips() == ["clip-01", "clip-02", "clip-03", "clip-04"] == items["join"]["waits_for"]
    assert "prompt-pictures-04" in items["prompt-clip-04"]["waits_for"]
    assert run.run.finished() and items["sound-piece-04"]["file"]
    assert not items["clip-04"]["note"].startswith("Not needed")
    reference_planner._hold(run.run)                                  # and it still knows its picks


def test_a_tv_drama_that_came_out_shorter(studio):
    run = studio(video="tv", length_s=60, longest_clip_s=15, quality="lower-cost")
    reference_planner._hold(run.run)
    assert len(run.clips()) == 4
    run.sound(41, sung(40, 13, 26), voice="voice-track.wav", voice_s=40)
    items = run.engine()
    assert lengths(run.plan()) == [13, 13, 15] and sound_problems(run, "voice-track.wav") == []
    assert run.clips() == ["clip-01", "clip-02", "clip-03"] == items["join"]["waits_for"]
    over = [i for i in items.values() if cut_plan.PIECE.search(i["id"]) and "04" in i["id"]]
    assert len(over) == 6 and not any(i["counted"] or i["file"] or i["jobs"] for i in over)
    assert [x["speaker"] for x in run.plan()["pieces"][1]["lines"]] == ["MAYA"]
    assert run.run.finished()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
