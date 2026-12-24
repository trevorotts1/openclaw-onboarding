"""Fakes and fixtures for U16 (speech and voice lane). No network beyond a fake Fish on localhost;
no real key; no paid call; every writer, Fish reply and program is a fake."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
PRES = SCRIPTS.parent
APP = PRES / "intake" / "interview-app"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from runner import unit_api  # noqa: E402
from runner.lanes import speech  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402
from runner.unit_api import Answer, Given  # noqa: E402


def wait_for(check, timeout=15.0, every=0.01):
    end = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < end, "waited too long"
        time.sleep(every)


# --------------------------------------------------------------------------------------------------
# a run folder with a plan outline
# --------------------------------------------------------------------------------------------------

def outline_for(count, title="The Quiet Habit", minutes=None, signature=True):
    if minutes is None:
        minutes = 90 if count >= 100 else (45 if count >= 30 else 20)
    slides = []
    if signature:
        names = [("avatar", "PAIN"), ("story", "STORY"), ("teaching", "TEACH"), ("pitch", "OFFER")]
        per = [count // 4] * 4
        for i in range(count - sum(per)):
            per[-1] += 1
        number = 0
        for (phase, _stage), size in zip(names, per):
            for i in range(size):
                number += 1
                tags = []
                if i == 0:
                    tags.append("PHASE-LABEL")
                if number == 1 or (i == 0 and phase != "avatar"):
                    tags += ["CENTRAL-HOOK" if number == 1 else "SECTION-HOOK"]
                if phase == "teaching":
                    tags.append("STEP-%d" % (i + 1))
                slides.append({
                    "slide": number, "phase": phase, "label_slide": i == 0,
                    "title": "Talk point %d" % number,
                    "body": "Slide %d of the talk." % number,
                    "purpose": "Make point %d land." % number,
                    "suggested_image": "A clear picture for slide %d." % number,
                    "tags": tags,
                })
        deck_type = "signature_presentation"
    else:
        opening = max(1, int(round(count * 0.15)))
        closing = max(1, int(round(count * 0.15))) if count >= 3 else 0
        for number in range(1, count + 1):
            phase = "opening" if number <= opening else ("close" if number > count - closing else "body")
            slides.append({
                "slide": number, "phase": phase, "label_slide": number == 1,
                "title": "Talk point %d" % number,
                "body": "Slide %d of the talk." % number,
                "purpose": "Make point %d land." % number,
                "suggested_image": "A clear picture for slide %d." % number,
                "tags": ["HOOK"] if number == 1 else [],
            })
        deck_type = "presentation"
    return {
        "deck_type": deck_type,
        "title": title,
        "slide_count": count,
        "minutes": minutes,
        "hook_package": {"central_hook": "Small steps keep the promise you made to yourself.",
                         "section_hooks": ["You already know the ache of stopping."]},
        "slides": slides,
    }


def seed_outline_done(run_dir):
    """A finished plan/outline in the ledger, as the plan lane leaves it (the lane's AFTER unit)."""
    with RunFolder(Path(run_dir)) as folder:
        folder.resume([("plan", "plan/outline")])
        folder.ledger.send("done", "plan", "plan/outline", rung=1, file="plan/outline.json",
                           credits=0.0, dollars=0.0).result()
        folder.tick()
    return Path(run_dir)


def make_run(tmp_path, count=30, *, asked=("speech",), title="The Quiet Habit", minutes=None,
             signature=True, intake_extra=None, intake=None):
    path = Path(tmp_path) / "run"
    RunFolder.create(path, run="run-1", title=title, asked=list(asked))
    outline = outline_for(count, title=title, minutes=minutes, signature=signature)
    (path / "plan").mkdir(parents=True, exist_ok=True)
    (path / "plan" / "outline.json").write_text(json.dumps(outline, indent=1), encoding="utf-8")
    doc = {
        "title": title,
        "duration_min": outline["minutes"],
        "tone": "warm and direct",
        "deliverables": ["script", "voice"],
        "voice": "studio",
        "speech_speed_preference": "default",
    }
    if intake is not None:
        doc = dict(intake)
    if intake_extra:
        doc.update(intake_extra)
    (path / "plan" / "intake.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return path


# --------------------------------------------------------------------------------------------------
# fake writers
# --------------------------------------------------------------------------------------------------

class BulkWriter:
    """Answers each script slide with the number of words the prompt asks for."""

    def __init__(self, bar=None, delay=0.0, words=None):
        self.lock = threading.Lock()
        self.calls = []
        self.bar = bar
        self.delay = delay
        self.words = words
        self.active = 0
        self.most_active = 0

    def write(self, shared, own, pictures=()):
        with self.lock:
            self.calls.append({"shared": shared, "own": own})
            self.active += 1
            self.most_active = max(self.most_active, self.active)
        try:
            if self.bar is not None:
                self.bar.wait(20)
            if self.delay:
                time.sleep(self.delay)
            match = re.search(r"Write about (\d+) words", own)
            want = int(match.group(1)) if match else 60
            if self.words is not None:
                return Answer(self.words(own, want))
            number = re.search(r"Slide (\d+) of \d+", own)
            lead = "slide%s" % (number.group(1) if number else "x")
            base = [lead] + ("clear words land with warmth and care and steady rhythm").split()
            words = (base * (want // len(base) + 2))[:want]
            return Answer(" ".join(words) + ".")
        finally:
            with self.lock:
                self.active -= 1


class StrongWriter:
    """Answers the stitch pass with a JSON changes list (empty means joins are fine)."""

    def __init__(self, changes=None, raw=None, error=None):
        self.calls = []
        self.changes = changes if changes is not None else []
        self.raw = raw
        self.error = error

    def write(self, shared, own, pictures=()):
        self.calls.append({"shared": shared, "own": own})
        if self.error is not None:
            raise self.error
        if self.raw is not None:
            return Answer(self.raw)
        changes = self.changes(own) if callable(self.changes) else self.changes
        return Answer(json.dumps({"changes": changes}))


class FakeWriters:
    """Runner-compatible writers object: bulk units get the bulk writer, strong get the strong."""

    def __init__(self, bulk=None, strong=None):
        self.bulk = bulk if bulk is not None else BulkWriter()
        self.strong = strong if strong is not None else StrongWriter()

    def writer_for(self, unit, rung):
        if unit.kind == "strong":
            return self.strong
        if unit.kind == "bulk":
            return self.bulk
        return None


class Room:
    def __init__(self, capacity=1000):
        self.capacity = capacity

    def room(self, in_flight):
        return max(0, self.capacity - in_flight)

    def heavy_fits(self, kind, in_flight):
        return True


# --------------------------------------------------------------------------------------------------
# fake Fish Audio on localhost
# --------------------------------------------------------------------------------------------------

def fake_mp3():
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + (b"fish-audio-frame" * 900)


class FakeFish:
    """A fake Fish Audio /v1/tts that allows `allow` calls at once and answers 429 past that."""

    def __init__(self, allow=5, busy_first=0, delay=0.02, force_429_for=(), first_statuses=(),
                 bad_content_type=False, hold_until_over=False):
        self.allow = int(allow)
        self.hold_until_over = bool(hold_until_over)
        self._over_event = threading.Event()
        self.busy_first = int(busy_first)
        self.delay = float(delay)
        self.force_429_for = set(force_429_for)
        self.first_statuses = list(first_statuses)
        self.bad_content_type = bool(bad_content_type)
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = []
        self.refused = []
        self.seen = 0
        self.server = None
        self.thread = None
        self._url = ""

    @property
    def url(self):
        return self._url

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep test output quiet
                return

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = {}
                with fake.lock:
                    fake.seen += 1
                    n = fake.seen
                    fake.active += 1
                    fake.max_active = max(fake.max_active, fake.active)
                    over = fake.active > fake.allow
                    if over:
                        fake._over_event.set()
                    forced = n <= fake.busy_first or body.get("reference_id") in fake.force_429_for
                    planned = fake.first_statuses.pop(0) if fake.first_statuses else None
                try:
                    if planned is not None and planned != 429:
                        payload = json.dumps({"error": "status_%d" % planned}).encode()
                        self.send_response(planned)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                    if planned == 429:
                        forced = True
                    if forced or over:
                        with fake.lock:
                            fake.refused.append({"model": self.headers.get("model"), "body": body,
                                                 "over": over, "forced": forced})
                        payload = json.dumps({"error": "concurrency_exceeded"}).encode()
                        self.send_response(429)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("x-fish-error-code", "concurrency_exceeded")
                        self.send_header("Retry-After", "0.03")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                    if fake.hold_until_over:
                        fake._over_event.wait(timeout=10)
                    time.sleep(fake.delay)
                    with fake.lock:
                        fake.calls.append({"path": self.path, "model": self.headers.get("model"),
                                           "auth": bool(self.headers.get("Authorization")),
                                           "body": body})
                    if fake.bad_content_type:
                        payload = json.dumps({"oops": "not audio"}).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                        return
                    audio = fake_mp3()
                    self.send_response(200)
                    self.send_header("Content-Type", "audio/mpeg")
                    self.send_header("Content-Length", str(len(audio)))
                    self.end_headers()
                    self.wfile.write(audio)
                finally:
                    with fake.lock:
                        fake.active = max(0, fake.active - 1)

        handler = Handler
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def close(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self.thread is not None:
            self.thread.join(timeout=2)
            self.thread = None


# --------------------------------------------------------------------------------------------------
# fake run_program for the wrapped local scripts
# --------------------------------------------------------------------------------------------------

def flag(argv, name):
    items = list(argv)
    return items[items.index(name) + 1] if name in items else None


class FakeProgram:
    """Stands in for the wrapped local scripts: records argv, writes the file the script would."""

    def __init__(self, code=0, stderr="", write=True):
        self.code = code
        self.stderr = stderr
        self.write = write
        self.calls = []

    def __call__(self, argv):
        args = [str(a) for a in argv]
        self.calls.append(args)
        if self.code == 0 and self.write:
            script = Path(args[1]).name if len(args) > 1 else ""
            if "build_teleprompter" in script:
                Path(flag(args, "--out")).write_text("<!doctype html><title>Teleprompter</title>",
                                                     encoding="utf-8")
            elif "speech_pdf_chain" in script:
                Path(flag(args, "--out")).write_text("{}", encoding="utf-8")
                Path(flag(args, "--pdf-out")).write_bytes(b"%PDF-1.4 fake speech pdf")
            elif "presenter_guide" in script:
                stage = Path(flag(args, "--run-dir"))
                made = stage / "working" / "deliverables" / "PRESENTER-GUIDE.pdf"
                made.parent.mkdir(parents=True, exist_ok=True)
                made.write_bytes(b"%PDF-1.4 fake presenter guide")
        return types.SimpleNamespace(returncode=self.code, stdout="", stderr=self.stderr)


def real_program(argv):
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True)


# --------------------------------------------------------------------------------------------------
# lane wrappers and unit helpers
# --------------------------------------------------------------------------------------------------

def script_only_lane():
    def units(run_dir, asked):
        return [u for u in speech.units(run_dir, asked) if u.name.split("/")[0] == "script"]
    return types.SimpleNamespace(AFTER=speech.AFTER, units=units)


def voice_pipeline_lane():
    """The voice part of the real lane: script, stitch, tag and voice units."""
    def units(run_dir, asked):
        return [u for u in speech.units(run_dir, asked)
                if u.name.split("/")[0] in ("script", "stitch", "tag", "voice")]
    return types.SimpleNamespace(AFTER=speech.AFTER, units=units)


def unit_named(name, run_dir, asked=("speech",)):
    for unit in speech.units(Path(run_dir), asked):
        if unit.name == name:
            return unit
    raise KeyError(name)


def make_given(unit, run_dir, writer=None, inputs=None, lines=None, **changes):
    fields = dict(unit=unit, run_dir=Path(run_dir), inputs=dict(inputs or {}), writer=writer,
                  write_line=(lines.append if lines is not None else (lambda line: None)),
                  run_program=real_program, alive=lambda: None, overdue=lambda: False)
    fields.update(changes)
    return Given(**fields)


def run_unit(unit, run_dir, writer=None, inputs=None, **changes):
    lines = []
    given = make_given(unit, run_dir, writer=writer, inputs=inputs, lines=lines, **changes)
    result = unit_api.run_once(given)
    return result, lines


def read_ledger(run_dir):
    from runner.ledger import read_lines
    return read_lines(Path(run_dir) / "ledger.jsonl")


def read_units(run_dir):
    return json.loads((Path(run_dir) / "units.json").read_text(encoding="utf-8"))


def plain(reason):
    """A failure reason a person reads: plain words, ends on a next step, no codes or paths."""
    text = (reason or "").strip()
    assert text and text[-1] in ".?!" and len(text) < 220, text
    for bad in ("AF-", "P4-", ".py", "/", "\\", "http", "{", "}", "HTTP ", "429", "402", "401", "403"):
        assert bad not in text, (bad, text)
    return text


def fishless_env(monkeypatch, base_url=None, key="fake-fish-key-not-real", voice="studio-voice-1"):
    """Point the lane at a fake Fish on localhost with a throwaway (non-real) key."""
    if base_url is not None:
        monkeypatch.setenv("FISH_AUDIO_BASE_URL", base_url)
    else:
        monkeypatch.delenv("FISH_AUDIO_BASE_URL", raising=False)
    if key is None:
        monkeypatch.delenv("FISH_AUDIO_API_KEY", raising=False)
    else:
        monkeypatch.setenv("FISH_AUDIO_API_KEY", key)
    if voice is None:
        monkeypatch.delenv("FISH_AUDIO_VOICE_ID", raising=False)
    else:
        monkeypatch.setenv("FISH_AUDIO_VOICE_ID", voice)
    monkeypatch.delenv("FISH_AUDIO_MODEL", raising=False)
