"""join.py - the finished video: every clip cut to its planned frames, and the whole sound on top.

R-JOIN-1  FFmpeg makes every clip the same (24 frames a second, one size, one pixel format), cuts it
          to its planned length to the frame and puts the clips in order with hard cuts. The clips'
          own sound is thrown away. The master sound is laid on top once, as it is, and the video is
          exactly as long as the sound.
R-JOIN-2  Each clip starts on the frame of its planned time, counted from zero. A clip that is too
          short is held on its last frame, so nothing after it moves.

With an order for both shapes there are two joins, and each one takes the clips of its own shape.

A `join` item makes two files in <run folder>/made/<item id>/ and lands with them:
    working         working.mov: the pictures, and master.wav as plain PCM, sample for sample.
                    Titles and captions (polish.py) start from this one.
    file            video.mp4: the same pictures, and the sound as AAC
    length_s        how long both are
Each file is written under another name first, and the .json beside it says what it was made of, so
a stopped join leaves no half file and a finished one is not made again until a clip changes.

shortcut: every cut is a hard cut. R-JOIN-1 has a short fade where the story asks for one, and no
file of a run can ask for it yet; the filter goes in pictures() when one can.
"""
from __future__ import annotations

import collections
import math
import os
import subprocess
import sys
import wave
from pathlib import Path

from delivery_audio import AUDIO_OUT_ARGS, FASTSTART_ARGS

from . import cut_plan, eyes, ledger, meter, planner, sender, song, timings

sys.path.append(str(Path(__file__).resolve().parents[2]))
from video_still_fill import cover_crop_filter                         # noqa: E402

FPS = 24
PIXELS = "yuv420p"
VIDEO = ["-c:v", "libx264", "-crf", "18"]      # a start value: titles encode it once more
SOUND = AUDIO_OUT_ARGS + ["-ac", "2"]          # AAC, 48,000 samples a second, 256 kbps, stereo


# ── what goes where ─────────────────────────────────────────────────────────

def clips(run, item):
    """[(the second it starts, its file)] of every clip of this join, in order. The first join waits for the
    clips of both shapes (planner.py)."""
    plan, found = timings._json(run.folder / cut_plan.PLAN_FILE), []
    shape = planner.WIDE if planner.wide(item) else ""
    waits = [run.items[i] for i in (run.items["join"] if shape else item)["waits_for"] if i in run.items]
    if plan["length_s"] != timings.seconds(run.folder / song.SOUND / "master.wav"):
        raise ValueError("the cut plan was made for another sound")
    for piece in plan["pieces"]:
        name = "clip-%02d%s" % (piece["piece"], shape)
        # lipsync.py may have had it made again for its mouths: then the new one is in the list in its place
        first = next((i for i in waits if i.get("remade_for") == name), run.items[name])
        found.append((piece["start"], first))
        # ladder.py cut this piece in shorter clips: the later ones know how long they are
        later, at = [], piece["start"] + piece["ask_s"]
        for clip in reversed(waits):
            if clip.get("ladder_root") in (name, first["id"]):
                at -= clip["duration_s"]
                later.insert(0, (at, clip))
        found += later
    return [(at, eyes._path(run, clip)) for at, clip in found]


def pictures(starts, frames, size):
    """FFmpeg's filters for the whole picture track. Clip n is on screen from the frame of
    starts[n] up to the frame of the next start: each is worked out from zero, never added up."""
    edges, each = [math.floor(at * FPS + 0.5) for at in starts] + [frames], []
    for n, (first, after) in enumerate(zip(edges, edges[1:])):
        if after <= first:
            raise ValueError("clip %d of %d has no time on screen" % (n + 1, len(starts)))
        # no setpts: a clip whose first picture comes late keeps its own time, as its sound did
        each.append("[%d:v:0]fps=%d:start_time=0,tpad=stop_mode=clone:stop=%d,trim=end_frame=%d,%s,"
                    "format=%s[v%d]" % (n, FPS, after - first, after - first,
                                        cover_crop_filter(*size), PIXELS, n))
    joined = "concat=n=%d" % len(each) if len(each) > 1 else "null"
    return ";".join(each + ["".join("[v%d]" % n for n in range(len(each))) + joined + "[v]"])


# ── making the files ────────────────────────────────────────────────────────

def make(timeline, master, folder, started=lambda pid: None):
    """The finished video of these clips ([(the second it starts, its file)]) and this sound, as
    the facts a join lands with. `started` is told the process id of each FFmpeg."""
    starts, files = zip(*timeline)
    with wave.open(str(master), "rb") as sound:    # rounded up: the end of the sound has a picture
        frames = -(-sound.getnframes() * FPS // sound.getframerate())
        mono = sound.getnchannels() == 1
    shapes = [(s["width"], s["height"]) for s in map(eyes._probe, files)]
    wide, high = collections.Counter(shapes).most_common(1)[0][0]     # the size most of them have
    folder.mkdir(parents=True, exist_ok=True)
    working, video = folder / "working.mov", folder / "video.mp4"
    _made(working, frames, [*files, master], [
        *(word for file in files for word in ("-i", str(file))), "-i", str(master),
        "-filter_complex", pictures(starts, frames, (wide - wide % 2, high - high % 2)),
        "-map", "[v]", "-map", "%d:a:0" % len(files), *VIDEO, "-r", str(FPS),
        "-frames:v", str(frames), "-c:a", "copy"], started)
    _made(video, frames, [working], [
        "-i", str(working), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
        # FFmpeg's own way from one channel to two makes it 3 dB softer
        *(["-af", "pan=stereo|c0=c0|c1=c0"] if mono else []), *SOUND, *FASTSTART_ARGS], started)
    return {"file": str(video), "working": str(working), "length_s": round(frames / FPS, 3)}


def _made(target, frames, sources, args, started):
    """FFmpeg makes `target`, unless it is there and was made the same way of the same files."""
    receipt, made_of = target.with_suffix(".json"), [args, [sender._stamp(s) for s in sources]]
    if target.is_file() and timings._json(receipt) == made_of:
        return
    new = target.with_name("." + target.name)
    new.unlink(missing_ok=True)                    # a killed engine's FFmpeg may still write to it
    _ffmpeg(args + [str(new)], 600 + 30 * frames / FPS, started)
    got = int(subprocess.run(eyes.FFPROBE + [
        "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames", "-of",
        "default=nk=1:nw=1", str(new)], check=True, capture_output=True,
        timeout=eyes.TOOL_TIMEOUT_S).stdout)
    if got != frames:
        raise ValueError("%s has %d frames and not %d" % (target.name, got, frames))
    os.replace(new, target)
    song._write_json(receipt, made_of)


def _ffmpeg(args, limit_s, started):
    with subprocess.Popen(eyes.FFMPEG + ["-v", "error", "-y"] + args, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as ran:
        started(ran.pid)
        try:
            said = ran.communicate(timeout=limit_s)[1]
        except subprocess.TimeoutExpired:
            ran.kill()
            raise
    if ran.returncode:
        raise RuntimeError("FFmpeg: " + said.decode("utf-8", "replace").strip()[-300:])


# ── the engine's turn ───────────────────────────────────────────────────────

def _join(run, name):
    try:
        run.land(name, error=None, **make(clips(run, run.items[name]), run.folder / song.SOUND /
                                          "master.wav", run.folder / "made" / name,
                                          meter.METER.program))
    except Exception as why:                       # noqa: BLE001 - tried again after a rest
        run.note(name, error=repr(why), again_at=run.clock() + ledger.REST_S)


def work(run):
    """The engine's turn (ledger.py): one join at a time on this computer (meter.py), on a thread
    of its own. meter.py's own turn says that it is still going."""
    for item in list(run.items.values()):
        if (item["kind"] == meter.JOIN and item["status"] == "ready"
                and run.clock() >= (item.get("again_at") or 0)
                and (run.folder / cut_plan.PLAN_FILE).is_file()
                and meter.METER.room(run, meter.JOIN, 1)):
            meter.METER.start(run, meter.JOIN, _join, run, item["id"], program=True)
    return False
