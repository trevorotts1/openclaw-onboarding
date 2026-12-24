"""video_happywan.py - the request of every video piece that HappyWan makes, standard or Prime.

R-VID-2  The piece's length rounded up to a whole second, the size of the quality answer (720P unless
         changed), the shape answer, the piece's pictures, and its voice alone as Audio1. Only a piece
         with nobody singing or speaking in it gets the full mix. A start or end picture together with
         a reference is refused: KIE does not take the two at once.
R-VID-3  All pieces go at the same time.
R-VID-4  A piece the cut plan marks "continuous" goes after the one before it is done, and gets the end
         of that one as one more picture. The planner kept a place free for it.
R-VID-7  sender.py sends the piece, and saves its file in the same call that finds it finished.

The pictures come from reference_planner.py, the words and what Audio1 is from clips.py, the sound from
cut_plan.py. This part only puts `request` on a clip item that is ready, when all of that is there.
Money is pauses.py's: over the limit, or with no known price, it holds the piece back and asks.
`shape` in the order is the answer to question 11.

The end of the piece before is cut out of its file here, and is not the last frame KIE hands back: that
clip is up to a second longer than the piece, and the film stops at the piece's end.

shortcut: "Both" makes the tall video only; a run has one item for each piece. The wide one needs clip
items of its own in planner.py.
"""
from __future__ import annotations

import re
import subprocess

from . import clips, cut_plan, eyes, ladder, reference_planner, song, story, timings

MODELS = (ladder.VIDEO_BEST, ladder.VIDEO_PRIME)
NAME = re.compile(r"clip-(\d+)(-take-\d+)?")               # the piece and the take of a clip item
END_OF = "\nImage%d is the last moment of the part before this one. Go on from there."


def mixed(request):
    """A start or end picture together with a reference: the one thing no model list says no to."""
    asks = (request or {}).get("input") or {}
    return (request or {}).get("model") in MODELS and bool(
        (asks.get("first_frame_url") or asks.get("last_frame_url"))
        and any(asks.get("reference_%s_urls" % kind) for kind in ("image", "video", "audio")))


# ── what the order says ─────────────────────────────────────────────────────

def _size(run, model, row):
    """The size of the quality answer in the capitals KIE wants, or this model's usual one when the
    answer is a size it does not make."""
    asked = run.order.get("resolution") or reference_planner._quality(run).get("resolution")
    modes = timings._json(song.SKILL_ROOT / "references" / "quality-modes.json")
    usual = next(m["resolution"] for m in modes["modes"] + [modes["ultra"]] if m["video_model"] == model)
    return str(asked).upper() if str(asked).upper() in row["resolutions"] else usual


def _shape(order):
    said = str(order.get("shape") or "").lower()
    found = re.search(r"(\d+)\s*[:x]\s*(\d+)", said)
    return "%s:%s" % found.groups() if found else "16:9" if "wide" in said else "9:16"


# ── one long scene across a cut (R-VID-4) ───────────────────────────────────

def _before(run, clip, number):
    """The clips of the piece before this one, as the film shows them: more than one when the ladder
    cut that piece up. The join knows their order."""
    want = ("%02d" % (number - 1), NAME.match(clip["id"])[2])
    names = [n for n in run.items["join"]["waits_for"] if NAME.match(n) and NAME.match(n).groups() == want]
    return [run.items[reference_planner._now(run, name)] for name in names]


def _end_of(run, clip, shown_s):
    """A picture of the last moment of this clip that is in the film, which shows its first `shown_s`
    seconds. None when FFmpeg can not make one: the piece is then made without it."""
    file = eyes._path(run, clip)
    picture = file.with_name("last-frame.jpg")
    try:
        picture.unlink(missing_ok=True)
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-y", "-ss", "%.3f" % max(0, shown_s - 1), "-t", "1", "-i", str(file),
            "-update", "1", "-q:v", "2", str(picture)],
            check=True, capture_output=True, timeout=eyes.TOOL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        pass
    return picture if picture.is_file() else None


# ── the request (R-VID-2) ───────────────────────────────────────────────────

def _prepare(run, clip, model, lists):
    row, prompt = ladder._row(lists, "video", model), reference_planner._prompt(run, clip)
    words, given = story._item_text(prompt), clip.get("reference_pictures")
    if row is None or not words or given is None or not all(p.get("file") for p in given):
        return                                             # reference_planner.py is not done with it
    number = int(re.search(r"\d+", prompt["id"])[0])
    piece = reference_planner._piece(run, number)
    before = _before(run, clip, number) if piece.get("continuous") else []
    if any(one["status"] != "done" for one in before):
        return                                             # looked at too: a remake would end elsewhere
    files = [{"file": p["file"]} for p in given]
    if before:
        was = reference_planner._piece(run, number - 1)
        # a clip the ladder cut off this piece knows how long it is itself
        end = _end_of(run, before[-1],
                      before[-1].get("duration_s", was["ask_s"]) - (was["ask_s"] - was["length_s"]))
        run.log("happywan", item=clip["id"], goes_on_from=before[-1]["id"], picture=bool(end))
        if end:
            files.append({"file": str(end)})
            words += END_OF % len(files)
    sound = next(run.items[w] for w in clip["waits_for"] if w.startswith(cut_plan.SOUND_PIECE))
    voice = clips.facts(run, prompt)["sound"] != clips.MUSIC
    run.note(clip["id"], error=None, request={"model": model, "input": {
        "prompt": words, "duration": piece["ask_s"], "resolution": _size(run, model, row),
        "aspect_ratio": _shape(run.order), "reference_image_urls": files,
        "reference_audio_urls": [{"file": sound["voice_file" if voice else "file"]}],
        "reference_task_type": "reference", "audio": True, "output_format": "mp4",
        "return_last_frame": True}})


# ── the engine's turn ───────────────────────────────────────────────────────

def work(run):
    """The engine's turn (ledger.py). Once a request is on a clip it is the sender's, and the ladder's
    when it fails."""
    mine = [i for i in list(run.items.values()) if i["kind"] == "clip" and i["status"] in (
        "todo", "ready")]
    for clip in mine:
        if mixed(clip.get("request")):
            run.note(clip["id"], request=None,
                     error="a start or end picture can not go with references: made anew")
    bare = [i for i in mine if i["status"] == "ready" and not i.get("request")]
    model = reference_planner.video_model(run) if bare else None
    if model in MODELS:
        lists = ladder._catalogs()
        for clip in bare:
            _prepare(run, clip, model, lists)
    return False
