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
import shlex
import shutil
import socketserver
import sqlite3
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
        out.append("%s (quietly): Line %d is said here in the kitchen now%s" % (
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


def writes(seconds, talk=1):
    """The fake writer does what its brief says; the fake checker says yes. `talk` makes the first
    scripts of a TV drama that much too long."""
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
            asked, told, layout = said.partition("Answer in these plain lines and nothing else. No JSON")
            assert told and "JSON" not in asked + layout and "{" not in said, said[:300]
            wish = re.search(r"wants this changed: (.*)", said)
            return spoken(seconds * (talk if head.startswith("WRITE script-0") else 1), " " + wish[1] if wish else "")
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
        """An order of the mini app, taken in by the bridge: (exit code, the line for the agent). Each has a
        claim list of its own: the bridge says one order again until its agent has taken it."""
        if order:
            self.service.waits(name, order)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = self.at.bridge.main(["poll", "--runs", str(self.runs), "--skill-root", str(self.at.skill),
                                        "--base-url", self.service.url, "--db", str(self.tmp / (name + ".db"))])
        return code, json.loads(out.getvalue()) if out.getvalue().strip() else None

    # -- the engine
    def resume(self, *args, seconds=60, talk=1, dead=lambda: False):
        """`factory.py resume` until nothing moves by itself: (exit code, what it says)."""
        self.writer.words = writes(seconds, talk)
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
    jobs = [job["task_id"] for item in studio.read(run).items.values() for job in item["jobs"]
            if job["task_id"] != "nothing-sent"]                # a place that the story does not have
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
    assert "MAYA counts every dollar" in text.split("\n")[0]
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
def test_the_next_episode_is_made_with_the_pictures_of_the_one_before(studio):
    """The page's order for a next episode, all the way: planner.py takes the library over."""
    studio.page("r_0a1b2c3d", answers(studio.at))
    studio.resume("--all")
    delivered(studio, studio.runs / "r_0a1b2c3d")
    before = len(studio.kie.jobs)
    code, line = studio.page("r_0a1b2c3e", answers(studio.at, {"story_source": 2}, {"story_source": {
        "story": "Maya opens a second shop.", "episode_after": "r_0a1b2c3d"}}))
    assert code == 0 and line["order_id"] == "r_0a1b2c3e"
    studio.resume("--all")
    end = delivered(studio, studio.runs / "r_0a1b2c3e")
    made = [job["model"] for job in list(studio.kie.jobs.values())[before:]]
    assert end.order["kept"]["pictures"] and not [m for m in made if m.startswith(("gpt-image", "nano"))], made
    assert "Maya opens a second shop." in end.items["bible"]["brief"]


@needs_ffmpeg
def test_a_star_whose_photo_never_came_is_asked_for_and_no_face_is_made_up(studio):
    """A chat takes no photo, and the page lets the client go on without one."""
    studio.client.says["photo"] = None                          # the client has not looked yet
    run, _ = studio.chat(say={"who_stars": "2", "permission": "yes"})
    place = run / studio.at.factory.engine_order(run)["star_photos"][0]
    studio.resume("--all", dead=lambda: studio.clock.time() - studio.start >= 150)
    held = studio.read(run)
    assert held.decisions["photo"]["status"] == "open" and held.items["bible"]["status"] == "done"
    assert not [item["id"] for item in held.items.values() if item["kind"] == "picture" and item["jobs"]]
    place.parent.mkdir(parents=True)
    place.write_bytes(picture())
    studio.resume("--all")
    end = delivered(studio, run)
    assert end.decisions["photo"]["status"] == "closed" and end.items["face-01"]["file"].endswith("star-photo.jpg")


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
    assert not [name for name in end.items if name.startswith("script-trim")]         # the words fit at once
    assert took(run) < TIME_2
    once_each(studio, run)
    assert [c for c in studio.client.cards() if not c.startswith("money")] == [
        "script-ok", "pictures-ok", "sound-ok", "delivery"]
    voices = json.loads((run / "sound" / "voices.json").read_text(encoding="utf-8"))
    assert voices["voices"] == {who: end.order["voices"][who] for who in ("MAYA", "TASHA")}
    assert len(set(voices["voices"].values())) == 2             # voice 2 for the one, voice 1 for the other
    page = Path(next(show for _, card, _, show in studio.client.seen if card == "script-ok")[0]["file"])
    text = page.read_text(encoding="utf-8")
    assert "MAYA (quietly): Line 1 is said here in the kitchen now" in text and "{" not in text


@needs_ffmpeg
def test_the_words_and_the_pictures_can_be_changed_before_anything_is_made_of_them(studio):
    studio.client.says.update({"script-ok": "Change it: she wears a green coat",
                               "pictures-ok": "Change it: picture 1 should smile"})
    run, _ = studio.chat()
    studio.resume("--all")
    end = delivered(studio, run)
    cards = studio.client.cards()
    assert [c for c in cards if c.startswith(("script", "pictures"))] == [
        "script-ok", "script-ok-2", "pictures-ok", "pictures-ok-2"], cards
    shown = {card: show for _, card, _, show in studio.client.seen}
    assert shown["script-ok-2"][0]["item"] == "lyrics-01-v2"
    assert Path(shown["script-ok-2"][0]["file"]).name.startswith("first-look-")      # a page, not the raw sheet
    before = {s["item"] for s in shown["pictures-ok"]}
    again = {s["item"] for s in shown["pictures-ok-2"]} - before
    assert "face-01-v2" in again and "face-02-v2" not in again
    assert end.items["song-01"]["sheet"] == "lyrics-01-v2"      # the songs are made of the new words
    sent = {i["id"]: first(run, i["id"], "sending") for i in end.items.values() if i["kind"] in ("sound", "clip")}
    assert min(at for name, at in sent.items() if name.startswith("song")) > first(run, "script-ok-2", "answered")
    assert min(at for name, at in sent.items() if name.startswith("clip")) > first(run, "pictures-ok-2", "answered")


@needs_ffmpeg
def test_the_script_and_the_voices_of_a_tv_drama_can_be_changed(studio):
    studio.client.says.update({"script-ok": "Change it: in the garden instead",
                               "sound-ok": "Change it: she says it with hope"})
    studio.page("r_0a1b2c3d", answers(studio.at, {"video_kind": 2}, CAST))
    run = studio.runs / "r_0a1b2c3d"
    studio.resume("--all")
    delivered(studio, run)
    assert [c for c in studio.client.cards() if c.startswith(("script", "sound"))] == [
        "script-ok", "script-ok-2", "sound-ok", "sound-ok-2"]
    words = json.loads((run / "sound" / "words.json").read_text(encoding="utf-8"))
    assert "she says it with hope" in " ".join(line["text"] for line in words["lines"])
    # a line that stays word for word keeps its voice: nothing is paid for twice
    voiced = [job["input"]["dialogue"][0]["text"] for job in studio.kie.jobs.values()
              if job["model"] == studio.at.tv.MODEL_VOICE]
    assert len(voiced) == len(set(voiced)), voiced


@needs_ffmpeg
def test_a_script_that_talks_too_long_is_written_shorter_and_kept_lines_are_paid_once(studio):
    """tv_drama.py asks for a shorter script in JSON, which no writer can hand in: it gets plain lines."""
    studio.page("r_0a1b2c3d", answers(studio.at, {"video_kind": 2}, CAST))
    run = studio.runs / "r_0a1b2c3d"
    studio.resume("--all", talk=1.4)
    end = delivered(studio, run)
    assert end.items["script-trim-01"]["file"].endswith(".json") and "script-trim-02" not in end.items
    voiced = [job for job in studio.kie.jobs.values() if job["model"] == studio.at.tv.MODEL_VOICE]
    assert len(voiced) == len(re.findall("Line", spoken(60 * 1.4)))
    assert abs(end.items["voice-track"]["master_length_s"] - 60) <= 6


@needs_ffmpeg
def test_a_tv_drama_without_a_voice_list_stops_with_plain_words(studio, capsys):
    """Neither Skill 68's list nor Skill 74's can be read: each way in stops by the engine's own error
    path (a new order as not ready, the engine's turn as the item's own error) and no voice is paid."""
    a, plain = studio.at, "No voice list can be read"
    new_order = lambda name: studio.page(name, answers(studio.at, {"video_kind": 2}, CAST))
    a.tv.voice_model.cache_clear()
    assert new_order("r_0a1b2c3d")[0] == 0
    run = studio.runs / "r_0a1b2c3d"
    with studio.patch.context() as gone:
        gone.setattr(a.tv, "_load_voice_model", lambda path, kind: None)
        a.tv.voice_model.cache_clear()
        capsys.readouterr()
        assert new_order("r_0b1b2c3d") == (0, None)
        assert plain in capsys.readouterr().err
        halted = json.loads((studio.runs / "r_0b1b2c3d/control/replay-halted.json").read_text(encoding="utf-8"))
        assert halted.get("reason_code") == "ENGINE_NOT_READY"
        code, told = studio.resume("--run-dir", run, talk=1)
        end = studio.read(run)
        assert end.trouble is None and end.items["voice-track"]["status"] != "done"
        assert plain in end.items["voice-track"]["error"]
        assert not [j for j in studio.kie.jobs.values() if j["model"] == a.tv.MODEL_VOICE]
        assert code in (0, 1) and (code == 0 or told["reason_code"] == "engine-run-failed")
        assert end.items["voice-track"]["status"] == "ready"
    a.tv.voice_model.cache_clear()
    studio.resume("--run-dir", run, talk=1)
    end = studio.read(run)
    assert end.items["voice-track"].get("error") is None
    assert end.items["voice-track"]["status"] == "done"

def test_the_plain_lines_of_a_writer_become_the_script_that_is_voiced(install):
    told = install.factory._script_doc("""**TITLE: The Tin**
ACT 1: Before dawn
SCENE 1: the KITCHEN, night
**JOSÉ (whispering)**: One tin: that is all we have.
(She looks at him.)
MAYA O’NEIL (firmly): Then we bake.
MAYA O’NEIL: Now.
ACT TWO: The shop
JOSÉ (glad): It is open!""")
    assert [(s["act"], s["heading"], [(x["speaker"], x["feeling"], x["words"]) for x in s["lines"]]) for s in told["scenes"]] == [
        (1, "the KITCHEN, night", [("JOSÉ", "whispering", "One tin: that is all we have."), (
            "MAYA O’NEIL", "firmly", "Then we bake."), ("MAYA O’NEIL", "naturally", "Now.")]),
        (2, "", [("JOSÉ", "glad", "It is open!")])]
    assert install.tv.parse_script(json.dumps(told))["scenes"]
    assert install.factory._script_doc("MAYA: We bake.\nTASHA: Now.")["scenes"][0]["lines"][1]["speaker"] == "TASHA"
    assert install.factory._script_doc("I can not write this script. Note: it is too long.") is None


def first(run, name, what):
    """Where in the ledger this happened first."""
    return next(n for n, line in enumerate(lines_of(run)) if name in (line.get("item"), line.get("id"))
                and what in (line.get("to"), line.get("status")))


# ── R-ERR-3 for scripts nobody can read: told, asked again after a rest, never a silent stall ──

TV_ORDER = {"video": "tv", "length_s": 60, "longest_clip_s": 45, "takes_per_clip": 1,
            "characters": 1, "places": 1, "products": 0, "see": [], "music": False}
NONSENSE = "I can not write this NONSENSETHING at all."


def planted_scripts(install, tmp_path, clock, texts, tries=3):
    """A planned TV run whose script items have landed with the given answers."""
    folder = tmp_path / "planted-tv"
    run = install.planner.plan(folder, TV_ORDER, clock=clock.time)
    for name, text in texts.items():
        path = folder / "words" / (name + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        run.move(name, "writing")
        run.land(name, file=str(path))
        run.note(name, tries=tries)
    return folder, install.ledger.Ledger(folder, clock.time)


def land_again(run, name, text):
    item = run.items[name]
    Path(item["file"]).write_text(text, encoding="utf-8")
    if item["status"] == "retry":
        run.move(name, "writing")
    run.land(name, file=item["file"])


def operator_lines(folder):
    path = Path(folder) / "operator-report.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x] if path.exists() else []


def client_notices(folder):
    path = Path(folder) / "control" / "client-notices.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x] if path.exists() else []


def test_all_scripts_unreadable_are_told_asked_again_after_a_rest_then_wait_visibly(install, tmp_path):
    clock = install.FakeClock()
    folder, run = planted_scripts(install, tmp_path, clock,
                                  {"script-01": NONSENSE, "script-02": NONSENSE, "script-03": NONSENSE})
    safe = install.factory.client_message("problem-unknown")
    still = install.factory.client_message("problem-still-stuck")
    install.factory._tv_scripts(run)

    # at once: the safe message with its three parts, and the raw detail for the operator only, once
    told = json.loads((folder / "STATE.json").read_text(encoding="utf-8"))
    assert told["trouble"] == {k: safe[k] for k in install.factory.CLIENT_MESSAGE_PARTS}
    assert told["next"] == " ".join(safe[k] for k in install.factory.CLIENT_MESSAGE_PARTS)
    assert "NONSENSETHING" not in (folder / "STATE.json").read_text(encoding="utf-8")
    report = operator_lines(folder)
    assert len(report) == 1 and report[0]["kind"] == "unknown-error" and report[0]["at"] == clock.now
    assert "NONSENSETHING" in report[0]["raw_detail"] and report[0]["item"] == "script-01"
    assert {k: report[0][k] for k in install.factory.CLIENT_MESSAGE_PARTS} == {
        k: safe[k] for k in install.factory.CLIENT_MESSAGE_PARTS}
    for name in ("script-01", "script-02", "script-03"):
        item = run.items[name]
        assert item["status"] == "check_failed" and item["retry_at"] == clock.now + 60, item
    install.factory._tv_scripts(run)                       # again at once: nobody hears it twice
    assert len(operator_lines(folder)) == 1

    # after the rest the writer is asked again: two further rounds, and no more
    for reruns in (1, 2):
        clock.now += 59
        install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
        assert install.ledger.Ledger(folder, clock.time).items["script-01"]["status"] == "check_failed"
        clock.now += 1
        fresh = install.ledger.Ledger(folder, clock.time)
        install.factory._tv_scripts(fresh)
        assert fresh.items["script-01"]["status"] == "retry" and fresh.items["script-01"]["reruns"] == reruns
        land_again(fresh, "script-01", NONSENSE)
        install.factory._tv_scripts(fresh)
    fresh = install.ledger.Ledger(folder, clock.time)
    assert fresh.items["script-01"]["status"] == "waiting_client"     # then it waits, and says so
    assert len(operator_lines(folder)) == 1 and client_notices(folder) == []

    # minute 15 on the planted clock: the follow-up and the operator notice, once each
    first_at = report[0]["at"]
    clock.now = first_at + 899
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert client_notices(folder) == [] and len(operator_lines(folder)) == 1
    clock.now = first_at + 900
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    notices = client_notices(folder)
    assert len(notices) == 1 and {k: notices[0][k] for k in install.factory.CLIENT_MESSAGE_PARTS} == {
        k: still[k] for k in install.factory.CLIENT_MESSAGE_PARTS}
    assert [r["kind"] for r in operator_lines(folder)] == ["unknown-error", "still-stuck"]
    assert "NONSENSETHING" in operator_lines(folder)[1]["raw_detail"]
    told = json.loads((folder / "STATE.json").read_text(encoding="utf-8"))
    assert told["trouble"] == {k: still[k] for k in install.factory.CLIENT_MESSAGE_PARTS}
    clock.now += 600
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert len(client_notices(folder)) == 1 and len(operator_lines(folder)) == 2


def test_a_readable_script_before_minute_15_ends_the_trouble_and_sends_no_follow_up(install, tmp_path):
    clock = install.FakeClock()
    folder, run = planted_scripts(install, tmp_path, clock,
                                  {"script-01": NONSENSE, "script-02": NONSENSE, "script-03": NONSENSE})
    install.factory._tv_scripts(run)
    assert run.trouble is not None and len(operator_lines(folder)) == 1
    clock.now += 60                                          # the rest is over: the writer is asked again
    fresh = install.ledger.Ledger(folder, clock.time)
    install.factory._tv_scripts(fresh)
    assert fresh.items["script-01"]["status"] == "retry"
    land_again(fresh, "script-01", spoken(60))               # this time it can be read
    install.factory._tv_scripts(fresh)
    done = fresh.items["script-01"]
    assert done["file"].endswith(".json") and Path(done["file"]).is_file()
    fresh.move("script-01", "checked", "done")               # the beat and its look, as the engine does
    install.factory._tv_scripts(fresh)
    assert fresh.trouble is None and fresh.order["script_item"] == "script-01"
    assert "trouble" not in json.loads((folder / "STATE.json").read_text(encoding="utf-8"))
    clock.now += 900
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert client_notices(folder) == [] and len(operator_lines(folder)) == 1


def test_one_unreadable_of_three_never_blocks_the_run_or_tells_the_client(install, tmp_path):
    clock = install.FakeClock()
    folder, run = planted_scripts(install, tmp_path, clock, {
        "script-01": NONSENSE, "script-02": spoken(60), "script-03": spoken(60)})
    install.factory._tv_scripts(run)
    for name in ("script-02", "script-03"):
        run.move(name, "checked", "done")                    # the beat and their looks
    install.factory._tv_scripts(run)
    assert run.items["script-01"]["status"] == "done"        # settled: the readable ones carry the voices
    assert run.order["script_item"] == "script-02"
    assert run.trouble is None and operator_lines(folder) == [] and client_notices(folder) == []
    assert all(run.items["script-%02d" % n]["status"] == "done" for n in (1, 2, 3))


def planted_extra_script(install, tmp_path, clock, name, fallback):
    """A planned TV run with one more script version (a trim, or the client's change) landed unreadable."""
    folder, run = planted_scripts(install, tmp_path, clock, {})
    run.add([{"id": name, "kind": "text", "note": "a later script version", "counted": False}])
    path = folder / "words" / (name + ".txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(NONSENSE, encoding="utf-8")
    run.move(name, "writing")
    run.land(name, file=str(path))
    run.note(name, tries=3)
    if fallback:                                 # the readable script this version was made from
        orig = folder / "words" / "orig.json"
        orig.write_text("{}", encoding="utf-8")
        run.note("voice-track", tv_script_file=str(orig), tv_trim_item=name)
    return folder


def drive_extra_reruns(install, folder, clock, name):
    """The planted clock over the two rests: the writer is asked again, and lands unreadable again."""
    fresh = None
    for expected in (1, 2):
        clock.now += 60
        fresh = install.ledger.Ledger(folder, clock.time)
        install.factory._tv_scripts(fresh)
        assert fresh.items[name]["status"] == "retry" and fresh.items[name]["reruns"] == expected, fresh.items[name]
        land_again(fresh, name, NONSENSE)
        install.factory._tv_scripts(fresh)
    return install.ledger.Ledger(folder, clock.time)


def extra_script_settles_on_its_fallback(install, tmp_path, name):
    """Unreadable after its tries: told once, asked again after each rest twice, then settled on the
    readable script it was made from, with the trouble over and no follow-up ever sent."""
    clock = install.FakeClock()
    folder = planted_extra_script(install, tmp_path, clock, name, fallback=True)
    run = install.ledger.Ledger(folder, clock.time)
    install.factory._tv_scripts(run)
    assert run.items[name]["status"] == "check_failed" and run.items[name]["retry_at"] == clock.now + 60
    assert run.trouble is not None and len(operator_lines(folder)) == 1
    assert "NONSENSETHING" in operator_lines(folder)[0]["raw_detail"]
    fresh = drive_extra_reruns(install, folder, clock, name)
    item = fresh.items[name]
    assert item["status"] == "done" and item.get("script_settled") is True, item
    track = fresh.items["voice-track"]
    assert track.get("tv_trim_item") is None and track.get("tv_trim_invalid") is True, track
    assert fresh.trouble is None and len(operator_lines(folder)) == 1 and client_notices(folder) == []
    clock.now += 900
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert client_notices(folder) == [] and len(operator_lines(folder)) == 1


def test_a_script_trim_that_can_not_be_read_is_told_asked_again_then_settles_on_its_fallback(
        install, tmp_path):
    extra_script_settles_on_its_fallback(install, tmp_path, "script-trim-01")


def test_a_script_change_that_can_not_be_read_is_told_asked_again_then_settles_on_its_fallback(
        install, tmp_path):
    extra_script_settles_on_its_fallback(install, tmp_path, "script-change-01")


def test_a_trim_with_no_readable_fallback_is_told_asked_again_then_waits_visibly(install, tmp_path):
    """No readable version to settle on: told once at once, asked again after each rest a fixed
    number of rounds, then left waiting_client where the client can see it, with the follow-up
    and the operator notice once each at minute 15 and never again."""
    clock = install.FakeClock()
    folder = planted_extra_script(install, tmp_path, clock, "script-trim-01", fallback=False)
    run = install.ledger.Ledger(folder, clock.time)
    install.factory._tv_scripts(run)
    assert run.items["script-trim-01"]["status"] == "check_failed"
    assert run.trouble is not None and len(operator_lines(folder)) == 1
    assert operator_lines(folder)[0]["kind"] == "unknown-error"
    assert "NONSENSETHING" in operator_lines(folder)[0]["raw_detail"]
    install.factory._tv_scripts(run)                       # at once again: nobody hears it twice
    assert len(operator_lines(folder)) == 1
    first_at = operator_lines(folder)[0]["at"]
    fresh = drive_extra_reruns(install, folder, clock, "script-trim-01")
    item = fresh.items["script-trim-01"]
    assert item["status"] == "waiting_client" and item.get("retry_at") is None, item
    assert fresh.trouble is not None and len(operator_lines(folder)) == 1 and client_notices(folder) == []
    clock.now = first_at + 899
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert client_notices(folder) == [] and len(operator_lines(folder)) == 1
    clock.now = first_at + 900
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    still = install.factory.client_message("problem-still-stuck")
    notices = client_notices(folder)
    assert len(notices) == 1 and {k: notices[0][k] for k in install.factory.CLIENT_MESSAGE_PARTS} == {
        k: still[k] for k in install.factory.CLIENT_MESSAGE_PARTS}
    assert [row["kind"] for row in operator_lines(folder)] == ["unknown-error", "still-stuck"]
    clock.now += 600
    install.factory._tv_scripts(install.ledger.Ledger(folder, clock.time))
    assert len(client_notices(folder)) == 1 and len(operator_lines(folder)) == 2


def test_the_two_card_labels_are_read_from_client_messages(install):
    doc = json.loads((install.skill / "references" / "client-messages.json").read_text(encoding="utf-8"))
    assert doc["labels"]["story-and-words"] == "The story and the words"
    assert doc["labels"]["voices-and-music"] == "The voices and the music"
    assert install.factory._card_label("story-and-words") == "The story and the words"
    assert install.factory._card_label("voices-and-music") == "The voices and the music"
    source = Path(install.factory.__file__).read_text(encoding="utf-8")
    assert '"The story and the words"' not in source and '"The voices and the music"' not in source
    assert '_card_label("story-and-words")' in source and '_card_label("voices-and-music")' in source


@needs_ffmpeg
def test_a_tv_drama_whose_writer_answers_nonsense_is_told_then_goes_on_when_a_script_can_be_read(studio):
    base = writes(60)

    def words(body):
        head = body["messages"][-1]["content"].split("\n")[0]
        return NONSENSE if head.startswith("WRITE script-") else base(body)

    studio.writer.words = words
    studio.page("r_0a1b2c3d", answers(studio.at, {"video_kind": 2}, CAST))
    run = studio.runs / "r_0a1b2c3d"
    studio.clock.now = max(studio.clock.now, time.time())
    studio.start, studio.dead = studio.clock.time(), lambda: False

    def resume():
        """One `resume`: while the trouble stands the engine rests the run at the end of its beat
        and answers engine-run-failed, as it does for a part that broke."""
        code, told = studio.factory("resume", "--run-dir", run)
        studio.rest(1)
        assert code in (0, 1) and (code == 0 or json.loads(told)["reason_code"] == "engine-run-failed"), told
        return code, json.loads(told)

    def until(check, beats=90):
        for _ in range(beats):
            resume()
            if check(studio.read(run)):
                return True
        return check(studio.read(run))

    assert until(lambda r: r.trouble
                 and any(r.items["script-%02d" % n]["status"] == "check_failed" for n in (1, 2, 3))
                 and any(i["kind"] == "picture" and i["status"] == "ready" and i.get("request")
                         for i in r.items.values()), beats=40)
    held = studio.read(run)
    safe = {k: studio.at.factory.client_message("problem-unknown")[k]
            for k in studio.at.factory.CLIENT_MESSAGE_PARTS}
    assert held.trouble["parts"] == safe                     # the client reads the safe message, three parts
    assert any(held.items["script-%02d" % n].get("retry_at") for n in (1, 2, 3))   # parked past a rest
    assert not [held.items["script-%02d" % n]["status"] for n in (1, 2, 3) if held.items["script-%02d" % n]["status"] == "landed"]
    assert [r["kind"] for r in operator_lines(run)] == ["unknown-error"]
    assert "NONSENSETHING" in operator_lines(run)[0]["raw_detail"]
    assert any(i["kind"] == "picture" and i["status"] == "ready" and i.get("request")
               for i in held.items.values())   # the pictures went on meanwhile: their words are written
    script_calls = [c for c in studio.writer.calls
                    if c["body"]["messages"][-1]["content"].startswith("WRITE script-")]
    assert 0 < len(script_calls) <= 18, len(script_calls)    # a small fixed number, never an endless loop

    studio.writer.words = writes(60)                         # the next round can be read
    studio.clock.now += 900                                  # minute 15 on the planted clock
    assert until(lambda r: len(client_notices(run)) == 1, beats=10)
    assert [r["kind"] for r in operator_lines(run)] == ["unknown-error", "still-stuck"]

    assert until(lambda r: r.finished())
    delivered(studio, run)
    assert "trouble" not in json.loads((run / "STATE.json").read_text(encoding="utf-8"))
    assert all(studio.read(run).items["script-%02d" % n]["status"] == "done" for n in (1, 2, 3))


# ── U40-A2: with the switch off nothing of this is there ────────────────────

def old_flow(skill, folder, service, settings="as shipped"):
    """One chat and one mini app order on this install, every command in a process of its own:
    [(the command, exit code, what it printed, its trouble)] without what changes from run to run, and
    the names of all the files it left."""
    where = skill / "references" / "engine-settings.json"
    if settings != "as shipped":
        where.unlink(missing_ok=True)
        if settings is not None:
            where.write_text(settings, encoding="utf-8")
    folder.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("OPEN", "DS_", "KIE", "DRAMA", "DEEPSEEK", "AGNES", "DSAF"))}
    env.update(HOME=str(folder), TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1", DS_KEY="not-a-real-key",
               OPENCLAW_HOME=str(folder / "openclaw"), OPENCLAW_DATA_ROOT=str(folder / "data"),
               DRAMA_STUDIO_STATE=str(folder / "state"))
    runs, out = folder / "openclaw" / "drama-runs", []
    names = [(str(one), name) for one, name in (
        (folder.resolve(), "<box>"), (folder, "<box>"), (skill.resolve(), "<skill>"), (skill, "<skill>"),
        (service.url, "<studio>"))]

    def plain(text):
        for real, name in names:
            text = text.replace(real, name)
        text = re.sub(r'("agents": )\d+', r"\g<1>0", text)        # as many as this computer has room for
        return re.sub(r"\b[0-9a-f]{12,64}\b|\b\d{10}(\.\d+)?\b|\d{4}-\d\d-\d\dT[\d:.+Z]+", "<n>", text)

    def tell(script, *args):
        done = subprocess.run([sys.executable, str(skill / script), *map(str, args)], capture_output=True,
                              text=True, timeout=240, cwd=str(skill), env=env)
        out.append((plain(" ".join(map(str, args))), done.returncode, plain(done.stdout), plain(done.stderr)))
        return done

    factory, bridge, chat = "scripts/core/intake_preflight/factory.py", "shared-bridge/studio_bridge.py", runs / "chat"
    replies = old_replies(skill, env)
    tell(factory, "card", "--step", "--run-dir", chat, "--target", "123456")
    for n, reply in enumerate(replies):
        tell(factory, "answer", "--run-dir", chat, "--reply", reply, "--from", "message-%d" % n)
    assert out[-1][2].strip() == LOCKED, out[-1]
    for command in ("next", "status", "resume"):
        tell(factory, command, "--run-dir", chat)
    service.waits("os-today", {"replies": replies})
    line = json.loads(tell(bridge, "poll", "--runs", runs, "--skill-root", skill, "--base-url", service.url,
                           "--db", folder / "studio.db").stdout)
    tell(factory, "next", "--run-dir", line["run_dir"])
    tell(factory, "resume", "--all")
    return out, sorted(plain(str(p.relative_to(folder))) for p in runs.rglob("*") if p.is_file())


def old_replies(skill, env):
    """A whole set of answers to today's card, from the helper the bridge's own checks use."""
    sys.path.append(str(skill / "shared-bridge" / "checks"))
    from card_replies_helper import card_replies
    return card_replies(skill, env)


@pytest.fixture
def service():
    one = Service()
    yield one
    one.server.shutdown()
    one.server.server_close()


def test_u40_a2_the_file_ships_with_the_switch_on():
    assert json.loads((SKILL / "references" / "engine-settings.json").read_text(encoding="utf-8")) == {
        "engine_enabled": True}


def test_u40_a2_with_the_switch_off_an_order_runs_on_the_old_flow_and_no_engine_item_is_made(tmp_path, service):
    skill = copy_install(tmp_path / "skills")
    off = '{"engine_enabled": false}\n'
    shipped, files = old_flow(skill, tmp_path / "shipped", service, off)
    asked = [json.loads(row[2])["reason_code"] for row in shipped if row[0].startswith("next ")]
    assert asked == ["next-stage", "next-stage"]
    assert " next --run-dir" in json.loads(next(row for row in shipped if row[0].startswith("poll "))[2])["next"]
    told = [json.loads(row[2])["reason_code"] for row in shipped if row[0].startswith("resume ")]
    assert told == ["no-ledger", "no-open-runs"]
    names = {Path(f).name for f in files}
    assert "state.sqlite3" in names and not names & {"ledger.jsonl", "order.json", "STATE.json", "open-runs.json"}
    # with no file, with a broken one, and with anything but a plain true every command prints the same
    for n, settings in enumerate((None, "{broken", '{"engine_enabled": "yes"}')):
        assert old_flow(skill, tmp_path / ("off-%d" % n), service, settings) == (shipped, files), settings
    # and the same as another tree, when one is named: DS_U40_BASE=<the skills folder of the commit before>
    if os.environ.get("DS_U40_BASE"):
        before = copy_install(tmp_path / "before", Path(os.environ["DS_U40_BASE"]))
        assert old_flow(before, tmp_path / "base", service) == (shipped, files)
        print("with the switch off: %d commands print the same as %s" % (len(shipped), "the base"))


def test_u40_a2_an_order_with_the_new_answers_is_not_the_engines_while_the_switch_is_off(studio):
    """The page asks the 16 questions, and today's flow can not read their answers: the order goes back to
    the client, as it did before this unit."""
    a, folder = studio.at, studio.runs / "r_0a1b2c3d"
    switch(a, False)
    assert studio.page("r_0a1b2c3d", answers(a)) == (0, None)
    assert studio.service.states[-1][1]["event"] == "needs_you"
    assert a.ledger.open_runs() == [] and not (folder / "ledger.jsonl").exists()
    assert not (folder / "control" / "order.json").exists()
    # it never began anywhere, so the engine takes the same order once the switch is on
    switch(a, True)
    code, line = studio.page("r_0a1b2c3d", answers(a))
    assert code == 0 and " resume --run-dir" in line["next"] and len(lines_of(folder)) == 1


# ── U40-A4: an order stays where it began ───────────────────────────────────

def test_u40_a4_an_order_begun_with_the_switch_off_finishes_on_the_old_flow(studio, monkeypatch):
    a, run, boards = studio.at, studio.runs / "chat", []
    monkeypatch.setattr(a.bridge, "ensure_campaign", lambda root, name, title: boards.append(name))
    switch(a, False)
    replies = old_replies(a.skill, dict(os.environ))
    assert studio.factory("card", "--step", "--run-dir", run)[0] == 0
    for n, reply in enumerate(replies[:3]):
        assert studio.factory("answer", "--run-dir", run, "--reply", reply, "--from", "m%d" % n)[0] == 0

    def dies(*args):                                            # the box goes down while it takes an order in
        raise Killed
    with monkeypatch.context() as m:
        m.setattr(a.bridge, "_replay", dies)
        with pytest.raises(Killed):
            studio.page("os-today", {"replies": replies})

    switch(a, True)
    for n, reply in enumerate(replies[3:], 3):
        code, shown = studio.factory("answer", "--run-dir", run, "--reply", reply, "--from", "m%d" % n)
        assert code == 0, shown
    with contextlib.closing(sqlite3.connect(studio.tmp / "os-today.db")) as claims, claims:
        claims.execute("UPDATE orders SET lease_expires_at = 0")          # some time later
    code, line = studio.page("os-today", None)                  # the next look of the box finds it again
    assert code == 0 and " next --run-dir" in line["next"], line
    assert studio.page("os-today", None)[1]["next"] == line["next"]
    for folder in (run, studio.runs / "os-today"):
        code, told = studio.factory("next", "--run-dir", folder)
        assert code == 0 and json.loads(told)["reason_code"] == "next-stage"
        assert not (folder / "control" / "order.json").exists()
        assert not a.factory.start_engine_run(folder)
    assert studio.resume("--all")[1]["reason_code"] == "no-open-runs"        # what the timer does
    assert not list(studio.runs.glob("*/ledger.jsonl"))
    # not even with the answers of the new card, had it begun there
    assert a.bridge._engine_for(a.skill, studio.runs / "os-today", answers(a)) is None
    # what begins now is a new order, and that one is the engine's, with a card of its own on the board
    assert studio.factory("card", "--step", "--run-dir", studio.runs / "later")[1].startswith("Question 1 of 16")
    assert " resume --run-dir" in studio.page("r_0a1b2c3d", answers(a))[1]["next"] and boards == ["os-today"]


def test_todays_flow_never_touches_a_run_of_the_engine(studio):
    """Whoever still asks for the next stage is sent to the engine, and nobody is interviewed again."""
    run, _ = studio.chat()
    studio.page("r_0a1b2c3d", answers(studio.at))
    for switched in (True, False):
        switch(studio.at, switched)
        for folder in (run, studio.runs / "r_0a1b2c3d"):
            before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
            code, told = studio.factory("next", "--run-dir", folder)
            told = json.loads(told)
            assert code == 1 and told["data"]["stage"] is told["data"]["command"] is None
            assert not told["client_message"]["used_safe_message"]         # words the client can be told
            said = shlex.split(told["data"]["resume_command"])
            assert said[1:] == [str(Path(studio.at.factory.__file__).resolve()), "resume", "--run-dir", str(folder.resolve())]
            assert studio.factory("card", "--step", "--run-dir", folder) == (0, LOCKED)
            assert studio.factory("answer", "--run-dir", folder, "--reply", "1", "--from", "m1") == (2, LOCKED)
            assert {p: p.read_bytes() for p in folder.rglob("*") if p.is_file() and "intake-session" not in p.name} == {
                p: was for p, was in before.items() if "intake-session" not in p.name}


@needs_ffmpeg
@pytest.mark.parametrize("after_s", (0, 40, 75))
def test_an_engine_run_finishes_on_the_engine_when_the_switch_goes_off_and_the_engine_dies(studio, after_s):
    run, _ = studio.chat()
    studio.page("r_0a1b2c3d", answers(studio.at))
    page = studio.runs / "r_0a1b2c3d"
    assert studio.resume("--all", dead=lambda: studio.clock.time() - studio.start >= after_s) == (None, None)
    switch(studio.at, False)
    assert studio.page("r_0a1b2c3d", None)[1]["next"].endswith(" resume --run-dir %s" % page.resolve())
    code, told = studio.resume("--all")
    assert code == 0, told
    for folder in (run, page):
        end = delivered(studio, folder)
        assert [i["id"] for i in end.items.values() if len(i["jobs"]) > 1 or i.get("possible_double_send")] == []
    songs = [j for j in studio.kie.jobs.values() if j["model"] == "ai-music-api/generate"]
    assert len(songs) == 4                                      # two orders with two requests each


def test_a_start_that_dies_or_comes_twice_makes_one_run(studio, monkeypatch):
    a, run = studio.at, studio.runs / "chat"

    def broken(*args, **more):
        raise OSError("the disk is full")
    with monkeypatch.context() as m:
        m.setattr(a.planner, "plan", broken)
        assert studio.chat()[1] == LOCKED                       # the client's part is done
        code, line = studio.page("r_0a1b2c3d", answers(a))
        assert code == 0 and " resume " in line["next"]
        code, told = studio.resume("--all")                     # no better yet, and it says why
        assert code != 0 and told["reason_code"] == "engine-run-failed" and "disk is full" in json.dumps(told)
    both = [str(run.resolve()), str((studio.runs / "r_0a1b2c3d").resolve())]
    assert a.ledger.open_runs() == both and not list(studio.runs.glob("*/ledger.jsonl"))
    starts = [threading.Thread(target=a.factory.start_engine_run, args=(folder,)) for folder in both * 4]
    for one in starts:
        one.start()
    for one in starts:
        one.join()
    kept = [Path(folder, "ledger.jsonl").read_bytes() for folder in both]
    assert [len(lines_of(folder)) for folder in both] == [1, 1]
    # the last message once more, the same order once more: nothing changes
    assert studio.factory("card", "--step", "--run-dir", run)[0] == 0 and studio.page("r_0a1b2c3d", None)[0] == 0
    assert all(a.factory.start_engine_run(folder) for folder in both)
    assert [Path(folder, "ledger.jsonl").read_bytes() for folder in both] == kept and a.ledger.open_runs() == both


def test_an_order_the_engine_took_is_not_judged_again(studio, monkeypatch):
    """The box goes down between the two files of an order; when it is back the answers can not be read as
    they were (here: another card), and the order goes on all the same."""
    a, run = studio.at, studio.runs / "r_0a1b2c3d"
    swap = os.replace

    def dies(source, target):
        if str(target).endswith("studio-order.json"):
            raise Killed
        swap(source, target)
    with monkeypatch.context() as m:
        m.setattr(a.bridge.os, "replace", dies)
        with pytest.raises(Killed):
            studio.page("r_0a1b2c3d", answers(a))
    assert (run / "control/order.json").is_file() and not (run / "control/studio-order.json").exists()
    doc = a.card.load_questions()
    next(q for q in doc["questions"] if q["id"] == "length")["options"].reverse()
    (studio.tmp / "questions.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("DS_QUESTIONS_FILE", str(studio.tmp / "questions.json"))
    switch(a, False)
    with contextlib.closing(sqlite3.connect(studio.tmp / "r_0a1b2c3d.db")) as claims, claims:
        claims.execute("UPDATE orders SET lease_expires_at = 0")          # some time later
    code, line = studio.page("r_0a1b2c3d", None)
    assert code == 0 and " resume --run-dir" in line["next"] and "needs_you" not in str(studio.service.states)
    assert studio.read(run).order["length_s"] == 60 and a.ledger.open_runs() == [str(run.resolve())]


def test_an_order_that_can_not_start_goes_back_to_the_client_and_the_box_goes_on(studio):
    bridge, order = studio.at.bridge, answers(studio.at)
    order["replies"][order["reply_ids"].index("shape")] = "2. Tall, for phones"      # the page showed another list
    assert studio.page("r_0a1b2c3d", order) == (0, None)
    assert studio.service.states[-1][1] == {"event": "needs_you", "reason": bridge.HALT_SECOND_SENTENCE}
    # the next episode of somebody else's story: nothing the client can put right
    theirs = studio.runs / "r_ffffffff" / "control"
    theirs.mkdir(parents=True)
    (theirs / "studio-order.json").write_text(json.dumps({"client_id": STRANGER, "order_id": "r_ffffffff"}))
    assert studio.page("r_0a1b2c3e", answers(
        studio.at, more={"story_source": {"episode_after": "r_ffffffff"}})) == (0, None)
    assert studio.service.states[-1][1] == {"event": "needs_you", "reason": bridge.HALT_DEFAULT}
    assert studio.at.ledger.open_runs() == [] and not list(studio.runs.glob("*/control/order.json"))
    code, line = studio.page("r_0a1b2c3f", answers(studio.at))
    assert code == 0 and line["order_id"] == "r_0a1b2c3f" and len(lines_of(studio.runs / "r_0a1b2c3f")) == 1


def test_not_yet_starts_nothing_and_a_later_yes_starts_one_run(studio):
    run = studio.runs / "chat"
    with pytest.raises(AssertionError, match="the chat never ended"):
        studio.chat(say={"story_source": "3", "permission": "not yet"})
    assert json.loads((run / "control/order.json").read_text(encoding="utf-8"))["status"] == "waiting_permission"
    assert studio.resume("--run-dir", run)[1]["reason_code"] == "no-ledger"
    assert studio.at.ledger.open_runs() == [] and not (run / "ledger.jsonl").exists()
    switch(studio.at, False)                                    # a chat that began for the engine stays its
    assert studio.chat(say={"permission": "yes"})[1] == LOCKED
    assert studio.at.ledger.open_runs() == [str(run.resolve())] and len(lines_of(run)) == 1


def test_a_chat_that_was_given_only_a_state_file_becomes_a_run_too(studio):
    folder, more = studio.runs / "loose", {"offer": "Cookie Kit", "audience": "Moms who bake.",
                                           "recap": "lock it in", "deliverables": "$25"}
    folder.mkdir(parents=True)
    card = ("card", "--step", "--run-state-file", folder / "run-state.json")
    studio.factory(*card)                                       # the hello, and then the first question
    code, shown = studio.factory(*card)
    while not (now := json.loads((folder / "intake-session.json").read_text(encoding="utf-8")))["done"]:
        assert code == 0, shown
        code, shown = studio.factory(*card, "--reply", more.get(now["pending"]["id"], "recommended"))
    assert shown == LOCKED
    assert len(lines_of(folder)) == 1 and studio.at.ledger.open_runs() == [str(folder.resolve())]


def test_reading_factory_py_starts_nothing(install, tmp_path):
    """ledger.py reads it while it holds the lock of the run list, so reading it may do nothing at all."""
    home = tmp_path / "openclaw"
    home.mkdir()
    done = subprocess.run([sys.executable, "-c", (
        "import os, sys; sys.path[:0] = sys.argv[1:]; from intake_preflight import factory; "
        "print([m for m in sys.modules if m.startswith('engine')], os.listdir(os.environ['OPENCLAW_HOME']))"),
        str(install.skill / "scripts/core")], text=True, capture_output=True,
        env=dict(os.environ, OPENCLAW_HOME=str(home), HOME=str(tmp_path)))
    assert done.returncode == 0 and done.stdout.strip() == "[] []", (done.stdout, done.stderr)


# ── the order, answer by answer ─────────────────────────────────────────────

def ordered(studio, picks=(), more=(), record=None):
    return studio.at.factory.engine_order(studio.runs / "r_0a1b2c3d", dict(
        answers(studio.at, picks, more), status="started"), record or {"client_id": CLIENT})


def test_every_choice_of_every_question_makes_an_order(studio):
    a = studio.at
    card, seen = a.card.Questionnaire(a.card.load_questions(), {"ultra_priced": True, "own_plan_ready": True}), {}
    for kind in (1, 2):
        for q in card.questions:
            if q["kind"] in ("text", "two-part") or q["id"] == "video_kind":
                continue
            way = {"video_kind": kind, **({"story_source": 3} if q["id"] == "permission" else {})}
            for n in range(1, len(card.options_for(q, {"video_kind": {"n": kind}})) + 1):
                if (q["id"], n) == ("permission", 2):
                    with pytest.raises(a.factory.OrderRefused):
                        ordered(studio, dict(way, permission=2))
                    continue
                seen[kind, q["id"], n] = ordered(studio, dict(way, **{q["id"]: n}))

    def get(q, field, kind=1):
        return [seen[k][field] for k in sorted(seen) if k[:2] == (kind, q)]
    assert get("length", "length_s") == [60, 90, 120, 180, 300] and get("length", "places") == [2, 2, 3, 4, 7]
    assert get("characters", "characters") == [1, 2, 3, 4]
    assert get("shape", "shape") == ["9:16", "16:9", "both"]
    assert get("quality", "quality") == ["best", "lower-cost", "ultra"]
    assert get("quality", "takes_per_clip") == [1, 1, 2]
    assert get("quality", "quality_card_version") == [3, 3, 2]  # a saved Ultra was approved on the old card
    assert get("checkpoints", "see") == [["script", "sound", "pictures"], ["script"], [],
                                         ["script", "sound", "pictures"]]
    assert [song["vocal_gender"] for song in get("voice", "song")] == ["f", "m", None]
    styles = [song["style"] for song in get("sound", "song")]
    assert len(set(styles)) == len(styles) >= 3
    assert get("sound", "music", 2) == [True] * 5 + [False] and len(set(get("sound", "score_style", 2))) == 6
    for (kind, _, _), order in seen.items():
        assert ("song" in order, "voices" in order) == ((True, False) if kind == 1 else (False, True))
        assert set(order) <= WRITTEN, set(order) - WRITTEN
        if kind == 1:                                           # R-SONG-1: sound words, as many as fit
            assert a.song.check_style(order["song"]["style"]) == []


#: What engine_order() writes.
WRITTEN = set("""video length_s quality quality_card_version takes_per_clip characters places products shape title profile video_model
    resolution picture_maker longest_clip_s quick_test see people product_photos star_photos music voices
    score_style takes_per_request song answers episode_after deliverables spend_limit_usd""".split())
#: What the engine can read from an order besides, and why no answer fills it.
NOT_ASKED = dict({name: "the engine writes it" for name in (
    "asked_length_s", "script_item", "ultra_size", "writer", "measured_s", "kept")}, **{
    name: "the same is there under another name" for name in (
        "length", "style", "negative_tags", "vocal_gender", "quick_test_seconds", "spend_limit", "writer_profile")}, **{
    name: "the story and the words find it" for name in ("props", "key_props", "lyrics")}, **{
    name: "a setting of the computer" for name in (
        "kie_key_owner", "other_writing_model", "twins", "slow_after_s", "score_model")}, **{
    name: "nobody sets it: only plain looks at a file" for name in ("vision", "writer_model")}, **{
    name: "of control/studio-order.json, which is another order" for name in ("base_url", "order_id")})


def test_every_field_the_engine_reads_is_filled_or_has_a_reason():
    """A new order["..."] in the engine that nobody fills turns this red."""
    import ast

    def order(node):
        return (getattr(node, "id", getattr(node, "attr", None)) == "order" or isinstance(node, ast.BoolOp)
                and any(map(order, node.values)) or isinstance(node, ast.Call)
                and getattr(node.func, "id", "") == "getattr" and getattr(node.args[1], "value", "") == "order")

    read = {}
    for path in sorted((SKILL / "scripts/core/engine").glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            key = node.slice if isinstance(node, ast.Subscript) and order(node.value) else (
                node.args[0] if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get"
                and node.args and order(node.func.value) else None)
            if isinstance(key, ast.Constant):
                read.setdefault(key.value, set()).add(path.name)
    assert len(read) > 30
    assert {name: files for name, files in read.items() if name not in WRITTEN and name not in NOT_ASKED} == {}


def test_the_details_of_an_answer_reach_the_field_that_is_read(studio):
    a = studio.at
    rows = [{"name": "maya", "about": "34, tired\nbut hopeful", "photo": "u-maya"}, {"name": "Tasha", "about": ""},
            {"name": "", "about": "a boy of nine"}]
    record = {"client_id": CLIENT, "uploads": [{"upload_id": "u-logo", "path": "/here/u-logo.png"},
                                               {"upload_id": "u-star", "path": "/here/u-star.jpg"}]}
    order = ordered(studio, {"characters": 3, "who_stars": 2, "story_source": 2, "shape": 3, "checkpoints": 4,
                             "quality": 2, "sound": 2}, {
        "story_source": {"story": "She baked at night."}, "characters": {"rows": rows},
        "who_stars": {"product_photos": ["u-logo"], "star_photos": ["u-star", "../../etc"]},
        "quality": {"quick_test": {"on": True, "seconds": 30}, "tools": {"picture_maker": "nano-banana-3"}},
        "checkpoints": {"show": ["sound"]}, "deliverables": {"items": ["The video", "A trailer"], "spend": 45.5}},
        record)
    told = order["answers"]
    assert told["offer"].startswith("Cookie Kit") and order["title"] == "Cookie Kit"
    assert told["story_source"].endswith("\nShe baked at night.")
    assert "MAYA: 34, tired but hopeful; TASHA; person 3: a boy of nine" in told["characters"]
    assert [p["name"] for p in order["people"]] == ["maya", "Tasha", ""]
    # a photo that has not come yet keeps its place, so the engine asks for it and makes no face up
    assert order["people"][0]["photo"] == "intake/uploads/u-maya.jpg" and "photo" not in order["people"][1]
    assert order["product_photos"] == ["/here/u-logo.png"] and order["star_photos"] == ["/here/u-star.jpg"]
    assert order["shape"] == "both" and order["see"] == ["sound"] and order["picture_maker"] == "nano-banana-3"
    assert order["quick_test"] == {"on": True, "seconds": 30}
    assert order["deliverables"] == ["The video", "A trailer"] and order["spend_limit_usd"] == 45.5
    assert told["where"] == "Facebook or Instagram ad"           # handed over; no part reads it yet
    for offer, title in (("The Reset Course, it helps moms", "The Reset Course"),
                         ("https://www.example.com/class?x=1", "example.com"), ("A" * 30 + " " + "b" * 40, "A" * 30)):
        assert ordered(studio, {"offer": offer})["title"] == title
    # with made-up characters a photo that was left on the page is nobody's face
    assert "star_photos" not in ordered(studio, {}, {"who_stars": {"star_photos": ["u-star"]}}, record)


def test_every_video_maker_on_the_card_is_one_the_engine_has_or_is_refused(studio):
    a = studio.at
    card = a.card.Questionnaire(a.card.load_questions(), {"ultra_priced": True, "own_plan_ready": True})
    level, made = {"lower-cost": 2, "ultra": 3}, {}
    for maker in card.by_id["quality"]["which_tools"]["video_maker"]["choices"]:
        name = maker["id"]
        try:
            made[name] = ordered(studio, {"quality": level.get(name, 1)}, {"quality": {"tools": {"video_maker": name}}})
        except a.factory.OrderRefused as why:
            made[name] = str(why)
    refused = {name: why for name, why in made.items() if isinstance(why, str)}
    assert set(refused) == {"own-plan"}, refused                 # the shipped list has no whole entry for one
    assert all(order["longest_clip_s"] >= 4 for order in made.values() if isinstance(order, dict))
    assert made["veo-3-1"]["video_model"] == "veo3_lite" != "happywan/video"
    assert "kling" not in json.dumps(made).lower()


def test_an_answer_that_is_no_choice_of_the_card_is_refused(studio):
    a, good = studio.at, answers(studio.at)

    def broken(name, reply):
        replies = list(good["replies"])
        replies[good["reply_ids"].index(name)] = reply
        return dict(good, replies=replies)
    for saved in (broken("length", "4. 1 minute"), broken("length", "0. 1 minute"), broken("length", "one"),
                  broken("length", ""), broken("quality", "1. Best\n{broken"), broken("quality", "1. Best\n[1]"),
                  broken("deliverables", "Changed\n[]"), dict(good, reply_ids=good["reply_ids"][1:]),
                  dict(good, replies=None), {"replies": [], "reply_ids": []}):
        with pytest.raises(a.factory.OrderRefused):
            a.factory.engine_order(studio.runs / "x", dict(saved, status="started"), {"client_id": CLIENT})


def test_the_next_episode_is_only_after_an_order_of_the_same_client(studio):
    for name, owner in (("r_mine0001", CLIENT), ("r_theirs01", STRANGER), ("r_nobody01", None)):
        control = studio.runs / name / "control"
        control.mkdir(parents=True)
        (control / "studio-order.json").write_text(json.dumps({"order_id": name, "client_id": owner}))

    def after(name, client=CLIENT):
        return ordered(studio, more={"story_source": {"episode_after": name}}, record={"client_id": client})
    assert after("r_mine0001")["episode_after"] == "r_mine0001"
    for name, client in (("r_theirs01", CLIENT), ("r_nobody01", CLIENT), ("r_not_there", CLIENT),
                         ("../r_mine0001", CLIENT), ("r_mine0001", ""), ("r_nobody01", None)):
        with pytest.raises(ValueError):
            after(name, client)


def test_ultra_is_on_the_chats_card_only_when_the_engine_can_price_it(studio, monkeypatch):
    """U35-D1: a price of zero is no price. The chat asks the engine's own judge. Today's card has no Ultra."""
    a, path = studio.at, studio.tmp / "video-list.json"

    def offered(usd, credits=10, link="https://kie.example.com/prime"):
        doc = json.loads((a.skill.parent / "67-kie-video/models.json").read_text(encoding="utf-8"))
        row = next(r for r in doc["models"] if r["canonical_model_id"] == "happywan/video-prime")
        row["pricing"] = {"usd_per_second": {"4K": usd}, "credits_per_second": {"4K": credits}, "source_url": link}
        path.write_text(json.dumps(doc), encoding="utf-8")
        monkeypatch.setitem(a.ladder.LISTS, "video", path)
        card = a.card.Questionnaire(a.card.load_questions(), {"models_list": str(path)})
        shown = "Ultra" in [o["text"] for o in card.options_for(card.by_id["quality"], {})]
        assert a.card.ultra_priced({"models_list": str(path)}) == shown == bool(a.happy.ultra(60))
        return shown
    assert offered(0.47) is False                               # since 2026-12-29, whatever its price
    monkeypatch.setattr(a.happy, "TODAY", {"quality_card_version": 2})       # the card that has it
    assert offered(0.47) is True
    assert not any((offered(0), offered(0.47, 0), offered(None), offered(0.47, link=""), offered(0.47, link=None)))


@needs_node
def test_the_page_that_ships_locks_in_an_order_the_engine_takes_and_shows_its_limit(studio, tmp_path, monkeypatch):
    """The orders come from the page's own code (test_ds_u19.py runs it over the shipped service), and what
    the page says will never be passed is the limit of the run."""
    sys.path.append(str(Path(__file__).resolve().parent))
    import test_ds_u19 as u19
    a, tv = studio.at, "video_kind: 'TV-style drama. People talk. Music plays under it. No singing.',"
    steps = """
      env.R2_ACCOUNT_ID = 'a'.repeat(32); env.R2_ACCESS_KEY_ID = 'test'; env.R2_SECRET_ACCESS_KEY = 'test';
      const png = (name) => new File([new Uint8Array([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82])], name, { type: 'image/png' });
      await start(); await goTo(RECAP, {%s});
      const recap = look().text; await tap('Lock it in');
      return { recap, order: JSON.parse(world.kv[Object.keys(world.kv).find((k) => k.startsWith('order:'))]) };"""
    ways = {"recommended": "", "both": "shape: 'Both', length: '2 minutes',", "lower": "quality: 'Lower cost',",
            "ultra": "quality: 'Ultra',", "silent": tv + "sound: 'No music. Just the voices.',",
            "tv": tv + """characters: async () => { await choose('2'); await type('person-1-name', 'Maya');
              await type('person-2-name', 'Tasha'); await next(); },""",
            "full": """
      story_source: async () => { await choose("It is a client's success story. I will tell it."); await type('story', 'She baked at night.'); await next(); },
      who_stars: async () => { await choose('Someone else. I will upload their photos.'); await addFile('add-star_photos', png('star.png'));
        await addFile('add-product_photos', png('logo.png')); await next(); },
      checkpoints: async () => { await choose('Let me choose each one.'); await choose('show-sound'); await next(); },
      quality: async () => { await choose('quick-test'); await choose('30 seconds'); await next(); },
      deliverables: async () => { await choose('A trailer'); await type('spend', '$45'); await next(); },"""}
    orders = {}
    for n, (way, says) in enumerate(ways.items()):
        (tmp_path / way).mkdir()
        page = u19.Studio(tmp_path / way)
        u19.fake_prices(page)
        if way == "ultra":                                      # sent from a page of before 2026-12-29
            u19.old_card(page)
        for kind, rel in zip(("image", "video", "audio"), u19.LISTS):
            monkeypatch.setitem(a.ladder.LISTS, kind, page.skills / rel)
        got = page.browse(steps % says)
        studio.service.files.update({name: b"\x89PNG\r\n\x1a\n" + b"a photo" for name in got["order"]["upload_ids"]})
        name = "r_0000000%d" % n
        code, line = studio.page(name, {k: got["order"][k] for k in ("replies", "reply_ids", "upload_ids")})
        assert code == 0 and line and "upload_warnings" not in line, (way, line)
        orders[way] = made = studio.read(studio.runs / name).order
        shown = re.search(r"Never over \$([\d.]+) without asking you", got["recap"])
        assert shown and float(shown[1]) == made["spend_limit_usd"] > 0, (way, got["recap"][-400:], made["spend_limit_usd"])
    limit = {way: order["spend_limit_usd"] for way, order in orders.items()}
    # Best at 480P is today's cheapest road; Lower cost is dearer at 768P; Both is two shapes of the
    # same size, and a saved Ultra is still the old card's 4K Prime with two takes
    assert limit["ultra"] > limit["both"] > limit["lower"] > limit["recommended"] > 0 and limit["full"] == 45
    assert orders["ultra"]["takes_per_clip"] == 2 and orders["silent"]["music"] is False
    assert orders["tv"]["people"] == [{"name": "Maya"}, {"name": "Tasha"}] and "MAYA" in orders["tv"]["voices"]
    full = orders["full"]
    assert full["quick_test"] == {"on": True, "seconds": 30} and full["see"] == ["script", "pictures"]
    assert "A trailer" in full["deliverables"] and "She baked at night." in full["answers"]["story_source"]
    assert [Path(p).is_file() for p in full["star_photos"] + full["product_photos"]] == [True, True]


def test_with_no_amount_the_run_asks_before_it_pays(studio):
    """The chat says: with no amount, we will ask you before we spend. A limit of nothing does that."""
    run, _ = studio.chat(say={"deliverables": "recommended"})
    assert studio.at.ladder.spend_limit_usd(studio.read(run)) == 0


# ── U40-A5: R-BUILD-1, the ledger of the build itself ───────────────────────

DONE = ("ACCEPTED", "MERGED", "CLEANED")
BATCH = re.compile(r"Merge pull request #\d+ from \S+/batch/")


def build_problems(ledger, receipts=None, units=(), main=()):
    """R-BUILD-1: every way this build breaks it, one line each ([] = none).
    ledger    the build's ledger.json: {"units": [{"id", "phase", "author", "digest", "qc_receipt"}, ...]}
    receipts  the folder its qc/<unit>.<digest>.json files are under (the ledger's own when not given)
    units     the ids of the units of 06 that must have their one row
    main      what reached main while this was built: "<commit> <first line of its message>"
    A unit that is not done yet is open and not wrong."""
    ledger = Path(ledger)
    rows, wrong = json.loads(ledger.read_text(encoding="utf-8"))["units"], []
    ids = [row["id"] for row in rows]
    wrong += ["%s: %d rows" % (one, ids.count(one)) for one in sorted(set(ids) | set(units)) if ids.count(one) != 1]
    for row in (r for r in rows if r["phase"] in DONE):
        name = row.get("qc_receipt") or "qc/%s.%s.json" % (row["id"], row.get("digest"))
        try:
            check = json.loads((Path(receipts or ledger.parent) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            wrong.append("%s: done, and there is no check to read at %s" % (row["id"], name))
            continue
        builders = {str(who).strip().lower() for who in (row.get("author"), check.get("author")) if who}
        checker = str(check.get("checker") or "").strip().lower()
        if check.get("unit") != row["id"]:
            wrong.append("%s: done with the check of %s" % (row["id"], check.get("unit")))
        if not checker or not builders or checker in builders:
            wrong.append("%s: done, and its checker is its builder or has no name" % row["id"])
        if check.get("verdict") != "PASS" or not any(
                ran.get("exit") == 0 and "test" in str(ran.get("cmd")) for ran in check.get("checks") or ()):
            wrong.append("%s: done with no test command that passed" % row["id"])
    return wrong + ["%s: on main without the batch merger" % line.split()[0] for line in main
                    if not BATCH.match(line.partition(" ")[2])]


def a_build(folder, **change):
    """A build of three units: two done, one open. `change` is {unit: (what is other in its row, in its check)}."""
    (folder / "qc").mkdir(parents=True)
    rows = []
    for name, phase in (("U01", "MERGED"), ("U02", "CLEANED"), ("U03", "BUILDING")):
        other, others = change.get(name, ({}, {}))
        rows.append(dict({"id": name, "phase": phase, "author": "builder-%s-a1" % name, "digest": "d" + name}, **other))
        if phase != "BUILDING" and others is not None:
            (folder / "qc" / ("%s.d%s.json" % (name, name))).write_text(json.dumps(dict({
                "unit": name, "author": "builder-%s-a1" % name, "checker": "opus-chain", "verdict": "PASS",
                "checks": [{"cmd": "python3 -m pytest test_%s.py" % name.lower(), "exit": 0}]}, **others)))
    path = folder / "ledger.json"
    path.write_text(json.dumps({"units": rows + change.get("more", [])}))
    return path


MAIN = ["5cbaf6834 Merge pull request #7 from example/batch/openclaw-onboarding/20261225-015657-n1"]


def test_u40_a5_r_build_1_a_build_that_keeps_the_rule_passes_and_each_way_to_break_it_is_seen(tmp_path):
    units = ("U01", "U02", "U03")
    assert build_problems(a_build(tmp_path / "good"), units=units, main=MAIN) == []
    test = [{"cmd": "python3 -m pytest test_u02.py", "exit": 1}]
    bad = {
        "two rows": (dict(more=[{"id": "U03", "phase": "READY"}]), ["U03: 2 rows"]),
        "no check": (dict(U02=({}, None)), ["U02: done, and there is no check to read at qc/U02.dU02.json"]),
        "its own checker": (dict(U02=({}, {"checker": "Builder-U02-a1 "})),
                            ["U02: done, and its checker is its builder or has no name"]),
        "no checker": (dict(U02=({}, {"checker": None})), ["U02: done, and its checker is its builder or has no name"]),
        "a red test": (dict(U02=({}, {"checks": test})), ["U02: done with no test command that passed"]),
        "no test": (dict(U02=({}, {"checks": [{"cmd": "git diff", "exit": 0}]})), [
            "U02: done with no test command that passed"]),
        "a check that said no": (dict(U02=({}, {"verdict": "FAIL"})), ["U02: done with no test command that passed"]),
        "another unit's check": (dict(U02=({}, {"unit": "U01"})), ["U02: done with the check of U01"])}
    for name, (change, said) in bad.items():
        assert build_problems(a_build(tmp_path / name, **change), units=units, main=MAIN) == said, name
    good = tmp_path / "good" / "ledger.json"
    assert build_problems(good, units=units + ("U04",)) == ["U04: 0 rows"]
    assert build_problems(good, main=MAIN + ["abc123 U02: a push of its own", "def456 Merge pull request #8 from example/ds/U02"]
                          ) == ["abc123: on main without the batch merger", "def456: on main without the batch merger"]


@pytest.mark.skipif(not os.environ.get("DS_BUILD_LEDGER"), reason="no ledger of a real build was named")
def test_u40_a5_r_build_1_on_the_ledger_of_a_real_build():
    given = os.environ["DS_BUILD_LEDGER"]
    main = os.environ.get("DS_BUILD_MAIN")                       # git log --first-parent --format='%h %s'
    wrong = build_problems(given, main=Path(main).read_text(encoding="utf-8").splitlines() if main else ())
    rows = json.loads(Path(given).read_text(encoding="utf-8"))["units"]
    print("R-BUILD-1: %d units, %d done, open: %s" % (len(rows), sum(r["phase"] in DONE for r in rows), ", ".join(
        "%s (%s)" % (r["id"], r["phase"]) for r in rows if r["phase"] not in DONE)))
    assert wrong == [], "\n".join(wrong)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
