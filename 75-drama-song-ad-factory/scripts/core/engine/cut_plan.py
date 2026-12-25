"""cut_plan.py - where the video is cut to fit the sound, and the sound of each piece.

R-CUT-1  The sound is the ruler: without a finished sound/master.wav there is no plan.
R-CUT-2  Fewest pieces, cut in the gaps between lines. From the front, each piece wants to end at
         "start + longest piece"; the cut moves back to the middle of the last gap in the 6 seconds
         before that, then in 12. A gap is a quarter of a second or more with no word in words.json,
         not inside a line. With no gap there, the cut goes between two words, as late as it can,
         and is marked tight. No piece is under 5 seconds: the cut before a last piece that would
         be moves back too. The longest piece comes from the model list.
R-CUT-3  FFmpeg cuts sound/piece-NN.wav out of master.wav at the plan's times, no re-timing, and
         sound/voice-piece-NN.wav the same way out of the voice alone (voice.wav of a song,
         voice-track.wav of a TV drama).

The item `cut-plan` lands with <run>/cut-plan.json; all times are seconds from the start of the sound:
    {"length_s", "longest_s", "pieces": [{"piece": 1, "start", "end", "length_s",
     "ask_s": the length in whole seconds, rounded up, that the video maker is asked for,
     "tight": the cut that ends this piece is between two words and not in a gap,
     "lines": [the lines of words.json that are heard in it],
     "continuous": true, only when it goes on in a scene of the piece before (a TV drama: the
     lines' scene; a music video: a part the story marked as one long scene, R-VID-4)}]}
Each `sound-piece-NN` lands with its file, its voice_file, start_s and length_s.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
from pathlib import Path

from . import eyes, ladder, planner, reference_planner, song, timings

CUTS, SOUND_PIECE, PLAN_FILE = timings.CUTS, "sound-piece-", "cut-plan.json"
PIECE = re.compile(r"(?:clip|sound-piece|prompt-pictures)-(\d+)")     # the items of one piece

GAP_S = 0.25               # this long with no word is a gap
LOOK_BACK_S = 12           # 6 seconds and then 12 is the same: it is always the last gap there
SHORTEST_S = 5             # no piece is shorter


class NoSound(ValueError):
    """The finished sound is not there, so there is nothing to cut the video to."""


def longest_piece(run):
    """The longest clip this run's video maker makes, in whole seconds, from the model list. For a
    maker the list has no clip length for (an own plan), the number the order came with."""
    model = reference_planner.video_model(run)
    row = ladder._row(ladder._catalogs(), "video", model) if model else None
    said = re.findall(r"\d+(?:\.\d+)?", re.sub(                # "2-45s (or -1 auto)", [4, 15]
        r"\(.*?\)", "", str((row or {}).get("duration_window_seconds") or "")))
    return int(max(map(float, said)) if said else run.order["longest_clip_s"])


# ── where to cut (R-CUT-2) ──────────────────────────────────────────────────

def _pauses(words, lines, length):
    """Every stretch with no word in it, as (from, to, is it a gap). The quiet before the first
    word and after the last one is a gap too."""
    at, found = 0.0, []
    for start, end in sorted((w["start"], w["end"]) for w in words) + [(length, length)]:
        if start >= at:
            in_a_line = any(line["start"] < at and line["end"] > start for line in lines)
            found.append((at, start, round(start - at, 6) >= GAP_S and not in_a_line))
        at = max(at, end)
    return found


def _middle(pause, low, high):
    """The middle of a pause to the thousandth, if it is from `low` to `high`. In a pause too short
    for that, the exact middle: a cut is never inside a word."""
    at = (pause[0] + pause[1]) / 2
    return next((s for s in (round(at, 3), at)
                 if max(low, pause[0]) <= s <= min(high, pause[1])), None)


def _late(pause, low, high):
    """For a long quiet stretch whose middle is out of reach: its latest second that is as far from
    a word as the middle of the smallest gap."""
    at = min(high, math.floor((pause[1] - GAP_S / 2) * 1000) / 1000)
    return at if at >= max(low, pause[0] + GAP_S / 2) else None


def _between(pause, low, high):
    """Between two words, as late as `high`."""
    at = _middle(pause, low, high)
    return high if at is None and pause[0] <= high <= pause[1] else at


def _spots(pauses, low, high, any_gap, in_a_word):
    """Every place from `low` to `high` where a piece may end, as (second, tight), best one first."""
    gaps = [p for p in pauses if p[2]]

    def look(place, among, back, high, tight=False):
        found = [place(pause, max(low, high - back), high) for pause in among]
        return [(s, tight) for s in sorted((s for s in found if s is not None), reverse=True)]

    yield from look(_middle, gaps, high if any_gap else LOOK_BACK_S, high)
    yield from look(_late, gaps, LOOK_BACK_S, high)
    yield from look(_between, pauses, high, high, tight=True)
    for sooner in range(1, int(high - low) + 1):   # only when the end does not fit any other way
        yield from look(_late, gaps, high, high - sooner)
    if in_a_word:
        yield high, True


def cuts(words, lines, length, longest):
    """The cuts of a sound this long, from the front, as [(second, tight)]."""
    pauses = _pauses(words, lines, length)

    def walk(start, shortest, in_a_word, dead):
        """The cuts after `start`, or None when the end can not be reached from there."""
        left = round(length - start, 9)
        if left <= longest:
            return [] if left >= shortest or not start else None
        want = round(start + longest, 9)
        # what comes after this cut has to be long enough for its own pieces
        rest = length - shortest * math.ceil(round((length - want) / longest, 9))
        low, high = round(start + shortest, 9), math.floor(round(min(want, rest) * 1000, 6)) / 1000
        if start in dead or high < low:
            return None
        for cut, tight in _spots(pauses, low, high, rest < want, in_a_word):
            after = walk(cut, shortest, in_a_word, dead)
            if after is not None:
                return [(cut, tight)] + after
        dead.add(start)
        return None

    # Under 5 seconds only when nothing else fits (9 seconds with 8-second clips), and through a
    # word only when one word is as long as a piece: the run still finishes.
    return next(found for found in (
        walk(0.0, shortest, in_a_word, set()) for in_a_word in (False, True)
        for shortest in range(SHORTEST_S, 0, -1)) if found is not None)


def _marks(lines):
    """What a piece goes on in: its scenes in a TV drama, or the part the story marked as one
    long scene in a music video (R-VID-4)."""
    return ({line["scene"] for line in lines if "scene" in line}
            | {line["long_scene"] for line in lines if "long_scene" in line})


def plan(run_dir, longest):
    """The cut plan of this run's finished sound (the shape is at the top of this file)."""
    sound = Path(run_dir) / song.SOUND
    master, timed = sound / "master.wav", timings._json(sound / "words.json")
    try:
        length = timings.seconds(master) if master.is_file() else 0
    except ValueError:                             # it is no sound file
        length = 0
    if not length or timed is None:
        raise NoSound("the finished sound is not there yet: sound/%s"
                      % ("words.json" if length else "master.wav"))
    lines = timed.get("lines") or []
    found = cuts(timed["words"], lines, length, longest)
    edges, pieces, scenes = [0.0] + [at for at, _ in found] + [length], [], set()
    for n, (start, end) in enumerate(zip(edges, edges[1:]), 1):
        long = round(end - start, 9)
        pieces.append({
            "piece": n, "start": start, "end": end, "length_s": long, "ask_s": math.ceil(long),
            "tight": n <= len(found) and found[n - 1][1],
            "lines": [{k: v for k, v in line.items() if k != "words"} for line in lines
                      if line["start"] < end and line["end"] > start]})
        scenes, before = _marks(pieces[-1]["lines"]), scenes
        if scenes & before:
            pieces[-1]["continuous"] = True
    return {"length_s": length, "longest_s": longest, "pieces": pieces}


# ── the sound of a piece (R-CUT-3) ──────────────────────────────────────────

def cut_sound(source, target, start, end=None, fill=False):
    """FFmpeg copies `start` to `end` of a sound (or all that is left of it) into a WAV, with no
    re-timing. `fill`: where the source stops early, silence makes up the length."""
    what = "atrim=start=%.6f" % start + ("" if end is None else ":end=%.6f" % end)
    if fill:
        what += ",apad=whole_dur=%.6f" % (end - start)
    new = target.with_name("." + target.name)
    subprocess.run(eyes.FFMPEG + ["-v", "error", "-y", "-i", str(source), "-vn", "-af", what,
                                  "-c:a", "pcm_s16le", "-f", "wav", str(new)],
                   check=True, capture_output=True, timeout=eyes.TOOL_TIMEOUT_S)
    os.replace(new, target)
    return target


# ── the engine's turn ───────────────────────────────────────────────────────

def _settle(run, count):
    """Give the run's list this many pieces, in one ledger line: planner.py counted them before the
    sound was there. A piece that timings.py crossed out can be needed after all."""
    rows = [r for r in planner.items(dict(run.order, length_s=count, longest_clip_s=1))
            if PIECE.search(r["id"])]
    change = [r for r in rows if r["id"] not in run.items]
    change += [dict(run.items[r["id"]], status="todo", counted=r["counted"], note=r["note"])
               for r in rows if run.items.get(r["id"], {}).get("status") == "done"]
    change += [dict(i, status="done", counted=False, note="Not needed: the sound has fewer pieces")
               for i in list(run.items.values()) if i["status"] == "todo" and PIECE.search(i["id"])
               and int(PIECE.search(i["id"])[1]) > count]
    join = run.items["join"]
    waits = [w for w in join["waits_for"] if not PIECE.search(w)] + [
        r["id"] for r in rows if r["kind"] == "clip"]
    if change or waits != join["waits_for"]:       # Ledger.add() takes no known id; its line does
        run._write([{"event": "add", "items": change + [dict(join, waits_for=waits)]}])


def _make(run):
    try:
        doc = plan(run.folder, longest_piece(run))
    except NoSound as why:                         # it goes on by itself once the sound is there
        if run.items[CUTS].get("error") != str(why):
            run.note(CUTS, error=str(why))
        return
    song._write_json(run.folder / PLAN_FILE, doc)
    _settle(run, len(doc["pieces"]))
    run.land(CUTS, file=run.folder / PLAN_FILE, error=None, pieces=len(doc["pieces"]),
             tight=sum(p["tight"] for p in doc["pieces"]))


def _sound(run, item):
    pieces, sound = timings._json(run.items[CUTS]["file"])["pieces"], run.folder / song.SOUND
    number = int(item["id"][len(SOUND_PIECE):])
    start, end = pieces[number - 1]["start"], pieces[number - 1]["end"]
    voice = "voice-track.wav" if run.order["video"] == "tv" else "voice.wav"
    run.land(item["id"], start_s=start, length_s=pieces[number - 1]["length_s"],
             file=cut_sound(sound / "master.wav", sound / ("piece-%02d.wav" % number), start,
                            end if number < len(pieces) else None),
             voice_file=str(cut_sound(sound / voice, sound / ("voice-piece-%02d.wav" % number),
                                      start, end, fill=True)))


def work(run):
    """The engine's turn (ledger.py): the plan, then the sound of one piece a turn."""
    status = run.items.get(CUTS, {}).get("status")
    if status == "ready":
        _make(run)
    elif status == "done":
        for item in list(run.items.values()):
            if item["status"] == "ready" and item["id"].startswith(SOUND_PIECE):
                _sound(run, item)
                break
    return False
