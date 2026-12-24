#!/usr/bin/env python3
"""U37: the join (scripts/core/engine/join.py).

R-JOIN-1  FFmpeg does the cuts and the sound: every clip the same, cut to the frame, hard cuts, the
          clips' own sound gone, master.wav on top once. The two-step sound test: (1) the PCM of the
          working file is master.wav, by checksum; (2) the delivery file is 24 frames a second all
          the way, sound and picture end within one frame, and its sound lines up with master.wav.
R-JOIN-2  No drift: with one clip 3 frames short every later clip still starts on its planned frame,
          and the short one is held on its last frame.

Free: the clips and the sounds are made here, very small, and every picture says which clip and
which frame it is. The rows that need the real FFmpeg say "skipped: no FFmpeg" where there is none;
the plan, the command line, a kill half way and the engine's turn are tested without it.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u37.py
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
import hashlib
import json
import math
import operator
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time
import wave
from array import array
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path.insert(0, str(CORE))

from engine import cut_plan, eyes, join, ledger, meter, planner       # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                                  reason="skipped: no FFmpeg")
ORDER = {"video": "music", "length_s": 90, "longest_clip_s": 45, "takes_per_clip": 1,
         "takes_per_request": 2, "characters": 1, "places": 1, "products": 0, "quality": "best"}


def on_frame(second):
    """The frame a planned second is on, worked out with whole fractions."""
    return math.floor(Fraction(str(second)) * 24 + Fraction(1, 2))


def write_sound(path, samples, rate=44100, channels=2, width=2):
    """Quiet notes, another one every fifth of a second, not the same in both ears."""
    path.parent.mkdir(parents=True, exist_ok=True)
    chance, out = random.Random(7), []
    notes = [[chance.uniform(200, 2000) for _ in range(channels)]
             for _ in range(samples * 5 // rate + 1)]
    for n in range(samples):
        at = n * 5 % rate / rate
        out += [int(9000 * (1 - at) * math.sin(2 * math.pi * tone * n / rate))
                for tone in notes[n * 5 // rate]]
    with wave.open(str(path), "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(width)
        f.setframerate(rate)
        f.writeframes(array("h", out).tobytes() if width == 2 else
                      b"".join((v * 256 + 5).to_bytes(3, "little", signed=True) for v in out))
    return path


# ── the plan and the command line, with no FFmpeg ───────────────────────────

#: A stand-in for both programs. A clip file holds its width and height; what this "FFmpeg" makes
#: holds how many frames it has. FAKE says what goes wrong.
FAKE = '''
import json, os, sys, time
args, mode = sys.argv[2:], os.environ.get("FAKE", "")
if sys.argv[1] == "ffprobe":
    told = open(args[-1]).read().split()
    print(json.dumps({"format": {"duration": 9}, "streams": [
        {"codec_type": "video", "width": int(told[0]), "height": int(told[1])}]})
        if "-show_format" in args else told[0])
    sys.exit()
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
frames = (args[args.index("-frames:v") + 1] if "-frames:v" in args
          else open(args[args.index("-i") + 1]).read().split()[0])
with open(args[-1], "w") as out:
    if mode == "breaks":
        out.write("half")
        sys.exit("no space left")
    if mode == "is killed":                         # its engine dies, and it goes on writing
        out.write("half")
        out.flush()
        while not os.path.exists(os.environ["FAKE_LOG"] + ".go"):
            time.sleep(0.02)
        out.write("garbage" * 9)
    else:
        out.write("%d frames" % (int(frames) - (mode == "is short")))
open(os.environ["FAKE_LOG"] + ".over", "w").close()
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """The fake FFmpeg; call it for the commands it was given so far."""
    script, log = tmp_path / "fake.py", tmp_path / "fake.log"
    script.write_text(FAKE)
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setattr(eyes, "FFMPEG", [sys.executable, str(script), "ffmpeg"])
    monkeypatch.setattr(eyes, "FFPROBE", [sys.executable, str(script), "ffprobe"])
    return lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


def paper_clips(folder, *shapes):
    """Clip files only the fake can read."""
    folder.mkdir(parents=True, exist_ok=True)
    files = [folder / ("clip %d.mp4" % n) for n in range(1, len(shapes) + 1)]
    for file, shape in zip(files, shapes):
        file.write_text("%d %d" % shape)
    return files


def after(args, word):
    return [b for a, b in zip(args, args[1:]) if a == word]


def test_r_join_2_every_clip_starts_on_its_own_frame_however_many_there_are():
    chance, starts = random.Random(3), [0.0]
    for _ in range(400):
        starts.append(round(starts[-1] + chance.uniform(1, 45), 3))
    end = on_frame(starts[-1]) + 100
    text = join.pictures(starts, end, (64, 48))
    cut = [int(n) for n in re.findall(r"trim=end_frame=(\d+)", text)]
    assert [sum(cut[:n]) for n in range(len(cut))] == [on_frame(s) for s in starts]
    assert sum(cut) == end
    # the wrong way, each length rounded by itself, ends somewhere else on the same plan
    added = sum(round((b - a) * 24) for a, b in zip(starts, starts[1:]))
    assert added != on_frame(starts[-1])
    with pytest.raises(ValueError, match="clip 2 of 3 has no time"):
        join.pictures([0, 5, 5.01], 240, (64, 48))


def test_r_join_1_the_command_line(tmp_path, fake):
    files = paper_clips(tmp_path, (1280, 720), (1366, 768), (1280, 720))
    master = write_sound(tmp_path / "master.wav", 4417, 441)           # ten seconds and a bit
    told = join.make(list(zip([0, 3.02, 7.5], files)), master, tmp_path / "out")
    working, video = fake()
    assert after(working, "-i") == [str(f) for f in files] + [str(master)]
    each = working[working.index("-filter_complex") + 1].split(";")
    assert each[-1] == "[v0][v1][v2]concat=n=3[v]"                     # hard cuts, in order
    for n, frames in enumerate([72, 108, 61]):                         # 3.02 s is frame 72.48
        assert each[n].startswith("[%d:v:0]fps=24:" % n)
        assert "stop_mode=clone:stop=%d,trim=end_frame=%d," % (frames, frames) in each[n]
        assert each[n].endswith("crop=w=1280:h=720:x=0:y=0,setsar=1,format=yuv420p[v%d]" % n)
    assert after(working, "-map") == ["[v]", "3:a:0"]                  # the only sound is the master
    assert after(working, "-c:a") == ["copy"] and after(working, "-c:v") == ["libx264"]
    assert after(video, "-i") == [told["working"]] and after(video, "-c:v") == ["copy"]
    assert [after(video, w) for w in ("-c:a", "-ar", "-ac", "-b:a", "-af")] == [
        ["aac"], ["48000"], ["2"], ["256k"], []]
    assert told == {"file": str(tmp_path / "out" / "video.mp4"), "length_s": round(241 / 24, 3),
                    "working": str(tmp_path / "out" / "working.mov")}
    assert not re.search("48000|256k", Path(join.__file__).read_text(encoding="utf-8"))


@pytest.mark.parametrize("shapes,size", [
    ([(854, 480), (1280, 720), (1280, 720)], "w=1280:h=720"),          # the size most of them have
    ([(720, 1280), (768, 1366)], "w=720:h=1280"),                      # as many of each: the first
    ([(853, 481)], "w=852:h=480")])                                    # H.264 needs even numbers
def test_r_join_1_one_size_for_all(tmp_path, fake, shapes, size):
    files = paper_clips(tmp_path, *shapes)
    join.make([(n, f) for n, f in enumerate(files)], write_sound(tmp_path / "m.wav", 2000, 441),
              tmp_path / "out")
    assert fake()[0][fake()[0].index("-filter_complex") + 1].count("crop=" + size) == len(files)


def test_a_finished_join_is_not_made_again(tmp_path, fake):
    files, master = paper_clips(tmp_path, (64, 48), (64, 48)), write_sound(tmp_path / "m.wav", 2000, 441)

    def again(expected):
        before = len(fake())
        told = join.make([(0, files[0]), (2, files[1])], master, tmp_path / "out")
        assert len(fake()) - before == expected and Path(told["file"]).is_file()

    again(2)
    again(0)
    (tmp_path / "out" / "video.mp4").unlink()                          # stopped before the last step
    again(1)
    files[1].write_text("64 48 and other pictures")                    # one clip was made again
    again(2)
    write_sound(master, 1900, 441)
    again(2)
    again(0)


@pytest.mark.parametrize("mode,why", [("breaks", "no space left"), ("is short", "frames and not")])
def test_a_join_that_goes_wrong_leaves_no_video(tmp_path, fake, monkeypatch, mode, why):
    files, out = paper_clips(tmp_path, (64, 48)), tmp_path / "out"
    master = write_sound(tmp_path / "m.wav", 2000, 441)
    monkeypatch.setenv("FAKE", mode)
    with pytest.raises((RuntimeError, ValueError), match=why):
        join.make([(0, files[0])], master, out)
    assert [p.name for p in out.iterdir()] == [".working.mov"]
    monkeypatch.setenv("FAKE", "")
    join.make([(0, files[0])], master, out)
    assert sorted(p.name for p in out.iterdir()) == [
        "video.json", "video.mp4", "working.json", "working.mov"]


def test_a_killed_engine_and_its_ffmpeg_can_not_spoil_the_next_join(tmp_path, fake):
    files, out = paper_clips(tmp_path, (64, 48)), tmp_path / "out"
    master = write_sound(tmp_path / "m.wav", 2000, 441)
    child = subprocess.Popen([sys.executable, "-c", (
        "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1])\n"
        "from engine import eyes, join\n"
        "eyes.FFMPEG, eyes.FFPROBE = ([sys.executable, sys.argv[2], w] for w in ('ffmpeg', 'ffprobe'))\n"
        "join.make([(0, sys.argv[3])], sys.argv[4], Path(sys.argv[5]))"), str(CORE),
        eyes.FFMPEG[1], str(files[0]), str(master), str(out)], env=dict(os.environ, FAKE="is killed"))
    half, over = out / ".working.mov", tmp_path / "fake.log.over"

    def wait(done, seconds=10):
        until = time.monotonic() + seconds
        while not done():
            assert time.monotonic() < until
            time.sleep(0.02)

    wait(lambda: half.exists() and half.read_text() == "half")
    child.send_signal(signal.SIGKILL)
    child.wait()
    assert [p.name for p in out.iterdir()] == [".working.mov"]         # nothing that looks finished
    told = join.make([(0, files[0])], master, out)                     # the old FFmpeg still runs
    over.unlink()
    (tmp_path / "fake.log.go").touch()
    wait(over.exists)
    time.sleep(0.2)                                                   # let it write what it has
    assert [Path(told[w]).read_text() for w in ("working", "file")] == ["109 frames"] * 2
    assert not half.exists()


# ── the engine's turn ───────────────────────────────────────────────────────

def test_the_clips_of_a_run(tmp_path):
    """The plan's times, the clips' files, and a piece that the ladder cut in shorter clips."""
    write_sound(tmp_path / "sound" / "master.wav", 90 * 441, 441)
    (tmp_path / "cut-plan.json").write_text(json.dumps({"length_s": 90.0, "pieces": [
        {"piece": 1, "start": 0.0, "end": 42.3, "ask_s": 43},
        {"piece": 2, "start": 42.3, "end": 85.0, "ask_s": 43},
        {"piece": 3, "start": 85.0, "end": 90.0, "ask_s": 5}]}))
    more = {"clip-02-2": {"ladder_root": "clip-02", "duration_s": 15},
            "clip-02-3": {"ladder_root": "clip-02", "duration_s": 13},
            "clip-02-take-2": {}, "clip-02-take-2-2": {"ladder_root": "clip-02-take-2", "duration_s": 9}}
    names = ["clip-01", "clip-02", *more, "clip-03"]
    run = SimpleNamespace(folder=tmp_path, items={
        n: dict(more.get(n, {}), id=n, file="made/%s/a.mp4" % n) for n in names})
    want = {"clip-01": 0.0, "clip-02": 42.3, "clip-02-2": 57.3, "clip-02-3": 72.3, "clip-03": 85.0}
    got = join.clips(run, {"waits_for": names})
    assert [(pytest.approx(at), tmp_path / "made" / n / "a.mp4") for n, at in want.items()] == got
    write_sound(tmp_path / "sound" / "master.wav", 80 * 441, 441)
    with pytest.raises(ValueError, match="another sound"):
        join.clips(run, {"waits_for": names})


class Studio:
    """A real run on the real engine, up to its clips. Everything before them is done at once."""

    def __init__(self, folder, monkeypatch, clip, length=90, rate=441, **order):
        monkeypatch.setenv("OPENCLAW_HOME", str(folder))
        self.folder, self.now = (folder / "drama-runs" / "run").resolve(), 1e9
        run = planner.plan(self.folder, dict(ORDER, **order), self.clock)
        run.decision("song-choice", status="answered", answer="Song 1")
        sound = self.folder / "sound"
        write_sound(sound / "master.wav", length * rate + 1, rate)
        shutil.copy(sound / "master.wav", sound / "voice.wav")
        (sound / "words.json").write_text('{"words": [], "lines": []}')
        monkeypatch.setattr(cut_plan, "cut_sound", lambda source, target, *a, **k: target)

        def everyone_else(run):
            for item in list(run.items.values()):
                name = item["id"]
                if item["kind"] == "text" and item["status"] == "todo" and run.can_start(item):
                    run.move(name, "writing")
                    run.land(name)
                elif item["kind"] == "clip" and item["status"] == "ready":
                    plan = json.loads((self.folder / "cut-plan.json").read_text())
                    run.land(name, job={"task_id": "job-" + name},
                             file=clip(plan["pieces"][int(name[5:7]) - 1]))
                elif item["status"] == "ready" and item["kind"] not in ("cut", "join"):
                    run.land(name, job={"task_id": "job-" + name})
            return False

        monkeypatch.setattr(ledger, "_workers", lambda: [
            everyone_else, cut_plan.work, join.work, meter.work])

    def clock(self):
        return self.now

    def engine(self):
        until = time.monotonic() + 15              # a join that keeps failing fast fails the test

        def beat(seconds):
            assert time.monotonic() < until, "the engine kept the join going"
            time.sleep(0.01)

        told = ledger.engine(self.clock, sleep=beat)
        assert not any("error" in t for t in told.values()), told
        return ledger.Ledger(self.folder)


def test_the_engine_runs_this_part():
    assert "engine.join" in [work.__module__ for work in ledger._workers()]


def test_the_run_joins_its_clips_by_itself_and_tries_again_when_that_breaks(tmp_path, fake, monkeypatch):
    files = paper_clips(tmp_path / "clips", (64, 48), (64, 48), (64, 48))
    studio = Studio(tmp_path, monkeypatch, lambda piece: files[piece["piece"] - 1])
    monkeypatch.setenv("FAKE", "breaks")
    item = studio.engine().items["join"]
    assert (item["status"], item["file"]) == ("ready", None) and "no space left" in item["error"]
    assert item["again_at"] == studio.now + ledger.REST_S
    assert len(fake()) == 1 and after(fake()[0], "-i")[:-1] == [str(f) for f in files]
    studio.engine()
    assert len(fake()) == 1                                            # a minute's rest first
    monkeypatch.setenv("FAKE", "")
    studio.now += 60
    run = studio.engine()
    item = run.items["join"]
    assert run.finished() and item["error"] is None and len(fake()) == 3
    assert item["file"] == str(studio.folder / "made" / "join" / "video.mp4")
    assert Path(item["working"]).read_text() == "2161 frames"          # 90 seconds and a bit
    assert item["length_s"] == round(2161 / 24, 3)


# ── with the real FFmpeg ────────────────────────────────────────────────────

WIDE, HIGH, SQUARE = 64, 48, 16


def picture(clip, n, times=1, below=0):
    """One grey picture: 12 squares, black or white, that say which clip and which frame it is."""
    code, rows = clip % 16 << 8 | n, b""
    for down in range(3):
        rows += b"".join((b"\xeb" if code >> (4 * down + across) & 1 else b"\x10") * SQUARE * times
                         for across in range(4)) * SQUARE * times
    return rows + b"\x80" * WIDE * times * below


def ffmpeg(*args, feed=None):
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], input=feed, check=True,
                          stdout=subprocess.PIPE, timeout=120).stdout


def real_clip(path, clip, frames, fps=24, times=1, below=0, silent=False):
    """A clip like a video maker's: H.264 in an MP4, with a loud sound of its own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg("-f", "rawvideo", "-pix_fmt", "gray", "-s", "%dx%d" % (WIDE * times, HIGH * times + below),
           "-r", fps, "-i", "-", *([] if silent else [
               "-f", "lavfi", "-i", "sine=f=333:d=%f" % (frames / fps), "-c:a", "aac"]),
           "-c:v", "libx264", "-crf", 12, "-pix_fmt", "yuv420p", path,
           feed=b"".join(picture(clip, n, times, below) for n in range(frames)))
    return path


def shown(video):
    """[(clip, frame)] of every picture of a video, read off the pictures."""
    raw, size = ffmpeg("-i", video, "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "gray", "-"), WIDE * HIGH
    assert len(raw) % size == 0
    out = []
    for at in range(0, len(raw), size):
        code = sum((raw[at + (SQUARE * down + 8) * WIDE + SQUARE * across + 8] > 128) << 4 * down + across
                   for down in range(3) for across in range(4))
        out.append((code >> 8, code & 255))
    return out


def off_plan(seen, starts, have, frames, rates=()):
    """Every way the pictures break R-JOIN-1 and R-JOIN-2 ([] = none). have[n] is how many frames
    clip n came with: after its last one that one stays."""
    bad, edges = [], [on_frame(s) for s in starts] + [frames]
    if len(seen) != frames:
        bad.append("%d frames and not %d" % (len(seen), frames))
    for n, (first, last) in enumerate(zip(edges, edges[1:])):
        fps = dict(rates).get(n, 24)
        for k, (clip, frame) in enumerate(seen[first:last]):
            want = min(k * fps / 24, have[n] - 1)
            if clip != (n + 1) % 16 or abs(frame - want) > (0 if fps == 24 else 1):
                bad.append("frame %d is clip %d's %d and not clip %d's %g" % (
                    first + k, clip, frame, n + 1, want))
                break
    return bad


def probe(video, *what):
    return json.loads(subprocess.run(["ffprobe", "-v", "error", *what, "-of", "json", str(video)],
                                     check=True, stdout=subprocess.PIPE, timeout=60).stdout)


def sound_of(path, rate=16000):
    out = array("h")
    out.frombytes(ffmpeg("-i", path, "-map", "0:a:0", "-ac", 1, "-ar", rate, "-f", "s16le", "-"))
    return out


def alike(master, other):
    """(the shift in milliseconds that fits best, the match there, how loud beside the master)."""
    def match(a, b):
        both = sum(map(operator.mul, a, b))
        return (both / math.sqrt(sum(x * x for x in a) * sum(x * x for x in b) or 1),
                both / sum(x * x for x in a))

    part = master[8000:40000]
    shift = max(range(-160, 161), key=lambda s: match(part, other[8000 + s:40000 + s])[0])
    whole = min(len(master), len(other))
    return shift / 16, *match(master[:whole], other[:whole])


STARTS, HAVE, RATES = [0.0, 1.7, 3.3333, 5.02, 7.777], [48, 36, 70, 72, 72], {2: 30}


@pytest.fixture(scope="module")
def film(tmp_path_factory):
    """Five awkward clips and a sound of 10 seconds and 17 samples, joined once for all the tests:
    too long; 3 frames short; 30 frames a second; twice the size and silent; taller than wide, with
    a space in its name."""
    folder = tmp_path_factory.mktemp("film")
    files = [real_clip(folder / "1.mp4", 1, HAVE[0]), real_clip(folder / "2.mp4", 2, HAVE[1]),
             real_clip(folder / "3.mp4", 3, HAVE[2], fps=30),
             real_clip(folder / "4.mp4", 4, HAVE[3], times=2, silent=True),
             real_clip(folder / "clip 5 it's.mp4", 5, HAVE[4], below=60)]
    master = write_sound(folder / "master.wav", 441017)
    told = join.make(list(zip(STARTS, files)), master, folder / "out")
    return SimpleNamespace(files=files, master=master, **told)


@needs_ffmpeg
def test_r_join_2_every_later_clip_starts_on_its_planned_frame(film):
    seen = shown(film.file)
    assert off_plan(seen, STARTS, HAVE, 241, RATES) == []
    assert [on_frame(s) for s in STARTS] == [0, 41, 80, 120, 187]
    assert seen[76:80] == [(2, 35)] * 4 and seen[80][0] == 3           # 39 planned, 36 there: held
    assert (seen[40], seen[41]) == ((1, 40), (2, 0))                   # a hard cut, and too long is cut
    assert shown(film.working) == seen


@needs_ffmpeg
def test_r_join_2_the_check_goes_red_when_nothing_is_held(film, monkeypatch, tmp_path):
    args = json.loads(Path(film.working).with_suffix(".json").read_text())[0]
    loose = [re.sub(r"tpad=[^,]*,", "", a) for a in args]
    assert loose != args
    ffmpeg(*loose, tmp_path / "loose.mov")
    bad = off_plan(shown(tmp_path / "loose.mov"), STARTS, HAVE, 241, RATES)
    assert len(bad) == 5 and "frame 77 is clip 3's" in bad[1]          # and every one after it moved
    whole = join.pictures                                              # the join itself sees it too
    monkeypatch.setattr(join, "pictures", lambda *a: re.sub(r"tpad=[^,]*,", "", whole(*a)))
    with pytest.raises(ValueError, match="working.mov has 238 frames and not 241"):
        join.make(list(zip(STARTS, film.files)), film.master, tmp_path / "out")


@needs_ffmpeg
def test_r_join_1_step_1_the_working_file_holds_the_master_untouched(film):
    def checksum(data):
        return hashlib.sha256(data).hexdigest()

    with wave.open(str(film.master), "rb") as f:
        master = f.readframes(f.getnframes())
    assert checksum(ffmpeg("-i", film.working, "-map", "0:a:0", "-c:a", "copy", "-f", "s16le", "-")) \
        == checksum(master)
    sounds = [s for s in probe(film.working, "-show_streams")["streams"] if s["codec_type"] == "audio"]
    assert [(s["codec_name"], s["sample_rate"], s["channels"]) for s in sounds] == [
        ("pcm_s16le", "44100", 2)]
    assert checksum(ffmpeg("-i", film.file, "-map", "0:a:0", "-ar", 44100, "-f", "s16le", "-")) \
        != checksum(master)                                            # AAC is not: hence step 2


@needs_ffmpeg
def test_r_join_1_step_2_the_delivery_file(film):
    streams = probe(film.file, "-show_streams")["streams"]
    assert [s["codec_type"] for s in streams] == ["video", "audio"]
    video, sound = streams
    assert (video["codec_name"], video["pix_fmt"], video["width"], video["height"]) == (
        "h264", "yuv420p", WIDE, HIGH)
    assert (sound["codec_name"], sound["sample_rate"], sound["channels"]) == ("aac", "48000", 2)
    assert video["r_frame_rate"] == video["avg_frame_rate"] == "24/1"
    times = sorted(float(p["pts_time"]) for p in probe(
        film.file, "-select_streams", "v:0", "-show_entries", "packet=pts_time")["packets"])
    assert times == [pytest.approx(n / 24, abs=1e-4) for n in range(241)]      # constant, all the way
    long = 441017 / 44100
    # in frames, not printed seconds: ffprobe prints 6 decimals (10.041667 for 241/24) and older
    # builds drop the sound's sub-millisecond tail (10.000000), putting the printed gap a hair
    # over float(1/24) when the true gap is one frame; a real extra/missing frame still fails
    assert abs(round(float(sound["duration"]) * 24) - len(times)) <= 1
    assert 0 <= float(video["duration"]) - long < 1 / 24 and film.length_s == round(241 / 24, 3)

    master, heard = sound_of(film.master), sound_of(film.file)
    shift, match, loud = alike(master, heard)
    assert abs(shift) <= 1 and match >= 0.98 and loud == pytest.approx(1, abs=0.05)
    assert alike(master[-48000:], heard[len(master) - 48000:])[0] == shift     # and at the end too
    # the check can fail: a sound 2 milliseconds late, and the clips' own sound in it
    assert alike(master, array("h", [0] * 32) + heard)[0] == shift + 2
    hum = sound_of(film.files[0])
    assert alike(master, array("h", (a + b for a, b in zip(heard, (hum * 9)[:len(heard)]))))[1] < 0.98


@needs_ffmpeg
@pytest.mark.parametrize("rate,channels,width,samples", [
    (48000, 1, 2, 96001),              # a TV drama's voices: one channel, a sample over 48 frames
    (44100, 2, 3, 88200)])             # 24-bit, 48 frames to the sample
def test_r_join_1_one_clip_and_other_kinds_of_master(tmp_path, rate, channels, width, samples):
    master = write_sound(tmp_path / "master.wav", samples, rate, channels, width)
    frames = 48 + (samples * 24 % rate > 0)
    told = join.make([(0, real_clip(tmp_path / "a.mp4", 1, 60))], master, tmp_path / "out")
    assert off_plan(shown(told["file"]), [0], [60], frames) == []
    kind = "s16le" if width == 2 else "s24le"
    with wave.open(str(master), "rb") as f:
        assert ffmpeg("-i", told["working"], "-map", "0:a:0", "-c:a", "copy", "-f", kind, "-") \
            == f.readframes(samples)
    shift, match, loud = alike(sound_of(master), sound_of(told["file"]))
    assert abs(shift) <= 1 and match >= 0.98 and loud == pytest.approx(1, abs=0.05)
    assert probe(told["file"], "-show_streams")["streams"][1]["channels"] == 2


@needs_ffmpeg
def test_r_join_1_a_picture_that_comes_late_stays_with_its_own_sound(tmp_path):
    """The mouths of a clip move to the sound of the clip, so its pictures keep their own times."""
    clip, late = real_clip(tmp_path / "a.mp4", 1, 60), tmp_path / "late.mp4"
    ffmpeg("-itsoffset", 2 / 24, "-i", clip, "-i", clip, "-map", "0:v", "-map", "1:a", "-c", "copy", late)
    assert probe(late, "-show_streams")["streams"][0]["start_time"].startswith("0.083")
    told = join.make([(0, late)], write_sound(tmp_path / "m.wav", 16000, 8000), tmp_path / "out")
    assert shown(told["file"]) == [(1, max(0, n - 2)) for n in range(48)]


@needs_ffmpeg
def test_r_join_2_many_clips_do_not_drift(tmp_path):
    starts = [round(n * 1.0207, 3) for n in range(30)]                 # 24.497 frames: half a frame off
    length = 30 * 1.0207
    master = write_sound(tmp_path / "master.wav", round(length * 8000), 8000, 1)
    clip = [real_clip(tmp_path / ("%d.mp4" % n), n, 25, silent=True) for n in range(1, 17)]
    told = join.make([(s, clip[n % 16]) for n, s in enumerate(starts)], master, tmp_path / "out")
    frames = math.ceil(Fraction(round(length * 8000), 8000) * 24)
    assert off_plan(shown(told["file"]), starts, [25] * 30, frames) == []
    assert abs(sum(round(1.0207 * 24) for _ in starts) - frames) > 10  # lengths added up: far off


@needs_ffmpeg
def test_a_whole_run_ends_with_its_video(tmp_path, monkeypatch):
    """From the cut plan to the landed join, on the real engine with the real FFmpeg."""
    have = {}

    def clip(piece):
        have[piece["piece"]] = 24 * piece["ask_s"] - 3 * (piece["piece"] == 1)
        return real_clip(tmp_path / "clips" / ("%d.mp4" % piece["piece"]), piece["piece"],
                         have[piece["piece"]])

    studio = Studio(tmp_path, monkeypatch, clip, length=17, rate=8000, quality="own-plan",
                    video_model="own", length_s=17, longest_clip_s=6)
    run = studio.engine()
    pieces = json.loads((studio.folder / "cut-plan.json").read_text())["pieces"]
    assert run.finished() and len(pieces) == len(have) == 3
    assert off_plan(shown(run.items["join"]["file"]), [p["start"] for p in pieces],
                    [have[n] for n in (1, 2, 3)], 409) == []
    assert not list((studio.folder / "made" / "join").glob(".*"))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-rs"]))
