#!/usr/bin/env python3
"""U40: the switch, and the client's answers become the engine's order.

U40-A1  four checks on one clean install: the four rows below
U40-A2  with the switch off a fake order runs on the old flow, from the chat and from the mini app, and
        no engine item is made
U40-A3  with it on a fake order runs on the engine from the first question to the delivery inside the
        time of R-TIME-2: 60 seconds and 3 minutes of video, each in under 6 minutes; a planted pause
        that makes the pictures run one after the other turns that check red
U40-A4  an order that was started with the switch off, and then switched on, finishes on the old flow;
        an order that was started on the engine finishes on the engine, whatever the switch says
U40-A5  R-BUILD-1: the build ledger has one row for every unit; nothing is done without a checker that is
        not its builder and a test command that passed; nothing is on main without the batch merger

Every run is the shipped code on a clean install: a fresh scratch folder with the skill, the model lists
and Skill 74 copied from the branch under test, a scratch home and no old run folders. The answers go in
through the two real doors, `factory.py card` and `studio_bridge.py poll`, and `factory.py resume` works
the run with every part of the engine. Pictures, songs, voices and clips come from the fake KIE and words
from the fake writer, both on this computer: no network, no key, no spend. FFmpeg cuts, joins and polishes
real files. Time is a planted clock: a job of the fake KIE takes 30 seconds, and time stands still while a
call or a program on this computer is still at work.

What this cannot prove: how long FFmpeg, the writers and the uploads take (they take no time on the planted
clock); that the real makers take these requests; that a real chat or a real studio page shows the cards (a
scripted client answers them here, and test_ds_u21.py has the places); that a picture or a song is any good.

R-BUILD-1 over a real build: DS_BUILD_LEDGER=<the ledger file> [DS_BUILD_RECEIPTS=<folder with qc/>]

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u40.py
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
import contextlib
import functools
import http.server
import io
import json
import math
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILLS = SKILL.parent
LISTS = ("66-kie-image", "67-kie-video", "68-kie-audio")
GB = 1024 ** 3
RATE = 8000
JOB_S = 30                     # R-TIME-2: every job of the fake KIE takes this long
TIME_2 = 360                   # and a run is over in less than this
LOCKED = "Locked in. I am starting now."
CLIENT, STRANGER = "c-" + "a" * 32, "c-" + "b" * 32
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg is not on this computer")
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not on this computer")

STORY = """## STORY
1. MAYA counts every dollar in the KITCHEN before dawn.
2. TASHA walks into the KITCHEN with a box and asks MAYA to teach the class.
3. MAYA hands the COOKIE KIT to TASHA in the SHOP.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face, freckles
Hair: dark braids tied back with a red scarf
Build: short and strong
Voice: low, warm and steady
Outfits:
- denim apron over a cream sweater

### TASHA
Age: 41
Face: olive skin, sharp cheekbones
Hair: short black curls
Build: tall and slim
Voice: bright and quick
Outfits:
- mustard cardigan and black trousers

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter

### SHOP
What it looks like: a bright corner shop with a blue door and full shelves

### STREET
What it looks like: a narrow street with old brick houses and one tall tree

### HALLWAY
What it looks like: a dim hallway with a coat rack and a yellow lamp

## KEY PROPS
### RED APRON
What it is: a worn denim apron with a pocket full of wooden spoons

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin of cookie cutters; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera, hopeful mood.
"""
CHORUS = """[Chorus]
We rise above the noise tonight
We hold the line and burn the light
No storm can take what we have found
We rise together, safe and sound"""
VERSES = ("""I packed my bag and left the town
The rain was falling on my face
I did not turn to look behind
I found a quieter, kinder place""", """The morning came in silver light
I heard a new song in the air
The fear went out with each small step
I stood up tall and walked away""", """The kitchen light was burning low
I counted every coin I had
You came along and took my hand
And now the tin is full again""")
FILLER = "The face turns slowly to the window while the hands keep moving over the steel counter. " * 60


# ── a clean install ─────────────────────────────────────────────────────────

def copy_install(skills, tree=SKILLS):
    """What a client's computer has: the skill, Skill 74, the three model lists, the shared tools."""
    junk = shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules")
    for name in (SKILL.name, "74-kie-live-adapter"):
        shutil.copytree(tree / name, skills / name, ignore=junk)
    for name in LISTS:
        (skills / name).mkdir()
        shutil.copy(tree / name / "models.json", skills / name)
    (skills / "shared-utils").mkdir()
    for path in (tree / "shared-utils").iterdir():
        if path.suffix in (".py", ".sh"):
            shutil.copy(path, skills / "shared-utils")
    return skills / SKILL.name


@pytest.fixture(scope="module")
def install(tmp_path_factory):
    skill = copy_install(tmp_path_factory.mktemp("u40-clean-install") / "skills")
    sys.path[:0] = [str(skill / "scripts" / "core"), str(skill.parent / "shared-utils"),
                    str(skill / "shared-bridge")]
    import studio_bridge
    from choice_card.intake_card import delivery_outbox, questionnaire
    from intake_preflight import card_session_cli, factory
    from engine import (decisions, deliver, ladder, ledger, meter, pauses, planner, polish, progress,
                        reminders, sender, song, story, timings, tv_drama, video_happywan, writers)
    from engine.testing.fake_kie import FakeClock, FakeKie
    from engine.testing.fake_writer import FakeWriter
    assert Path(factory.__file__).resolve().is_relative_to(skill.resolve())
    return SimpleNamespace(
        skill=skill, bridge=studio_bridge, outbox=delivery_outbox, card=questionnaire, chat=card_session_cli,
        factory=factory, decisions=decisions, deliver=deliver, ladder=ladder, ledger=ledger, meter=meter,
        pauses=pauses, planner=planner, polish=polish, progress=progress, reminders=reminders, sender=sender, song=song,
        story=story, timings=timings, tv=tv_drama, happy=video_happywan, writers=writers, FakeClock=FakeClock,
        FakeKie=FakeKie, FakeWriter=FakeWriter, settings=skill / "references" / "engine-settings.json",
        engine=ledger.engine, workers=ledger._workers)


def switch(install, on):
    """What the operator does: one word in one file."""
    install.settings.write_text(json.dumps({"engine_enabled": on}) + "\n", encoding="utf-8")


# ── real files, made here ───────────────────────────────────────────────────

_made = {}


def ffmpeg(name, *args):
    """The bytes of a small real file; each kind is made once."""
    if name not in _made:
        folder = Path(os.environ["DS_U40_FILES"])
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(folder / name)], check=True,
                       capture_output=True)
        _made[name] = (folder / name).read_bytes()
    return _made[name]


def picture():
    return ffmpeg("picture.png", "-f", "lavfi", "-i", "color=c=olive:s=64x64", "-frames:v", "1")


def clip(length, wide):
    size = "128x72" if wide else "72x128"
    return ffmpeg("clip-%g-%s.mp4" % (length, size), "-f", "lavfi", "-i", "color=c=olive:s=%s:r=24" % size,
                  "-f", "lavfi", "-i", "sine=frequency=440", "-t", "%g" % length, "-pix_fmt", "yuv420p",
                  "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac")


@functools.lru_cache(maxsize=None)
def tone(length_s, number=0):
    """A real sound of this many seconds; `number` tells one from another."""
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", None))
        step = b"".join(int(6000 * math.sin(2 * math.pi * k * (440 + number) / RATE)).to_bytes(
            2, "little", signed=True) for k in range(RATE))
        f.writeframes((step * (int(length_s) + 1))[:round(length_s * RATE) * 2])
    return out.getvalue()


# ── the two makers, on this computer ────────────────────────────────────────

def fake_kie(install, clock):
    """KIE as the engine meets it: every kind of job gives back a real file of the length it asked for."""
    class Kie(install.FakeKie):
        def rule(self, text, status=False):
            if not status and install.timings.TIMING in text:            # word times are answered at once
                return {"sync": {"alignedWords": self.sung(self.jobs[json.loads(text)["input"]["task_id"]])}}
            return super().rule(text, status)

        def sung(self, job):
            """Suno's word times: the words of the sheet spread over the song, a breath after each line."""
            lines = [line for line in install.song.strip_mark(job["input"]["lyrics"]).splitlines()
                     if line and not line.startswith("[")]
            each, words = self.length(job) / len(lines), []
            for n, line in enumerate(lines):
                said = line.split()
                step = (each - 0.6) / len(said)
                words += [{"word": word, "success": True, "startS": round(n * each + 0.3 + k * step, 3),
                           "endS": round(n * each + 0.3 + (k + 1) * step, 3)} for k, word in enumerate(said)]
            return words

        @staticmethod
        def length(job):
            return float(job["input"].get("duration") or 0)

        def _info(self, task):
            told = super()._info(task)
            job, data = self.jobs.get(task), told.get("data") or {}
            if data.get("state") == "success":
                link = "%s/files/%s/%%s" % (self.url, task)
                if job["model"] == install.timings.SPLIT:
                    rows = {"resultUrls": [link % "a_Instrumental.wav", link % "a_Vocals.wav"]}
                elif job["model"].startswith("ai-music-api/"):
                    rows = {"data": [{"id": "%s-%d" % (task, n), "audio_url": link % ("%d.wav" % n)}
                                     for n in (1, 2)]}
                else:
                    rows = {"resultUrls": [link % ("1" + self.kind(job))]}
                data["resultJson"] = json.dumps(rows)
            return told

        @staticmethod
        def kind(job):
            return (".wav" if job["model"] == install.tv.MODEL_VOICE else
                    ".mp4" if "duration" in job["input"] else ".png")

        def answer(self, method, path, body):
            if not path.startswith("/files/"):
                return super().answer(method, path, body)
            _, _, task, name = path.split("/")
            job, number = self.jobs[task], int(task.split("-")[1])
            if job["model"] == install.tv.MODEL_VOICE:
                said = " ".join(row["text"] for row in job["input"]["dialogue"])
                return 200, tone(round(len(re.sub(r"\[[^]]*\]", "", said).split()) / 2.5, 2))
            if name.endswith(".wav"):
                return 200, tone(self.length(job) or 60.0, 10 * number + int(re.sub(r"\D", "", name) or 0))
            if name.endswith(".mp4"):
                return 200, clip(self.length(job), "16:9" in job["request"])
            return 200, picture() + task.encode()

    kie = Kie(clock)
    kie.credits, kie.seconds = 10 ** 6, JOB_S
    return kie


def sheet(seconds):
    """A song sheet for this length: 2 choruses in a minute, 3 in three minutes (R-SONG-5)."""
    middle = [part for n, words in enumerate(VERSES[:3 if seconds > 90 else 2], 1)
              for part in ("[Verse %d]\n%s" % (n, words), CHORUS)]
    return "\n\n".join(["[Spoken Intro]\nThe phone rang at midnight and I almost let it go.", *middle,
                        "[Spoken Outro]\nAnd that is where the story starts for us.", "[End]"])


def spoken(seconds, extra=""):
    """A script of plain lines, as factory.py asks for them: 9 words and a breath are 4 seconds."""
    out = []
    for n in range(round(seconds / 4)):
        if n % 15 == 0:
            out += ["ACT %d" % (n // 30 + 1), "SCENE: the KITCHEN, night"]
        out.append("%s (quietly): Line %d is said here in the kitchen right now%s" % (
            "TASHA" if n % 2 else "MAYA", n + 1, extra if n == 1 else ""))
    return "\n".join(out)


def written(brief):
    """A clip prompt that follows its brief, and is as short as it may be."""
    said = [found[1] for found in (
        re.search(r"in the beats:\n(.*)", brief), re.search(r"word for word:\n(Audio1.*)", brief)) if found]
    said += re.findall(r"(?m)^[\d.]+-[\d.]+ s: .*$", brief)
    text = "\n".join(said + ["Camera and look: slow push in, warm amber light."])
    least = int(re.search(r"whole prompt is (\d+)", brief)[1])
    return (text + (" " + FILLER)[:max(0, least + 40 - len(text))].rstrip() + ". ...")[:least + 60]


def writes(seconds):
    """The fake writer does what its brief says; the fake checker says yes."""
    def words(body):
        said = body["messages"][-1]["content"]
        head = said.split("\n")[0]
        if head.startswith("CHECK "):
            return "PASS"
        if head.startswith("WRITE bible"):
            return STORY
        if head.startswith("WRITE lyrics-"):
            return sheet(seconds)
        if head.startswith("WRITE script-"):
            assert "No JSON and no curly brackets" in said, said[:300]
            wish = re.search(r"wants this changed: (.*)", said)
            return spoken(seconds, " " + wish[1] if wish else "")
        if head.startswith("WRITE reference-plan"):
            return "no extra pictures"
        if head.startswith("WRITE prompt-pictures-"):
            return "\n".join(re.findall(r"(?m)^([a-z]+-\d+\S*): ", said.split("The pictures:")[1]))
        if head.startswith("WRITE prompt-clip-"):
            return written(said.split("Guidance:")[0])
        if head.startswith("WRITE post-text"):
            return "A tin of cookie cutters, and a whole new day. Watch the story."
        return "A calm picture in warm light. " + FILLER[:700].rstrip() + "."
    return words


# ── the client, and the studio's own service ────────────────────────────────

class Client:
    """Answers every card the way it is told to: the recommended answer, or what the script says."""

    def __init__(self, says=None):
        self.says, self.seen = dict(says or {}), []

    def show(self, folder, card, mark):
        if card["status"] == "open":
            self.seen.append((Path(folder).name, card["id"], card["ask"], card["show"]))
        return {}

    def look(self, folder, card, mark):
        return self.says.get(card["id"], card["recommended"] or "Yes")

    def cards(self, run=None):
        return [card for name, card, *_ in self.seen if run in (None, name)]


class Service:
    """The studio service as the bridge meets it, on 127.0.0.1: one waiting order and its files."""

    def __init__(self):
        self.orders, self.files, self.line, self.states = {}, {}, None, []
        at = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.reply(None)

            def do_POST(self):
                self.reply(json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}"))

            def reply(self, body):
                status, told, kind = at.answer(self.path, body)
                raw = told if isinstance(told, bytes) else json.dumps(told).encode()
                self.send_response(status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self):                     # no looking up of names here
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def answer(self, path, body):
        kind = "application/json"
        if path.endswith("/checkin"):
            return 200, {"ok": True, "line": self.line}, kind
        found = re.fullmatch(r"/api/studio/orders/([^/]+)(/state)?", path)
        if found and found[2]:
            self.states.append((found[1], body))
            if body["event"] == "claim":
                self.line = None
            return 200, {"ok": True}, kind
        if found and found[1] in self.orders:
            return 200, {"ok": True, "order": self.orders[found[1]]}, kind
        name = next((n for n in self.files if n in path), None)
        return (200, self.files[name], "image/png") if name else (404, {"ok": False}, kind)

    def waits(self, name, order):
        self.orders[name] = dict({"order_id": name, "client_id": CLIENT, "state": "waiting",
                                  "title": "Cookie Kit"}, **order)
        self.line = 'DRAMA_ORDER %s "Cookie Kit"' % name


# ── the engine on that install ──────────────────────────────────────────────

class Killed(BaseException):
    """The engine died here."""


class Studio:
    """One client's computer: two doors for an order, and the engine behind them."""

    def __init__(self, install, tmp, patch):
        self.at, self.tmp, self.patch = install, tmp, patch
        self.clock = install.FakeClock(time.time())
        self.kie, self.writer = fake_kie(install, self.clock.time), install.FakeWriter(self.clock.time)
        self.service, self.client = Service(), Client()
        self.runs = tmp / "openclaw" / "drama-runs"
        self.others = set(threading.enumerate())
        self.dead = lambda: False

    def close(self):
        self.kie.close()
        self.writer.close()
        self.service.server.shutdown()
        self.service.server.server_close()

    # -- the clock: it stands still while a call or a program is at work
    def rest(self, seconds):
        until = time.monotonic() + 120
        while set(threading.enumerate()) - self.others:
            assert time.monotonic() < until, [t.name for t in set(threading.enumerate()) - self.others]
            time.sleep(0.0005)
        if self.dead():
            raise Killed
        self.clock.sleep(seconds)
        assert self.clock.time() - self.start < 3600, "the run never came to rest: %s" % self.held()

    # -- the two doors
    def factory(self, *args):
        """factory.py with these arguments: (exit code, what it printed)."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.at.factory.main([str(a) for a in args])
        return code, out.getvalue().strip()

    def chat(self, name="chat", say=(), target=None):
        """A whole chat, one message after the other, up to the last one. Gives back the run."""
        run, more = self.runs / name, ["--target", target] if target else []
        code, shown = self.factory("card", "--step", "--run-dir", run, *more)
        for n in range(40):
            assert code == 0, shown
            state = json.loads((run / "control/intake-session.json").read_text(encoding="utf-8"))
            if state["done"]:
                return run, shown
            words = dict({"offer": "Cookie Kit - a red tin of cookie cutters. $20", "permission": "yes",
                          "audience": "Moms who bake with their children.", "recap": "lock it in",
                          "deliverables": "$25"}, **dict(say)).get(state["pending"]["id"], "recommended")
            code, shown = self.factory("card", "--step", "--run-dir", run, "--reply", words, *more)
        raise AssertionError("the chat never ended: %s" % shown)

    def page(self, name, order):
        """An order of the mini app, taken in by the bridge: (exit code, the line for the agent)."""
        if order:
            self.service.waits(name, order)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.at.bridge.main(["poll", "--runs", str(self.runs), "--skill-root", str(self.at.skill),
                                        "--base-url", self.service.url, "--db", str(self.tmp / "studio.db")])
        return code, json.loads(out.getvalue()) if out.getvalue().strip() else None

    # -- the engine
    def resume(self, *args, seconds=60, dead=lambda: False):
        """`factory.py resume` until nothing moves by itself: (exit code, what it says)."""
        self.writer.words = writes(seconds)
        self.clock.now = max(self.clock.now, time.time())
        self.start, self.dead = self.clock.time(), dead
        try:
            code, told = self.factory("resume", *args)
            return code, json.loads(told)
        except Killed:
            until = time.monotonic() + 120
            while set(threading.enumerate()) - self.others:
                assert time.monotonic() < until, "a call never came back after the kill"
                time.sleep(0.0005)
            return None, None
        finally:
            self.dead = lambda: False

    def read(self, run):
        return self.at.ledger.Ledger(run, self.clock.time)

    def held(self):
        """What the listed runs are waiting for."""
        return "\n".join("%s: %s\n%s" % (Path(folder).name, [
            (i["id"], i["status"], i.get("error"), [w for w in i["waits_for"] if w not in run.items or run.items[w]["status"] != "done"])
            for i in run.items.values() if i["status"] != "done"], [
            (d["id"], d["status"], d.get("answer"), d.get("shown")) for d in run.decisions.values()])
            for folder in self.at.ledger.open_runs() for run in [self.read(folder)]) + "\n" + str(
                self.client.seen)[:600] + "".join("\n%s" % line for folder in self.at.ledger.open_runs()
                                                 for line in lines_of(folder) if line.get("error"))[:3000]


@pytest.fixture
def studio(install, tmp_path, monkeypatch):
    a, tmp = install, tmp_path
    one = Studio(a, tmp, monkeypatch)
    for name in [n for n in os.environ if n.startswith(("OPENCLAW", "KIE_", "DS_", "OPENROUTER", "DEEPSEEK"))]:
        if name not in ("OPENCLAW_PLATFORM", "DS_U40_FILES"):
            monkeypatch.delenv(name)
    (tmp / "data").mkdir()
    for name, value in {
            "HOME": tmp / "home", "DS_U40_FILES": tmp, "OPENCLAW_HOME": tmp / "openclaw",
            "OPENCLAW_DATA_ROOT": tmp / "data", "DSAF_GOVERNOR_DIR": tmp / "counter",
            "KIE_LIVE_CACHE_DIR": tmp / "cache", "KIE_API_KEY": "not-a-real-key",
            "KIE_LIVE_ADAPTER_MODE": "active", "KIE_LIVE_API_BASE": one.kie.url,
            "KIE_LIVE_UPLOAD_BASE": one.kie.url, "KIE_LIVE_MIN_SPACING": "0", "DS_KEY": "not-a-real-key",
            "DRAMA_STUDIO_STATE": tmp / "studio-state", "OPENROUTER_API_KEY": "not-a-real-key",
            "DS_ROAD_OPENROUTER_URL": one.writer.url + "/v1"}.items():
        monkeypatch.setenv(name, str(value))
    (tmp / "home").mkdir()
    road = json.loads((a.skill / "references/writer-roads.json").read_text(encoding="utf-8"))["roads"][
        "openrouter"]
    one.writer.models = [{"id": road[who], "context_length": 10 ** 6, "max_output_tokens": 64000}
                         for who in ("writer", "checker")]
    nap = one.clock.sleep
    monkeypatch.setitem(sys.modules, "singing_detector", None)      # as on a computer without numpy
    monkeypatch.setattr(a.ledger, "engine", functools.partial(
        a.engine, clock=one.clock.time, sleep=one.rest))
    monkeypatch.setattr(a.ledger, "BEAT_S", 1.0)
    monkeypatch.setattr(a.pauses, "SLEEP", nap)
    monkeypatch.setattr(a.ladder, "SLEEP", nap)
    monkeypatch.setattr(a.sender, "work", a.sender.Sender(sleep=nap).work)
    monkeypatch.setattr(a.pauses, "work", a.pauses.Pauses().work)
    monkeypatch.setattr(a.decisions, "FACES", {"chat": (one.client.show, one.client.look)})
    monkeypatch.setattr(a.decisions, "_calls", {})
    monkeypatch.setattr(a.progress, "work", lambda run: False)      # test_ds_u22.py has the message
    monkeypatch.setattr(a.polish, "_engine", lambda run: a.polish.composers.FFMPEG_FALLBACK)
    monkeypatch.setattr(a.meter, "METER", a.meter.Meter(
        memory=lambda: (64 * GB, 60 * GB), used_by=lambda pid: 0, files=lambda: 4096,
        disk=lambda folder: 10 ** 12))
    a.writers._POOLS.clear()
    one.others = set(threading.enumerate())
    switch(a, True)
    yield one
    switch(a, False)
    one.close()


# ── reading a run back ──────────────────────────────────────────────────────

def lines_of(run):
    return [json.loads(line) for line in (Path(run) / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]


def took(run):
    """Seconds on the planted clock from the first line of the ledger to the last thing that was made."""
    lines = lines_of(run)
    return max(line["at"] for line in lines if line["event"] in ("move", "decision")) - lines[0]["at"]


def delivered(studio, run):
    """The run is over: everything is made and the finished video is in the delivery folder."""
    end = studio.read(run)
    open_ = {i["id"]: (i["status"], i.get("error")) for i in end.items.values() if i["status"] != "done"}
    assert end.finished(), (open_, {d["id"]: d["status"] for d in end.decisions.values()})
    assert studio.at.ledger.open_runs() == [] or str(run) not in studio.at.ledger.open_runs()
    assert (Path(run) / "delivery" / "video.mp4").stat().st_size > 1000
    return end


def once_each(studio, run):
    """No job was paid for twice: every item has one job, and KIE took no other."""
    jobs = [job["task_id"] for item in studio.read(run).items.values() for job in item["jobs"]]
    assert len(jobs) == len(set(jobs)) == len(studio.kie.jobs), (len(studio.kie.jobs), [
        (item["id"], [job["task_id"] for job in item["jobs"]]) for item in studio.read(run).items.values()
        if item["jobs"]], [(k, j["model"]) for k, j in studio.kie.jobs.items()])


def answers(install, picks=(), more=(), ids=True):
    """The order as studio.js locks it in: a reply for every screen on the way, the recommended one unless
    `picks` names another, with the details of `more` as its second line; then the "yes" of the recap."""
    card = install.card.Questionnaire(install.card.load_questions(), {"ultra_priced": True, "own_plan_ready": True})
    picks, more = dict(PICKS, **dict(picks)), dict(more)
    said, replies = {}, []
    while True:
        q = next((q for q in card.path(said) if q["id"] not in said), None)
        if q is None:
            break
        name = q["id"]
        if q["kind"] == "text":
            said[name] = {"text": picks[name]}
            reply = picks[name]
        elif q["kind"] == "two-part":
            said[name] = more.get(name, {"items": ["The video"], "spend": 25})
            reply = "Changed\n" + json.dumps(said[name])
        else:
            options = card.options_for(q, said)
            n = picks.get(name) or card.recommended_option(q, said)
            said[name] = {"n": n, "text": options[n - 1]["text"]}
            reply = "%d. %s" % (n, options[n - 1]["text"]) + (
                "\n" + json.dumps(more[name]) if name in more else "")
        replies.append(reply)
    return {"replies": replies + ["yes"], "reply_ids": list(said) + [""]}


PICKS = {"offer": "Cookie Kit - a red tin of cookie cutters. $20", "link": "https://example.com/kit",
         "audience": "Moms who bake with their children.", "permission": 1}
CAST = {"characters": {"rows": [{"name": "Maya", "about": "34, tired but hopeful"},
                                {"name": "Tasha", "about": "a baker who laughs"}]},
        "voice": {"voices": [2, 1]}}


def one_by_one(studio):
    """The planted pause: a picture waits until no other picture is on its way."""
    ledger = studio.at.ledger.Ledger
    can_start = ledger.can_start

    def waits(run, item):
        return can_start(run, item) and not (item["kind"] == "picture" and any(
            other["kind"] == "picture" and other["status"] in ("ready", "sending", "sent")
            for other in run.items.values()))
    studio.patch.setattr(ledger, "can_start", waits)


# ── U40-A3: from the first question to the delivery, inside the time of R-TIME-2 ──

@needs_ffmpeg
@pytest.mark.parametrize("seconds", (60, 180))
def test_u40_a3_a_chat_becomes_a_delivered_song_video_in_time(studio, seconds):
    run, shown = studio.chat(say={"length": {60: "1", 180: "4"}[seconds]}, target="123456")
    assert shown == LOCKED                                      # and nothing else is said
    assert studio.at.outbox.load_origin(str(run))["conversation_id"] == "123456"
    code, told = studio.resume("--all", seconds=seconds)
    assert code == 0 and told["reason_code"] == "resumed", told
    end = delivered(studio, run)
    assert end.order["length_s"] == seconds and end.order["video"] == "music"
    print("R-TIME-2: %d seconds of video in %d seconds" % (seconds, took(run)))
    assert took(run) < TIME_2
    once_each(studio, run)
    cards = studio.client.cards("chat")
    assert [c for c in cards if not c.startswith("money")] == [
        "script-ok", "song-choice", "pictures-ok", "delivery"]
    # the words are a page to read: the story, and the song without its own marks
    page = Path(next(show for _, card, _, show in studio.client.seen if card == "script-ok")[0]["file"])
    text = page.read_text(encoding="utf-8")
    assert text.startswith("1. MAYA counts every dollar") or "MAYA counts every dollar" in text.split("\n")[0]
    assert "We rise above the noise tonight" in text and "ONE LONG SCENE" not in text


@needs_ffmpeg
@pytest.mark.parametrize("seconds", (60, 180))
def test_u40_a3_a_pause_that_makes_pictures_one_after_the_other_is_too_slow(studio, seconds):
    one_by_one(studio)
    run, _ = studio.chat(say={"length": {60: "1", 180: "4"}[seconds]})
    studio.resume("--all", seconds=seconds)
    delivered(studio, run)
    print("R-TIME-2, planted: %d seconds of video in %d seconds" % (seconds, took(run)))
    assert not took(run) < TIME_2


@needs_ffmpeg
def test_u40_a3_a_mini_app_order_becomes_a_delivered_song_video_in_time(studio):
    code, line = studio.page("r_0a1b2c3d", answers(studio.at))
    run = studio.runs / "r_0a1b2c3d"
    assert code == 0 and line["run_dir"] == str(run.resolve())
    assert line["next"].endswith("factory.py resume --run-dir %s" % run.resolve())
    code, told = studio.resume("--run-dir", run)
    assert code == 0, told
    delivered(studio, run)
    assert took(run) < TIME_2
    once_each(studio, run)


@needs_ffmpeg
@pytest.mark.parametrize("seconds", (60, 180))
def test_u40_a3_a_mini_app_order_becomes_a_delivered_tv_drama_in_time(studio, seconds):
    code, line = studio.page("r_0a1b2c3d", answers(
        studio.at, {"video_kind": 2, "length": {60: 1, 180: 4}[seconds]}, CAST))
    run = studio.runs / "r_0a1b2c3d"
    assert code == 0, line
    code, told = studio.resume("--run-dir", run, seconds=seconds)
    assert code == 0, told
    end = delivered(studio, run)
    print("R-TIME-2, TV drama: %d seconds of video in %d seconds" % (seconds, took(run)))
    assert took(run) < TIME_2
    once_each(studio, run)
    assert [c for c in studio.client.cards() if not c.startswith("money")] == [
        "script-ok", "pictures-ok", "sound-ok", "delivery"]
    voices = json.loads((run / "sound" / "voices.json").read_text(encoding="utf-8"))
    print(voices, end.order["voices"])
