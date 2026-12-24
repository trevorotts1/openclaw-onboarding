"""Fakes and fixtures for U17 (video lane). No network, no real FFmpeg, no paid call.

The fake `ffmpeg` and `ffprobe` programs are small Python scripts on a temporary PATH. They
record when each clip render starts and ends, so the tests can see how many clips really ran
at the same moment, and they write the files a real render would write.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from runner import unit_api  # noqa: E402
from runner.lanes import video  # noqa: E402
from runner.ledger import read_lines  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Given  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"fake slide picture"
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"fake voice audio"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"fake video bytes"


def outline_for(count, title="The Quiet Habit"):
    slides = []
    for number in range(1, count + 1):
        slides.append({
            "slide": number,
            "title": "Talk point %d" % number,
            "body": "Slide %d of the talk." % number,
            "purpose": "Make point %d land." % number,
            "suggested_image": "A clear picture for slide %d." % number,
            "tags": ["HOOK"] if number == 1 else [],
        })
    return {"deck_type": "presentation", "title": title, "slide_count": count,
            "minutes": 45 if count >= 30 else 20, "slides": slides}


def make_run(tmp_path, count=30, *, asked=("video",), title="The Quiet Habit", goal="book_call"):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=title, asked=list(asked))
    (path / "plan").mkdir(parents=True, exist_ok=True)
    (path / "plan" / "outline.json").write_text(json.dumps(outline_for(count, title), indent=1),
                                               encoding="utf-8")
    (path / "plan" / "intake.json").write_text(json.dumps({
        "title": title, "goal": goal, "duration_min": 45, "tone": "warm and direct",
        "deliverables": ["script", "voice", "video"],
    }, indent=1), encoding="utf-8")
    return path


def seed_prereqs(run_dir, count):
    """Write the finished deck/speech files and ledger lines the video lane waits for."""
    root = Path(run_dir)
    for sub in ("renders", "checks", "speech", "audio"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    entries = [("plan", "plan/outline", "plan/outline.json")]
    for number in range(1, count + 1):
        picture = "renders/slide-%03d.png" % number
        check = "checks/picture-slide-%03d.json" % number
        script = "speech/slide-%03d.txt" % number
        voice = "audio/slide-%03d.mp3" % number
        (root / picture).write_bytes(PNG)
        (root / check).write_text(json.dumps({"slide": number, "pass": True}), encoding="utf-8")
        (root / script).write_text("Slide %d spoken words.\n" % number, encoding="utf-8")
        (root / voice).write_bytes(MP3)
        entries += [
            ("deck", "picture/slide-%03d" % number, picture),
            ("deck", "picture_check/slide-%03d" % number, check),
            ("speech", "script/slide-%03d" % number, script),
            ("speech", "voice/slide-%03d" % number, voice),
        ]
    with RunFolder(root) as folder:
        folder.resume([(lane, name) for lane, name, _ in entries])
        for lane, name, rel in entries:
            folder.ledger.send("done", lane, name, rung=1, file=rel, credits=0.0, dollars=0.0).result()
        folder.tick()
    return root


class Guard:
    """A fake safe-width guard that allows everything and records heavy permits (U39)."""

    def __init__(self, capacity=1000):
        self.capacity = capacity
        self.permit_checks = []
        self.permit_starts = []
        self.permit_ends = []

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        self.permit_checks.append((kind, in_flight))
        return True

    def heavy_started(self, kind, pid):
        self.permit_starts.append((kind, pid))

    def heavy_finished(self, pid):
        self.permit_ends.append(pid)


FFPROBE_SCRIPT = r'''
import json, os, sys
from pathlib import Path
state = json.loads(Path(os.environ["U17_FAKE_STATE"]).read_text())
args = sys.argv[1:]
path = args[-1] if args else ""
if path.endswith(".mp3"):
    name = Path(path).name
    durations = state.get("durations") or {}
    print(durations.get(name, state.get("audio_duration", 2.0)))
    sys.exit(0)
if path.endswith(".mp4"):
    if state.get("probe_fail"):
        sys.stderr.write("probe failed\n")
        sys.exit(1)
    duration = state.get("final_duration")
    if duration is None:
        duration = state.get("audio_duration", 2.0) * state.get("slide_count", 1)
    streams = []
    if state.get("has_video", True):
        streams.append({"codec_type": "video", "codec_name": "h264",
                        "width": state.get("final_width", 1920),
                        "height": state.get("final_height", 1080),
                        "avg_frame_rate": "30/1"})
    if state.get("has_audio", True):
        streams.append({"codec_type": "audio", "codec_name": "aac"})
    size = Path(path).stat().st_size if Path(path).is_file() else 1024
    print(json.dumps({"streams": streams,
                      "format": {"duration": str(duration), "size": str(size)}}))
    sys.exit(0)
print("0")
'''

FFMPEG_SCRIPT = r'''
import json, os, sys, time
from pathlib import Path
state_path = os.environ["U17_FAKE_STATE"]
def state():
    return json.loads(Path(state_path).read_text())
def log(event, **fields):
    log_path = state().get("log")
    if log_path:
        line = json.dumps({"event": event, "t": time.time(), "pid": os.getpid(), **fields}) + "\n"
        with open(log_path, "a") as fh:
            fh.write(line)
args = sys.argv[1:]
st = state()
if "null" in args and "-f" in args:
    if st.get("decode_fail"):
        sys.stderr.write("decode error\n")
        sys.exit(1)
    sys.exit(0)
if "-filter_complex" in args:
    out = Path(args[-1])
    if st.get("join_fail"):
        log("join_fail", out=out.name)
        sys.stderr.write("join failed\n")
        sys.exit(1)
    log("join_start", out=out.name)
    if float(st.get("join_sleep", 0.0)):
        time.sleep(float(st.get("join_sleep", 0.0)))
    out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"joined-video-bytes")
    log("join_end", out=out.name)
    sys.exit(0)
inp = args[args.index("-i") + 1] if "-i" in args else ""
slide = Path(inp).stem.split("-")[1] if Path(inp).stem.startswith("slide-") else ""
out = Path(args[-1])
fail_slide = st.get("clip_fail_slide")
if st.get("clip_fail") or (fail_slide is not None and str(fail_slide) == str(slide)):
    log("clip_fail", slide=slide, out=out.name)
    sys.stderr.write("clip failed\n")
    sys.exit(1)
log("clip_start", slide=slide, out=out.name)
if float(st.get("clip_sleep", 0.0)):
    time.sleep(float(st.get("clip_sleep", 0.0)))
out.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"clip-" + str(slide).encode())
log("clip_end", slide=slide, out=out.name)
sys.exit(0)
'''


class FakeFfmpeg:
    def __init__(self, root: Path, state: dict):
        self.root = Path(root)
        self.bin = self.root / "bin"
        self.state_path = self.root / "state.json"
        self.log_path = self.root / "events.jsonl"
        self.bin.mkdir(parents=True, exist_ok=True)
        for name, body in (("ffprobe", FFPROBE_SCRIPT), ("ffmpeg", FFMPEG_SCRIPT)):
            path = self.bin / name
            path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
            path.chmod(0o755)
        self.state = {
            "audio_duration": 2.0, "durations": {}, "final_duration": None,
            "final_width": 1920, "final_height": 1080, "has_video": True, "has_audio": True,
            "clip_sleep": 0.0, "join_sleep": 0.0, "clip_fail": False, "clip_fail_slide": None,
            "join_fail": False, "decode_fail": False, "probe_fail": False,
            "log": str(self.log_path),
        }
        self.state.update(state)
        self.write()

    def write(self):
        self.state_path.write_text(json.dumps(self.state), encoding="utf-8")

    def set(self, **changes):
        self.state.update(changes)
        self.write()

    def env(self):
        env = os.environ.copy()
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["U17_FAKE_STATE"] = str(self.state_path)
        return env

    def events(self):
        if not self.log_path.is_file():
            return []
        out = []
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def reset_log(self):
        if self.log_path.exists():
            self.log_path.unlink()


def install_fake_ffmpeg(tmp_path, monkeypatch, **state):
    fake = FakeFfmpeg(Path(tmp_path) / "fakeffmpeg", state)
    monkeypatch.setenv("PATH", str(fake.bin) + os.pathsep + os.environ.get("PATH", ""))
    monkeypatch.setenv("U17_FAKE_STATE", str(fake.state_path))
    return fake


def clip_max_active(events):
    active = 0
    most = 0
    for event in events:
        if event.get("event") == "clip_start":
            active += 1
            most = max(most, active)
        elif event.get("event") == "clip_end":
            active = max(0, active - 1)
    return most


def real_program(argv):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True,
                          env=os.environ.copy())


def make_given(unit, run_dir, inputs=None, run_program=None, lines=None, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs=dict(inputs or {}), writer=None,
                  write_line=(lines.append if lines is not None else (lambda line: None)),
                  run_program=run_program or real_program, alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return Given(**fields)


def run_unit(unit, run_dir, inputs=None, **changes):
    lines = []
    given = make_given(unit, run_dir, inputs=inputs, lines=lines, **changes)
    result = unit_api.run_once(given)
    return result, lines


def unit_named(run_dir, name, asked=("video",)):
    for unit in video.units(Path(run_dir), asked):
        if unit.name == name:
            return unit
    raise KeyError(name)


def read_units(run_dir):
    return json.loads((Path(run_dir) / "units.json").read_text(encoding="utf-8"))["units"]


def read_ledger(run_dir):
    return read_lines(Path(run_dir) / "ledger.jsonl")


def plain(reason):
    """A failure reason a person reads: plain words, no codes, no paths, ends on a next step."""
    text = (reason or "").strip()
    assert text and text[-1] in ".?!" and len(text) < 220, text
    for bad in ("AF-", "P4-", ".py", "/", "\\", "http", "{", "}", "HTTP ", "429", "402", "401", "403"):
        assert bad not in text, (bad, text)
    return text
