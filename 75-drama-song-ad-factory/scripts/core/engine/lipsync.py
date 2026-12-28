"""lipsync.py - the mouths: every line is checked, and OmniHuman 2.0 makes only the ones that failed.

R-LIP-1  A piece with lines goes out with one sound and "Audio1" in its prompt, or it does not go out.
R-LIP-2  This part puts `lines` on every clip: who sings or speaks when. eyes.py looks at each of them
         and says which failed.
R-LIP-3  A failed line is one OmniHuman job: one picture of that person, the voice of the line, 4 seconds
         or more of it. What comes back takes the whole screen for exactly the line, and then the first
         video goes on.
R-LIP-4  When more than half of the lines of a clip fail, it is made once more with other words (the
         ladder's step 2) before anything is repaired. After that the failed lines are repaired.
R-LIP-5  The cheaper road, and an own plan whose maker takes no sound: every line that is marked close-up
         is an OmniHuman job from the start.
R-LIP-6  The other roads plan none.

A line is marked close-up when it has "close_up": true in words.json, or when the written prompt says
close-up in the beat of that line.

The join takes one file for each clip. So the lines go into a copy of the clip here, on the frames where
the film has them, and the clip's `file` becomes that copy. The join waits for HOLD until that is done.
A repair that no step of the ladder can make is left out, and the first video stays.

What this part writes on a clip:
    lines                 [{"name", "start_s", "end_s", "says", "how", "close_up"}], from the clip's start
    mouth_lines_passed    how many of them the eyes said yes to, of this take. None: nobody looked
    landed_at             when this take landed
    mouth_remade          it was made again for its mouths, and that is done once
    inserts               [{"repair", "start_s", "length_s"}] in seconds of the film; [] is none
    first_file            the file the video maker made, when `file` is the copy with the lines in it
and on a repair (`clip` and `mouth_line` say which line): request, price_usd, start_s and length_s in the
film, duration_s and gaps for the ladder. `unused`: it is not needed after all.

With two takes only the one that is kept is repaired: more lines passed, or else the first one that landed.

shortcut: what OmniHuman sends back is not looked at. A second look costs another call for each line, and
there is nothing after OmniHuman that could make it better.
"""
from __future__ import annotations

import copy
import math
import re
import textwrap
from pathlib import Path

from . import (clips, cut_plan, eyes, join, ladder, ledger, meter, planner, reference_planner, song, story,
               timings)

HOLD = "mouths"                # in the join's waits_for while a mouth is not settled
CLOSE = re.compile(r"(?i)\bclose[ -]?ups?\b")
SAYS = ("Close-up of this person, who %s one line to the camera%s. The mouth follows the voice word for "
        "word and rests when the voice stops. Natural blinks, small head movements, a steady camera.")
KEEP = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "10"]    # near lossless: the join encodes again


# ── what the model list says about OmniHuman ────────────────────────────────

def _maker():
    """Its id, limits and price, or None when no list has it. Skill 74's list is the one the sender
    checks a request against (the one model list; this skill keeps no copy of it)."""
    from kie_dispatch import resolve_adapter
    model = timings._json(song.SKILL_ROOT / "references" / "quality-modes.json")["lipsync"]["model"]
    beside = [Path(path).resolve().parents[1] for path in [resolve_adapter()] if path]
    for folder in beside + [Path(song.SKILL_ROOT).parent / "74-kie-live-adapter"]:
        rows = (timings._json(folder / "references" / "kie-model-registry.json") or {}).get("models") or ()
        row = next((r for r in rows if r.get("id") == model), None)
        if row:
            break
    else:
        return None
    fields, pricing = row["input_fields"], row.get("pricing") or {}
    price = pricing.get("credits_estimate") if pricing.get("unit") == "per-second" else None
    template = timings._json(song.SKILL_ROOT / "references" / "prompt-templates" / "models"
                             / (model + ".json")) or {}

    def said(field, words):
        words_of = fields[field].get("description") or (template.get("inputs") or {}).get(field) or ""
        return [float(n) for n in re.search(words, words_of).groups()]

    number = r"(\d+(?:\.\d+)?)"
    return {"model": model, "fields": fields, "price": price if ladder._number(price) else None,
            "prompt": fields["prompt"]["maxLength"],
            "seconds": said("audio_url", number + " to " + number + " seconds"),
            "pixels": said("image_urls", number + " to " + number + " pixels"),
            "shape": said("image_urls", "between " + number + " and " + number)}


def _takes(maker, picture):
    """Is this a picture that OmniHuman takes?"""
    try:
        seen = eyes._probe(picture)
    except ValueError:
        return False
    sides = seen["width"], seen["height"]
    return (maker["pixels"][0] <= min(sides) and max(sides) <= maker["pixels"][1]
            and maker["shape"][0] <= sides[0] / sides[1] <= maker["shape"][1])


# ── where a clip and its lines are in the film ──────────────────────────────

def _frame(second):
    return math.floor(second * join.FPS + 0.5)     # as join.py puts a clip on its frame


def _root(clip):
    return clip.get("ladder_root") or clip["id"]


def _take(clip):
    """Which take of the piece this clip is: 1, or 2 for the second take of an Ultra run."""
    if clip.get("take_of"):
        return clip["take_of"]
    found = re.search(r"-take-(\d+)$", _root(clip))
    return int(found[1]) if found else 1


def _number(run, clip):
    return int(re.search(r"\d+", reference_planner._prompt(run, clip)["id"])[0])


def _shown(run, clip, plan):
    """(from, to): the seconds of the film that show this clip. The ladder can have cut a piece in
    shorter clips, and the later ones know how long they are (join.py counts the same way)."""
    piece = plan["pieces"][_number(run, clip) - 1]
    order = {name: n for n, name in enumerate(run.items.get("join", {}).get("waits_for") or ())}
    family = sorted((i for i in list(run.items.values()) if i["kind"] == "clip" and _root(i) == _root(clip)),
                    key=lambda i: order.get(i["id"], len(order)))
    at, starts = piece["start"] + piece["ask_s"], []
    for one in reversed(family[1:]):
        at -= one["duration_s"]
        starts.insert(0, at)
    edges, n = [piece["start"], *starts, piece["end"]], [i["id"] for i in family].index(clip["id"])
    return edges[n], edges[n + 1]


def _cheaper(run):
    """Do the mouths go the cheaper road (R-LIP-5)?"""
    model = reference_planner.video_model(run)
    road = ladder._road(run, {"request": {"model": model}})
    return road == "lower-cost" or road == "own-plan" and not (
        ladder._row(ladder._catalogs(), "video", model) or {}).get("max_reference_audios")


def _lines(run, clip, plan, shown):
    """Every line somebody in the pictures sings or speaks in this clip."""
    prompt, piece = reference_planner._prompt(run, clip), plan["pieces"][_number(run, clip) - 1]
    people = [p["name"] for p in story.parse(story._item_text(run.items.get(story.BIBLE) or {}))["characters"]]
    _, *beats = clips.WHEN.split(clips.CAMERA.split(story._item_text(prompt) or "")[0])
    close = [(float(a), float(b)) for a, b, text in zip(beats[::3], beats[1::3], beats[2::3])
             if CLOSE.search(re.sub(r'"[^"]*"', "", text))]           # not in the words that are sung
    close += [(line["start"] - piece["start"], line["end"] - piece["start"])
              for line in piece["lines"] if line.get("close_up")]
    begins, found = piece["start"], []
    for line in clips.heard(run, piece, plan["length_s"], people, prompt.get("legend") or ""):
        middle = (line["start"] + line["end"]) / 2
        if not shown[0] <= begins + middle < shown[1]:
            continue
        if people and line["who"] not in people:       # a voice from nowhere has no mouth to look at
            run.log("lipsync", item=clip["id"], not_in_the_pictures=line["who"], text=line["text"])
            continue
        found.append({"name": line["who"], "says": line["says"], "how": line["how"],
                      "start_s": round(max(0, begins + line["start"] - shown[0]), 3),
                      "end_s": round(min(shown[1], begins + line["end"]) - shown[0], 3),
                      "close_up": any(a <= middle < b for a, b in close)})
    return found


# ── the repairs of a clip ───────────────────────────────────────────────────

def _repairs(run, clip):
    return [i for i in list(run.items.values()) if i["kind"] == "repair" and i.get("clip") == clip["id"]
            and not i.get("unused")]


def _over(item, **facts):
    """This item as a finished one that made nothing, for an "add" line as in timings.py."""
    return dict(item, status="done", counted=False, **facts)


def _planned(run, clip):
    return [n for n, line in enumerate(clip["lines"], 1) if line["close_up"]] if _cheaper(run) else []


def _settle(run, clip, wanted):
    """Exactly these lines (numbers, as eyes.py counts them) have a repair: more, fewer, or again."""
    rows = []
    for number in wanted:
        name, line = "repair-%s-%02d" % (clip["id"], number), clip["lines"][number - 1]
        what = {"line": number, "name": line["name"], "start_s": line["start_s"], "end_s": line["end_s"]}
        seen = next((bad for bad in clip.get("mouths_failed") or () if bad["line"] == number), {})
        if name not in run.items:
            rows.append({"id": name, "kind": "repair", "counted": True, "waits_for": [clip["id"]],
                         "clip": clip["id"], "mouth_line": dict(what, **seen), "note":
                         "Lip sync: %s line %d (%s)" % (clip.get("note") or clip["id"], number, line["name"])})
        elif run.items[name].get("unused"):        # put away before the clip was made again
            rows.append({"id": name, "kind": "repair", "counted": True, "waits_for": [clip["id"]],
                         "clip": clip["id"], "mouth_line": dict(what, **seen), "note":
                         "Lip sync: %s line %d (%s)" % (clip.get("note") or clip["id"], number, line["name"])})
    rows += [_over(i, unused=True) for i in _repairs(run, clip) if i["mouth_line"]["line"] not in wanted]
    if rows:
        run._write([{"event": "add", "items": rows}])


def _again(run, clip, bad):
    """R-LIP-4: this clip had more than half its lines fail, so it is made once more with other words.
    The new clip goes on the ladder at its reworded-prompt step, so ladder.py and the writers do that
    work. One write, so a kill leaves no half of it."""
    why = "look failed: the mouths do not follow the voice: " + ", ".join(
        "%s at %g-%g s" % (one["name"], one["start_s"], one["end_s"]) for one in bad)
    number, piece = 2 if clip.get("remade_for") else 1, "clip-%02d%s" % (
        _number(run, clip), planner.WIDE if planner.wide(clip) else "")
    name = "%s-remake-%d" % (piece, number)
    while name in run.items:
        number += 1
        name = "%s-remake-%d" % (piece, number)
    look = "check-" + name
    fresh = {"id": name, "kind": "clip", "counted": True, "note": clip.get("note") or name,
             "waits_for": list(clip["waits_for"]), "request": copy.deepcopy(clip["request"]),
             "reference_pictures": copy.deepcopy(clip.get("reference_pictures") or []),
             "legend": clip.get("legend"), "take_of": _take(clip), "remade_for": clip["id"],
             "mouth_remade": True, "status": "retry", "error": why, "send_again_at": None,
             "ladder": {"step": 1, "same": ladder.SAME_AGAIN}}
    join = run.items.get("join") or {}
    waits = [name if w == clip["id"] else w for w in join.get("waits_for") or ()]
    rows = [{"event": "add", "items": [fresh, {"id": look, "kind": "check", "counted": True,
                                                "note": "A look at: " + fresh["note"],
                                                "waits_for": [name], "checks": name}] + [
        _over(i, unused=True) for i in _repairs(run, clip)]},
        {"event": "note", "item": clip["id"], "retired": True, "counted": False, "inserts": [],
         "error": why}]
    if waits and waits != join.get("waits_for"):
        rows.append({"event": "note", "item": "join", "waits_for": waits})
    rows.append({"event": "lipsync", "item": clip["id"], "action": "remake", "made": name,
                 "why": why})
    run._write(rows)


def _verdict(run, clip):
    """Take in what the eyes said about this take: True once that is on the clip."""
    look = next((i for i in list(run.items.values()) if i.get("checks") == clip["id"]), None)
    if clip["status"] not in timings.HERE or look and look["status"] not in timings.HERE:
        return False
    if clip.get("mouths_in") != clip["file"]:
        bad = ((look or {}).get("look") or {}).get("mouth")
        run.note(clip["id"], mouths_in=clip["file"], landed_at=clip["since"], mouths_failed=bad,
                 mouth_lines_passed=None if bad is None else len(clip["lines"]) - len(bad))
    return True


def _choose(run, takes):
    """Every take of one piece is looked at: the take with more lines passed is kept (the first to
    land on a tie), and only its failed lines are repaired."""
    if len({_take(clip) for clip in takes}) > 1:
        by_take = {}
        for clip in takes:
            by_take.setdefault(_take(clip), []).append(clip)
        remade = [clip for clip in takes if clip.get("remade_for")]
        takes = by_take[_take(remade[0])] if remade else min(by_take.values(), key=lambda take: (
            -sum(clip.get("mouth_lines_passed") or 0 for clip in take),
            max(clip["landed_at"] or 0 for clip in take)))
    kept, kept_ids = takes, [clip["id"] for clip in takes]
    for clip in kept:
        planned = _planned(run, clip)
        bad = [one for one in clip.get("mouths_failed") or () if one["line"] not in planned]
        if 2 * len(bad) > len(clip["lines"]) - len(planned) and not clip.get("mouth_remade"):
            _again(run, clip, bad)
        else:
            _settle(run, clip, planned + [one["line"] for one in bad])
    return kept


# ── one OmniHuman job (R-LIP-3) ─────────────────────────────────────────────

def _part(run, item):
    """(from, to) of what this repair shows, in seconds of its clip: the line, or the half of it that
    is left after the ladder cut it in two."""
    line = item["mouth_line"]
    if item.get("split_of"):
        return line["start_s"] + run.items[item["split_of"]]["duration_s"], line["end_s"]
    return line["start_s"], min(line["end_s"], line["start_s"] + item.get("duration_s", math.inf))


def _frames(run, clip, plan, item):
    """(the frame of the film where this repair starts, how many it has)."""
    starts, (a, b) = _shown(run, clip, plan)[0], _part(run, item)
    return _frame(starts + a), max(1, _frame(starts + b) - _frame(starts + a))


def _pictures(run, clip, item, folder):
    """The pictures this person can be sent as, the first one first: a still of the line, and the face
    picture. The eyes saw that mouth move, or it is a planned close-up: then the person is there to be
    seen. When they did not, somebody else may be singing, and then only the face picture is sure."""
    a, b = _part(run, item)
    face = next((run.items[reference_planner._now(run, i["id"])]["file"] for i in list(run.items.values())
                 if i.get("shot") == "face" and i.get("who") == [item["mouth_line"]["name"]]
                 and not i.get("remakes")), None)

    def still():
        file = folder / "still.jpg"
        join._ffmpeg(["-ss", "%.3f" % ((a + b) / 2), "-i", str(eyes._path(run, clip)), "-frames:v", "1",
                      "-q:v", "2", "-update", "1", str(file)], eyes.TOOL_TIMEOUT_S, lambda pid: None)
        return file

    sure = item["mouth_line"].get("moving") is not False and (item.get("ladder") or {}).get("step") not in (2, 3)
    return ([still] if sure else []) + [lambda: face] + ([] if sure else [still])


def _prepare(run, clip, plan, item):
    """Put the request on a repair, or mend the one the ladder has changed: it knows no `image_urls`,
    and a half of a line needs a sound of its own."""
    first, count = _frames(run, clip, plan, item)
    made_of = [(item.get("ladder") or {}).get("step") in (2, 3), first, count]
    if item.get("request") and item.get("made_of") == made_of and "image_url" not in item["request"]["input"]:
        return False
    maker = _maker()
    if maker is None:
        _leave(run, item, "no model list knows the lip sync maker")
        return True
    folder, line = run.folder / "made" / item["id"], clip["lines"][item["mouth_line"]["line"] - 1]
    folder.mkdir(parents=True, exist_ok=True)
    picture = next((str(file) for file in (make() for make in _pictures(run, clip, item, folder))
                    if file and _takes(maker, file)), None)
    if picture is None:
        _leave(run, item, "no picture of %s that the lip sync maker takes" % line["name"])
        return True
    sounds, long = run.folder / song.SOUND, max(maker["seconds"][0], count / join.FPS)
    sound = cut_plan.cut_sound(         # from the frame it is shown on; what comes after the line pads it
        sounds / ("voice-track.wav" if run.order.get("video") == "tv" else "voice.wav"),
        folder / ("line-%d-%d.wav" % (first, count)), first / join.FPS, first / join.FPS + long, fill=True)
    asks = {"image_urls": [{"file": picture}], "audio_url": {"file": str(sound)},
            "prompt": textwrap.shorten(SAYS % (line["says"], ", " + line["how"] if line["how"] else ""),
                                       maker["prompt"], placeholder="")}
    if "enable_watermark" in maker["fields"]:
        asks["enable_watermark"] = False
    begins, (a, b), rate = _shown(run, clip, plan)[0], _part(run, item), ladder._credits_usd()
    times = [w for w in (timings._json(sounds / "words.json") or {}).get("words") or ()
             if begins + a <= (w["start"] + w["end"]) / 2 < begins + b]
    run.note(item["id"], request={"model": maker["model"], "input": asks}, made_of=made_of, error=None,
             price_usd=round(maker["price"] * math.ceil(long) * rate, 6) if maker["price"] and rate else None,
             start_s=round(first / join.FPS, 3), length_s=round(count / join.FPS, 3), duration_s=b - a,
             gaps=[round((w["end"] + after["start"]) / 2 - begins - a, 3) for w, after in zip(times, times[1:])])
    return True


def _leave(run, item, why):
    """The first video stays for this line; the operator can read why."""
    run.log("lipsync", item=item["id"], left_out=why)
    run._write([{"event": "add", "items": [_over(item, operator_note=why)]}])


# ── the lines go into the clip ──────────────────────────────────────────────

def _stream(n, frames, size, more):
    """FFmpeg's filter that makes input n so many frames of this size, as join.py makes a clip.
    settb+setpts=N puts every frame on its frame number, from 0."""
    return "[%d:v:0]fps=%d:start_time=0,tpad=stop_mode=clone:stop=%d,trim=end_frame=%d,%s,format=%s,settb=1/%d,setpts=N%s" % (
        n, join.FPS, frames, frames, join.cover_crop_filter(*size), join.PIXELS, join.FPS, more)


def _insert(run, name, plan):
    """A copy of this clip with its repairs in it, on the thread the meter gives. The clip itself is
    never written to, and join.py needs no change: it still gets one file for the clip. The note
    `inserts` gives each line's start and length in the film, for join.py to read where it adds
    inserts of its own. shortcut: what OmniHuman sent back is not looked at (see the top of the file)."""
    clip = run.items[name]
    source, starts = eyes._path(run, clip), [_frame(s) for s in _shown(run, clip, plan)]
    try:
        there = [i for i in _repairs(run, clip) if i["file"] and _readable(run, i)]
        rows, line = [], {"event": "note", "item": name, "inserts": [], "error": None}
        if there:
            seen, target = eyes._probe(source), run.folder / "made" / name / "with-lines.mp4"
            size = seen["width"] - seen["width"] % 2, seen["height"] - seen["height"] % 2
            spots = [_frames(run, clip, plan, i) for i in there]
            frames = max(1, _frame(_shown(run, clip, plan)[1]) - starts[0])
            # Segments by frame number only: trim counts frames (start_frame to end_frame, the
            # first frame not kept) and concat takes its segments in the order they are given, as
            # join.py already joins clips that way. No filter here matches two inputs up by their
            # timestamps, so an older FFmpeg's timebase cannot move a repair onto another frame.
            # Each segment is (input, first frame of that input, first frame after it, frames the
            # _stream for that input makes: the clip's whole length, or a repair padded or cut to
            # the length of its line).
            segments, cursor = [], 0
            placed = sorted(enumerate([(first - starts[0], count) for first, count in spots], 1),
                            key=lambda one: one[1][0])
            for n, (first, count) in placed:
                at = max(first, cursor)
                if at >= frames or first + count <= cursor:
                    continue
                if at > cursor:
                    segments.append((0, cursor, at, frames))
                shown = min(first + count, frames) - at
                segments.append((n, at - first, at - first + shown, count))
                cursor = at + shown
            if cursor < frames:
                segments.append((0, cursor, frames, frames))
            graph, bases = [], [k for k, seg in enumerate(segments) if seg[0] == 0]
            if bases:
                graph.append(_stream(0, frames, size, "[base]"))
                if len(bases) > 1:
                    graph.append("[base]split=%d%s" % (len(bases), "".join("[b%d]" % k for k in bases)))
            made = set()
            for k, (n, src_first, src_last, count) in enumerate(segments):
                if n and n not in made:
                    graph.append(_stream(n, count, size, "[r%d]" % n))
                    made.add(n)
                head = "[b%d]" % k if n == 0 and len(bases) > 1 else "[base]" if n == 0 else "[r%d]" % n
                graph.append("%strim=start_frame=%d:end_frame=%d,setpts=N[s%d]" % (
                    head, src_first, src_last, k))
            joined = "[s0]"
            if len(segments) > 1:
                joined = "[v%d]" % len(there)
                graph.append("%sconcat=n=%d:v=1:a=0%s" % (
                    "".join("[s%d]" % k for k in range(len(segments))), len(segments), joined))
            files = [source] + [eyes._path(run, i) for i in there]
            target.parent.mkdir(parents=True, exist_ok=True)
            join._made(target, frames, files, [
                *(word for file in files for word in ("-i", str(file))), "-filter_complex", ";".join(graph),
                "-map", joined, "-an", *KEEP, "-r", str(join.FPS), "-frames:v", str(frames)],
                meter.METER.program)
            line["inserts"] = [{"repair": i["id"], "start_s": round(first / join.FPS, 3),
                                "length_s": round(count / join.FPS, 3)} for i, (first, count) in zip(there, spots)]
            rows = [{"event": "note", "item": name, "file": str(target), "first_file": clip["file"]}]
        run._write([line] + rows)
    except Exception as why:                       # noqa: BLE001 - tried again after a rest
        tries = clip.get("insert_tries", 0) + 1
        run.note(name, insert_tries=tries, error=repr(why), again_at=run.clock() + ledger.REST_S,
                 **({} if tries < eyes.UNREADABLE_TRIES else {
                     "inserts": [], "operator_note": "the lip sync repairs could not be put into this clip"}))


def _readable(run, item):
    try:
        if eyes._probe(eyes._path(run, item))["width"]:
            return True
    except ValueError:
        pass
    run.log("lipsync", item=item["id"], left_out="what the lip sync maker sent is no video")
    return False


# ── the engine's turn ───────────────────────────────────────────────────────

def _silent(run, clip):
    """R-LIP-1, the last look before a clip with lines goes out: one sound, and the prompt names it.
    Without the sound the request is taken away and its builder makes it anew; a prompt the ladder had
    written again gets its sound line back."""
    asks = clip["request"].get("input") or {}
    sounds, words = asks.get("reference_audio_urls") or [], asks.get("prompt") or ""
    if len(sounds) == 1 and "Audio1" in words or clip.get("lip_sync") == "close-ups" or not (
            ladder._row(ladder._catalogs(), "video", asks.get("model") or clip["request"].get("model"))
            or {}).get("max_reference_audios"):
        return
    if len(sounds) != 1:
        run.note(clip["id"], request=None, error="a piece with lines goes out with one sound: made anew")
    else:
        run.note(clip["id"], request=dict(clip["request"], input=dict(asks, prompt=words + "\n" + clips.VOICE)))


def _settled(clip):
    if clip.get("retired"):
        return True
    if clip["status"] != "done" or clip.get("lines") is None:
        return False
    return not clip["file"] or not clip["lines"] or clip.get("inserts") is not None


def _turn(run, takes, plan):
    """The next step for one piece that is not settled."""
    for clip in takes:
        if clip["status"] in ("todo", "ready") and clip.get("reference_pictures") is not None and (
                reference_planner._prompt(run, clip).get("status") == "done"):
            shown = list(_shown(run, clip, plan))
            if clip.get("shown") != shown:         # new, or the ladder has cut it
                run.note(clip["id"], shown=shown, lines=_lines(run, clip, plan, shown))
                _settle(run, clip, _planned(run, clip))
            if not clip["lines"] and clip.get("inserts") is None:
                run.note(clip["id"], inserts=[])
            if clip["lines"] and clip.get("request"):
                _silent(run, clip)
    takes = [clip for clip in takes if clip.get("lines")]
    if not takes or not all([_verdict(run, clip) for clip in takes]):
        return
    kept = _choose(run, takes)
    kept_ids = [clip["id"] for clip in kept]
    for clip in takes:
        if clip["id"] not in kept_ids:
            _settle(run, clip, [])
        if clip["status"] != "done" or clip.get("inserts") is not None:
            continue
        mine = _repairs(run, clip)
        for item in mine:
            if (item.get("ladder") or {}).get("stopped") and item["status"] == "retry":
                _leave(run, item, item["operator_note"])       # the ladder has no more steps for it
            elif item["status"] == "ready" and run.clock() >= (item.get("again_at") or 0):
                try:
                    if _prepare(run, clip, plan, item):
                        return                     # FFmpeg ran: the others have their turn next beat
                except Exception as why:           # noqa: BLE001 - a mouth never stops a run
                    tries = item.get("make_tries", 0) + 1
                    run.note(item["id"], make_tries=tries, error=repr(why),
                             again_at=run.clock() + ledger.REST_S)
                    if tries >= eyes.UNREADABLE_TRIES:
                        _leave(run, run.items[item["id"]], "the lip sync job could not be put together")
        if all(run.items[i["id"]]["status"] == "done" for i in mine):
            if clip["id"] not in kept_ids or not any(i["file"] for i in mine):
                run.note(clip["id"], inserts=[])
            elif run.clock() >= (clip.get("again_at") or 0) and meter.METER.room(run, meter.JOIN, 1):
                meter.METER.start(run, meter.JOIN, _insert, run, clip["id"], plan, program=True)


def work(run):
    """The engine's turn (ledger.py). It comes after the eyes' and the ladder's, and before the sender's
    and the video makers'. The join is held from the moment there is a cut plan, so a kill at any moment
    can not let it start on a mouth that is not settled."""
    everything = list(run.items.values())
    open_ones = [i for i in everything if i["kind"] == "clip" and not _settled(i)]
    plan = timings._json(run.folder / cut_plan.PLAN_FILE) if open_ones else None
    if plan:
        pieces = {}
        for clip in everything:                    # every take of every piece, in its shape, that is not settled
            if clip["kind"] == "clip" and not clip.get("retired") and (
                    reference_planner._prompt(run, clip).get("id")) and (
                    not _settled(clip) or clip.get("lines")):
                pieces.setdefault((reference_planner._prompt(run, clip)["id"], planner.wide(clip)), []).append(clip)
        for takes in pieces.values():
            if any(not _settled(clip) for clip in takes):
                _turn(run, [run.items[clip["id"]] for clip in takes], plan)
    film = run.items.get("join")
    if film and film["status"] == "todo" and (plan or HOLD in film["waits_for"]):
        made = [run.items[name] for name in film["waits_for"] if run.items.get(name, {}).get("kind") == "clip"]
        hold = not all(_settled(clip) for clip in made)
        if hold != (HOLD in film["waits_for"]):
            run.note("join", waits_for=[w for w in film["waits_for"] if w != HOLD] + [HOLD] * hold)
            if not hold:
                run.log("lipsync", lines=sum(len(clip.get("lines") or ()) for clip in made),
                        repaired=sum(len(clip.get("inserts") or ()) for clip in made))
    return False
