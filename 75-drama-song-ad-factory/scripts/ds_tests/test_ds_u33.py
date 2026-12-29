#!/usr/bin/env python3
"""U33: a video piece on HappyWan (scripts/core/engine/video_happywan.py).

R-VID-2  the request passes both model lists; a start picture together with a reference is refused
         before sending; a music video sends voice-piece-NN.wav, never the full mix
R-VID-3  4 pieces are sent inside one 10-second window
R-VID-4  in a plan with one marked pair exactly that pair is sent in order, the rest together
R-VID-7  every landed piece has a file of the right size within 60 seconds of KIE finishing it
and      a price nobody knows is asked about first; a kill never sends a piece twice; HappyWan's line
         on the price menu changes nothing for an old order that names no model

Free: the real ledger, planner, clip prompts, cut plan, reference planner, ladder, sender, TV drama part
and Skill 74 talk to the fake KIE on this computer, with FFmpeg and a planted clock. A stand-in writes
the words, lands the pictures and looks at the clips. A TV drama starts from its script.

What this cannot prove: that KIE takes the request, or that a real clip follows Audio1 and goes on from
the picture it is given. That is the paid check (U55).

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u33.py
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
import functools
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
SKILL_67, SKILL_74 = SKILL.parent / "67-kie-video", SKILL.parent / "74-kie-live-adapter"
sys.path[:0] = [str(SKILL / "scripts" / "core"), str(SKILL.parent / "shared-utils"),
                str(SKILL_67 / "scripts"), str(SKILL_74 / "scripts")]

import kie_live_adapter                                                         # noqa: E402
import validate_payload                                                         # noqa: E402
from engine import (clips, cut_plan, decisions, eyes, ladder, ledger, pauses,   # noqa: E402
                    planner, reference_planner, sender, video_happywan)
from engine.testing.fake_kie import FakeClock, FakeKie                          # noqa: E402
from kie_dispatch import model_lock                                             # noqa: E402

STANDARD, PRIME = "happywan/video", "happywan/video-prime"
OLD_CARD = {"quality_card_version": 2}                     # an order from before 2026-12-29
LOOK_S = 10                                                # how long a look at a clip takes here
PARTS = ("clips", "cut_plan", "decisions", "ladder", "pauses", "reference_planner", "sender",
         "tv_drama", "video_happywan")
STORY = """## STORY
1. MAYA counts every dollar in the KITCHEN before dawn.
2. TASHA walks into the KITCHEN and asks MAYA to teach the class.

## CHARACTERS
### MAYA
Age: 34
Face: warm brown eyes, round face
Hair: dark braids
Build: short and strong
Voice: low and warm
Outfits:
- denim apron

### TASHA
Age: 41
Face: olive skin, sharp cheekbones
Hair: short black curls
Build: tall and slim
Voice: bright and quick
Outfits:
- mustard cardigan

## PLACES
### KITCHEN
What it looks like: a small tidy baking kitchen with a steel counter

## KEY PROPS
### RED APRON
What it is: a worn denim apron

## PRODUCT
### COOKIE KIT
What it is and what its label says: a red tin; the label reads Cookie Kit

## LOOK
Warm amber light, soft shadows, gentle handheld camera.
"""
ORDER = {"longest_clip_s": 45, "takes_per_clip": 1, "takes_per_request": 2, "characters": 2, "places": 1,
         "products": 1, "see": [], "quality": "best", "music": False}


# ── sounds, words and clips made here ───────────────────────────────────────

@functools.lru_cache(maxsize=None)
def sound(length_s, level):
    with tempfile.TemporaryFile() as f:
        with wave.open(f, "wb") as w:
            w.setparams((1, 2, 1000, 0, "NONE", None))
            w.writeframes(level.to_bytes(2, "little") * round(length_s * 1000))
        f.seek(0)
        return f.read()


def sung(length, *gaps, quiet_from=None):
    """words.json of a song with half a second of quiet at each of these moments, a line between two.
    From `quiet_from` on there is only music."""
    edges = [0.0] + [at + side for at in gaps for side in (-0.25, 0.25)] + [length]
    lines = []
    for n, (start, end) in enumerate(zip(edges[::2], edges[1::2]), 1):
        if quiet_from is None or start < quiet_from:
            words = [{"word": "la%d" % n, "start": start + k * (end - start) / 20, "line": n,
                      "end": start + (k + 1) * (end - start) / 20} for k in range(20)]
            lines.append({"line": n, "speaker": "MAYA", "delivery": "sung", "start": start, "end": end,
                          "text": " ".join(w["word"] for w in words), "words": words})
    return {"lines": lines, "words": [w for line in lines for w in line["words"]]}


@functools.lru_cache(maxsize=None)
def video(seconds, film_s, colour):
    """A clip that is this colour for as long as the film shows it, and blue after that."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "clip.mp4"
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-f", "lavfi", "-i", "color=c=%s:s=64x64:r=24:d=%g,drawbox=c=blue:t=fill:"
            "enable='gte(t,%g)'" % (colour, seconds, film_s), "-pix_fmt", "yuv420p", str(file)], check=True)
        return file.read_bytes()


def colour(picture):
    rgb = subprocess.run(eyes.FFMPEG + ["-v", "error", "-i", str(picture), "-vf", "scale=1:1", "-f",
                                        "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return ("red", "lime", "blue")[rgb.index(max(rgb))]


# ── a run on the real engine ────────────────────────────────────────────────

class Killed(BaseException):
    """The engine died here."""


class Clock(FakeClock):
    """Time stands still while a call to KIE is open, and moves on a second when the engine rests."""
    calls, killed = (lambda self: 0), (lambda self: False)

    @staticmethod
    def sleep_a_call(seconds):
        raise AssertionError("a call waited %g seconds for something" % seconds)

    def all_calls_over(self):
        patience = time.monotonic() + 60
        while self.calls():
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)

    def sleep(self, seconds):
        self.all_calls_over()
        if self.killed():
            raise Killed
        self.now += 1


class Run:
    def __init__(self, folder, monkeypatch, length, script=None, **order):
        self.patch, self.clock, self.script = monkeypatch, Clock(), script
        self.kie = FakeKie(self.clock.time, seconds=30)
        self.replies, self.bad_looks, self.plan_words, self.picks = {}, [], "no extra pictures", None
        self.before_beat = lambda run: None
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(decisions, "FACES", {})        # no chat, page or board in this test
        monkeypatch.setattr(decisions, "AWAKE_S", 0)
        monkeypatch.setattr(pauses, "SLEEP", self.clock.sleep_a_call)
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()
        self.book = planner.plan(self.folder, dict(
            ORDER, video="tv" if script else "music", length_s=length, **order), self.clock.time)
        if not script:
            self.book.decision("song-choice", status="answered", answer="Song 1")

    def song(self, length, words):
        (self.folder / "sound").mkdir()
        (self.folder / "sound" / "master.wav").write_bytes(sound(length, 1))
        (self.folder / "sound" / "voice.wav").write_bytes(sound(length, 2))
        (self.folder / "sound" / "words.json").write_text(json.dumps(words), encoding="utf-8")
        return self

    def engine(self, *front, dead=lambda: False):
        """Work the run until nothing moves by itself, and give it back as it is on the disk."""
        end, send, pausing = time.monotonic() + 120, sender.Sender(), pauses.Pauses()

        def in_time(run):
            assert time.monotonic() < end, "the run never came to rest: %s" % [
                (i["id"], i["status"], i.get("error")) for i in run.items.values() if i["status"] != "done"]
            self.before_beat(run)

        found = {w.__module__.split(".")[-1]: w for w in ALL_PARTS()}
        assert list(found) == sorted(found)
        found.update(sender=send.work, pauses=pausing.work)        # new ones know this KIE and clock
        self.patch.setattr(ledger, "_workers", lambda: [
            in_time, self.stand_in, *front, *(found[name] for name in PARTS)])
        self.clock.calls, self.clock.killed = (lambda: len(send.busy) + pausing.looking), dead
        try:
            told = ledger.engine(self.clock.time, self.clock.sleep)
        except Killed:
            self.clock.all_calls_over()
        else:
            assert "error" not in (told.get(str(self.folder)) or {}), told
        self.book = ledger.Ledger(self.folder, self.clock.time)
        return self.book

    def stand_in(self, run):
        """The writers, the picture maker, the eyes, the join and the client."""
        looking = False
        for name, reply in self.replies.items():
            if run.decisions.get(name, {}).get("status") == "open":
                decisions.answer(self.folder, name, reply, "question box")
        for item in list(run.items.values()):
            name, kind, looked_at = item["id"], item["kind"], run.items.get(item.get("checks")) or {}
            if kind == "text" and item["status"] == "todo" and run.can_start(item):
                run.move(name, "writing")
                (self.folder / "words").mkdir(exist_ok=True)
                file = self.folder / "words" / (name + ".txt")
                file.write_text(self.words(run, item), encoding="utf-8")
                run.land(name, file=file)
            elif kind == "check" and item["status"] == "retry" and looked_at["status"] == "landed":
                run.move(name, "ready")                    # eyes.py does this
            elif (kind == "check" and item["status"] == "ready" and looked_at["kind"] == "clip"
                    and run.clock() < item["since"] + LOOK_S):
                looking = True
            elif name in self.bad_looks and item["status"] == "ready":
                self.bad_looks.remove(name)
                run.move(item["checks"], "check_failed", "retry", error="look failed: broken")
                run.move(name, "sending", "sent", "landed", "check_failed", "retry")
            elif item["status"] == "ready" and kind != "clip" and not item.get("request") and (
                    name not in ("library", "voice-track", "cut-plan")
                    and not name.startswith("sound-piece-")):
                file = self.folder / "pictures" / (name + ".png")
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"a picture of " + name.encode())
                run.land(name, file=file, job={"task_id": "made-" + name})
        return looking

    def words(self, run, item):
        name = item["id"]
        if name.startswith("prompt-clip-"):
            return clips.own_words(clips.facts(run, item))
        if name.startswith("prompt-pictures-"):
            return self.picks or "face-01\nface-02\nplace-01\nproduct-01"
        return {"bible": STORY, "reference-plan": self.plan_words}.get(name) or (
            json.dumps(self.script) if name.startswith("script-") else "Words for " + name)

    # reading a run back
    def plan(self):
        return json.loads((self.folder / "cut-plan.json").read_text(encoding="utf-8"))["pieces"]

    def lines(self):
        return [json.loads(line) for line in (self.folder / "ledger.jsonl").read_text(
            encoding="utf-8").splitlines()]

    def when(self, name, to):
        """Every moment this item came to this status."""
        return [line["at"] for line in self.lines() if line.get("item") == name and line.get("to") == to]

    def sent(self):
        """{clip item: [what KIE was sent for it]}, known by the prompt."""
        found = {}
        for send in self.kie.sends:
            if send["model"] in (STANDARD, PRIME):
                name = next(i["id"] for i in self.book.items.values() if i["kind"] == "clip" and any(
                    send["input"]["prompt"] == p for p in self.prompts(i)))
                found.setdefault(name, []).append(send)
        return found

    def prompts(self, clip):
        words = Path(reference_planner._prompt(self.book, clip)["file"]).read_text(encoding="utf-8")
        return [words] + [words + video_happywan.END_OF % n for n in range(1, 51)]


ALL_PARTS = ledger._workers


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(length, script=None, **order):
        folder = tmp_path / ("run-%d" % len(made))
        folder.mkdir()
        made.append(Run(folder, monkeypatch, length, script, **order))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


def names(urls):
    return [url.rsplit("/", 1)[-1] for url in urls]


# ── U33-A1  R-VID-2: a piece is sent like this ──────────────────────────────

def list_problems(model, asks, tmp_path, old_approved=False):
    """What Skill 67's list and Skill 74's list say against a request ([] = nothing). old_approved is
    True only for a request of an order approved on the old quality card."""
    book = kie_live_adapter.Adapter(env={                  # no key: it answers from its own list
        "HOME": str(tmp_path), "PATH": os.environ.get("PATH", ""),
        "KIE_LIVE_CACHE_DIR": str(tmp_path / "list-cache")})
    told = book.cmd_validate(model, asks)
    return ([] if told["state"] == "validated" else [told["error"]["msg"]]) + validate_payload.validate(
        {"model": model, "input": asks}, old_approved=old_approved)["errors"]


def test_u33_a1_r_vid_2_every_field_of_the_request(studio, tmp_path):
    run = studio(120).song(120, sung(120, 42.3, 84.8))
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    assert [p["ask_s"] for p in run.plan()] == [43, 43, 36]
    sent = run.sent()
    assert sorted(sent) == ["clip-01", "clip-02", "clip-03"]
    for n, piece in enumerate(run.plan(), 1):
        (send,), clip = sent["clip-%02d" % n], end.items["clip-%02d" % n]
        asks = dict(send["input"])
        assert list_problems(send["model"], asks, tmp_path) == []
        assert reference_planner.legend_problems(asks["prompt"], clip["reference_pictures"]) == []
        assert asks["prompt"] == run.prompts(clip)[0] and "Audio1 is the voice" in asks.pop("prompt")
        assert names(asks.pop("reference_image_urls")) == [
            Path(p["file"]).name for p in clip["reference_pictures"]] and clip["reference_pictures"]
        assert names(asks.pop("reference_audio_urls")) == ["voice-piece-%02d.wav" % n]    # not the mix
        assert send["model"] == STANDARD and asks == {
            "duration": piece["ask_s"], "resolution": "480P", "aspect_ratio": "9:16",
            "reference_task_type": "reference", "audio": True, "output_format": "mp4",
            "return_last_frame": True}
    # the lists can say no
    asks = sent["clip-01"][0]["input"]
    for wrong in ({"resolution": "144p"}, {"duration": 46}, {"aspect_ratio": "tall"}):
        assert list_problems(STANDARD, dict(asks, **wrong), tmp_path), wrong


@pytest.mark.parametrize("order, model, size, shape", [
    ({}, STANDARD, "480P", "9:16"),
    ({"resolution": "720p"}, STANDARD, "720P", "9:16"),
    ({"resolution": "1080p", "shape": "Wide, for YouTube and TV"}, STANDARD, "720P", "16:9"),    # the most
    ({"video_model": PRIME, "resolution": "4K"}, STANDARD, "480P", "9:16"),                      # never Prime
    ({"resolution": "480P", "shape": "16:9"}, STANDARD, "480P", "16:9"),
    ({"quality": "lower-cost", "video_model": STANDARD, "shape": "Tall, for phones"}, STANDARD, "480P", "9:16"),
    # an order approved on the old quality card is made as it was approved
    (dict(OLD_CARD), STANDARD, "720P", "9:16"),
    (dict(OLD_CARD, resolution="1080p", shape="Wide, for YouTube and TV"), STANDARD, "1080P", "16:9"),
    (dict(OLD_CARD, quality="lower-cost", video_model=STANDARD), STANDARD, "720P", "9:16"),
    (dict(OLD_CARD, quality="ultra", takes_per_clip=2), PRIME, "4K", "9:16"),
    (dict(OLD_CARD, quality="ultra", resolution="1080P", shape="Both"), PRIME, "1080P", "9:16 and 16:9")])
def test_u33_a1_r_vid_2_the_answers_of_the_client(studio, tmp_path, order, model, size, shape):
    run = studio(20, **order).song(20, sung(20))
    run.engine()
    sends = [s for s in run.kie.sends if s["code"] == 200]
    shapes = shape.split(" and ") * order.get("takes_per_clip", 1)       # Both: a tall one and a wide one
    assert sorted(s["input"]["aspect_ratio"] for s in sends) == sorted(shapes)
    assert max(s["at"] for s in sends) - sends[0]["at"] <= 10
    for send in sends:
        asks = send["input"]
        assert (send["model"], asks["resolution"]) == (model, size)
        assert list_problems(model, asks, tmp_path,
                             old_approved=order.get("quality_card_version") == 2) == []


def test_a_run_planned_before_the_new_card_keeps_the_card_it_was_approved_on(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path))
    order = dict(ORDER, video="music", length_s=20, quality="ultra", takes_per_clip=2)
    ledger.start(tmp_path / "old", order, planner.items(order))          # what the engine wrote before the update
    old = planner.plan(tmp_path / "old", order)                          # and the same start comes in once more
    assert old.order == order and ladder.is_legacy_quality(old.order)
    assert reference_planner.video_model(old) == PRIME
    new = planner.plan(tmp_path / "new", dict(ORDER, video="music", length_s=20))
    card = json.loads((SKILL / "references" / "quality-modes.json").read_text(encoding="utf-8"))
    assert new.order["quality_card_version"] == ladder.CARD_VERSION == card["quality_card_version"]
    assert reference_planner.video_model(new) == STANDARD


def test_u33_a1_r_vid_2_a_piece_with_no_voice_gets_the_full_mix(studio):
    run = studio(80).song(80, sung(80, 40, quiet_from=40))
    run.engine()
    first, second = (run.sent()["clip-%02d" % n][0]["input"] for n in (1, 2))
    assert names(first["reference_audio_urls"]) == ["voice-piece-01.wav"]
    assert names(second["reference_audio_urls"]) == ["piece-02.wav"]
    assert "Audio1 is the voice for this clip." in first["prompt"]
    assert "Audio1 is the music. Nobody sings or speaks." in second["prompt"]


BOTH = {"model": STANDARD, "input": {"prompt": "x", "duration": 20, "resolution": "720P",
                                     "first_frame_url": "https://kie.example/start.png",
                                     "reference_image_urls": ["https://kie.example/face.png"]}}


def test_u33_a1_r_vid_2_a_start_picture_with_a_reference_is_refused_before_sending(studio, monkeypatch):
    assert video_happywan.mixed(BOTH)
    for frame, kind in itertools.product(("first", "last"), ("image", "video", "audio")):
        assert video_happywan.mixed({"model": PRIME, "input": {
            frame + "_frame_url": "u", "reference_%s_urls" % kind: ["u"]}})
    for fine in ({"first_frame_url": "u", "last_frame_url": "u"}, {"reference_image_urls": ["u"]},
                 {"first_frame_url": "u", "reference_image_urls": []}):
        assert not video_happywan.mixed({"model": STANDARD, "input": fine})

    def on_a_ready_clip(book):
        clip = book.items["clip-01"]
        if clip["status"] == "ready" and not clip.get("planted"):
            book.note("clip-01", request=BOTH, planted=True)

    for early in (True, False):                            # from anywhere: it is not the builder's own
        run = studio(20).song(20, sung(20))
        if early:
            run.book.note("clip-01", request=BOTH)
        else:
            run.before_beat = on_a_ready_clip
        assert run.engine().finished()
        (send,) = run.sent()["clip-01"]                    # one good request in its place
        assert "first_frame_url" not in send["input"] and len(run.kie.sends) == 1

    monkeypatch.setattr(video_happywan, "mixed", lambda request: False)
    loose = studio(20).song(20, sung(20))                  # without the check KIE would get it
    loose.book.note("clip-01", request=BOTH)
    loose.engine()
    assert "first_frame_url" in loose.kie.sends[0]["input"]


def test_another_video_maker_is_left_alone(studio):
    run = studio(20, quality="lower-cost", longest_clip_s=15).song(20, sung(20, 12))
    end = run.engine()
    assert run.kie.sends == [] and end.items["clip-01"]["status"] == "ready"


# ── U33-A2  R-VID-3: all pieces at the same time ────────────────────────────

def window(run):
    """Seconds from the first piece that is sent to the last one."""
    at = [send["at"] for sends in run.sent().values() for send in sends]
    return len(at), max(at) - min(at)


def one_by_one(run):
    """Planted: every piece waits for the one before it."""
    for n in range(2, 5):
        clip = run.items["clip-%02d" % n]
        if clip["status"] == "todo" and "clip-%02d" % (n - 1) not in clip["waits_for"]:
            run.note(clip["id"], waits_for=clip["waits_for"] + ["clip-%02d" % (n - 1)])
    return False


def test_u33_a2_r_vid_3_four_pieces_inside_ten_seconds(studio):
    run = studio(180).song(180, sung(180, 45, 90, 135))
    assert run.engine().finished() and not any("continuous" in p for p in run.plan())
    count, seconds = window(run)
    assert count == 4 and seconds <= 10

    slow = studio(180).song(180, sung(180, 45, 90, 135))
    slow.engine(one_by_one)                                # and this test can go red
    count, seconds = window(slow)
    assert count == 4 and seconds > 3 * 30


# ── U33-A3  R-VID-4: one long scene across a cut ────────────────────────────

def drama(*scenes):
    """A script: scenes of lines, each line this many seconds long when it is spoken."""
    count = itertools.count(1)
    return {"title": "The Class", "scenes": [{"heading": "INT. KITCHEN - DAY", "act": 1, "lines": [
        {"id": "L%03d" % n, "speaker": ("MAYA", "TASHA")[n % 2], "words": "line%02d is said here" % n,
         "feeling": "quiet", "gap_s": 0.5} for _, n in zip(lines, count)]} for lines in scenes]}


def tv(studio, *scenes, **order):
    """A TV run from its script. Every line comes back from KIE as long as it says here."""
    lengths = [s for lines in scenes for s in lines]
    run = studio(sum(lengths) + 0.5 * len(lengths) + 1, drama(*scenes), **order)
    for n, seconds in enumerate(lengths, 1):
        run.kie.on("line%02d is said here\"" % n, data=sound(seconds, n), ext=".wav", seconds=5)
    return run


def pair_problems(run):
    """Every way the pieces were not sent as R-VID-4 has it, worked out from the script's scenes, the
    ledger and what KIE got."""
    bad, sent, plan = [], run.sent(), run.plan()
    scenes = [{line["scene"] for line in p["lines"]} for p in plan]
    first = min(send["at"] for sends in sent.values() for send in sends)
    for n, piece in enumerate(plan, 1):
        name, before = "clip-%02d" % n, "clip-%02d" % (n - 1)
        goes_on = n > 1 and bool(scenes[n - 1] & scenes[n - 2])
        pictures = names(sent[name][-1]["input"]["reference_image_urls"])
        if goes_on and sent[name][0]["at"] < run.when(before, "done")[-1]:
            bad.append("%s did not wait for the one before" % name)
        if not goes_on and sent[name][0]["at"] - first > 10:
            bad.append("%s was not sent with the others" % name)
        if [p == "last-frame.jpg" for p in pictures] != [False] * (len(pictures) - 1) + [goes_on]:
            bad.append("%s has the wrong pictures" % name)
    return bad


def test_u33_a3_r_vid_4_exactly_the_marked_pair_is_sent_in_order(studio, monkeypatch):
    scenes = ([40], [39.7, 40], [40])
    run = tv(studio, *scenes)
    run.kie.on(STANDARD, data=video(41, 40.2, "red"), ext=".mp4")
    end = run.engine()
    assert end.finished()
    # the story's own output marks the third piece: it shares a scene with the second
    assert [p.get("continuous") for p in run.plan()] == [None, None, True, None]
    assert [p["length_s"] for p in run.plan()] == [40.25, 40.2, 40.5, 41.75] and pair_problems(run) == []
    asks = run.sent()["clip-03"][0]["input"]
    count = len(asks["reference_image_urls"])
    assert count == len(end.items["clip-03"]["reference_pictures"]) + 1 == 5
    assert asks["prompt"].endswith(
        "\nImage%d is the last moment of the part before this one. Go on from there." % count)
    assert not any("last moment" in run.sent()["clip-%02d" % n][0]["input"]["prompt"] for n in (1, 2, 4))
    # the picture is of the last moment the film shows; the clip itself goes on for 0.8 seconds more
    assert colour(Path(end.items["clip-02"]["file"]).with_name("last-frame.jpg")) == "red"
    assert colour(video_happywan._end_of(end, end.items["clip-02"], 41)) == "blue"
    assert [names(s["input"]["reference_audio_urls"])[0] for n in range(1, 5)
            for s in run.sent()["clip-%02d" % n]] == ["voice-piece-%02d.wav" % n for n in range(1, 5)]

    slow = tv(studio, *scenes)                             # one after the other: too much waiting
    slow.engine(one_by_one)
    assert "clip-02 was not sent with the others" in pair_problems(slow)

    def unmarked(run_dir, longest, real=cut_plan.plan):
        doc = real(run_dir, longest)
        for piece in doc["pieces"]:
            piece.pop("continuous", None)
        return doc

    monkeypatch.setattr(cut_plan, "plan", unmarked)        # and nobody waits when nothing is marked
    loose = tv(studio, *scenes)
    loose.engine()
    assert pair_problems(loose) == ["clip-03 did not wait for the one before",
                                    "clip-03 has the wrong pictures"]


def test_u33_a3_r_vid_4_there_is_always_room_for_the_last_picture(studio):
    run = tv(studio, [40, 40, 40])                         # three pieces in one scene
    run.plan_words = "\n".join("MAYA | view %d | scene 1 | it helps" % n for n in range(1, 56))
    run.picks = "\n".join(["face-01"] + ["view-%02d" % n for n in range(1, 56)])
    run.kie.on(STANDARD, data=video(41, 40.5, "red"), ext=".mp4")
    end = run.engine()
    assert end.finished() and pair_problems(run) == []
    assert [p.get("continuous") for p in run.plan()] == [None, True, True]
    assert [len(end.items["clip-%02d" % n]["reference_pictures"]) for n in (1, 2, 3)] == [50, 49, 49]
    assert [len(run.sent()["clip-%02d" % n][0]["input"]["reference_image_urls"])
            for n in (1, 2, 3)] == [50, 50, 50]


def test_u33_a3_r_vid_4_a_first_piece_that_is_made_again_is_waited_for(studio):
    run = tv(studio, [40, 40])
    run.kie.on(STANDARD, data=video(41, 40.25, "red"), ext=".mp4", times=1)
    run.kie.on(STANDARD, data=video(41, 40.25, "lime"), ext=".mp4")
    run.bad_looks = ["check-clip-01"]
    end = run.engine()
    assert end.finished() and pair_problems(run) == []
    sent = run.sent()
    assert (len(sent["clip-01"]), len(sent["clip-02"])) == (2, 1)
    assert colour(Path(end.items["clip-01"]["file"]).with_name("last-frame.jpg")) == "lime"


def test_u33_a3_r_vid_4_a_first_piece_the_ladder_cut_in_two_is_waited_for_whole(studio):
    run = tv(studio, [40, 40])
    run.kie.on(STANDARD, fail=True, times=5)               # the same 3 times, other words, fewer pictures
    run.kie.on('"duration": 21', data=video(21, 21, "blue"), ext=".mp4")
    run.kie.on(STANDARD, data=video(21, 20, "red"), ext=".mp4")
    end = run.engine()
    assert end.finished() and end.items["join"]["waits_for"] == ["clip-01", "clip-01-2", "clip-02"]
    second = [s for s in run.kie.sends if s["model"] == STANDARD and "last moment" in s["input"]["prompt"]]
    assert len(second) == 1 and second[0]["at"] >= max(
        run.when(name, "done")[-1] for name in ("clip-01", "clip-01-2"))
    logged, = [line for line in run.lines() if line["event"] == "happywan"]
    assert (logged["goes_on_from"], logged["picture"]) == ("clip-01-2", True)


def test_u33_a3_a_clip_no_picture_can_be_cut_out_of_does_not_stop_the_run(studio):
    run = tv(studio, [40, 40])                             # the fake's own files are no videos
    end = run.engine()
    assert end.finished()
    asks = run.sent()["clip-02"][0]["input"]
    assert "last moment" not in asks["prompt"] and "last-frame.jpg" not in names(asks["reference_image_urls"])
    assert run.sent()["clip-02"][0]["at"] >= run.when("clip-01", "done")[0]
    assert [line["picture"] for line in run.lines() if line["event"] == "happywan"] == [False]


# ── U33-A4  R-VID-7: files are saved as they land ───────────────────────────

def late_files(run):
    """Every made piece without a whole file of its own within 60 seconds of KIE finishing it."""
    bad = []
    for clip in [i for i in run.book.items.values() if i["kind"] == "clip"]:
        job, landed = run.kie.jobs[clip["jobs"][-1]["task_id"]], run.when(clip["id"], "landed")
        file = Path(clip["file"] or "nothing")
        if not landed or landed[-1] - job["ready_at"] > 60:
            bad.append("%s came late" % clip["id"])
        if not file.is_relative_to(run.folder) or not file.is_file() or file.read_bytes() != job["data"]:
            bad.append("%s has no whole file" % clip["id"])
    return bad


def test_u33_a4_r_vid_7_every_file_is_here_within_a_minute(studio, monkeypatch):
    def seven(seconds=(20, 45, 95, 200, 330, 700, 1500)):
        run = studio(300).song(300, sung(300, *range(45, 300, 45)))
        for n, takes in enumerate(seconds, 1):             # each piece is known by its own words
            run.kie.on("la%d la%d" % (n, n), seconds=takes, data=bytes([n]) * 1000 * n, ext=".mp4")
        end = run.engine()
        assert end.finished() and len(run.sent()) == 7
        return run

    run = seven()
    assert late_files(run) == []
    assert len({run.when(name, "landed")[0] for name in run.sent()}) == 7      # as they land, not at the end
    Path(run.book.items["clip-03"]["file"]).write_bytes(b"half")
    assert late_files(run) == ["clip-03 has no whole file"]

    monkeypatch.setattr(sender, "LOOK_GAPS_S", ((float("inf"), 400),))
    assert "clip-01 came late" in late_files(seven())


# ── money, and a kill at any moment ─────────────────────────────────────────

def no_price(tmp_path, monkeypatch):
    doc = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    next(m for m in doc["models"] if m["canonical_model_id"] == STANDARD)["pricing"] = None
    (tmp_path / "video.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", tmp_path / "video.json")


@pytest.mark.parametrize("gone", ["from the start", "after the pictures"])
@pytest.mark.parametrize("reply", [None, "No", "Yes"])
def test_with_a_limit_a_price_nobody_knows_is_asked_about_before_anything_is_sent(
        studio, tmp_path, monkeypatch, gone, reply):
    run = studio(60, spend_limit_usd=100).song(60, sung(60, 40))
    if gone == "from the start":
        no_price(tmp_path, monkeypatch)                    # the reference planner's card names the clips
    else:
        def later(book):
            if book.items.get("library", {}).get("status") == "done" and not (
                    tmp_path / "video.json").exists():
                no_price(tmp_path, monkeypatch)
        run.before_beat = later
    card = "money-pictures" if gone == "from the start" else "money-price"         # pauses.py's own
    run.replies = {card: reply} if reply else {}

    def ten_minutes():                                     # an engine with a piece held back stays awake
        until = run.clock.now + 600
        return run.engine(dead=lambda: run.clock.now >= until)

    end = ten_minutes()
    asked = [d["id"] for d in end.decisions.values() if d.get("kind") == "money"]
    assert asked == [card] + [card + "-2"] * (reply == "No")       # asked once; a No can be taken back
    assert len(run.kie.sends) == (2 if reply == "Yes" else 0)
    if gone == "after the pictures":
        assert end.decisions[card]["parts"][1] == "We need your OK to spend up to $100.00. Tap Yes or No."
    run.replies = {}
    end = ten_minutes()                                    # a second engine asks and sends nothing new
    assert len(run.kie.sends) == (2 if reply == "Yes" else 0)
    assert asked == [d["id"] for d in end.decisions.values() if d.get("kind") == "money"]


def test_a_known_price_is_not_asked_about(studio):
    end = studio(60, spend_limit_usd=100).song(60, sung(60, 40)).engine()
    assert end.finished() and not [d for d in end.decisions.values() if d.get("kind") == "money"]


class Death:
    """Kills the engine at the `moment`-th line about the second piece: an even moment is just before
    the line is on the disk, an odd one just after. Nothing of a dead engine writes again."""

    def __init__(self, monkeypatch, moment):
        self.armed, self.died, count, write = True, False, itertools.count(), ledger.Ledger._write

        def one_line(book, lines, show=True):
            if self.is_dead():
                raise Killed
            if self.armed and any(line.get("item") == "clip-02" and line["event"] != "add" and (
                    "legend" not in line) for line in lines) and next(count) == moment // 2:
                self.died = True
                if moment % 2:
                    write(book, lines, show)
                raise Killed
            write(book, lines, show)

        monkeypatch.setattr(ledger.Ledger, "_write", one_line)

    def is_dead(self):
        return self.armed and self.died


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_kill_at_any_moment_never_sends_a_piece_twice(studio, monkeypatch):
    clip = video(41, 40.25, "red")
    for moment in itertools.count():
        run = tv(studio, [40, 40])
        run.kie.on(STANDARD, data=clip, ext=".mp4")
        with monkeypatch.context() as patch:
            death = Death(patch, moment)
            run.engine(dead=death.is_dead)
            death.armed = False                            # the next engine lives
            end = run.engine()
        assert end.finished(), moment
        # R-ENG-3: only a send whose own answer got lost with the engine may go out twice, marked
        lost = bool(end.items["clip-02"].get("possible_double_send"))
        assert len(run.sent()["clip-01"]) == 1 and len(run.sent()["clip-02"]) <= 1 + lost, moment
        assert pair_problems(run) == [], moment
        run.kie.close()
        if not death.died:
            break
    assert moment > 15                                     # every line was tried, before and after


# ── the price menu: HappyWan is on it, and an old order gets what it gets today ─

def menu_without_happywan(tmp_path):
    lines = (SKILL / "references" / "price-menu.md").read_text(encoding="utf-8").splitlines()
    old = tmp_path / "old-menu.md"
    old.write_text("\n".join(line for line in lines if STANDARD not in line), encoding="utf-8")
    return old


def old_order(folder):
    """What the flow of today does with an order that names no model: the lock, the card row, the card
    and the router."""
    from choice_card.video_models import video_models
    from style_defaults import card_gate
    from video_router import video_router
    folder.mkdir()
    lock = model_lock.lock_run_model(str(folder / "state.db"), "old-order")
    return {"locked": lock["model"], "read back": model_lock.read_locked_model(folder / "state.db", "old-order"),
            "row": video_models.chosen(str(folder / "state.db"), "old-order")["kie_model"],
            "menu": card_gate.video_model_picks(prices=card_gate.parse_price_menu(
                Path(model_lock.resolve_price_menu()).read_text(encoding="utf-8"))),
            "route": [((out := video_router.route({"capabilities": caps, "duration_seconds": seconds}))
                       ["outcome"], out.get("model_id"))
                      for caps in ([], ["image_to_video"], ["multi_reference"]) for seconds in (5, 40)]}


def test_an_old_order_that_names_no_model_gets_the_model_it_gets_today(tmp_path, monkeypatch):
    new = old_order(tmp_path / "new")
    monkeypatch.setenv("PRICE_MENU_MD", str(menu_without_happywan(tmp_path)))
    old = old_order(tmp_path / "old")
    assert new == old
    assert new["locked"] == new["read back"] == "hailuo/02-image-to-video-*"
    assert "happywan" not in json.dumps(new).lower()


def test_the_menu_lets_standard_happywan_through_with_the_prices_of_the_model_list(tmp_path, monkeypatch):
    from style_defaults import card_gate
    assert model_lock.assert_allowed(STANDARD) == STANDARD
    for model in (PRIME, "bytedance/seedance-1.5-pro"):
        with pytest.raises(model_lock.ModelLockError, match="price-menu.md"):
            model_lock.assert_allowed(model)
    row = card_gate.parse_price_menu()["rates"]["HappyWan"]
    said = dict(re.findall(r"(\d+P) \$([\d.]+)/s", row["low"] + ", " + row["high"]))
    listed = ladder._row(ladder._catalogs(), "video", STANDARD)["pricing"]["usd_per_second"]
    assert {size: float(usd) for size, usd in said.items()} == {size: listed[size] for size in ("480P", "720P")}
    text = (SKILL / "references" / "price-menu.md").read_text(encoding="utf-8")
    assert not [line for line in text.splitlines() if "prime" in line.lower() and "$" in line]
    monkeypatch.setenv("PRICE_MENU_MD", str(menu_without_happywan(tmp_path)))
    with pytest.raises(model_lock.ModelLockError):         # without the line it is refused
        model_lock.assert_allowed(STANDARD)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
