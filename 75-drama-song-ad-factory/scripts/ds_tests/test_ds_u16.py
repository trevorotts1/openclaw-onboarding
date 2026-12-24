#!/usr/bin/env python3
"""U16: the eyes - looks at pictures and clips (scripts/core/engine/eyes.py).

R-QC-1  each picture and clip is looked at once, as it lands, by a vision model that did not
        write its prompt: right people, right place, anything broken, and the mouth check
        (R-LIP-2) for clips with singing or talking. Planted bad items are flagged; checks start
        before the last item lands.
R-QC-2  people, place or broken -> the item goes down the ladder (check_failed -> retry). A mouth
        line -> one OmniHuman repair item per failed line, no ladder step. A clip that fails its
        check 4 times and passes on the 5th is in the final video.
R-QC-3  a check is a look, not a wall: an old measured gate (word budget, hook count, spoken
        share) firing on a fake run adds an operator note and the run continues.
R-QC-4  a 45-second fake clip gives 45 frames in 3 calls of 15; mouth lines send 6 frames a
        second plus 3; a profile with no vision model finishes with the `eyes: none` mark and
        the plain code checks still run.

Free: the real engine talks to the fake KIE and the fake writer on this computer, and to fake
FFmpeg/ffprobe tools the test writes beside its scratch files. Nothing is spent.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u16.py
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
import json
import sys
import time
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
sys.path[:0] = [str(CORE)]
sys.path.insert(0, str(SKILL.parent / "shared-utils"))

from engine import eyes, ledger                                           # noqa: E402
from engine.testing.fake_kie import FakeKie                               # noqa: E402
from engine.testing.fake_writer import FakeWriter                         # noqa: E402

GOOD_LOOK = json.dumps({"people": "yes", "place": "yes", "broken": "no"})
BAD_PEOPLE = json.dumps({"people": "no", "place": "yes", "broken": "no"})
BAD_BROKEN = json.dumps({"people": "yes", "place": "yes", "broken": "yes"})
GOOD_MOUTH = json.dumps({"moving": "yes", "still": "yes"})
BAD_STILL = json.dumps({"moving": "yes", "still": "no"})
BAD_MOVING = json.dumps({"moving": "no", "still": "yes"})
GOOD_MEDIA = {"duration": 5.0, "width": 512, "height": 288, "audio": True}

FAKE_FFPROBE = r'''
import json, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
with open(here / "ffprobe.log", "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
target = args[-1]
side = Path(target + ".json")
doc = json.loads(side.read_text()) if side.exists() else {}
if doc.get("unreadable"):
    print("Invalid data found", file=sys.stderr)
    sys.exit(1)
streams = [{"codec_type": "video", "width": doc.get("width", 512),
            "height": doc.get("height", 288)}]
if doc.get("audio", True):
    streams.append({"codec_type": "audio"})
print(json.dumps({"format": {"duration": str(doc.get("duration", 5.0))}, "streams": streams}))
'''

FAKE_FFMPEG = r'''
import json, re, sys
from pathlib import Path
here = Path(__file__).parent
args = sys.argv[1:]
with open(here / "ffmpeg.log", "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
if "-f" in args and args[args.index("-f") + 1] in ("rawvideo", "s16le"):
    target = args[args.index("-i") + 1]
    side = Path(target + ".json")
    doc = json.loads(side.read_text()) if side.exists() else {}
    if args[args.index("-f") + 1] == "rawvideo":
        sys.stdout.buffer.write((b"\x00" * 128) if doc.get("black") else (b"\x80" * 128))
    else:
        sample = (0).to_bytes(2, "little", signed=True) if doc.get("silent") else (
            (1000).to_bytes(2, "little", signed=True))
        sys.stdout.buffer.write(sample * 2000)
    sys.exit(0)
n = int(args[args.index("-frames:v") + 1])
text = " ".join(args)
hit = re.search(r"fps=([0-9.]+)", text)
fps = float(hit.group(1)) if hit else 1.0
target = args[args.index("-i") + 1]
side = Path(target + ".json")
doc = json.loads(side.read_text()) if side.exists() else {}
if "-t" in args:
    count = int(round(float(args[args.index("-t") + 1]) * fps))
elif "duration" in doc:
    count = int(round(float(doc["duration"]) * fps))
else:
    count = n
count = min(n, count)
pattern = Path(args[-1])
pattern.parent.mkdir(parents=True, exist_ok=True)
for i in range(1, count + 1):
    pattern.parent.joinpath(pattern.name.replace("%04d", "%04d" % i)).write_bytes(
        b"\x89PNG fake frame %d" % i)
'''


class Tools:
    """Fake FFmpeg and ffprobe beside the test's own scratch files."""

    def __init__(self, tmp_path, monkeypatch):
        self.dir = tmp_path / "tools"
        self.dir.mkdir()
        self.ffmpeg = self.dir / "fake_ffmpeg.py"
        self.ffprobe = self.dir / "fake_ffprobe.py"
        self.ffmpeg.write_text(FAKE_FFMPEG, encoding="utf-8")
        self.ffprobe.write_text(FAKE_FFPROBE, encoding="utf-8")
        monkeypatch.setattr(eyes, "FFMPEG", [sys.executable, str(self.ffmpeg)])
        monkeypatch.setattr(eyes, "FFPROBE", [sys.executable, str(self.ffprobe)])

    def calls(self, name):
        path = self.dir / (name + ".log")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def tools(tmp_path, monkeypatch):
    return Tools(tmp_path, monkeypatch)


def vision(writer, model="fake-checker", **more):
    return dict({"url": writer.url + "/v1", "model": model,
                 "modalities": ["text", "vision"]}, **more)


def picture(name, note="a picture", **more):
    base = {"id": name, "kind": "picture", "note": note, "waits_for": [],
            "request": {"model": "fake/picture", "input": {"prompt": "[%s]" % name}}}
    base.update(more)
    return base


def clip(name, note="a clip", lines=None, **more):
    base = {"id": name, "kind": "clip", "note": note, "waits_for": [],
            "request": {"model": "fake/clip", "input": {"prompt": "[%s]" % name}}}
    if lines is not None:
        base["lines"] = lines
    base.update(more)
    return base


def look(target, **more):
    base = {"id": "check-" + target, "kind": "check", "note": "A look at: " + target,
            "waits_for": [target], "checks": target, "counted": True}
    base.update(more)
    return base


def join(*targets):
    return {"id": "join", "kind": "join", "counted": False, "note": "The finished video",
            "waits_for": list(targets)}


def ended(name):
    """A worker part that fails the test instead of hanging when a run never ends."""
    until = time.monotonic() + 45

    def guard(run):
        assert time.monotonic() < until, "the run never ended"
        return False
    return guard


class Run:
    """A fake run on the real ledger, with a sender, a one-step ladder and a join lander."""

    def __init__(self, tmp_path, monkeypatch, items, order=None, kie=None, writer=None,
                 sidecars=None, ladder_on=False):
        self.patch, self.kie, self.writer = monkeypatch, kie, writer
        self.sidecars, self.ladder_on = sidecars or {}, ladder_on
        self.folder = (tmp_path / "run").resolve()
        monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
        if order is None:
            order = {"vision": vision(writer)} if writer is not None else {}
        order = dict(order)
        self.run = ledger.start(self.folder, order, items, time.time)

    def sender(self, run):
        """Every ready clip or picture goes to the fake KIE; a landed job gets its file here."""
        kie, busy = self.kie, False
        for name, item in list(run.items.items()):
            if item["kind"] not in ("picture", "clip"):
                continue
            if item["status"] == "ready" and item.get("request"):
                busy = True
                def post(one=name):
                    got = kie._create({"model": "fake/m",
                                       "input": {"prompt": "[%s]" % one}})
                    return got["data"]["taskId"]
                run.send(name, post)
            elif item["status"] == "sent":
                busy = True
                job = item["jobs"][-1]
                if kie._info(job["task_id"])["data"].get("state") == "success":
                    file = run.folder / "made" / name / (job["task_id"] + "_0.bin")
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_bytes(kie.jobs[job["task_id"]]["data"])
                    facts = dict(GOOD_MEDIA, **(self.sidecars.get(name) or {}))
                    Path(str(file) + ".json").write_text(json.dumps(facts), encoding="utf-8")
                    run.land(name, file=str(file), cost=1.0)
            elif item["status"] == "sending":
                busy = True
        return busy

    def ladder(self, run):
        """One ladder step: a clip whose look failed is sent again."""
        if not self.ladder_on:
            return False
        for name, item in list(run.items.items()):
            if item["kind"] == "clip" and item["status"] == "retry" and item.get("look"):
                run.move(name, "ready")
        return False

    @staticmethod
    def ender(run):
        for name, item in list(run.items.items()):
            if item["kind"] == "join" and item["status"] == "ready":
                run.land(name)
        return False

    def engine(self, *more):
        parts = [eyes.work, self.sender, self.ladder, self.ender, ended("run")] + list(more)
        self.patch.setattr(ledger, "_workers", lambda: parts)
        told = ledger.engine(time.time, lambda s: time.sleep(0.004))
        assert told is not None and "error" not in told.get(str(self.folder), {}), told
        return ledger.Ledger(self.folder, time.time)


def lines_of(run):
    return [json.loads(x) for x in
            (run.folder / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if x]


def state_of(run):
    return json.loads((run.folder / "STATE.json").read_text(encoding="utf-8"))


def item_on_screen(run, name):
    return next(i for i in state_of(run)["items"] if i["id"] == name)


def calls_with(writer, marker):
    """Every writer call whose whole request holds this text."""
    return [c for c in writer.calls if marker in json.dumps(c["body"])]


def images_in(call):
    parts = call["body"]["messages"][-1]["content"]
    return [p for p in parts if p.get("type") == "image_url"]


# ── R-QC-1: planted bad items are flagged; checks start before the last lands ─

def test_r_qc_1_planted_bad_items_are_flagged(tmp_path, monkeypatch, tools):
    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("LOOK: place-01", text=BAD_PEOPLE)
        writer.on("LOOK: clip-02", text=BAD_BROKEN)
        writer.on("LOOK: ", text=GOOD_LOOK)
        run = Run(tmp_path, monkeypatch, [
            picture("face-01"), look("face-01"),
            picture("place-01"), look("place-01"),
            clip("clip-01"), look("clip-01"),
            clip("clip-02"), look("clip-02"),
            join("face-01", "place-01", "clip-01", "clip-02")],
            kie=kie, writer=writer)
        end = run.engine()

        assert end.items["face-01"]["status"] == "done"
        assert end.items["clip-01"]["status"] == "done"
        assert end.items["place-01"]["status"] == "retry"
        assert end.items["clip-02"]["status"] == "retry"
        assert "look failed: people" in end.items["place-01"]["error"]
        assert "look failed: broken" in end.items["clip-02"]["error"]
        flagged = [l for l in lines_of(run) if l.get("item") == "place-01"]
        assert [l["to"] for l in flagged if l["event"] == "move"][-2:] == [
            "check_failed", "retry"]
        assert end.items["check-place-01"]["status"] == "retry"
        assert end.items["check-clip-02"]["status"] == "retry"
        # each one was looked at once, by the vision model
        assert len(calls_with(writer, "LOOK: place-01")) == 1
        assert len(calls_with(writer, "LOOK: clip-02")) == 1
        assert {c["model"] for c in writer.calls} == {"fake-checker"}
        # a picture look is the picture itself, one call; a clip look sends its frames
        face = calls_with(writer, "LOOK: face-01")[0]
        assert len(images_in(face)) == 1
        assert "The picture itself" in json.dumps(face["body"])
        good_clip = calls_with(writer, "LOOK: clip-01")[0]
        assert len(images_in(good_clip)) == 5                 # 5 s clip: one frame a second
        assert end.items["join"]["status"] == "todo"          # not every piece passed yet


def test_r_qc_1_checks_start_before_the_last_item_lands(tmp_path, monkeypatch, tools):
    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("LOOK: ", text=GOOD_LOOK)
        run = Run(tmp_path, monkeypatch, [
            clip("clip-01"), look("clip-01"),
            clip("clip-02"), look("clip-02"),
            join("clip-01", "clip-02")], kie=kie, writer=writer)
        kie.on("clip-02", seconds=1.2)
        end = run.engine()
        assert end.finished()
        told = lines_of(run)
        done_at = next(l["at"] for l in told
                       if l.get("item") == "check-clip-01" and l.get("to") == "done")
        landed_at = next(l["at"] for l in told
                         if l.get("item") == "clip-02" and l.get("to") == "landed")
        looked_at = min(c["at"] for c in calls_with(writer, "LOOK: clip-01"))
        assert looked_at < landed_at and done_at < landed_at


def test_r_qc_1_the_vision_model_never_wrote_the_prompt(tmp_path, monkeypatch, tools):
    book = eyes.catalog()
    build = book["recommended"]["build"]
    assert eyes.pick()["id"] == build                  # ai_models.json line 26, "vision"
    assert eyes.pick(writer=build)["id"] == "ollama/minimax-m3"
    assert eyes.pick(writer="ollama/minimax-m3")["id"] == build
    assert eyes.pick(models=[{"id": "text-only", "modalities": ["text"]}]) is None
    assert eyes.pick(models=[{"id": build, "modalities": ["text", "vision"]}],
                     writer=build) is None

    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("LOOK: ", text=GOOD_LOOK)
        models = [{"id": "writer-vision", "modalities": ["text", "vision"],
                   "url": writer.url + "/v1"},
                  {"id": "checker-vision", "modalities": ["text", "vision"],
                   "url": writer.url + "/v1"}]
        run = Run(tmp_path / "one", monkeypatch, [
            picture("face-01", wrote_by="writer-vision"), look("face-01")],
            order={"vision": {"models": models, "writer": "writer-vision"}},
            kie=kie, writer=writer)
        end = run.engine()
        assert end.finished()
        assert {c["model"] for c in writer.calls} == {"checker-vision"}
        marks = [l for l in lines_of(run) if l["event"] == "eyes"]
        assert marks and marks[-1]["eyes"] == "checker-vision"

        # the only vision model wrote the prompt: it may not judge its own picture
        before = len(writer.calls)
        run = Run(tmp_path / "two", monkeypatch, [
            picture("face-01", wrote_by="writer-vision"), look("face-01")],
            order={"vision": vision(writer, model="writer-vision")},
            kie=kie, writer=writer)
        end = run.engine()
        assert end.finished() and len(writer.calls) == before          # nobody was asked
        assert "same model" in json.dumps(end.items["check-face-01"]["look"])
        marks = [l for l in lines_of(run) if l["event"] == "eyes"]
        assert marks[-1]["eyes"] == "none"


# ── R-QC-2: what a failed check does ────────────────────────────────────────

def test_r_qc_2_a_clip_that_fails_four_times_and_passes_on_the_fifth(tmp_path, monkeypatch,
                                                                   tools):
    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("LOOK: clip-01", text=BAD_BROKEN, times=4)
        writer.on("LOOK: ", text=GOOD_LOOK)
        run = Run(tmp_path, monkeypatch, [
            clip("clip-01"), look("clip-01"), join("clip-01")],
            kie=kie, writer=writer, ladder_on=True)
        end = run.engine()

        assert end.finished()
        assert state_of(run)["next"] == "Everything is done. Your video is ready."
        item = end.items["clip-01"]
        assert item["status"] == "done" and item["tries"] == 4
        assert len(item["jobs"]) == 5
        landed = [l for l in lines_of(run) if l.get("item") == "clip-01"
                  and l.get("to") == "landed"]
        assert len(landed) == 5
        retries = [l for l in lines_of(run) if l.get("item") == "clip-01"
                   and l.get("to") == "retry"]
        assert len(retries) == 4 and all(l["error"] == "look failed: broken" for l in retries)
        assert len(calls_with(writer, "LOOK: clip-01")) == 5
        assert item["jobs"][-1]["task_id"] in item["file"]        # the fifth take is the one
        assert end.items["join"]["status"] == "done"


MOUTH_LINES = [{"name": "person 1", "start_s": 0.0, "end_s": 2.0},
               {"name": "person 2", "start_s": 2.5, "end_s": 4.5}]


def test_r_qc_2_a_planted_bad_mouth_line_makes_one_repair_and_no_ladder_step(
        tmp_path, monkeypatch, tools):
    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("MOUTH: clip-01 line 1", text=BAD_STILL)
        writer.on("LOOK: ", text=GOOD_LOOK)
        writer.on("MOUTH: ", text=GOOD_MOUTH)
        run = Run(tmp_path, monkeypatch, [
            clip("clip-01", lines=MOUTH_LINES), look("clip-01")],
            kie=kie, writer=writer)
        end = run.engine()

        repairs = [i for i in end.items.values() if i["kind"] == "repair"]
        assert len(repairs) == 1
        repair = repairs[0]
        assert repair["id"] == "repair-clip-01-01" and repair["waits_for"] == ["clip-01"]
        assert repair["mouth_line"]["name"] == "person 1"
        assert [l for l in lines_of(run) if l["event"] == "add"][0]["items"][0]["id"] == repair["id"]
        # no ladder step: the piece itself passed people, place and not-broken
        assert end.items["clip-01"]["status"] == "done"
        assert end.items["clip-01"]["tries"] == 0
        assert not [l for l in lines_of(run) if l.get("item") == "clip-01"
                    and l.get("to") in ("check_failed", "retry")]
        assert end.items["check-clip-01"]["status"] == "done"

        # R-LIP-2: 6 frames a second of the line plus 3 from the half second after it
        one = calls_with(writer, "MOUTH: clip-01 line 1")
        two = calls_with(writer, "MOUTH: clip-01 line 2")
        assert len(one) == 1 and len(images_in(one[0])) == 15         # 2.0 s: 12 + 3
        assert len(two) == 1 and len(images_in(two[0])) == 15         # 2.0 s: 12 + 3
        assert "mouth of person 1" in json.dumps(one[0]["body"])
        mouth_runs = [a for a in tools.calls("ffmpeg")
                      if "fps=6,scale=512:-2" in " ".join(a)]
        assert len(mouth_runs) == 2
        first = mouth_runs[0]
        assert first[first.index("-ss") + 1] == "0"
        assert first[first.index("-t") + 1] == "2.5"
        assert first[first.index("-frames:v") + 1] == "15"


@pytest.mark.parametrize("answer", [BAD_STILL, BAD_MOVING])
def test_r_lip_2_one_no_fails_the_line(answer):
    assert eyes._verdict_mouth(GOOD_MOUTH)["pass"] is True
    assert eyes._verdict_mouth(answer)["pass"] is False
    assert eyes._verdict_mouth("not json") is None


# ── R-QC-3: a check is a look, not a wall ───────────────────────────────────

HOOK = "girl come back home"


def sheet(words_by_section, hook_times, hook=HOOK):
    rows = []
    for delivery, count in words_by_section:
        rows.append({"tag": "Verse" if delivery == "sung" else "Spoken", "delivery": delivery,
                     "lines": [" ".join(["w"] * count)]})
    rows += [{"tag": "Hook", "delivery": "sung", "lines": [hook]}] * hook_times
    return rows


GOOD_SHEET = sheet([("sung", 6), ("spoken", 12), ("sung", 12)], 3)


@pytest.mark.parametrize("sections,hook,gates", [
    (GOOD_SHEET, HOOK, set()),                                     # no gate fires
    (sheet([("spoken", 100)], 0), HOOK,
     {"word_budget", "spoken_share", "hook_count"}),               # three old gates at once
    (sheet([("sung", 78), ("spoken", 40)], 3), HOOK, {"word_budget"}),
    (sheet([("sung", 8), ("spoken", 12)], 3), HOOK, {"spoken_share"}),
    (GOOD_SHEET, "some other hook line", {"hook_count"}),
])
def test_r_qc_3_an_old_gate_firing_adds_a_note_and_the_run_continues(
        tmp_path, monkeypatch, sections, hook, gates):
    monkeypatch.setenv("OPENCLAW_HOME", str(tmp_path / "openclaw"))
    folder = tmp_path / "run"
    run = ledger.start(folder, {"length_s": 60}, [
        {"id": "lyrics-01", "kind": "text", "note": "The song words", "waits_for": [],
         "sections": sections, "hook": hook, "length_s": 60},
        {"id": "check-lyrics-01", "kind": "check", "counted": False, "note": "A look at words",
         "waits_for": ["lyrics-01"], "checks": "lyrics-01"}], time.time)
    run.move("lyrics-01", "writing")
    run.land("lyrics-01")
    run.beat([eyes.work])

    notes = item_on_screen(run, "lyrics-01").get("operator_notes")
    assert notes is not None
    assert {n["gate"] for n in notes} == gates                      # only the fired gates
    if gates:
        assert all(n["note"] for n in notes)
        assert any(l["event"] == "note" and l.get("operator_notes") == notes
                   for l in lines_of(run))
    assert run.items["lyrics-01"]["status"] == "landed"             # never failed by a note
    assert not run.items["lyrics-01"].get("error")

    # the run carries on: its check lands and the words item finishes
    run.land("check-lyrics-01")
    run.beat([eyes.work])
    assert run.items["check-lyrics-01"]["status"] == "done"
    run.beat([eyes.work])
    assert run.items["lyrics-01"]["status"] == "done"


# ── R-QC-4: the eyes ────────────────────────────────────────────────────────

def test_r_qc_4_a_45_second_clip_gives_45_frames_in_3_calls_of_15(tmp_path, monkeypatch,
                                                                 tools):
    with FakeKie() as kie, FakeWriter() as writer:
        writer.on("LOOK: ", text=GOOD_LOOK)
        run = Run(tmp_path / "long", monkeypatch, [
            clip("clip-01"), look("clip-01")],
            kie=kie, writer=writer, sidecars={"clip-01": {"duration": 45.0}})
        end = run.engine()
        assert end.finished()
        calls = calls_with(writer, "LOOK: clip-01")
        assert len(calls) == 3
        assert [len(images_in(c)) for c in calls] == [15, 15, 15]
        assert sum(len(images_in(c)) for c in calls) == 45
        frame_runs = [a for a in tools.calls("ffmpeg")
                      if "fps=1,scale=512:-2" in " ".join(a)]
        assert len(frame_runs) == 1
        args = frame_runs[0]
        assert args[args.index("-frames:v") + 1] == "45"
        assert args[-1].endswith("frame-%04d.png")
        assert len(list((run.folder / "looks" / "clip-01" / "frames").glob("frame-*.png"))) == 45

        # a 60-second clip is capped at 45 frames; a model that takes 10 gets calls of 10
        run = Run(tmp_path / "cap", monkeypatch, [
            clip("clip-01"), look("clip-01")],
            kie=kie, writer=writer, sidecars={"clip-01": {"duration": 60.0}})
        assert run.engine().finished()
        assert [len(images_in(c)) for c in calls_with(writer, "LOOK: clip-01")][-3:] == [15] * 3
        assert len(calls_with(writer, "LOOK: clip-01")) == 6          # 3 before, 3 now

        run = Run(tmp_path / "small", monkeypatch, [
            clip("clip-01"), look("clip-01")],
            order={"vision": vision(writer, max_frames=10)},
            kie=kie, writer=writer, sidecars={"clip-01": {"duration": 45.0}})
        assert run.engine().finished()
        assert [len(images_in(c)) for c in calls_with(writer, "LOOK: clip-01")][-5:] == [
            10, 10, 10, 10, 5]


def test_r_qc_4_no_vision_model_marks_eyes_none_and_code_checks_still_run(
        tmp_path, monkeypatch, tools):
    with FakeKie() as kie, FakeWriter() as writer:
        order = {"vision": {"url": "http://127.0.0.1:9/v1",
                            "models": [{"id": "text-only", "modalities": ["text"]}]}}
        run = Run(tmp_path / "good", monkeypatch, [
            picture("face-01"), look("face-01"),
            clip("clip-01", length_s=5.0), look("clip-01"),
            join("face-01", "clip-01")], order=order, kie=kie, writer=writer)
        end = run.engine()
        assert end.finished()
        assert writer.calls == []                                    # no vision call was made
        marks = [l for l in lines_of(run) if l["event"] == "eyes"]
        assert len(marks) == 1 and marks[0]["eyes"] == "none"
        assert "no vision model" in marks[0]["why"]
        assert end.items["check-face-01"]["look"]["eyes"] == "none"
        assert end.items["check-clip-01"]["look"]["eyes"] == "none"
        assert end.items["check-clip-01"]["look"]["failed"] == []
        probed = len(tools.calls("ffprobe"))
        assert probed >= 2                                            # both files were measured
        used = [" ".join(a) for a in tools.calls("ffmpeg")]
        assert sum("rawvideo" in u for u in used) == 2                # picture and clip not black
        assert sum("s16le" in u for u in used) == 1                   # clip not silent
        assert end.items["check-clip-01"]["look"]["measured"]["duration"] == 5.0


@pytest.mark.parametrize("plant,failed", [
    ({"black": True}, "black"),
    ({"silent": True}, "silent"),
    ({"duration": 1.0}, "length"),
    ({"size_bytes": 999}, "size"),
])
def test_r_qc_4_the_code_checks_can_fail(tmp_path, monkeypatch, tools, plant, failed):
    with FakeKie() as kie, FakeWriter() as writer:
        bad = dict(GOOD_MEDIA)
        bad.update({k: v for k, v in plant.items() if k != "size_bytes"})
        bad_clip = clip("clip-01", length_s=5.0, **{
            k: v for k, v in plant.items() if k == "size_bytes"})
        run = Run(tmp_path, monkeypatch, [
            picture("face-01"), look("face-01"),
            bad_clip, look("clip-01"),
            clip("clip-02", length_s=5.0), look("clip-02")],
            order={}, kie=kie, writer=writer, sidecars={"clip-01": bad})
        end = run.engine()
        assert end.items["face-01"]["status"] == "done"               # the rest carries on
        assert end.items["clip-02"]["status"] == "done"
        assert end.items["clip-01"]["status"] == "retry"
        assert end.items["clip-01"]["error"] == "look failed: " + failed
        assert end.items["clip-01"]["look"]["failed"] == [failed]
        assert end.items["check-clip-01"]["look"]["eyes"] == "none"


def test_r_qc_4_cost_is_counted_when_the_road_reports_it(tmp_path, monkeypatch, tools):
    class CostWriter(FakeWriter):
        def answer(self, method, path, raw):
            status, body = super().answer(method, path, raw)
            if isinstance(body, dict) and "choices" in body:
                body["usage"] = {"cost": 0.25}
            return status, body

    assert eyes._cost({"usage": {"cost": 0.5}}) == 0.5
    assert eyes._cost({"cost": 2}) == 2.0
    assert eyes._cost({}) is None and eyes._cost("x") is None

    with FakeKie() as kie, CostWriter() as writer:
        writer.on("LOOK: ", text=GOOD_LOOK)
        run = Run(tmp_path / "paid", monkeypatch, [
            picture("face-01"), look("face-01"),
            clip("clip-01"), look("clip-01")],
            kie=kie, writer=writer, sidecars={"clip-01": {"duration": 45.0}})
        end = run.engine()
        assert end.finished()
        assert end.items["check-face-01"]["cost"] == pytest.approx(0.25)   # one call
        assert end.items["check-clip-01"]["cost"] == pytest.approx(0.75)   # three calls
        assert end.items["check-clip-01"]["look"]["calls"] == 3


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
