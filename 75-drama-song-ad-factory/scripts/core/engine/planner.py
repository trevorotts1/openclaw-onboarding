"""planner.py - the whole item list of an order, written before anything is sent.

    plan(run_dir, order)      writes the ledger and STATE.json and puts the run on the open list

`order` is a plain dict. The numbers that belong to a model come in with it, read from the model
list by the caller; none is written here:
    video              "music" (a song tells the story) or "tv" (people talk)
    length_s           how long the video is
    longest_clip_s     the longest clip the video model makes
    takes_per_clip     tries at every piece (Ultra makes 2)
    shape              the answer to question 11. "both" is two finished videos, a tall and a wide one
    takes_per_request  songs one song request brings back (music only)
    characters, places, products    how many of each the story starts with
    see                what the client asked to see first: any of "script", "sound", "pictures"
    music              False for a TV drama with no music
    episode_after      the next episode only: the name of the run folder of the episode before, which
                       is its order id (R-SER-1)
Anything else in it is kept in the ledger as it is.

The list is the floor. The parts that learn more later add to it with Ledger.add() and
Ledger.note(waits_for=...): extra pictures, a TV drama's voice lines, an extra piece, a repair.

Both shapes share the words, the pictures, the sound and the cut plan; only the clips are made twice. The
wide clip of a piece is `clip-01-wide`, and everything that is made of it keeps that name in front
(clip-01-wide-2, -take-2, -remake-1), so wide() knows it. `join` waits for the clips of both shapes, since
that one list is what the cut plan, the ladder and the mouths keep right, and `join-wide` waits for `join`.
In the ledger takes_per_clip counts the clips of both shapes, as the price of the clips is worked out from it
(timings.py, reference_planner.py), and SETS says how many shapes that is.

`waits_for` names items, or a question to the client that must be answered first: "script-ok",
"song-choice", "sound-ok", "pictures-ok". A look also names the item it `checks`. Items that are
free and take seconds (looks at words, the cut plan, the sound pieces, the join) are marked
`counted: false`: they are in the list and not in the "15 of 44 parts done" the client reads.

R-SER-1, the next episode. plan() copies the picture library and the voices of the run before into
the new run folder and puts what else is kept in `order["kept"]`:
    pictures           the library: {"id", "shot", "who", "label", "file"}, the ids stay the same
    bible              the bible without its story: the people, the places, the things, the look
    story              what happened in the episode before
The kept pictures are in the list and done, so nothing about them is ever sent. Everything else is
this episode's own: the order comes in whole, and nothing of the old order goes over, so an old
spending limit never counts here. The run before is only read. work(run) puts the new story in front
of the kept bible, and lists pictures only for people, places and things the library has none of.
"""
from __future__ import annotations

import itertools
import math
import os
import re
import shutil
import time
from pathlib import Path

from . import ledger

SONG_TAKES = 3        # the client picks from three songs
WORD_VERSIONS = 3     # three lyric sheets, or three scripts, at once
KEPT = "kept"         # in the order, and the folder of the copied pictures
WIDE, SETS = "-wide", "clip_sets"                  # in the name of a wide item; in the order of the ledger
HOLD = "episode-page"                              # no item: the look at the bible waits for _bible()
JOINTS, LEAST = 100, 1000                          # characters: what _page() adds; room for a story
# shortcut: a kept page within LEAST of story.BIBLE_CHARS makes the whole page too long for the later
# writers, who then miss its first beats; a series that long needs a page with only who is in the episode.

EPISODE_BRIEF = """This is the next episode of a story. Its people, places, things and look are there
already, on this page. The page stays as it is, do not write it again:
%s

What happened in the episode before:
%s

What the client wants in this episode: %s
It is %g seconds long.

Write the story of this episode, and nothing that is on the page:
## STORY
4 to 8 numbered beats, in the order they happen, one or two sentences each. Write the names of the
page in capitals, exactly as they stand there, and no other word in capitals.
Only when the story can not do without somebody, a place or a thing that is not on the page, write it
after the beats, in the layout of the page: ## CHARACTERS, ## PLACES or ## KEY PROPS, and under it one
### NAME block each."""


def plan(run_dir, order, clock=time.time):
    """Write the run down, or find it already written. Gives back its Ledger."""
    if "quality_card_version" not in order:      # a new run is approved on today's quality card
        order = dict(order, quality_card_version=3)          # ladder.CARD_VERSION, which may not be here
    if order.get("episode_after"):
        order = _next_episode(Path(run_dir).resolve(), order)
    rows = items(order)
    if both(order) and SETS not in order:
        order = dict(order, takes_per_clip=2 * order["takes_per_clip"], **{SETS: 2})
    return ledger.start(run_dir, order, rows, clock)


def both(order):
    """Does the client want a tall and a wide video?"""
    return str(order.get("shape") or "").strip().lower() == "both"


def wide(item):
    """Is this clip or join of the wide video of an order for both shapes?"""
    return WIDE in item.get("id", "")


# ── what goes over from the episode before (R-SER-1) ────────────────────────

def _next_episode(folder, order):
    """The order with what is kept in it. Until the ledger is there only copies were made, so after a
    kill this is simply done again; once it is there no kept file is touched any more.
    The parts are imported here: a clean install of the engine may hold nothing but ledger and this."""
    from . import story, tv_drama                           # noqa: PLC0415
    with ledger._locked(ledger.INDEX + ".lock"):   # two starts at once do not write one file together
        if (folder / ledger.LEDGER).exists():      # planned already: the run before may be gone by now
            return ledger.Ledger(folder).order
        before = ledger.Ledger(folder.parent / str(order["episode_after"]))
        bible = before.items.get(story.BIBLE, {})
        text = story._item_text(bible) if bible.get("status") == "done" else None
        # the name comes from the client's page: it may lead to a run in this folder, and no further
        if before.folder.parent != folder.parent or before.folder == folder or not text:
            raise ValueError("there is no finished episode %r next to this one" % order["episode_after"])
        voices = before.folder / tv_drama.VOICES_FILE
        if voices.is_file():
            _copy(voices, folder / tv_drama.VOICES_FILE)
        return dict(order, kept={
            "pictures": _library(before, folder / KEPT), "story": story.parse(text)["story"],
            "bible": "\n".join(line for head, lines in _parts(text) if head not in (None, "story")
                               for line in lines).strip()})


def _copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target.with_name("." + target.name))
    os.replace(target.with_name("." + target.name), target)


def _library(before, folder):
    """Copy every picture the run before has, as the client saw it last. A scene of the old story says
    nothing about the new one, so it stays behind."""
    from . import reference_planner                         # noqa: PLC0415
    rows = []
    for row in reference_planner._pictures(before):
        there = [i for i in (before.items[reference_planner._now(before, row["id"])],
                             before.items[row["id"]]) if i["status"] == "done" and i["file"]]
        source = there and before.folder / there[0]["file"]
        if source and source.is_file():
            target = folder / (row["id"] + source.suffix)
            _copy(source, target)
            rows.append(dict({k: row[k] for k in ("id", "shot", "who", "label")}, file=str(target)))
            if row["photo"]:
                rows[-1]["photo"] = str(target)    # the client's own picture stays that
    alone = [row["who"] for row in rows]           # people together are made from each one's picture
    return [row for row in rows if all([who] in alone for who in row["who"])]


def _kept(pictures):
    """The items of the kept library. They were paid for in the run before: the price is 0, and the
    request that is not there is said, or timings.py counts what a new picture costs."""
    from . import reference_planner                         # noqa: PLC0415
    for row in pictures:
        for item in reference_planner._listed(row, pictures):
            yield dict(item, status="done", counted=False, **(
                {"price_usd": 0, "request": {"model": None}} if item["kind"] == "picture" else {}))


def items(order):
    """Every item the order will need, each with what it waits for."""
    tv = order["video"] == "tv"
    for name in ("length_s", "longest_clip_s", "takes_per_clip") + (
            () if tv else ("takes_per_request",)):
        if not order.get(name, 0) > 0:
            raise ValueError("the order needs a %s above zero" % name)
    see, rows = order.get("see", ()), []
    shapes, takes = ("", WIDE) if both(order) else ("",), order["takes_per_clip"] // order.get(SETS, 1)

    def add(name, kind, note, waits_for=(), **more):
        rows.append(dict({"counted": True}, **more, id=name, kind=kind, note=note,
                         waits_for=list(waits_for)))
        return name

    def look(name, note, **more):
        add("check-" + name, "check", "A look at: " + note, [name], checks=name, **more)

    def words(name, note, waits_for=()):
        add(name, "text", note, waits_for)
        look(name, note, counted=False)
        return name

    # Story and words
    kept = order.get(KEPT)
    bible = words("bible", "The story, the people, the places and the look")
    if kept:                                       # story.py leaves a bible that has its brief alone
        from . import story                             # noqa: PLC0415
        rows[-2].update(story_brief=True, max_chars=max(
            LEAST, story.BIBLE_CHARS - JOINTS - len(kept["bible"])), brief=EPISODE_BRIEF % (
                kept["bible"], "\n".join(kept["story"]), story._story_brief(order), order["length_s"]))
        rows[-1]["waits_for"].append(HOLD)
    versions = [words("%s-%02d" % ("script" if tv else "lyrics", n),
                      "The %s, version %d" % ("script" if tv else "song words", n), [bible])
                for n in range(1, WORD_VERSIONS + 1)]
    approved = versions + (["script-ok"] if "script" in see else [])
    library = words("reference-plan", "Which pictures the story needs", [bible])

    # Pictures: the face first, then everything made from it
    wanted = []
    if not kept:
        for n in range(1, order["characters"] + 1):
            wanted += [("face-%02d" % n, "The face of person %d" % n, []),
                       ("body-%02d" % n, "Person %d from head to toe" % n, ["face-%02d" % n])]
        wanted += [("place-%02d" % n, "Place %d" % n, []) for n in range(1, order["places"] + 1)]
        wanted += [("product-%02d" % n, "Product %d" % n, [])
                   for n in range(1, order["products"] + 1)]
        wanted += [("style-01", "The colours and light of the whole video", [])]
    for name, note, made_from in wanted:
        prompt = words("prompt-" + name, "The words for the picture: " + note, [library])
        add(name, "picture", note, [prompt] + made_from)
        look(name, note)
    pictures = [name for name, _, _ in wanted]
    if kept:
        rows += _kept(kept["pictures"])
        pictures = [row["id"] for row in kept["pictures"]]

    # Sound
    if tv:
        track = add("voice-track", "cut", "All the spoken lines on one track", approved,
                    counted=False)
        if order.get("music", True):
            score = add("score-01", "sound", "The music under the voices", [track])
            track = add("mix", "cut", "The voices and the music together", [track, score],
                        counted=False)
        chosen, voice = [track] + (["sound-ok"] if "sound" in see else []), []
    else:
        brings = order["takes_per_request"]
        songs = [add("song-%02d" % n, "sound", "Song request %d" % n, approved)
                 for n in range(1, math.ceil(SONG_TAKES / brings) + 1)]
        for n in range(1, SONG_TAKES + 1):
            song = songs[(n - 1) // brings]
            timing = add("timing-%02d" % n, "timing", "Word times for song %d" % n, [song])
            add("check-take-%02d" % n, "check", "Is song %d spoken and sung as planned" % n,
                [timing], checks=song)
        chosen = ["song-choice"]
        voice = [add("voice-split", "split", "The voice alone, from the picked song", chosen)]

    # Video: every piece of the finished sound gets its own clip
    cuts = add("cut-plan", "cut", "Where the video is cut to fit the sound", chosen,
               counted=False)
    clips = []
    for n in range(1, math.ceil(order["length_s"] / order["longest_clip_s"]) + 1):
        note = "Video piece %d" % n
        sound = add("sound-piece-%02d" % n, "cut", "The sound for video piece %d" % n,
                    [cuts] + voice, counted=False)
        prompt = words("prompt-clip-%02d" % n, "The words for video piece %d" % n,
                       [library, cuts])
        for shape, take in itertools.product(shapes, range(1, takes + 1)):
            name = "clip-%02d" % n + shape + ("-take-%d" % take if take > 1 else "")
            said = note + (", wide" if shape else "")
            clips.append(add(name, "clip", said, [prompt] + pictures + [sound] + (
                ["pictures-ok"] if "pictures" in see else [])))
            look(name, said)
    add("join", "join", "The finished video", clips, counted=False)
    if both(order):
        add("join" + WIDE, "join", "The finished video, wide", ["join"], counted=False)
    return rows


# ── the engine's turn, for the next episode only ────────────────────────────

def _parts(text):
    """[(which part of the bible, its lines with the heading in front)], as story.py names the parts.
    What stands before the first heading is of no part: None."""
    from . import story                                     # noqa: PLC0415
    parts = [(None, [])]
    for line in str(text or "").splitlines():
        head = re.match(r"##\s+(.+)", line.replace("**", ""))
        if head:
            parts.append((story.SECTIONS.get(story._key(head[1]), ""), []))
        parts[-1][1].append(line)
    return parts


def _page(page, reply):
    """The bible of this episode: its own beats, the kept page word for word, and after each part of it
    who and what is new. Made from its own result it comes out the same, so a kill does no harm."""
    from . import story                                     # noqa: PLC0415
    told, known = _parts(reply), {
        name.upper() for names in story.names(page).values() for name in names}
    lines = [line.replace("**", "").strip() for head, part in told if head in (None, "story")
             for line in part if line.strip() and not line.lstrip().startswith("#")]
    beats = [line for line in lines if re.match(r"\d+\s*[.)]\s", line)] or lines
    out = ["## STORY"] + ["%d. %s" % (n, re.sub(r"^(?:\d+\s*[.)]|[-*•])\s+", "", beat))
                          for n, beat in enumerate(beats, 1)]
    parts = _parts(page)
    for kind in ("characters", "places", "props"):
        new = []
        for block in re.split(r"(?m)^(?=###\s)", "\n".join(
                line for head, part in told if head == kind for line in part[1:])):
            name = story._clean_name(block.splitlines()[0].lstrip("# ")) if block[:3] == "###" else ""
            if story._value_ok(name) and name.upper() not in known:
                known.add(name.upper())
                new.append(block.strip())
        if new:
            mine = next((part for head, part in parts if head == kind), None)
            if mine is None:
                mine = ["## " + next(k for k, v in story.SECTIONS.items() if v == kind)]
                parts.append((kind, mine))
            while mine and not mine[-1].strip():
                mine.pop()
            mine += new + [""]
    return "\n".join(out + [""] + [line for _, part in parts for line in part]).strip() + "\n"


def _bible(run):
    """The writer's words are the new story; what the client knows from the episode before goes in
    unchanged. Everything that reads the bible waits for the look at it, and that waits for this."""
    from . import story, writers                            # noqa: PLC0415
    bible, look = run.items[story.BIBLE], run.items["check-" + story.BIBLE]
    if bible["status"] == "landed" and HOLD in look["waits_for"]:
        writers._save(run, story.BIBLE, _page(run.order[KEPT]["bible"], story._item_text(bible)))
        run.note(look["id"], waits_for=[name for name in look["waits_for"] if name != HOLD])


def _new_pictures(run):
    """Open the gate of the pictures before reference_planner.py does: it would also make what the
    library has already, and new pictures of the same people together. All of it is one ledger line, so
    no kill can list a picture twice. While the client has to say yes to the money nothing opens."""
    from . import reference_planner, story                  # noqa: PLC0415
    gate = run.items.get(reference_planner.LIBRARY, {})
    if (gate.get("status") != "ready"
            or run.decisions.get(reference_planner.MONEY, {}).get("status") == "open"
            or reference_planner.most(reference_planner.video_model(run)) is None):   # it says so
        return
    rows, refused = reference_planner.library(story._item_text(run.items[story.BIBLE]), story._item_text(
        run.items[reference_planner.PLAN]))
    kept = {name.upper() for row in run.order[KEPT]["pictures"] for name in row["who"]}
    settled = reference_planner._money(run, [
        row for row in rows if row["who"] and not kept & {name.upper() for name in row["who"]}])
    if settled is None:
        return
    rows, cost = settled
    taken = set(run.items) | {row["id"] for row in rows}
    for row in rows:
        if row["id"] in run.items:
            row["id"] = next(name for name in ("%s-%02d" % (row["shot"], n) for n in range(1, 10000))
                             if name not in taken)
            taken.add(row["id"])
    # the refused lines are only logged: on an item `refused` is KIE's word, and pauses.py reads it
    run.log("references", kept=len(run.order[KEPT]["pictures"]), to_make=len(rows), refused=refused,
            price_usd=cost["usd"], price_left=cost["left"])
    run._write([{"event": "add", "items": [
        item for row in rows for item in reference_planner._listed(row, rows)] + [dict(
            gate, status="done", error=None, pictures=len(rows), run_price_usd=cost["usd"],
            price_left=cost["left"])]}])


def work(run):
    """The engine's turn (ledger.py). It comes before story.py's, reference_planner.py's and
    writers.py's. A first episode has nothing to do here."""
    if run.order.get(KEPT):
        _bible(run)
        _new_pictures(run)
    return False
