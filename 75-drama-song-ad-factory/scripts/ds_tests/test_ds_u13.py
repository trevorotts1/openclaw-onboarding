#!/usr/bin/env python3
"""U13: the make-it-another-way ladder and the slow-job twin (scripts/core/engine/ladder.py).

R-KIE-6  a job that fails is made another way, one ladder per kind: clip, picture, song or
         score, voice line, lip-sync repair. A clip that fails steps 1 to 4 and passes at
         step 5 after the client's Yes is in the final video and the ledger shows the road it
         took; a clip that fails every step starts again after 15 minutes on the fake clock; a
         picture that fails steps 1 and 2 lands at step 3 on the other maker.
R-KIE-7  a job that is too slow gets a twin: a picture never landing gets one and the run goes
         on; a clip with twins off never gets a twin; two jobs that never land go to the ladder;
         a twin that would pass the spending limit raises a money question and is not sent.
R-ENG-2  nothing is dropped and nothing ships half-done: one fake clip fails 10 times, then
         succeeds; the final video has every piece, and no delivery message went out before
         that piece landed.

Free: the real engine (ledger, sender, ladder, decisions) talks to the fake KIE on this
computer; the writing model is a fake writer part and FFmpeg is never called. The clock is a
fake one that stands still while a call is open. Nothing is spent.

Run: python3 -m pytest 75-drama-song-ad-factory/scripts/ds_tests/test_ds_u13.py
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
import copy
import json
import re
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

SKILL = Path(__file__).resolve().parents[2]
CORE = SKILL / "scripts" / "core"
SKILL_74 = SKILL.parent / "74-kie-live-adapter" / "scripts" / "kie_live_adapter.py"
sys.path[:0] = [str(CORE), str(SKILL.parent / "shared-utils")]

from engine import decisions, ladder, ledger, sender                 # noqa: E402
from engine.testing.fake_kie import FakeClock, FakeKie               # noqa: E402

pytestmark = pytest.mark.skipif(not SKILL_74.is_file(), reason="Skill 74 is not beside this copy")
MINUTE = 60
BEST = "happywan/video"
OTHER = "minimax-h3/reference-to-video"
PRIME = "happywan/video-prime"
NANO = "nano-banana-3"
GPT = "gpt-image-2-6/sunburst-text-to-image"


def _step5_card_words():
    """The step-5 card words from their place now: references/client-messages.json."""
    doc = json.loads((SKILL / "references" / "client-messages.json").read_text(encoding="utf-8"))
    entry = doc["messages"]["ladder-lower-cost"]
    return [entry[part] for part in ("what_went_wrong", "what_to_do", "getting_back_on_track")]
WRITER_ROAD = {"url": "http://127.0.0.1:9/v1", "model": "writer-a",
               "writer_models": ["writer-a", "writer-b"], "checker": "checker-x"}


class Clock(FakeClock):
    """Fake time. It moves only when the engine sleeps and every sender or ladder thread is
    over or itself waiting for time to move."""

    BUSY = ("kie-sender", "ladder-twin")

    def __init__(self):
        super().__init__()
        self.start, self.turn, self.wakes = self.now, threading.Condition(), []

    def nap(self, seconds):                        # a thread waits on the fake clock
        with self.turn:
            until = self.now + seconds
            self.wakes.append(until)
            self.turn.notify_all()
            assert self.turn.wait_for(lambda: self.now >= until, timeout=120), "nap never woke"

    def sleep(self, seconds):                      # ledger.engine rests
        patience = time.monotonic() + 120
        while True:
            with self.turn:
                active = sum(t.name in self.BUSY for t in threading.enumerate())
                if active <= len(self.wakes):
                    self.now = round(self.now + seconds, 6)
                    self.wakes = [w for w in self.wakes if w > self.now]
                    self.turn.notify_all()
                    return
            assert time.monotonic() < patience, "a call never came back"
            time.sleep(0.0002)


class Studio:
    """One run on the real engine with the ladder, the sender, a fake writer part, a check
    lander, a join lander, a scripted client and a fake KIE on this computer."""

    def __init__(self, folder, monkeypatch, seconds=2.0, max_fake_s=4000):
        self.patch, self.clock, self.rewrites, self.deliveries = monkeypatch, Clock(), [], []
        self.deadline, self.max_fake_s = time.monotonic() + 180, max_fake_s
        self.words = None                              # what the pretend writer makes of a clip prompt
        self.kie = FakeKie(self.clock.time, seconds=seconds)
        (folder / "data").mkdir()
        for name, value in {
                "OPENCLAW_HOME": folder / "openclaw", "OPENCLAW_DATA_ROOT": folder / "data",
                "DSAF_GOVERNOR_DIR": folder / "counter", "KIE_LIVE_CACHE_DIR": folder / "cache",
                "KIE_API_KEY": "not-a-real-key", "KIE_LIVE_ADAPTER_MODE": "active",
                "KIE_LIVE_API_BASE": self.kie.url, "KIE_LIVE_UPLOAD_BASE": self.kie.url,
                "KIE_LIVE_MIN_SPACING": "0", "KIE_PROMPT_POLICY_TEST_OFF": "1"}.items():
            monkeypatch.setenv(name, str(value))
        monkeypatch.setattr(ladder, "SLEEP", self.clock.nap)
        monkeypatch.setattr(ledger, "BEAT_S", 1.0)
        self.folder = (folder / "openclaw" / "drama-runs" / "run").resolve()

    def plan(self, order, items):
        run = ledger.start(self.folder, order, items, self.clock.time)
        self.clock.start = self.clock.now
        return run

    def engine(self, script=None):
        door = sender.Sender(sleep=self.clock.nap)
        parts = [ladder.work, door.work,
                 lambda run: write_rewrites(run, self.rewrites, self.words),
                 land_checks,
                 lambda run: land_join(run, self.deliveries),
                 lambda run: answer_script(run, script),
                 lambda run: guard(run, self)]
        self.patch.setattr(ledger, "_workers", lambda: parts)
        told = ledger.engine(self.clock.time, self.clock.sleep)
        assert told is not None and "error" not in told.get(str(self.folder), {}), told
        return ledger.Ledger(self.folder, self.clock.time)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    made = []

    def build(**how):
        folder = tmp_path / ("studio-%d" % len(made))
        folder.mkdir()
        made.append(Studio(folder, monkeypatch, **how))
        return made[-1]

    yield build
    for one in made:
        one.kie.close()


# ── the test's own parts ────────────────────────────────────────────────────

def write_rewrites(run, log, words=None):
    """A pretend writer pool: a different writer answers every rewrite text item."""
    did = False
    for name, item in list(run.items.items()):
        if item["kind"] != "text" or not item.get("rewrite_for") or item["status"] != "todo":
            continue
        run.move(name, "writing")
        target = run.items.get(item["rewrite_for"]) or {}
        model = item.get("model") or "writer-b"
        if target.get("kind") == "sound":
            text = json.dumps({"style": "new style from " + model,
                               "negative_tags": "new tags from " + model})
        elif words:
            text = words
        else:
            text = "REWRITTEN %s [%s] %s (failure: %s)" % (
                model, target.get("id"), target.get("note") or "",
                item.get("failure_note") or "")
        path = run.folder / "words" / (name + ".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        ledger._replace(path, text)
        run.land(name, file=str(path), writer_model=model)
        log.append({"item": item["rewrite_for"], "id": name, "writer_model": model,
                    "avoid": item.get("avoid_writer"), "brief": item.get("brief") or ""})
        did = True
    return did


def land_checks(run):
    """A free look passes as soon as the picture or clip it checks has landed."""
    did = False
    for name, item in list(run.items.items()):
        if item["kind"] == "check" and item["status"] == "ready":
            target = run.items.get(item.get("checks"))
            if target is not None and target["status"] in ("landed", "checked", "done"):
                run.land(name)
                did = True
    return did


def land_join(run, deliveries):
    """The join lands when every piece it waits for is done; that landing is the delivery."""
    did = False
    for name, item in list(run.items.items()):
        if item["kind"] == "join" and item["status"] == "ready":
            run.land(name, file=str(run.folder / "final.mp4"))
            deliveries.append({"at": run.clock(), "waits_for": list(item.get("waits_for") or ()),
                               "files": {w: (run.items.get(w) or {}).get("file")
                                         for w in item.get("waits_for") or ()}})
            did = True
    return did


def answer_script(run, script):
    """A scripted client: answers the named decisions through the real answer door, then puts
    the first answer into the ledger as decisions.work does."""
    did, script = False, script or {}
    for did_ in list(run.decisions):
        rec = run.decisions.get(did_) or {}
        if rec.get("status") != "open":
            continue
        answer = script.get(did_) if isinstance(script, dict) else script(rec)
        if isinstance(answer, dict):
            if run.clock() < float(rec.get("opened_at") or 0) + float(answer.get("after_s") or 0):
                answer = None
            else:
                answer = answer.get("answer")
        if answer is not None and decisions.answer(run.folder, did_, answer, "question box", clock=run.clock).get("saved"):
            did = True
    for did_ in list(run.decisions):
        rec = run.decisions.get(did_) or {}
        if rec.get("status") != "open":
            continue
        fresh = decisions.read(run.folder, did_)
        if fresh and fresh.get("status") == "answered":
            run.decision(did_, status="answered", answer=fresh.get("answer"),
                         answered_by=fresh.get("answered_by"),
                         answered_at=fresh.get("answered_at"))
            did = True
    return did


def guard(run, studio):
    assert time.monotonic() < studio.deadline, "the run never ended"
    assert studio.clock.now - studio.clock.start < studio.max_fake_s, "the fake clock ran away"
    return False


# ── item builders ───────────────────────────────────────────────────────────

PICTURES = [
    {"id": "face-01", "kind": "face", "url": "face-url"},
    {"id": "body-01", "kind": "body", "url": "body-url"},
    {"id": "place-01", "kind": "place", "url": "place-url"},
    {"id": "style-01", "kind": "style", "url": "style-url"}]


def clip(name="clip-01", model=BEST, duration=30, gaps=(15.0,), **more):
    base = {"id": name, "kind": "clip", "counted": True, "note": "Video piece " + name,
            "waits_for": [], "wrote_by": "writer-a", "duration_s": duration,
            "gaps": list(gaps), "reference_pictures": copy.deepcopy(PICTURES),
            "request": {"model": model, "input": {
                "prompt": "[%s] a woman sings at a window" % name,
                "duration": int(duration), "resolution": "720P",
                "reference_image_urls": [p["url"] for p in PICTURES]}}}
    base.update(more)
    return base


def picture(name="face-01", model=GPT, prompt=None, **more):
    base = {"id": name, "kind": "picture", "counted": True, "note": "The face of person 1",
            "waits_for": [], "wrote_by": "writer-a",
            "request": {"model": model, "input": {
                "prompt": prompt or "[%s] a face looking at the camera" % name,
                "resolution": "1K"}}}
    base.update(more)
    return base


def check(target):
    return {"id": "check-" + target, "kind": "check", "counted": True,
            "note": "A look at: " + target, "waits_for": [target], "checks": target}


def join(*targets):
    return {"id": "join", "kind": "join", "counted": False, "note": "The finished video",
            "waits_for": list(targets)}


def order(**more):
    base = {"quality": "best", "writer": dict(WRITER_ROAD)}
    base.update(more)
    return base


# ── reading a run back ──────────────────────────────────────────────────────

def lines(run):
    return [json.loads(x) for x in run.path.read_text(encoding="utf-8").splitlines() if x]


def ladder_lines(run, name=None, action=None, step=None):
    return [l for l in lines(run) if l.get("event") == "ladder"
            and (name is None or l.get("item") == name)
            and (action is None or l.get("action") == action)
            and (step is None or l.get("step") == step)]


def decisions_of(run):
    return {l["id"]: l for l in lines(run) if l.get("event") == "decision"}


def landed_at(run, *names):
    out = {}
    for line in lines(run):
        if line.get("event") == "move" and line.get("to") == "landed" and line.get("item") in names:
            out[line["item"]] = line["at"]
    return out


def jobs_with(kie, text):
    """Every accepted fake job whose request holds this text, oldest first."""
    found = [j for j in kie.jobs.values() if text in j["request"]]
    return sorted(found, key=lambda j: j["task_id"])


def roads_taken(kie, text):
    return [j["model"] for j in jobs_with(kie, text)]


def road_problems(kie, text):
    """What is wrong with the road a remade piece took; [] when it went best then the other."""
    models = roads_taken(kie, text)
    bad = []
    if not models:
        return ["nothing was sent"]
    if models[0] != BEST:
        bad.append("first road was %s" % models[0])
    if len(models) < 2 or models[-1] != OTHER:
        bad.append("never moved to %s" % OTHER)
    seen_other = False
    for model in models:
        if model == OTHER:
            seen_other = True
        elif seen_other:
            bad.append("went back to %s" % model)
    return bad


def early_delivery_problems(deliveries, landed):
    """Delivery messages sent while a piece of the plan had not landed yet; [] = none."""
    bad = []
    for d in deliveries:
        for piece in d["waits_for"]:
            if piece not in landed:
                bad.append("%s was never landed" % piece)
            elif d["at"] < landed[piece] - 1e-6:
                bad.append("%s was delivered %.2f s before it landed"
                           % (piece, landed[piece] - d["at"]))
    return bad


def twin_logs(run, name=None):
    return ladder_lines(run, name=name, action="twin")


def twin_problems(jobs, expect=1):
    """How many of these jobs carry the twin mark, against what the rule expects ([] = right)."""
    twins = [j for j in jobs if j.get("twin")]
    return [] if len(twins) == expect else ["%d twins, wanted %d" % (len(twins), expect)]


def drop_problems(logged, jobs):
    """A drop line must name both jobs of the pair, first then twin ([] = right)."""
    if len(logged) != 1:
        return ["%d drop lines" % len(logged)]
    want = [j["task_id"] for j in jobs[:2]]
    return [] if logged[0].get("tasks") == want else ["dropped %r, wanted %r" % (
        logged[0].get("tasks"), want)]


# ── R-KIE-6: a clip fails steps 1 to 4 and passes at step 5 after a Yes ─────

def test_r_kie_6_a_clip_fails_steps_1_to_4_and_passes_at_step_5_after_a_yes(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "%s"' % OTHER, seconds=2)      # the other maker works
    lab.kie.on("[clip-01]", fail=True)                  # the best maker fails every time
    lab.plan(order(), [clip("clip-01"), check("clip-01"),
                       clip("clip-02"), check("clip-02"),
                       join("clip-01", "clip-02")])
    end = lab.engine(script={"ladder5-clip-01": {"answer": "Yes", "after_s": 20}})

    assert end.finished()
    assert all(end.items[n]["status"] == "done" for n in (
        "clip-01", "clip-02", "check-clip-01", "check-clip-02", "join"))
    # the problem card in the three plain parts, answered Yes before the other maker was used
    rec = end.decisions["ladder5-clip-01"]
    assert rec["kind"] == "problem" and rec["status"] == "answered" and rec["answer"] == "Yes"
    assert tuple(rec["parts"]) == tuple(_step5_card_words())
    assert [o["label"] for o in rec["options"]] == ["Yes", "No"] and rec["recommended"] == "Yes"
    card = decisions_of(end)["ladder5-clip-01"]
    assert card["status"] == "answered" and card["answer"] == "Yes"
    assert card["answered_at"] - rec["opened_at"] >= 20
    h3 = [s for s in lab.kie.sends if s["model"] == OTHER]
    assert h3 and min(s["at"] for s in h3) >= card["answered_at"] - 1e-6
    assert not [s for s in lab.kie.sends if s["model"] == OTHER and s["at"] < card["answered_at"] - 1e-6]

    # the ledger shows the road it took: best through 1-4, the other model at 5
    assert ladder_lines(end, "clip-01", "same", 1)
    assert ladder_lines(end, "clip-01", "rewrite", 2)
    assert ladder_lines(end, "clip-01", "smaller_pictures", 3)
    assert ladder_lines(end, "clip-01", "split", 4)
    assert ladder_lines(end, "clip-01", "other_model", 5)[0]["model"] == OTHER
    assert roads_taken(lab.kie, "[clip-01]") == [BEST] * 7 + [OTHER] * 2
    assert road_problems(lab.kie, "[clip-01]") == []
    assert road_problems(lab.kie, "[clip-02]") != []     # the check can fail: clip-02 never moved

    # a different writer rewrote the prompt with the failure note; it reached the request
    rewrite = [r for r in lab.rewrites if r["item"] == "clip-01"][0]
    assert rewrite["writer_model"] == "writer-b" != rewrite["avoid"]
    briefs = " ".join(r["brief"] for r in lab.rewrites if r["item"] == "clip-01")
    assert "failure note" in briefs and "The job did not work" in briefs
    rewritten = [j for j in jobs_with(lab.kie, "REWRITTEN writer-b [clip-01]")]
    assert rewritten and rewritten[0]["model"] == BEST

    # step 3 is a repair for this one piece, not a cap: clip-02 kept its four pictures
    kept = ladder_lines(end, "clip-01", "smaller_pictures", 3)[0]["kept"]
    assert kept == ["face-01", "place-01"]
    clip_two = jobs_with(lab.kie, "[clip-02]")[0]
    assert len(clip_two["input"]["reference_image_urls"]) == 4

    # step 5 made it on the other maker in two 15-second pieces at 768P
    other_jobs = [j for j in jobs_with(lab.kie, "[clip-01]") if j["model"] == OTHER]
    assert sorted(j["input"]["duration"] for j in other_jobs) == [15, 15]
    assert {j["input"]["resolution"] for j in other_jobs} == {"768P"}

    # the ledger shows the road it took on every piece
    assert end.items["clip-01"]["road"] == OTHER and end.items["clip-01-2"]["road"] == OTHER

    # the final video has that piece: both halves, checked, delivered in order
    assert end.items["join"]["waits_for"] == ["clip-01", "clip-01-2", "clip-02"]
    for piece in ("clip-01", "clip-01-2", "clip-02"):
        assert Path(end.items[piece]["file"]).is_file(), piece
    assert len(lab.deliveries) == 1
    assert lab.deliveries[0]["waits_for"] == ["clip-01", "clip-01-2", "clip-02"]
    assert all(Path(f).is_file() for f in lab.deliveries[0]["files"].values())


# ── R-KIE-6: a clip that fails every step starts again after 15 minutes ────

def test_r_kie_6_a_clip_that_fails_every_step_starts_again_after_15_minutes(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "%s"' % OTHER, fail=True, times=2)   # both step-5 pieces fail
    lab.kie.on("[clip-01]", fail=True, times=7)               # all seven best-model jobs fail
    lab.plan(order(), [clip("clip-01"), check("clip-01"), join("clip-01")])
    end = lab.engine(script={"ladder5-clip-01": "Yes"})

    assert end.finished()
    waits = [l for l in lines(end) if l.get("event") == "ladder" and l.get("action") == "wait"]
    restarts = [l for l in lines(end) if l.get("event") == "ladder" and l.get("action") == "restart"]
    assert waits and restarts
    first_wait = min(w["at"] for w in waits)
    restart = restarts[0]
    assert restart["round"] == 1 and restart["step"] == 2
    assert 15 * MINUTE <= restart["at"] - first_wait <= 15 * MINUTE + 5
    assert not [s for s in lab.kie.sends if first_wait < s["at"] < restart["at"]]
    failed_before_wait = [j for j in lab.kie.jobs.values() if j.get("fail")
                          and j["at"] <= first_wait]
    assert len(failed_before_wait) == 9                  # every step of round 0 failed once
    steps = {l["step"] for l in ladder_lines(end, "clip-01") if isinstance(l.get("step"), int)}
    assert {1, 2, 3, 4, 5} <= steps
    again = [r for r in lab.rewrites if r["item"] == "clip-01"]
    assert len(again) == 2 and all(r["writer_model"] == "writer-b" for r in again)
    assert [l for l in ladder_lines(end, "clip-01", "rewrite") if l["at"] >= restart["at"]]

    # the check itself can fail: a restart 100 s after the wait is not 15 minutes
    planted = [dict(restart, at=first_wait + 100)]
    assert not (15 * MINUTE <= planted[0]["at"] - first_wait <= 15 * MINUTE + 5)


# ── R-KIE-6: a picture fails steps 1 and 2 and lands at step 3 on the other maker ──

def test_r_kie_6_a_picture_fails_steps_1_and_2_and_lands_at_step_3_on_the_other_maker(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "%s"' % GPT, fail=True)
    lab.plan(order(), [picture("face-01", GPT), check("face-01"), join("face-01")])
    end = lab.engine()

    assert end.finished()
    item = end.items["face-01"]
    assert item["status"] == "done" and item["request"]["model"] == NANO
    assert roads_taken(lab.kie, "[face-01]") == [GPT] * 4 + [NANO]
    assert ladder_lines(end, "face-01", "same", 1) and len(ladder_lines(end, "face-01", "same", 1)) == 2
    assert ladder_lines(end, "face-01", "rewrite", 2)
    assert ladder_lines(end, "face-01", "other_picture_maker", 3)[0]["model"] == NANO
    assert lab.rewrites and lab.rewrites[0]["writer_model"] == "writer-b"
    assert "REWRITTEN writer-b [face-01]" in item["request"]["input"]["prompt"]
    assert Path(item["file"]).is_file()
    assert end.items["join"]["status"] == "done"
    # the check can fail: the wrong maker in the road list is caught
    wrong = SimpleNamespace(jobs={k: dict(v, model=GPT) for k, v in lab.kie.jobs.items()})
    assert roads_taken(wrong, "[face-01]") != [GPT] * 4 + [NANO]


# ── R-KIE-7: a slow picture gets a twin, and the twin lands ─────────────────

def test_r_kie_7_a_picture_that_never_lands_gets_a_twin_and_the_run_goes_on(studio):
    lab = studio(seconds=2.0)
    lab.kie.on("[face-01]", never=True, times=1)
    lab.plan({"spend_limit_usd": 10.0},
             [picture("face-01", NANO), check("face-01"), join("face-01")])
    end = lab.engine()

    assert end.finished()
    item = end.items["face-01"]
    assert item["status"] == "done" and len(item["jobs"]) == 2
    first, twin = item["jobs"]
    assert first["twin"] is False and twin["twin"] is True
    assert twin["task_id"] in item["file"]
    assert lab.kie.accepted("[face-01]") == 2
    sends = sorted(lab.kie.sends, key=lambda s: s["at"])
    assert 180 <= sends[1]["at"] - sends[0]["at"] <= 183        # 3 minutes, the start value
    logged = twin_logs(end, "face-01")
    assert len(logged) == 1 and logged[0]["slow_after_s"] == 180
    assert any(task == twin["task_id"] for _, task in lab.kie.looks)
    assert twin_problems(item["jobs"]) == []
    planted = [dict(first), dict(twin, twin=False)]             # the check can fail
    assert twin_problems(planted) != []


# ── R-KIE-7: a clip with twins off never gets a twin ────────────────────────

def test_r_kie_7_a_clip_never_gets_a_twin_until_the_usual_time_is_measured(studio):
    off = studio(seconds=2.0)
    off.kie.on("[clip-01]", seconds=400, times=1)        # slow, but twins are off for clips
    off.plan(order(), [clip("clip-01"), check("clip-01"), join("clip-01")])
    end = off.engine()
    assert end.finished()
    assert len(off.kie.sends) == 1 and off.kie.accepted("[clip-01]") == 1
    assert len(end.items["clip-01"]["jobs"]) == 1
    assert twin_problems(end.items["clip-01"]["jobs"], expect=0) == []
    assert twin_problems([{"twin": True}], expect=0) != []      # the check can fail
    assert twin_logs(end) == []
    plain = ledger.Ledger(off.folder, off.clock.time)
    assert ladder.twin_after_s(plain, "clip") is None     # clips are off by default
    assert ladder.twin_after_s(plain, "picture") == 180

    # once a measured usual time is known: slow = 3 x measured, and the clip gets its twin
    measured = studio(seconds=2.0)
    measured.kie.on("[clip-01]", never=True, times=1)
    measured.plan(order(measured_clip_s=10), [clip("clip-01"), check("clip-01"), join("clip-01")])
    run = ledger.Ledger(measured.folder, measured.clock.time)
    assert ladder.twin_after_s(run, "clip") == 30
    end = measured.engine()
    assert end.finished()
    item = end.items["clip-01"]
    assert [j["twin"] for j in item["jobs"]] == [False, True]
    sends = sorted(measured.kie.sends, key=lambda s: s["at"])
    assert 30 <= sends[1]["at"] - sends[0]["at"] <= 33
    assert twin_logs(end, "clip-01")[0]["slow_after_s"] == 30


# ── R-KIE-7: neither of two jobs ever lands, so the item goes to the ladder ─

def test_r_kie_7_two_fakes_that_never_land_send_the_item_to_the_ladder(studio):
    lab = studio(seconds=2.0)
    lab.kie.on("[face-01]", never=True, times=2)         # the first job and its twin never land
    lab.plan({"spend_limit_usd": 10.0},
             [picture("face-01", NANO), check("face-01"), join("face-01")])
    end = lab.engine()

    assert end.finished()
    item = end.items["face-01"]
    assert item["status"] == "done"
    assert lab.kie.accepted("[face-01]") == 3             # first, twin, then the ladder's resend
    dropped = ladder_lines(end, "face-01", "drop_both")
    first, twin = item["jobs"][0], item["jobs"][1]
    assert drop_problems(dropped, item["jobs"]) == []
    assert drop_problems([dict(dropped[0], tasks=[first["task_id"]])], item["jobs"]) != []
    sent_at = first["sent_at"]
    assert 360 <= dropped[0]["at"] - sent_at <= 365      # twice the 3-minute slow limit
    assert ladder_lines(end, "face-01", "same", 1)
    assert item["jobs"][-1]["task_id"] in item["file"] and item["jobs"][-1]["task_id"] not in (
        first["task_id"], twin["task_id"])


# ── R-KIE-7: a twin that would pass the spending limit asks first ───────────

def test_r_kie_7_a_twin_that_would_pass_the_spending_limit_raises_a_money_question(studio):
    lab = studio(seconds=2.0)
    lab.kie.on("[face-01]", seconds=45, times=1)         # first job lands at 45 s; slow is 30 s
    started = lab.plan({"slow_after_s": {"picture": 30}, "spend_limit_usd": 0.51},
                       [{"id": "spent-01", "kind": "text", "counted": False,
                         "note": "already spent", "waits_for": []},
                        picture("face-01", NANO), check("face-01"), join("face-01")])
    started.move("spent-01", "writing")
    started.land("spent-01", cost=100)                   # 100 credits = $0.50 already spent
    end = lab.engine()

    assert end.finished()
    rec = end.decisions["twin-face-01"]
    assert rec["kind"] == "money" and rec["status"] == "open" and rec["recommended"] is None
    assert [o["label"] for o in rec["options"]] == ["Yes", "No"]
    assert "0.02" in rec["ask"]                          # the twin costs $0.02; $0.50 + $0.02 > $0.51
    assert lab.kie.accepted("[face-01]") == 1
    assert len(end.items["face-01"]["jobs"]) == 1 and not twin_logs(end)
    assert end.items["face-01"]["status"] == "done"

    # answered Yes, the same twin is sent; the client's answer is what changed
    yes = studio(seconds=2.0)
    yes.kie.on("[face-01]", seconds=45, times=1)
    started = yes.plan({"slow_after_s": {"picture": 30}, "spend_limit_usd": 0.51},
                       [{"id": "spent-01", "kind": "text", "counted": False,
                         "note": "already spent", "waits_for": []},
                        picture("face-01", NANO), check("face-01"), join("face-01")])
    started.move("spent-01", "writing")
    started.land("spent-01", cost=100)
    end = yes.engine(script={"twin-face-01": "Yes"})
    assert end.finished() and end.decisions["twin-face-01"]["answer"] == "Yes"
    assert [j["twin"] for j in end.items["face-01"]["jobs"]] == [False, True]
    assert yes.kie.accepted("[face-01]") == 2


# ── R-ENG-2: one fake clip fails 10 times, then succeeds ────────────────────

def test_r_eng_2_a_clip_that_fails_ten_times_then_succeeds_delivers_every_piece(studio):
    lab = studio(seconds=2.0)
    lab.kie.on("[clip-01]", fail=True, times=10)         # ten failures, the eleventh job works
    lab.plan(order(), [clip("clip-01"), check("clip-01"), join("clip-01")])
    end = lab.engine(script={"ladder5-clip-01": "Yes"})

    assert end.finished()
    failed = [j for j in lab.kie.jobs.values() if j.get("fail")]
    landed_jobs = [j for j in lab.kie.jobs.values() if not j.get("fail")]
    assert len(failed) == 10 and len(landed_jobs) == 2   # 10 fails, then two passes
    assert len(lab.kie.sends) == 12

    # every piece in the plan is done and checked; the final video has both halves
    pieces = ["clip-01", "clip-01-2"]
    assert end.items["join"]["waits_for"] == pieces
    assert end.items["join"]["status"] == "done"
    for name in pieces + ["check-clip-01", "check-clip-01-2"]:
        assert end.items[name]["status"] == "done", name
    for name in pieces:
        assert Path(end.items[name]["file"]).is_file()
    assert len(lab.deliveries) == 1 and lab.deliveries[0]["waits_for"] == pieces

    # no delivery message went out before that piece landed
    times = landed_at(end, *pieces)
    assert set(times) == set(pieces)
    last_landed = max(times.values())
    assert lab.deliveries[0]["at"] >= last_landed
    assert early_delivery_problems(lab.deliveries, times) == []
    planted = [dict(lab.deliveries[0], at=last_landed - 5)]
    assert early_delivery_problems(planted, times) != []     # the check can fail

    # the ladder kept the work alive through the restart and went on to the end
    assert ladder_lines(end, action="restart")
    assert any(ladder_lines(end, piece, "smaller_pictures", 3) for piece in pieces)
    assert all(r["writer_model"] == "writer-b" for r in lab.rewrites if r["avoid"] == "writer-a")


# ── R-KIE-6: the song, voice and repair ladders ─────────────────────────────

def test_r_kie_6_a_song_rewrites_style_and_tags_then_tries_the_other_version(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "V6_1"', fail=True)
    song = {"id": "song-01", "kind": "sound", "counted": True, "note": "Song request 1",
            "waits_for": [], "wrote_by": "writer-a", "duration_s": 30,
            "request": {"model": "ai-music-api/generate", "input": {
                "model": "V6_1", "custom_mode": True, "instrumental": False,
                "style": "old style words", "negative_tags": "old tags", "lyrics": "[Verse] la",
                "title": "One", "duration": 30, "variety": 1}}}
    lab.plan(order(), [song, check("song-01"), join("song-01")])
    end = lab.engine()

    assert end.finished()
    item = end.items["song-01"]
    assert item["status"] == "done" and item["request"]["input"]["model"] == "V6"
    song_jobs = jobs_with(lab.kie, '"lyrics"')
    assert {j["model"] for j in song_jobs} == {"ai-music-api/generate"}
    assert [j["input"]["model"] for j in song_jobs] == [
        "V6_1", "V6_1", "V6_1", "V6_1", "V6"]
    assert ladder_lines(end, "song-01", "rewrite", 2)
    assert ladder_lines(end, "song-01", "other_song_version", 3)[0]["model"] == "V6"
    assert lab.rewrites[0]["writer_model"] == "writer-b"
    assert item["request"]["input"]["style"] == "new style from writer-b"
    assert item["request"]["input"]["negative_tags"] == "new tags from writer-b"


def test_r_kie_6_a_voice_line_drops_the_feeling_tag_then_tries_the_next_voice(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"voice": "v1"', fail=True)
    line = {"id": "voice-line-01", "kind": "sound", "counted": True, "note": "Line 1",
            "waits_for": [], "voice_kind": "woman", "voice": True,
            "request": {"model": "elevenlabs/text-to-dialogue-v3", "input": {
                "text": "[sad] I counted every dollar.", "feeling": "sad", "voice": "v1"}}}
    lab.plan(order(voices={"woman": ["v1", "v2"], "man": ["m1"]}),
             [line, check("voice-line-01"), join("voice-line-01")])
    end = lab.engine()

    assert end.finished()
    item = end.items["voice-line-01"]
    assert item["status"] == "done" and item["request"]["input"]["voice"] == "v2"
    sent = jobs_with(lab.kie, '"voice"')
    assert [j["input"]["voice"] for j in sent] == ["v1", "v1", "v1", "v1", "v2"]
    assert sent[0]["input"]["text"] == "[sad] I counted every dollar."
    assert sent[3]["input"]["text"] == "I counted every dollar." and "feeling" not in sent[3]["input"]
    assert ladder_lines(end, "voice-line-01", "feeling_removed", 2)
    assert ladder_lines(end, "voice-line-01", "next_voice", 3)[0]["voice"] == "v2"


def test_r_kie_6_a_lip_sync_repair_is_left_for_the_first_video_and_noted(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "omnihuman-2-0"', fail=True)
    repair = {"id": "repair-clip-01-01", "kind": "repair", "counted": True,
              "note": "Lip sync repair: piece 1 line 1", "waits_for": [],
              "face_picture": "face.png", "duration_s": 4, "gaps": [2.0],
              "request": {"model": "omnihuman-2-0", "input": {
                  "image_url": "still.png", "audio_url": "line.wav",
                  "duration": 4, "prompt": "She sings."}}}
    lab.plan(order(), [repair])
    end = lab.engine()

    assert lab.kie.accepted() == 6
    jobs = sorted(lab.kie.jobs.values(), key=lambda j: j["task_id"])
    assert jobs[3]["input"]["image_url"] == "face.png"           # step 2: face for still
    assert sorted(j["input"]["duration"] for j in jobs[4:]) == [2, 2]   # step 3: cut in two
    assert ladder_lines(end, "repair-clip-01-01", "face_for_still", 2)
    assert ladder_lines(end, "repair-clip-01-01", "split", 3)
    notes = [l for l in lines(end) if l.get("action") == "operator_note"]
    assert notes and len(notes) >= 1
    for name in ("repair-clip-01-01", "repair-clip-01-01-2"):
        item = end.items[name]
        assert item["status"] == "retry" and "first video stays" in item.get("operator_note", "")
        assert item["ladder"]["stopped"] is True and item["counted"] is False
    assert not [l for l in ladder_lines(end) if l.get("action") == "twin"]

    def noted(item):
        return bool(item.get("operator_note") and (item.get("ladder") or {}).get("stopped"))
    assert noted(end.items["repair-clip-01-01"]) and noted(end.items["repair-clip-01-01-2"])
    assert not noted(dict(end.items["repair-clip-01-01"], operator_note=None))   # can fail


# ── R-KIE-6: step 5 other-model rules, prices and the 15-minute wording ─────

def test_r_kie_6_step_5_follows_the_road_and_prime_is_used_only_when_priced(tmp_path, monkeypatch):
    cats = ladder._catalogs()
    best = SimpleNamespace(order={"quality": "best"})
    target = ladder.step5_target(best, {"request": {"model": BEST, "input": {}}}, cats)
    assert target == {"model": OTHER, "resolution": "768P", "max_s": 15, "card": "lower-cost"}
    assert ladder._pieces_for_length(45, target["max_s"]) == [15.0, 15.0, 15.0]
    assert ladder._step5_card(target) == _step5_card_words()
    assert ladder._step5_card({"card": "other"})[1] == (
        "We need your OK to make that one part on another video maker.")
    card = {"options": [{"label": "Yes"}, {"label": "No"}], "recommended": "Yes"}
    assert ladder._yes_answer(dict(card, answer="Yes")) is True
    assert ladder._yes_answer(dict(card, answer="No")) is False

    ultra = SimpleNamespace(order={"quality": "ultra"})
    target = ladder.step5_target(ultra, {"request": {"model": PRIME, "input": {}}}, cats)
    assert (target["model"], target["resolution"], target["max_s"]) == (BEST, "1080P", 45)
    assert "standard video maker" in ladder._step5_card(target)[1]

    lower = SimpleNamespace(order={"quality": "lower-cost"})
    assert ladder.step5_target(lower, {"request": {"model": OTHER, "input": {}}}, cats) is None
    own = SimpleNamespace(order={"quality": "own-plan"})
    assert ladder.step5_target(own, {"request": {"model": "agnes-video-3.0-preview",
                                                 "input": {}}}, cats) is None

    # no other video maker but HappyWan Prime: Prime is used only when its price is in the list
    video = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    video["models"] = [m for m in video["models"] if m.get("canonical_model_id") != OTHER]
    no_h3 = tmp_path / "no-h3.json"
    no_h3.write_text(json.dumps(video), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", no_h3)
    assert ladder.step5_target(best, {"request": {"model": BEST, "input": {}}})["model"] == PRIME
    today = SimpleNamespace(order={"quality": "best", "quality_card_version": ladder.CARD_VERSION})
    assert ladder.step5_target(today, {"request": {"model": BEST, "input": {}}}) is None     # never on today's card
    row = next(m for m in video["models"] if m.get("canonical_model_id") == PRIME)
    row["pricing"]["credits_per_second"] = {}
    row["pricing"]["usd_per_second"] = {}
    no_h3.write_text(json.dumps(video), encoding="utf-8")
    assert ladder.step5_target(best, {"request": {"model": BEST, "input": {}}}) is None


# ── U33-D2: when the ladder cuts the pictures, the prompt follows ─────────────

def _outside_numbers(prompt):
    """Image numbers named outside the client's own quoted words."""
    parts = re.split(r'("[^"]*")', prompt)
    return [int(n) for i, p in enumerate(parts) if i % 2 == 0
            for n in re.findall(r"(?i)\bimage\s*(\d+)\b", p)]


def _in_band(prompt, model):
    row = ladder._row(ladder._catalogs(), "video", model) or {}
    cap = row.get("owner_prompt_cap_chars") or row.get("vendor_hard_cap_chars")
    return len(prompt) <= int(0.9 * cap) if cap else True


def _legend_of(pics):
    return " ".join("Image%d = %s." % (n, p["label"]) for n, p in enumerate(pics, 1))


def test_u33_d2_a_continuous_piece_at_step_3_keeps_the_last_frame_and_renumbers():
    pics = [
        {"id": "face-01", "kind": "face", "label": "MAYA, face", "file": "face-01.png"},
        {"id": "face-02", "kind": "face", "label": "TASHA, face", "file": "face-02.png"},
        {"id": "body-01", "kind": "body", "label": "MAYA, full body", "file": "body-01.png"},
        {"id": "place-01", "kind": "place", "label": "the KITCHEN", "file": "place-01.png"},
        {"id": "prop-01", "kind": "prop", "label": "the RED APRON", "file": "prop-01.png"}]
    prompt = (_legend_of(pics) + " Audio1 is the voice for this clip.\n"
              "0-7 s: MAYA sings \"Image6 is only words, Image5\" as Image6. "
              "Image3 wears Image5 in Image4 while Image1 and Image2 watch.\n"
              "Camera and look: warm light."
              + "\nImage6 is the last moment of the part before this one. Go on from there.")
    item = {"id": "clip-02", "kind": "clip", "reference_pictures": pics}
    request = {"model": BEST, "input": {
        "prompt": prompt,
        "reference_image_urls": [{"file": p["file"]} for p in pics] + [{"file": "last-frame.jpg"}]}}
    req, kept = ladder._smaller_pictures(None, item, request)
    sent = req["input"]["reference_image_urls"]
    assert kept == ["face-01", "face-02", "place-01"]
    assert sent == [{"file": "face-01.png"}, {"file": "face-02.png"},
                    {"file": "place-01.png"}, {"file": "last-frame.jpg"}]
    words = req["input"]["prompt"]
    assert words.startswith("Image1 = MAYA, face. Image2 = TASHA, face. Image3 = the KITCHEN.")
    assert words.endswith(
        "\nImage4 is the last moment of the part before this one. Go on from there.")
    assert '"Image6 is only words, Image5"' in words          # the client's words stay as they are
    assert sorted(set(_outside_numbers(words))) == [1, 2, 3, 4]
    assert _outside_numbers(words) and max(_outside_numbers(words)) == len(sent)
    assert _in_band(words, BEST)


def test_u33_d2_an_h3_piece_at_step_3_renumbers_to_the_pictures_sent():
    pics = [
        {"id": "face-01", "kind": "face", "label": "MAYA, face", "url": "face-url"},
        {"id": "body-01", "kind": "body", "label": "MAYA, full body", "url": "body-url"},
        {"id": "place-01", "kind": "place", "label": "the KITCHEN", "url": "place-url"},
        {"id": "prop-01", "kind": "prop", "label": "the RED APRON", "url": "prop-url"}]
    prompt = (_legend_of(pics) + " Audio1 is the voice for this clip.\n"
              "0-7 s: Image3 behind Image2 holding Image4 while Image1 sings "
              "\"Image9 in the song\".\nCamera and look: warm light.")
    item = {"id": "clip-01", "kind": "clip", "reference_pictures": pics}
    request = {"model": OTHER, "input": {
        "prompt": prompt, "reference_image_urls": [p["url"] for p in pics]}}
    req, kept = ladder._smaller_pictures(None, item, request)
    sent = req["input"]["reference_image_urls"]
    assert kept == ["face-01", "place-01"] and sent == ["face-url", "place-url"]
    words = req["input"]["prompt"]
    assert words.startswith("Image1 = MAYA, face. Image2 = the KITCHEN.")
    assert '"Image9 in the song"' in words
    assert sorted(set(_outside_numbers(words))) == [1, 2]
    assert "last moment" not in words
    assert _in_band(words, OTHER)


def test_u33_d2_a_piece_with_more_pictures_than_h3_takes_at_step_5(studio):
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "%s"' % OTHER, seconds=2)      # the other maker works
    lab.kie.on("[clip-01]", fail=True)                  # the best maker fails every time
    pics = [{"id": "face-%02d" % n, "kind": "face", "label": "PERSON %d, face" % n,
             "url": "face-%02d-url" % n} for n in range(1, 11)] + [
        {"id": "body-01", "kind": "body", "label": "PERSON 1, full body", "url": "body-url"},
        {"id": "place-01", "kind": "place", "label": "the KITCHEN", "url": "place-url"},
        {"id": "prop-01", "kind": "prop", "label": "the RED APRON", "url": "prop-url"}]
    prompt = (_legend_of(pics) + " Audio1 is the voice for this clip.\n"
              "0-15 s: [clip-01] Image1 by Image10 past Image11 in Image12 with Image13.\n"
              "Camera and look: warm light.")
    assert max(_outside_numbers(prompt)) == 13          # before the cuts, more than H3 takes
    piece = clip("clip-01", reference_pictures=pics, request={
        "model": BEST, "input": {"prompt": prompt, "duration": 30, "resolution": "720P",
                                 "reference_image_urls": [p["url"] for p in pics]}})
    lab.plan(order(writer=None), [piece, check("clip-01"), join("clip-01")])
    end = lab.engine(script={"ladder5-clip-01": "Yes"})
    assert end.finished()
    assert ladder_lines(end, "clip-01", "smaller_pictures", 3)
    assert ladder_lines(end, "clip-01", "other_model", 5)
    limit = int((ladder._row(ladder._catalogs(), "video", OTHER) or {})["max_reference_images"])
    others = [j for j in jobs_with(lab.kie, "[clip-01]") if j["model"] == OTHER]
    assert others
    for job in others:
        asks = job["input"]
        assert asks["reference_image_urls"] == ["face-%02d-url" % n for n in range(1, limit + 1)]
        words = asks["prompt"]
        assert words.startswith(_legend_of(pics[:limit]))
        assert sorted(set(_outside_numbers(words))) == list(range(1, limit + 1))
        assert "last moment" not in words
        assert _in_band(words, OTHER)


# ── U33-D6, U34-ADV4: the names are the prompt's own, and the model list says how many ──

OWN = ["MAYA, face", "MAYA, full body, a St. John coat", "the KITCHEN", "the style picture"]
BEATS = ('\nAudio1 is the voice for this clip.\n0-15 s: [clip-01] Image1 by Image3, not Image2 or Image4, '
         'sings "Image4 is a song, Image 2".\nCamera and look: warm light.')


def _lines(names, form="Image%d = %s.", between=" "):
    return between.join(form % pair for pair in enumerate(names, 1))


@pytest.mark.parametrize("case", ["no names on the item", "only a wait list", "a line each",
                                  "other words", "a line in front", "no full stops",
                                  "colons", "st john last name"])
def test_u32_a_cut_picture_list_keeps_the_names_of_the_prompt(studio, case):
    lab, names = studio(seconds=2.0), list(OWN)
    lab.kie.on("[clip-01]", fail=True, times=4)         # steps 1 and 2 fail, step 3 works
    pics, prompt, written, front = copy.deepcopy(PICTURES), _lines(OWN) + BEATS, None, ""
    if case not in ("no names on the item", "only a wait list"):
        for picture_, name in zip(pics, OWN):           # the item knows them, and a writer changed them
            picture_["label"] = name
        if case == "other words":
            names = ["the face of MAYA", "MAYA in a St. John coat", "a small KITCHEN", "the style"]
        if case == "st john last name":
            names = ["the face of MAYA", "a small KITCHEN", "the style picture",
                     "MAYA in a St. John coat"]
        front = "One long take.\n" if case == "a line in front" else ""
        if case == "no full stops":
            lines = _lines(names, "Image %d = %s", "\n")
        elif case == "colons":
            lines = _lines(names, "Image%d: %s.", " ")
        else:
            lines = _lines(names, between="\n" if case in ("a line each", "st john last name") else " ")
        written = front + lines + BEATS
    piece = clip("clip-01", reference_pictures=pics)
    piece["request"]["input"]["prompt"] = prompt
    there = []
    if case == "only a wait list":
        del piece["reference_pictures"]
        piece["waits_for"] = [one["id"] for one in PICTURES]
        there = [{"id": one["id"], "kind": "text", "counted": False, "note": "a picture that is there",
                  "waits_for": []} for one in PICTURES]
    lab.words = written
    run = lab.plan(order(**({} if written else {"writer": None})),
                   there + [piece, check("clip-01"), join("clip-01")])
    for one in there:
        run.move(one["id"], "writing")
        run.land(one["id"])
    end = lab.engine()
    assert end.finished() and ladder_lines(end, "clip-01", "smaller_pictures", 3)
    asks = jobs_with(lab.kie, "[clip-01]")[-1]["input"]
    assert asks["reference_image_urls"] == ["face-url", "place-url"]
    words = asks["prompt"]
    assert words.startswith(front + _lines([names[0], names[2]]) + "\nAudio1 is the voice")
    assert "Image1 by Image2, not  or , sings \"Image4 is a song, Image 2\"." in words
    assert "Camera and look: warm light." in words and _outside_numbers(words) == [1, 2, 1, 2]
    if case == "st john last name":
        assert "St. John" not in words and "John coat" not in words


@pytest.mark.parametrize("limit", [5, None])
def test_u32_the_model_list_says_how_many_pictures_step_5_sends(studio, tmp_path, monkeypatch, limit):
    video = json.loads(Path(ladder.LISTS["video"]).read_text(encoding="utf-8"))
    next(m for m in video["models"] if m["canonical_model_id"] == OTHER)["max_reference_images"] = limit
    (tmp_path / "video.json").write_text(json.dumps(video), encoding="utf-8")
    monkeypatch.setitem(ladder.LISTS, "video", tmp_path / "video.json")
    lab = studio(seconds=2.0)
    lab.kie.on('"model": "%s"' % OTHER, seconds=2)
    lab.kie.on("[clip-01]", fail=True, times=7)         # steps 1 to 4 fail on the best maker
    pics = [{"id": "face-%02d" % n, "kind": "face", "url": "face-%02d-url" % n} for n in range(1, 12)]
    names = ["PERSON %d, face" % n for n in range(1, 12)]
    piece = clip("clip-01", reference_pictures=pics)
    piece["request"]["input"].update(prompt=_lines(names) + "\n0-15 s: [clip-01] Image11 by Image1.",
                                     reference_image_urls=[one["url"] for one in pics])
    lab.plan(order(writer=None), [piece, check("clip-01"), join("clip-01")])
    end = lab.engine(script={"ladder5-clip-01": "Yes"})
    assert end.finished()
    others = [job["input"] for job in jobs_with(lab.kie, "[clip-01]") if job["model"] == OTHER]
    if limit is None:                                   # nobody knows what it takes: as in video_h3.py
        assert others == [] and "ladder5-clip-01" not in end.decisions
        assert "does not say how many pictures" in ladder_lines(end, "clip-01", "wait")[0]["why"]
        return
    assert len(others) == 2                             # two pieces of 15 seconds
    for asks in others:
        assert asks["reference_image_urls"] == ["face-%02d-url" % n for n in range(1, limit + 1)]
        assert asks["prompt"].startswith(_lines(names[:limit]) + "\n0-15 s: [clip-01]  by Image1.")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
