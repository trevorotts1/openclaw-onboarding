"""video_h3.py - the cheaper road: what MiniMax H3 is asked for, one request for every video piece.

R-VID-5  minimax-h3/reference-to-video makes each piece of the cut plan. A request has the prompt of
         the piece (clips.py), its pictures in the order of the legend (reference_planner.py) and its
         sound as Audio1 (cut_plan.py): the voice alone, or the music when nobody sings or speaks in
         the piece, which is what its prompt says. H3 takes no sound without a picture.

How long a piece is and how many pictures it takes come from the model list, and so do the sizes. This
part only puts `request` on a clip that is ready and has none. sender.py sends it, and what ladder.py
makes of it after a failure stays as it is. With a spending limit and no price for H3 in the list, the
client is asked first (R-DEC-6). What the order may hold:
    resolution    a size of H3 in the model list; any other one means the first of them
    shape         "9:16", "16:9" or "both", the words of intake.py
"""
from __future__ import annotations

import math
import re

from . import clips, cut_plan, ladder, pictures, reference_planner, story

MODEL = ladder.VIDEO_OTHER


def _words(text, given):
    """The prompt, never shorter than this road asks for. Only one that clips.py had to put together
    itself can be: then the bible says more about who and what is in this piece's pictures."""
    bible = given["bible"]
    named = [one["name"] for kind in ("characters", "places", "props", "product") for one in bible[kind]
             if reference_planner._in(one["name"], given["legend"])]
    more = " " + " ".join((pictures._facts(bible, named, True) + " " + bible["look"]).split())
    return text + more * math.ceil(max(0, given["least"] - len(text)) / len(more))


def _request(run, item, lists):
    """The request of one piece, or None when it is not one that H3 can make."""
    row = ladder._row(lists, "video", MODEL)
    if row is None:
        return None
    prompt = reference_planner._prompt(run, item)
    text, given, order = story._item_text(prompt), clips.facts(run, prompt), run.order
    files = [ladder._value(picture) for picture in item.get("reference_pictures") or []]
    window = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", re.sub(       # "4-15s (default 6)"
        r"\(.*?\)", "", str(row.get("duration_window_seconds") or "")))]
    sizes, most = row.get("resolutions") or [], row.get("max_reference_images")
    if not window or not sizes or type(most) is not int:
        return None
    seconds = int(max(min(window), given["piece"]["ask_s"]))
    if (not text or not files or None in files or len(files) > most
            or seconds > max(window)):
        return None
    size = order.get("resolution") or reference_planner._quality(run).get("resolution")
    asks = {"prompt": _words(text, given), "reference_image_urls": files, "duration": seconds,
            "resolution": size if size in sizes else sizes[0],
            # shortcut: "both" is made tall; the wide one needs a second set of clips or a new cut
            "aspect_ratio": "16:9" if order.get("shape") == "16:9" else "9:16"}
    if given["sound"]:                             # clips.py leaves it out for a maker without ears
        sound = next((run.items.get(w) for w in item.get("waits_for") or ()
                      if w.startswith(cut_plan.SOUND_PIECE)), None)
        if sound is None:
            return None
        asks["reference_audio_urls"] = [
            {"file": sound["file" if given["sound"] == clips.MUSIC else "voice_file"]}]
    return {"model": MODEL, "input": asks}


def work(run):
    """The engine's turn (ledger.py): every piece that is ready gets its request in the same turn."""
    if reference_planner.video_model(run) != MODEL:
        return False
    for item in list(run.items.values()):          # the ladder's rewrite of a prompt, as in pictures.py
        if (item["kind"] == "text" and item["status"] == "todo" and not item.get("min_chars") and (
                run.items.get(item.get("rewrite_for")) or {}).get("kind") == "clip"):
            run.note(item["id"], min_chars=clips.H3_LEAST)
    mine = [i for i in list(run.items.values())
            if i["kind"] == "clip" and i["status"] == "ready" and not i.get("request")]
    if mine:
        lists = ladder._catalogs()
        for item in mine:
            request = _request(run, item, lists)
            why = "H3 can not make this piece: no words, no picture, or more than the model list allows"
            if request is None:
                if item.get("error") != why:
                    run.note(item["id"], error=why)
            elif not pictures._unpriced(run, lists, request) or pictures._said_yes(run):
                run.note(item["id"], request=request, error=None)
    return False
