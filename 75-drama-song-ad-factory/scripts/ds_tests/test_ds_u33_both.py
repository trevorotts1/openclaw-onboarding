#!/usr/bin/env python3
"""U33, question 11 answered with "Both": two finished videos, a tall one and a wide one.

BOTH-1  both videos are made and handed over, a song video and a TV drama, and they share the prompts, the
        pictures, the sound and the cut plan. What happens to a clip (one long scene, the better take, a
        clip the ladder cuts up, a mouth repair, "Change something") stays inside its shape. An order with
        Tall or Wide is planned exactly as it was
BOTH-2  the only extra jobs are one more set of clips, and that set is in the estimate, in the money
        question and in what the client's limit holds back; a kill at any moment never pays a wide clip twice

Free: ledger.engine() with every real part, FFmpeg, the mini app's own service, a pretend board and a pretend
`openclaw`, on a planted clock. Only KIE and the writing model are fakes, all on this computer. Red frames are
the tall film's and blue ones the wide film's.

What this cannot prove: that a real video maker makes both shapes equally well.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u33_both.py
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
import collections
import functools
import itertools
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(SKILL / "scripts" / "core"), str(Path(__file__).resolve().parent)]

import test_ds_u21 as u21                                                       # noqa: E402
import test_ds_u33 as u33                                                       # noqa: E402
import test_ds_u39 as u39                                                       # noqa: E402
import test_ds_u59 as u59                                                       # noqa: E402
from engine import (decisions, deliver, eyes, join, ladder, ledger, lipsync, planner,     # noqa: E402
                    polish, video_generic, video_happywan)
from intake_preflight import factory                                            # noqa: E402
from test_ds_u33 import studio                                                  # noqa: E402,F401
from test_ds_u38 import needs_ffmpeg                                            # noqa: E402

TALL, WIDE, MOUTHS = "9:16", "16:9", "omnihuman-2-0"
SIZES = {TALL: (72, 128), WIDE: (128, 72)}
RGB = {"red": (255, 0, 0), "blue": (0, 0, 255), "lime": (0, 255, 0), "yellow": (255, 255, 0),
       "white": (255, 255, 255)}
USUAL = {TALL: "red", WIDE: "blue"}
NEW = "she should be outside"


# ── whole runs on the real engine ───────────────────────────────────────────

@functools.lru_cache(maxsize=None)
def shaped_clip(length, size, colour):
    """A real clip with sound of this length, size and colour."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "clip.mp4"
        subprocess.run(eyes.FFMPEG + [
            "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=24" % (colour, *size),
            "-f", "lavfi", "-i", "sine=frequency=440", "-t", "%g" % length, "-pix_fmt", "yuv420p",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(file)], check=True)
        return file.read_bytes()


class ShapeKie(u39.WholeKie):
    """The fake provider: a clip has the shape and the length it was asked for, and the colour `paint` says."""
    planted, paint = (), staticmethod(lambda asks: USUAL[asks["aspect_ratio"]])

    def rule(self, text, status=False):
        """[how often, what the request must be like]: this many of those jobs fail."""
        for plan in self.planted if not status else ():
            if plan[0] and plan[1](json.loads(text)["input"]):
                plan[0] -= 1
                return {"fail": True}
        return super().rule(text, status)

    def kind(self, job):
        return ".mp4" if job["model"] == MOUTHS else super().kind(job)

    def answer(self, method, path, body):
        if path.startswith("/files/") and path.endswith(".mp4"):
            job = self.jobs[path.split("/")[2]]
            if job["model"] == MOUTHS:
                return 200, shaped_clip(12, (80, 80), "yellow")
            asks = job["input"]
            return 200, shaped_clip(asks["duration"], SIZES[asks["aspect_ratio"]], self.paint(asks))
        return super().answer(method, path, body)


@pytest.fixture
def whole(tmp_path, monkeypatch):
    """Whole runs on ledger.engine() with every real part; only KIE and the writing model are fakes."""
    made, plan = [], planner.plan
    monkeypatch.setattr(u39, "WholeKie", ShapeKie)

    def build(tv=False, sees=False, **order):
        def planned(where, asked, clock):
            if sees:
                order["vision"] = {"url": asked["writer"]["url"], "model": "fake-checker",
                                   "modalities": ["text", "vision"]}
            return plan(where, dict(asked, **order), clock)

        folder = tmp_path / ("whole-%d" % len(made))
        folder.mkdir()
        monkeypatch.setattr(ledger, "_workers", u33.ALL_PARTS)         # the harness leaves its own there
        with monkeypatch.context() as patch:
            patch.setattr(planner, "plan", planned)
            made.append(u39.WholeRun(folder, monkeypatch, tv))
        return made[-1]

    yield build
    for one in made:
        one.close()


def finish(run, **replies):
    """Work the run until it is over, with the client's replies to the cards that open."""
    end = run.engine()
    for card, reply in dict({"song-choice": "Song 1"}, **replies).items():
        if end.decisions.get(card, {}).get("status") == "open":
            assert decisions.answer(run.folder, card, reply, "chat", run.clock.time)["saved"]
            end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    return end


# ── reading a run back ──────────────────────────────────────────────────────

def clips_sent(run):
    """{which piece: [what was sent for it]}: the sound says which piece it is."""
    found = {}
    for send in run.kie.sends:
        sounds = u33.names(send["input"].get("reference_audio_urls") or ())
        if sounds:
            found.setdefault(int(re.search(r"\d+", sounds[0])[0]), []).append(send["input"])
    return found


def not_a_pair(sent, takes=1):
    """Every way these requests are not one tall and one wide of each piece, alike in all the rest."""
    bad = []
    for piece, asks in sent.items():
        shapes = sorted(a["aspect_ratio"] for a in asks)
        if shapes != sorted([TALL, WIDE] * takes):
            bad.append("piece %d is made as %s" % (piece, shapes))
        alike = [{k: u33.names(v) if isinstance(v, list) else v for k, v in a.items() if k != "aspect_ratio"}
                 for a in asks]
        bad += ["piece %d: %s is not the same" % (piece, k) for k in alike[0] if any(
            a.get(k) != alike[0][k] for a in alike)]
    return bad


def size(file):
    seen = eyes._probe(file)
    return seen["width"], seen["height"]


def colour(file, at):
    """The colour in the middle of this film at this second."""
    rgb = subprocess.run(eyes.FFMPEG + ["-v", "error", "-ss", "%.3f" % at, "-i", str(file), "-frames:v", "1",
                                        "-vf", "crop=8:8,scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return min(RGB, key=lambda name: sum(abs(a - b) for a, b in zip(rgb, RGB[name])))


def pieces(run):
    return json.loads((run.folder / "cut-plan.json").read_text(encoding="utf-8"))["pieces"]


def films(run):
    """{shape: the join's film}: with nothing drawn on it yet."""
    return {shape: run.folder / "made" / ("join" + end) / "video.mp4" for shape, end in (
        (TALL, ""), (WIDE, planner.WIDE))}


def shown(run):
    """{shape: the colour in the middle of every piece of its film}."""
    return {shape: [colour(file, (p["start"] + p["end"]) / 2) for p in pieces(run)]
            for shape, file in films(run).items()}


def kinds(run):
    """How many jobs KIE took, by what they are; a clip has a length and a shape."""
    names = ["clip" if "aspect_ratio" in job["input"] and "duration" in job["input"] else job["model"]
             for job in run.kie.jobs.values()]
    return {name: names.count(name) for name in names}


# ── BOTH-1: the plan ────────────────────────────────────────────────────────

ORDER = dict(u33.ORDER, video="music", length_s=60, quality_card_version=3)


@pytest.mark.parametrize("more", [{}, {"takes_per_clip": 2}, {"video": "tv", "see": ["pictures"]}],
                         ids=["song", "two takes", "tv"])
def test_both_1_the_plan_has_one_more_clip_for_every_clip_and_one_more_join(tmp_path, monkeypatch, more):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path))
    order = dict(ORDER, **more)
    one = planner.items(order)
    for shape in ("9:16", "16:9", "Wide, for YouTube and TV"):         # one shape: row for row as it was
        assert planner.items(dict(order, shape=shape)) == one
    assert not [row["id"] for row in one if planner.wide(row)] and [
        row["id"] for row in one if row["kind"] in ("clip", "join")] == [
        "clip-%02d%s" % (n, take) for n in (1, 2) for take in ("", "-take-2")[:order["takes_per_clip"]]] + ["join"]

    both = planner.items(dict(order, shape="both"))
    more = [row for row in both if planner.wide(row) or planner.wide({"id": row.get("checks", "")})]
    left = [dict(row, waits_for=[w for w in row["waits_for"] if not planner.wide({"id": w})])
            for row in both if row not in more]
    assert left == one                                                 # nothing else is there twice
    assert sorted(row["id"] for row in more) == sorted(
        [row["id"].replace("-0%d" % n, "-0%d-wide" % n) for n in (1, 2) for row in one
         if re.match(r"(check-)?clip-0%d" % n, row["id"])] + ["join-wide"])
    by_id = {row["id"]: row for row in both}
    assert by_id["clip-01-wide"]["waits_for"] == by_id["clip-01"]["waits_for"]
    assert by_id["join"]["waits_for"] == [row["id"] for row in both if row["kind"] == "clip"]
    assert by_id["join-wide"]["waits_for"] == ["join"]

    # the ledger's own order gives the same list again: cut_plan.py, timings.py and deliver.py work from it
    run = planner.plan(tmp_path / "both", dict(order, shape="both"))
    assert planner.items(run.order) == both and list(run.items) == [row["id"] for row in both]
    assert run.order["takes_per_clip"] == 2 * order["takes_per_clip"]
    assert planner.plan(tmp_path / "one", dict(order, shape="16:9")).order == dict(
        order, shape="16:9", quality_card_version=3)                   # today's quality card, and nothing else


# ── BOTH-1: two finished videos ─────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("tv", [False, True], ids=["song video", "tv drama"])
def test_both_1_and_2_two_finished_videos_for_one_more_set_of_clips(whole, monkeypatch, tv):
    looks, look = [], polish._look
    monkeypatch.setattr(polish, "_look", lambda w, h, where=None: looks.append((w, h, tuple(
        where or ()))) or look(w, h, where))
    ask = {"deliverables": deliver.chosen({"deliverables": ["A copy with captions", "A cover picture"]}),
           "title": "Her Last Dollar", "answers": {"where": "TikTok ad"}}
    run = whole(tv, shape="both", **ask)
    end = finish(run)

    # two videos, each of its own clips, over the whole sound, and each with its captions
    assert shown(run) == {TALL: ["red"] * 2, WIDE: ["blue"] * 2}
    there = {file.name: file for file in (run.folder / "delivery").iterdir()}
    assert {name: size(file) for name, file in there.items()} == {
        "video.mp4": SIZES[TALL], "captioned.mp4": SIZES[TALL], "cover.jpg": SIZES[TALL],
        "video-wide.mp4": SIZES[WIDE], "captioned-wide.mp4": SIZES[WIDE]}
    lengths = {polish._frames(there[name])[0] for name in there if name.endswith(".mp4")}
    assert len(lengths) == 1 and lengths.pop() / 24 == pytest.approx(pieces(run)[-1]["end"], abs=0.05)
    assert there["captioned-wide.mp4"].read_bytes() != there["video-wide.mp4"].read_bytes()
    assert set(looks) == {(*SIZES[TALL], ("TikTok ad",)), (*SIZES[WIDE], ("TikTok ad",))}     # its own margins
    card = end.decisions["delivery"]
    assert card["status"] == "open" and [row["label"] for row in card["show"]] == [
        "The video, tall", "The video, wide", "A copy with captions, tall", "A copy with captions, wide",
        "A cover picture"]
    assert [Path(end.items[name]["file"]).name for name in ("join", "join-wide")] == [
        "video.mp4", "video-wide.mp4"]                                 # what progress.py puts on the board

    # the same words, pictures and sound, sent for both shapes in one go
    sent = clips_sent(run)
    assert not_a_pair(sent) == [] and sorted(sent) == [1, 2]
    for wrong, why in (([sent[1][0]] * 2, "is made as"), ([sent[1][0], sent[2][1]], "prompt is not the same"),
                       ([sent[1][0], dict(sent[1][1], reference_image_urls=[])], "urls is not the same")):
        assert why in " ".join(not_a_pair({1: wrong})), why            # and this check can go red

    # against the same order with one shape: nothing is there twice but the clips
    alone = whole(tv, shape="9:16", **ask)
    finish(alone)
    extra = {name: count - kinds(alone).get(name, 0) for name, count in kinds(run).items()}
    assert extra.pop("clip") == len(pieces(run)) == kinds(alone)["clip"] and set(extra.values()) == {0}
    assert sorted(p.name for p in (alone.folder / "delivery").iterdir()) == [
        "captioned.mp4", "cover.jpg", "video.mp4"] and size(alone.folder / "delivery" / "video.mp4") == SIZES[TALL]
    assert [row["label"] for row in alone.book.decisions["delivery"]["show"]] == [
        "The video", "A copy with captions", "A cover picture"]


@needs_ffmpeg
def test_both_1_every_item_that_is_no_video_is_made_once_of_the_tall_one(tmp_path, monkeypatch):
    run = u39.finished(tmp_path, monkeypatch, u39.ALL, u39.LINES)
    wide = tmp_path / "wide"
    wide.mkdir()
    run.add([{"id": "join-wide", "kind": "join"}, {"id": "polish-wide", "kind": "cut", "status": "done",
              "file": str(u39.film(wide / "video.mp4", 9, 96, 48)),
              "captioned": str(u39.film(wide / "captioned.mp4", 9, 96, 48))}])
    files = deliver.make(run)
    assert [(label, path.name) for label, path in files[:4]] == [
        ("The video, tall", "video.mp4"), ("The video, wide", "video-wide.mp4"),
        ("A copy with captions, tall", "captioned.mp4"), ("A copy with captions, wide", "captioned-wide.mp4")]
    assert sorted(path.name for _, path in files) == sorted(u39.EVERY + ["captioned-wide.mp4", "video-wide.mp4"])
    assert {path.name for _, path in files if path.suffix != ".txt" and size(path) == (96, 48)} == {
        "captioned-wide.mp4", "video-wide.mp4"} and all(u39.opens(path) for _, path in files)
    run.note("polish-wide", captioned=None)                            # it could not be drawn: left out, no crash
    assert "captioned-wide.mp4" not in [path.name for _, path in deliver.make(run)]


class BothDesk(u39.Desk):
    """An order for both shapes that is handed over in every place (test_ds_u39.py's desk)."""

    @staticmethod
    def make(run, started=None):
        files = [("video.mp4", "The video, tall", "polish"), ("video-wide.mp4", "The video, wide", "polish-wide")]
        (run.folder / "delivery").mkdir(exist_ok=True)
        for name, _, made in files:
            (run.folder / "delivery" / name).write_text("film: " + Path(run.items[made]["file"]).read_text())
        return [(label, run.folder / "delivery" / name) for name, label, _ in files]

    def everyone_else(self, run):
        if "polish-wide" not in run.items:
            run.add([{"id": "polish-wide", "kind": "cut", "counted": False, "waits_for": ["join-wide"]}])
        return super().everyone_else(run)


@u21.needs_node
def test_both_1_the_chat_the_page_and_the_board_show_both_videos(tmp_path, monkeypatch):
    monkeypatch.setattr(u21, "MUSIC", dict(u21.MUSIC, shape="both"))
    desk = BothDesk(tmp_path, monkeypatch)
    try:
        run = desk.engine()
        want = ["https://media.example/1/video.mp4", "https://media.example/2/video-wide.mp4"]
        (message,), (card,) = desk.chat(), desk.service("/approvals")["items"]
        assert run.finished() and "Your two videos are ready, tall and wide. Want anything changed?" in message
        assert re.findall(r"https://\S+", message) == re.findall(r"https://\S+", card["text"]) == want
        assert desk.board() == [("The video, tall", want[0]), ("The video, wide", want[1])]
        assert desk.premiere() == want[0]
        assert desk.service()["order"]["delivery"]["wide_url"] == want[1]
        box = decisions.question_box(desk.dir, typed=True, clock=desk.clock.time)["ask"][0]
        assert [(row["label"], row["link"]) for row in box["above"]] == [
            ("The video, tall", want[0]), ("The video, wide", want[1])]
        assert decisions.answer(desk.dir, "delivery", "No, it is great", "telegram")["saved"]
        assert desk.engine().finished() and len(desk.board()) == 2     # nothing is on the done card twice
        assert desk.studio.board.card(u21.ORDER)["status"] == "done" and len(desk.uploads) == 2
    finally:
        desk.studio.close()
    assert desk.studio.board.wrong == []


@u21.needs_node
def test_both_1_a_second_delivery_of_both_videos_sends_no_second_message(tmp_path, monkeypatch):
    monkeypatch.setattr(u21, "MUSIC", dict(u21.MUSIC, shape="both"))
    desk = BothDesk(tmp_path, monkeypatch)
    try:
        run = desk.engine()
        want = ["https://media.example/1/video.mp4", "https://media.example/2/video-wide.mp4"]
        assert run.finished() and len(desk.chat()) == 1 and desk.uploads == ["video.mp4", "video-wide.mp4"]
        assert desk.service()["order"]["delivery"]["wide_url"] == want[1]
        ledger.open_run(desk.dir)                # handed over again, as after a change or a kill
        run._write([{"event": "add", "items": [
            dict(run.items[name], status="todo")
            for name in ("join", "join-wide", "polish", "polish-wide", "delivery") if name in run.items]}])
        run = desk.engine()
        assert run.finished() and len(desk.chat()) == 1 and desk.uploads == ["video.mp4", "video-wide.mp4"]
        assert desk.premiere() == want[0] and desk.service()["order"]["delivery"]["wide_url"] == want[1]
    finally:
        desk.studio.close()
    assert desk.studio.board.wrong == []


# ── BOTH-1: what happens to one clip stays in its shape ─────────────────────

@needs_ffmpeg
def test_both_1_one_long_scene_goes_on_from_the_piece_before_in_the_same_shape(studio, monkeypatch):
    def run_it():
        run = u33.tv(studio, [40, 40], shape="both")
        run.kie.on('"aspect_ratio": "16:9"', data=u33.video(41, 40.25, "lime"), ext=".mp4", seconds=100)
        run.kie.on(u33.STANDARD, data=u33.video(41, 40.25, "red"), ext=".mp4")
        end = run.engine()
        assert end.finished() and [p.get("continuous") for p in run.plan()] == [None, True]
        return run, end

    def goes_on_from(run):
        return {line["item"]: line["goes_on_from"] for line in run.lines() if line["event"] == "happywan"}

    run, end = run_it()
    assert goes_on_from(run) == {"clip-02": "clip-01", "clip-02-wide": "clip-01-wide"}
    for name, want in (("clip-01", "red"), ("clip-01-wide", "lime")):
        assert u33.colour(Path(end.items[name]["file"]).with_name("last-frame.jpg")) == want
    for name, before in goes_on_from(run).items():                     # and neither waits for the other shape
        asks = end.items[name]["request"]["input"]
        assert asks["reference_image_urls"][-1]["file"] == str(
            Path(end.items[before]["file"]).with_name("last-frame.jpg"))
        assert asks["aspect_ratio"] == (WIDE if planner.wide({"id": name}) else TALL)
    assert run.when("clip-02", "sent")[0] < run.when("clip-01-wide", "landed")[0]

    before = video_happywan._before
    monkeypatch.setattr(video_happywan, "_before", lambda run, piece: before(run, piece[:2]))
    assert goes_on_from(run_it()[0]) == {"clip-02": "clip-01", "clip-02-wide": "clip-01"}      # it can go red


@needs_ffmpeg
def test_both_1_the_better_take_is_picked_in_each_shape_by_itself(studio):
    run = studio(20, quality="ultra", quality_card_version=2, takes_per_clip=2, shape="both").song(20, u33.sung(20))
    fine, bad = {"pass": True, "failed": [], "mouth": []}, {"pass": True, "failed": ["place"], "mouth": []}
    for name, look in {"clip-01": bad, "clip-01-take-2": fine, "clip-01-wide": fine,
                       "clip-01-wide-take-2": bad}.items():
        run.book.note("check-" + name, look=look)
    end = run.engine()
    assert end.finished() and not_a_pair(clips_sent(run), takes=2) == []
    assert len(run.kie.sends) == 4 and end.items["join"]["waits_for"] == ["clip-01", "clip-01-wide"]
    assert {name: [Path(file).parent.name for _, file in join.clips(end, end.items[name])] for name in (
        "join", "join-wide")} == {"join": ["clip-01-take-2"], "join-wide": ["clip-01-wide"]}
    assert [(line["piece"], line["kept"]) for line in run.lines() if line["event"] == "takes"] == [
        (1, "clip-01-take-2"), (1, "clip-01-wide")]


@needs_ffmpeg
def test_both_1_a_wide_clip_the_ladder_cuts_up_is_in_the_wide_film_alone(whole):
    run = whole(shape="both")
    run.kie.planted = [[5, lambda asks: asks.get("aspect_ratio") == WIDE and "voice-piece-01" in str(
        asks.get("reference_audio_urls"))]]
    run.kie.paint = lambda asks: "lime" if asks["duration"] < 30 and "voice-piece-01" in str(
        asks["reference_audio_urls"]) else USUAL[asks["aspect_ratio"]]
    end = finish(run)
    assert end.items["join"]["waits_for"] == ["clip-01", "clip-01-wide", "clip-01-wide-2", "clip-02", "clip-02-wide"]
    assert end.items["clip-01-wide-2"]["request"]["input"]["aspect_ratio"] == WIDE
    first, (tall, wide) = pieces(run)[0], films(run).values()
    for at in (first["end"] / 4, first["end"] * 3 / 4):
        assert (colour(tall, at), colour(wide, at)) == ("red", "lime")
    assert shown(run)[TALL] == ["red", "red"] and shown(run)[WIDE][1] == "blue"
    assert size(tall) == SIZES[TALL] and size(wide) == SIZES[WIDE]
    assert [len(end.items[name]["jobs"]) for name in ("clip-01", "clip-01-wide")] == [1, 6]


GOOD, STILL = '{"moving": "yes", "still": "yes"}', '{"moving": "no", "still": "yes"}'


@needs_ffmpeg
def test_both_1_mouths_and_a_change_stay_in_their_shape_and_a_change_is_one_prompt_and_two_jobs(
        whole, monkeypatch):
    """Every mouth of the wide second piece is still, so it is made once more; one line of that and one of the
    tall first piece are repaired. Then the client wants the second piece changed."""
    monkeypatch.setattr(lipsync, "_takes", lambda maker, picture: True)        # these clips are very small
    run = whole(sees=True, shape="both")
    for match, text in (("LOOK: ", '{"people": "yes", "place": "yes", "broken": "no"}'),
                        ("SAME PERSON: ", '{"same": "yes"}'),
                        ("MOUTH: clip-02-wide line", STILL), ("MOUTH: clip-02-wide-remake-1 line 2.", STILL),
                        ("MOUTH: clip-01 line 3.", STILL), ("MOUTH: ", GOOD)):
        run.writer.on(match, text=text)
    # the ladder has the words of the remake written again, and the change is in the words of the change
    run.kie.paint = lambda asks: "white" if NEW in asks["prompt"] else (
        "lime" if "A calm picture" in asks["prompt"] else USUAL[asks["aspect_ratio"]])
    end = finish(run)
    assert end.items["join"]["waits_for"] == ["clip-01", "clip-01-wide", "clip-02", "clip-02-wide-remake-1"]
    assert end.items["clip-02-wide-remake-1"]["request"]["input"]["aspect_ratio"] == WIDE
    repairs = {i["id"]: i for i in end.items.values() if i["kind"] == "repair" and not i.get("unused")}
    assert sorted(repairs) == ["repair-clip-01-03", "repair-clip-02-wide-remake-1-02"]
    assert kinds(run)["clip"] == 5 and kinds(run)[MOUTHS] == 2
    spots = {}
    for name, item in repairs.items():
        clip = end.items[item["clip"]]
        spots[name] = clip["inserts"][0]["start_s"] + clip["inserts"][0]["length_s"] / 2
        assert size(clip["file"]) == SIZES[WIDE if planner.wide(item) else TALL]
    tall, wide = films(run).values()
    assert [colour(film, spots["repair-clip-01-03"]) for film in (tall, wide)] == ["yellow", "blue"]
    assert [colour(film, spots["repair-clip-02-wide-remake-1-02"]) for film in (tall, wide)] == ["red", "yellow"]
    at = pieces(run)[1]["start"] + end.items["clip-02-wide-remake-1"]["lines"][0]["start_s"] + 0.2
    assert [colour(film, at) for film in (tall, wide)] == ["red", "lime"]      # the one that was made again is shown

    # "Change something": one new prompt, two video jobs, and both videos again
    run.writer.rules = [rule for rule in run.writer.rules if "MOUTH: clip" not in rule["match"]]
    jobs, words = len(run.kie.sends), len(run.writer.calls)
    first = {name: end.items[name]["jobs"] for name in ("clip-01", "clip-01-wide")}
    run.clock.at.now += 5
    assert decisions.answer(run.folder, "delivery", "Change something: " + NEW, "chat", run.clock.time)["saved"]
    end = run.engine()
    assert end.finished(), [(i["id"], i["status"], i.get("error")) for i in end.items.values()
                            if i["status"] != "done"]
    sent = [send["input"] for send in run.kie.sends[jobs:]]
    assert len(sent) == 2 and not_a_pair({2: sent}) == [] and NEW in sent[0]["prompt"]
    written = [call["body"]["messages"][-1]["content"].split("\n")[0] for call in run.writer.calls[words:]
               if isinstance(call["body"]["messages"][-1]["content"], str)]
    assert sum(line.startswith("WRITE prompt-clip-") for line in written) == 1
    assert end.items["join"]["waits_for"] == ["clip-01", "clip-01-wide", "clip-02", "clip-02-wide"]
    assert {name: end.items[name]["jobs"] for name in first} == first
    middle = (pieces(run)[1]["start"] + pieces(run)[1]["end"]) / 2
    assert [colour(film, middle) for film in films(run).values()] == ["white", "white"]
    assert [row["label"] for row in end.decisions["delivery-2"]["show"]] == ["The video, tall", "The video, wide"]


@needs_ffmpeg
def test_both_1_after_a_change_the_better_take_is_picked_again_in_each_shape(tmp_path, monkeypatch):
    run = u39.Run(tmp_path, monkeypatch, quality="ultra", quality_card_version=2, takes_per_clip=2, shape="both")
    try:
        run.kie.on(u33.PRIME, data=u33.video(41, 41, "red"), ext=".mp4")
        run.kie.rules.insert(0, run.kie.rules.pop())
        assert run.engine().finished() and u39.paid(run) == ["video"] * 8
        run.clock.now += 5
        run.change()                                                   # of the second piece
        end = run.engine()
        assert end.finished() and u39.paid(run)[8:] == ["video"] * 4
        assert [line["piece"] for line in run.lines() if line["event"] == "takes"] == [1, 1, 2, 2, 2, 2]
        assert end.items["join"]["waits_for"] == ["clip-01", "clip-01-wide", "clip-02", "clip-02-wide"]
        for name in ("clip-02", "clip-02-wide"):                       # one of its own two takes
            assert end.items[name]["kept"] in (name, name + "-take-2")
    finally:
        run.kie.close()


def test_both_1_two_takes_in_two_shapes_are_two_choices_for_the_mouths(tmp_path, monkeypatch):
    """lipsync.py picks the better take of each shape: with the four in one heap it would pick two of one take."""
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path))
    run = planner.plan(tmp_path / "run", dict(ORDER, length_s=20, quality="ultra", quality_card_version=2, takes_per_clip=2, shape="both"))
    (run.folder / "cut-plan.json").write_text(json.dumps({"length_s": 20, "pieces": [
        {"piece": 1, "start": 0.0, "end": 20.0, "length_s": 20.0, "ask_s": 20, "lines": []}]}))
    clips = [name for name, item in run.items.items() if item["kind"] == "clip"]
    lines = [{"name": "MAYA", "start_s": 0, "end_s": 2, "says": "sings", "how": None, "close_up": False}] * 3
    for name, passed in zip(clips, (3, 1, 1, 3)):
        run.note(name, file=name, lines=lines, landed_at=1.0, mouths_in=name, mouth_lines_passed=passed,
                 mouths_failed=[], reference_pictures=[])
        run._write([{"event": "add", "items": [
            dict(run.items[one], status="done") for one in (name, "check-" + name)]}])
    kept, choose = [], lipsync._choose
    monkeypatch.setattr(lipsync, "_choose", lambda run, takes: kept.append(choose(run, takes)) or kept[-1])
    lipsync.work(run)
    assert [[clip["id"] for clip in some] for some in kept] == [["clip-01"], ["clip-01-wide-take-2"]]


@pytest.mark.parametrize("maker", ["veo-3-1"])
def test_both_1_the_road_of_the_model_list_makes_both_shapes_too(studio, monkeypatch, maker):
    monkeypatch.setattr(u33, "PARTS", tuple(sorted(u33.PARTS + ("video_generic",))))
    facts = video_generic.order_facts(maker)
    run = studio(8, shape="both", **facts).song(8, u33.sung(8))
    end = run.engine()
    assert end.finished()
    assert sorted((job["input"]["aspect_ratio"], job["input"]["prompt"]) for job in run.kie.jobs.values()) == sorted(
        (shape, end.items["clip-01"]["request"]["input"]["prompt"]) for shape in (TALL, WIDE)
        for _ in run.plan())


# ── BOTH-1: the quick test and the next episode ─────────────────────────────

@needs_ffmpeg
def test_both_1_the_quick_test_stays_one_video_and_both_come_after_the_yes(whole):
    run = whole(shape="both", quick_test={"on": True, "seconds": 15})
    end = run.engine()
    assert end.decisions["quick-test"]["status"] == "open" and kinds(run)["clip"] == 1
    (tested,), = clips_sent(run).values()
    assert tested["aspect_ratio"] == TALL and len(end.decisions["quick-test"]["show"]) == 1
    end = finish(run, **{"quick-test": "Yes"})
    full = {piece: asks[piece == 1:] for piece, asks in clips_sent(run).items()}      # the test was of piece 1
    assert not_a_pair(full) == [] and kinds(run)["clip"] == 1 + 2 * len(pieces(run))
    assert shown(run) == {TALL: ["red"] * 2, WIDE: ["blue"] * 2}


@needs_ffmpeg
def test_both_1_the_next_episode_is_made_in_both_shapes(tmp_path, monkeypatch):
    run = u59.Series(tmp_path, monkeypatch, shape="both")
    try:
        assert u39.paid(run).count("video") == 4
        jobs = len(run.kie.jobs)
        run.next("two", u59.TALE, shape="both").finish()
        assert u39.paid(run)[jobs:] == ["video"] * 4                   # and not one picture again
        assert sorted(job["input"]["aspect_ratio"] for job in list(run.kie.jobs.values())[jobs:]) == [
            WIDE] * 2 + [TALL] * 2
        assert {p.name for p in (run.folder / "delivery").iterdir()} == {"video.mp4", "video-wide.mp4"}
    finally:
        run.kie.close()


# ── BOTH-2: the money ───────────────────────────────────────────────────────

def limit_shown(shape):
    """The limit the card shows for this order when it is left as it is (factory.py)."""
    return factory._spend_limit(dict(ORDER, shape=shape), "recommended", 1.25)


def money(book):
    return [d for d in book.decisions.values() if d.get("kind") == "money"]


def test_both_2_the_second_set_of_clips_is_in_the_estimate_and_in_the_limit(studio):
    def run_it(shape, limit, reply=None):
        run = studio(60, shape=shape, spend_limit_usd=limit).song(60, u33.sung(60, 40))
        run.replies = {"money-pictures": reply} if reply else {}
        until = run.clock.now + 600
        return run, run.engine(dead=lambda: run.clock.now >= until)

    assert limit_shown("both") > limit_shown("9:16") > 0
    price = {}
    for shape in ("9:16", "both"):                                     # within what the card showed: no question
        run, end = run_it(shape, limit_shown(shape))
        assert end.finished() and money(end) == []
        price[shape] = end.items["library"]["run_price_usd"]
        assert len(run.kie.sends) == 2 * (1 + (shape == "both"))
    second = ladder.twin_price_usd(None, {"request": {"model": u33.STANDARD, "input": {
        "duration": 60, "resolution": "480P"}}})
    assert price["both"] - price["9:16"] == pytest.approx(1.15 * second, abs=0.02)

    limit = limit_shown("9:16")                                        # enough for one set and not for two
    run, end = run_it("both", limit)
    (card,) = money(end)
    assert "$%.2f" % price["both"] in card["ask"] and card["status"] == "open" and run.kie.sends == []
    run, end = run_it("both", limit, "Yes")
    assert end.finished() and len(run.kie.sends) == 4


def test_both_2_a_price_nobody_knows_is_asked_about_before_any_clip_of_the_two_sets(
        studio, tmp_path, monkeypatch):
    run = studio(60, shape="both", spend_limit_usd=100).song(60, u33.sung(60, 40))
    u33.no_price(tmp_path, monkeypatch)

    def ten_minutes():
        until = run.clock.now + 600
        return run.engine(dead=lambda: run.clock.now >= until)

    assert [d["status"] for d in money(ten_minutes())] == ["open"] and run.kie.sends == []
    run.replies = {"money-pictures": "Yes"}
    assert ten_minutes().finished() and not_a_pair(clips_sent(run)) == [] and len(run.kie.sends) == 4


def test_both_2_the_cut_plan_can_have_more_pieces_than_were_counted(studio):
    run = studio(90, shape="both").song(90, u33.sung(90, 40, 75))
    assert len([i for i in run.book.items.values() if i["kind"] == "clip"]) == 4
    end = run.engine()
    assert end.finished() and len(run.plan()) == 3 and not_a_pair(clips_sent(run)) == []
    assert len(run.kie.sends) == 6 and end.items["join"]["waits_for"] == [
        "clip-%02d%s" % (n, shape) for n in (1, 2, 3) for shape in ("", "-wide")]


@needs_ffmpeg
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_both_2_a_kill_at_any_moment_never_pays_a_wide_clip_twice(studio, monkeypatch):
    """The engine dies before and after every line about the second wide clip, in turn, and starts again."""
    clip, name = u33.video(41, 40.25, "red"), "clip-02-wide"
    for moment in itertools.count():
        run, count, state = u33.tv(studio, [40, 40], shape="both"), itertools.count(), {"dead": False}
        run.kie.on(u33.STANDARD, data=clip, ext=".mp4")
        with monkeypatch.context() as patch:
            write = ledger.Ledger._write

            def one_line(book, lines, show=True):
                if state["dead"]:
                    raise u33.Killed
                if any(line.get("item") == name for line in lines) and next(count) == moment // 2:
                    state["dead"] = True
                    if moment % 2:
                        write(book, lines, show)
                    raise u33.Killed
                write(book, lines, show)

            patch.setattr(ledger.Ledger, "_write", one_line)
            run.engine(dead=lambda: state["dead"])
        died = state["dead"]
        end = run.engine()
        assert end.finished(), moment
        # R-ENG-3: only a send whose own answer got lost with the engine may go out twice, marked
        count = collections.Counter("clip-%02d%s" % (piece, "-wide" * (asks["aspect_ratio"] == WIDE))
                                    for piece, some in clips_sent(run).items() for asks in some)
        assert set(count) == {"clip-01", "clip-01-wide", "clip-02", "clip-02-wide"}, moment
        assert all(n <= 1 + bool(end.items[one].get("possible_double_send")) for one, n in count.items()), moment
        run.kie.close()
        if not died:
            break
    assert moment > 15                                                 # every line was tried, before and after


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-rs"]))
