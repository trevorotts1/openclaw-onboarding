"""planner.py - the whole item list of an order, written before anything is sent.

    plan(run_dir, order)      writes the ledger and STATE.json and puts the run on the open list

`order` is a plain dict. The numbers that belong to a model come in with it, read from the model
list by the caller; none is written here:
    video              "music" (a song tells the story) or "tv" (people talk)
    length_s           how long the video is
    longest_clip_s     the longest clip the video model makes
    takes_per_clip     tries at every piece (Ultra makes 2)
    takes_per_request  songs one song request brings back (music only)
    characters, places, products    how many of each the story starts with
    see                what the client asked to see first: any of "script", "sound", "pictures"
    music              False for a TV drama with no music
Anything else in it is kept in the ledger as it is.

The list is the floor. The parts that learn more later add to it with Ledger.add() and
Ledger.note(waits_for=...): extra pictures, a TV drama's voice lines, an extra piece, a repair.

`waits_for` names items, or a question to the client that must be answered first: "script-ok",
"song-choice", "sound-ok", "pictures-ok". A look also names the item it `checks`. Items that are
free and take seconds (looks at words, the cut plan, the sound pieces, the join) are marked
`counted: false`: they are in the list and not in the "15 of 44 parts done" the client reads.
"""
from __future__ import annotations

import math
import time

from . import ledger

SONG_TAKES = 3        # the client picks from three songs
WORD_VERSIONS = 3     # three lyric sheets, or three scripts, at once


def plan(run_dir, order, clock=time.time):
    """Write the run down, or find it already written. Gives back its Ledger."""
    return ledger.start(run_dir, order, items(order), clock)


def items(order):
    """Every item the order will need, each with what it waits for."""
    tv = order["video"] == "tv"
    for name in ("length_s", "longest_clip_s", "takes_per_clip") + (
            () if tv else ("takes_per_request",)):
        if not order.get(name, 0) > 0:
            raise ValueError("the order needs a %s above zero" % name)
    see, rows = order.get("see", ()), []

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
    bible = words("bible", "The story, the people, the places and the look")
    versions = [words("%s-%02d" % ("script" if tv else "lyrics", n),
                      "The %s, version %d" % ("script" if tv else "song words", n), [bible])
                for n in range(1, WORD_VERSIONS + 1)]
    approved = versions + (["script-ok"] if "script" in see else [])
    library = words("reference-plan", "Which pictures the story needs", [bible])

    # Pictures: the face first, then everything made from it
    wanted = []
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
        for take in range(1, order["takes_per_clip"] + 1):
            name = "clip-%02d" % n + ("-take-%d" % take if take > 1 else "")
            clips.append(add(name, "clip", note, [prompt] + pictures + [sound] + (
                ["pictures-ok"] if "pictures" in see else [])))
            look(name, note)
    add("join", "join", "The finished video", clips, counted=False)
    return rows
