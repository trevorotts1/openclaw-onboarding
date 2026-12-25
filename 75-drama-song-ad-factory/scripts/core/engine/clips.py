"""clips.py - the prompt of every video piece: its pictures, its sound, and who sings or speaks when.

R-CLIP-1  One prompt per piece: the picture legend, the sound line, beats with times from words.json
          that say who "sings" or "speaks" which words, then the camera and the look. 300 to 500
          characters a beat, 2,400 to 4,500 for 6 beats, never over 90 percent of what the model
          list says the video maker takes.
R-CLIP-2  All of them are written at once, each by one writer call and checked by another model
          (writers.py does both).

The brief is templates/clip.md, filled from the cut plan, words.json, the bible and the legend that
reference_planner.py put on the prompt. A song and a TV drama go the same way; a TV line is always
spoken. A song whose words have no times gets the lines of its delivery map spread over it.

What this part puts on the items, and nothing else:
    prompt-clip-NN          brief, min_chars, max_chars. HOLD is in its waits_for until they are there,
                            and again once it is done: a clip the client wants changed gets a copy of
                            it (decisions.py, after this part's turn), which has to wait for its own.
    check-prompt-clip-NN    HOLD in its waits_for until plain code has read the landed prompt. One that
                            lost a line, or says "sings" where the line is spoken, goes back to the
                            writer with the reason, SEND_BACK times at most. After that the prompt is
                            put together here from the same facts, so no run stops on it.
How long one beat is, is asked for and not counted here: only the whole prompt is held to its range.
Rewriting until a small count fits is what made prompts slow.
"""
from __future__ import annotations

import math
import re
import textwrap
from pathlib import Path

from . import ladder, pictures, reference_planner, song, story, timings, tv_drama, writers

TEMPLATE = Path(__file__).resolve().parent / "templates" / "clip.md"
CLIP, CUTS, HOLD = reference_planner.CLIP, reference_planner.CUTS, "clip-words"

#: R-CLIP-1's start values, all of them. A prompt of 6 beats is CHARS long; one beat more or less
#: changes that by BEAT_CHARS.
BEAT_S, BEATS = 7.5, 6                                     # 45 seconds are 6 beats
BEAT_CHARS, CHARS = (300, 500), (2400, writers.CLIP_CHARS)
SHARE = 0.9                                                # of the longest prompt the maker takes
H3_LEAST = 1500                                            # R-VID-5: the cheaper road's own minimum
SEND_BACK = writers.REWRITES

VOICE = "Audio1 is the voice for this clip."
MUSIC = "Audio1 is the music. Nobody sings or speaks."     # R-VID-2: a piece with no voice in it
SAYS = {"sung": "sings", "spoken": "speaks"}
WHEN = re.compile(r"(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)\s*s(?:ec|econds)?\W{0,3}?:")
CAMERA = re.compile(r"(?i)\bcamera and look\W{0,3}?:")


# ── what is heard in a piece ────────────────────────────────────────────────

def _spread(run, length):
    """The lines of the delivery map laid over the whole song, each for its share of the seconds its
    part was planned to take."""
    try:
        parts = song._parts_of(song.load_map(run.folder))
    except (OSError, ValueError):
        return []
    rows, at, lines = [], 0.0, []
    for part in parts:
        texts = [text for text in song._part_lines(part) if text.split()]
        count = sum(len(text.split()) for text in texts)
        rows += [(part, text, (part.get("planned_seconds") or count) * len(text.split()) / count)
                 for text in texts]
    for part, text, share in rows:
        end = at + length * share / sum(row[2] for row in rows)
        lines.append({"text": text, "delivery": part.get("delivery"), "speaker": part.get("speaker"),
                      "start": at, "end": end, "words": tv_drama.spread_words(text, at, end)})
        at = end
    return lines


def heard(run, piece, length, people, legend=""):
    """Every line sung or spoken in this piece: who, says ("sings" or "speaks"), text, how, start and
    end, in seconds from the start of the piece. Where a cut goes through a line, only the words that
    are in this piece. A song line that names nobody is the first person who is in the pictures."""
    tv = run.order.get("video") == "tv"
    timed = timings._json(run.folder / song.SOUND / "words.json") or {}
    lead = next((name for name in people if reference_planner._in(name, legend)),
                people[0] if people else "The singer")
    found = []
    for line in timed.get("lines") or ([] if tv else _spread(run, length)):
        every = line.get("words") or [dict(line, word=line["text"])]
        words = [w for w in every if piece["start"] <= (w["start"] + w["end"]) / 2 < piece["end"]]
        if words:
            who = line.get("speaker") or lead
            found.append({
                "who": next((name for name in people if name.upper() == who.upper()), who),
                "says": SAYS.get(line.get("delivery"), "speaks" if tv else "sings"),
                "text": line["text"] if len(words) == len(every) else " ".join(
                    w["word"] for w in words),
                "how": line.get("feeling"),
                "start": max(piece["start"], words[0]["start"]) - piece["start"],
                "end": min(piece["end"], words[-1]["end"]) - piece["start"]})
    return found


def beats(lines, length):
    """The piece as [(from, to, [its lines])], about BEAT_S each. None changes inside a line."""
    count, edges = max(1, round(length / BEAT_S)), [0.0]
    for n in range(1, count):
        at = n * length / count
        for line in lines:
            if line["start"] < at < line["end"]:
                at = line["start"] if at - line["start"] < line["end"] - at else line["end"]
        if min(at - edges[-1], length - at) >= BEAT_S / 3:         # else too short to see anything
            edges.append(round(at, 1))
    edges.append(math.floor(round(length * 10, 6)) / 10)           # never past the end of the piece
    found = [(start, end, []) for start, end in zip(edges, edges[1:])]
    for line in lines:
        middle = (line["start"] + line["end"]) / 2
        next(beat for beat in reversed(found) if beat[0] <= middle)[2].append(line)
    return found


def _said(line):
    return '%s %s "%s"%s.' % (line["who"], line["says"], line["text"].replace('"', "'"),
                              ", " + line["how"] if line["how"] else "")


def _beat(start, end, lines, more=""):
    said = " ".join(map(_said, lines)) or "Nobody sings or speaks."
    return "%g-%g s: %s" % (start, end, (said + " " + more).strip())


# ── one prompt: its facts, its brief, and a look at it ──────────────────────

def room(count, legend, model, row):
    """(the least, the most) characters of a prompt with this many beats. A legend with very many
    pictures in it takes no room from the beats."""
    least, most = (whole + (count - BEATS) * one for whole, one in zip(CHARS, BEAT_CHARS))
    if model == ladder.VIDEO_OTHER:
        least = max(least, H3_LEAST)
    most = max(most, len(legend) + least)
    longest = row.get("owner_prompt_cap_chars") or row.get("vendor_hard_cap_chars")
    if longest:                                                    # None: its page gives no number
        most = min(most, int(SHARE * longest))
    return min(least, most), most


def _story(bible, start, end, length):
    """The beats of the story that are told from one second to another, all being equally long."""
    count = len(bible["story"])
    return " ".join(bible["story"][int(start / length * count):math.ceil(end / length * count)])


def facts(run, prompt):
    """Everything the prompt of one piece has to hold."""
    number, cuts = int(re.search(r"\d+", prompt["id"])[0]), timings._json(run.items[CUTS]["file"])
    piece, length = cuts["pieces"][number - 1], cuts["length_s"]
    clip = next(i for i in list(run.items.values())
                if i["kind"] == "clip" and prompt["id"] in i["waits_for"])
    bible = story.parse(story._item_text(run.items[story.BIBLE]))
    model, legend = reference_planner.video_model(run), prompt["legend"]
    row = ladder._row(ladder._catalogs(), "video", model) or {}
    people = [person["name"] for person in bible["characters"]]
    lines = heard(run, piece, length, people, legend)
    found = beats(lines, piece["length_s"])
    least, most = room(len(found), legend, model, row)
    return {"number": number, "piece": piece, "length_s": length, "bible": bible, "legend": legend,
            "pictures": clip["reference_pictures"], "beats": found, "least": least, "most": most,
            # a maker that takes no sound is not told about one
            "sound": (VOICE if lines else MUSIC) if row.get("max_reference_audios") else ""}


def _scenes(run, piece):
    """What the script of a TV drama calls the scenes in this piece, in order."""
    spoken = (timings._json(run.folder / song.SOUND / "voicing.json") or {}).get("lines") or []
    heading = {line["line"]: line.get("heading") for line in spoken}
    return "; ".join(dict.fromkeys(filter(None, (
        heading.get(line.get("line")) for line in piece.get("lines") or ()))))


def brief(run, prompt, given):
    """The writer's brief: the template, filled."""
    piece, bible = given["piece"], given["bible"]
    scenes, told = _scenes(run, piece), _story(bible, piece["start"], piece["end"], given["length_s"])
    changes = [one["change_words"] for one in pictures._chain(run, prompt)[::-1]
               if one.get("change_words")]
    fill = dict(
        given, seconds="%g" % round(piece["length_s"], 1), look=bible["look"],
        beats="\n".join(_beat(*beat) for beat in given["beats"]),
        beat_least=BEAT_CHARS[0], beat_most=BEAT_CHARS[1],
        moment=" ".join(filter(None, (told and "About here in the story: " + told,
                                      scenes and "The script calls it: %s." % scenes))),
        change=changes and "The client asked for this change, do it: " + " Then: ".join(changes) or "")
    if given["legend"]:
        fill["legend"] = ("Begin with this line, word for word. It says who and what the pictures "
                          "show; use its names, and its Image numbers, in the beats:\n" + given["legend"])
    if given["sound"]:
        fill["sound"] = "Then this line, word for word:\n" + given["sound"]
    text = TEMPLATE.read_text(encoding="utf-8").format(**fill)
    return "\n".join(line for line in text.splitlines() if line.strip())


def _plain(text):
    return " %s " % re.sub(r"[\W_]+", " ", str(text).lower()).strip()


def _missing(text, lines):
    """The lines that this beat does not have, by the right person and with the right word."""
    text, at, says, missing = _plain(text), 0, None, []
    for line in lines:
        words = _plain(line["text"])
        to = text.find(words, at)
        if to >= 0:
            says = (re.findall(r"\b(?:sings|speaks)\b", text[at:to]) or [says])[-1]
            at = to + len(words) - 1
        if to < 0 or says != line["says"] or _plain(line["who"]) not in text:
            missing.append(line)
    return missing


def problems(words, given):
    """Every way a written prompt breaks R-CLIP-1 ([] = none). Its length is writers.py's check."""
    head, *rest = WHEN.split(CAMERA.split(words)[0])
    said = {(float(a), float(b)): text for a, b, text in zip(rest[::3], rest[1::3], rest[2::3])}
    bad = reference_planner.legend_problems(words, given["pictures"])
    if given["sound"] and _plain(given["sound"]) not in _plain(head):
        bad.append("this line is not there: " + given["sound"])
    for start, end, lines in given["beats"]:
        text = said.pop((start, end), None)
        if text is None:
            bad.append("the beat %g-%g s is not there" % (start, end))
        else:
            bad += ["the beat %g-%g s does not have this: %s" % (start, end, _said(line))
                    for line in _missing(text, lines)]
    bad += ["%g-%g s is not one of the beats" % when for when in said]
    if not CAMERA.search(words):
        bad.append("the last line, Camera and look:, is not there")
    return bad


def own_words(given):
    """The same prompt with no writer: every line at its time, and what the bible says beside it."""
    bible, look = given["bible"], "Camera and look: " + given["bible"]["look"]
    named = [one["name"] for kind in ("characters", "places", "props", "product")
             for one in bible[kind]]
    seen = " ".join((pictures._facts(bible, [name for name in named if reference_planner._in(
        name, given["legend"])] or named[:1], True)).split())
    head = [line for line in (given["legend"], given["sound"]) if line]
    wide = min(BEAT_CHARS[1], (given["most"] - sum(map(len, head + [look]))) // len(given["beats"]) - 4)
    rows = []
    for start, end, lines in given["beats"]:
        begins = given["piece"]["start"]
        bare = _beat(start, end, lines)
        rows.append(_beat(start, end, lines, textwrap.shorten(
            _story(bible, begins + start, begins + end, given["length_s"]) + " " + seen,
            max(1, wide - len(bare)), placeholder="")))
    return "\n".join(head + rows + [look])


# ── the engine's turn ───────────────────────────────────────────────────────

def _without(item):
    return [name for name in item["waits_for"] if name != HOLD]


def _look_at(run, prompt, look):
    """Plain code reads a prompt that landed: on to the next step, or back to the writer."""
    given = facts(run, prompt)
    bad, tries = problems(story._item_text(prompt) or "", given), prompt.get("sent_back") or 0
    if bad and tries < SEND_BACK:
        run.move(prompt["id"], "check_failed", "retry", sent_back=tries + 1, error="; ".join(bad),
                 brief="%s\nThe last try was not right: %s" % (brief(run, prompt, given),
                                                             "; ".join(bad)))
        return
    if bad:
        run.log("clips", item=prompt["id"], action="own words", problems=bad)
        run.note(prompt["id"], own_words=True,
                 file=writers._save(run, prompt["id"], own_words(given)))
    if tries:
        run.note(prompt["id"], error=None)
    run.note(look["id"], waits_for=_without(look))


def work(run):
    """The engine's turn (ledger.py). Everything here is quick; the writing is writers.py's."""
    if reference_planner.PLAN not in run.items:
        return False
    bible = None
    for prompt in [i for i in list(run.items.values()) if i["id"].startswith(CLIP)]:
        look = next((i for i in list(run.items.values()) if i.get("checks") == prompt["id"]), None)
        if prompt["status"] == "todo" and (HOLD in prompt["waits_for"] or not prompt.get("brief")):
            bible = bible or story._item_text(run.items.get(story.BIBLE) or {})
            if prompt.get("legend") is None:               # the engine died before it was put here too
                known = next((i["legend"] for i in list(run.items.values()) if i["kind"] == "clip"
                              and prompt["id"] in i["waits_for"] and i.get("legend") is not None), None)
                if known is not None:
                    run.note(prompt["id"], legend=known)
            if HOLD not in prompt["waits_for"]:            # the writers' turn comes after this one
                run.note(prompt["id"], waits_for=prompt["waits_for"] + [HOLD])
            elif bible and prompt.get("legend") is not None:       # the pictures of the piece are known
                given = facts(run, prompt)
                if look:
                    run.note(look["id"], waits_for=_without(look) + [HOLD])
                run.note(prompt["id"], brief=brief(run, prompt, given), min_chars=given["least"],
                         max_chars=given["most"], waits_for=_without(prompt))
        elif prompt["status"] == "landed" and look and HOLD in look["waits_for"]:
            _look_at(run, prompt, look)
        elif prompt["status"] == "done" and HOLD not in prompt["waits_for"]:
            # for the copy; not before it is done, or a prompt that went back could not start again
            run.note(prompt["id"], waits_for=prompt["waits_for"] + [HOLD])
    return False
