#!/usr/bin/env python3
"""Tests for agnes_dispatch: the one Agnes door (BUILD-PLAN W1-agnes-core-U1).

Zero paid calls: every HTTP answer comes from the fake Agnes below, the clock
and the sleeper are test-driven, and the key is a fake string that must never
reach stdout, stderr, an envelope or a ledger. Nothing here talks to
``apihub.agnes-ai.com`` or ``api.kie.ai``.

Run: python3 agnes_dispatch/test_agnes_dispatch.py
"""
from __future__ import annotations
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
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                 # core/

import agnes_dispatch.agnes_dispatch as A   # noqa: E402 (module under test)
import spend_ledger as L                     # noqa: E402 (same core/ tree)

#: Every clip carries a START and an END picture link (Trevor 2026-12-01).
START_URL = "https://cdn.example.invalid/start.png"
END_URL = "https://cdn.example.invalid/end.png"
FAKE_KEY = "cpk-FAKE-KEY-9f3a1bZZ-never-a-real-key"
#: A prompt inside the decided 5,000-20,000 band.
BIG_PROMPT = ("The character stands in the kitchen, breathing hard, hands flat "
              "on the counter, morning light cutting across her face. ") * 160
VIDEO_URL = "https://cdn.example.invalid/clip.mp4"
MP4 = b"FAKE-MP4-BYTES"
PNG = b"\x89PNG\r\n\x1a\nFAKE-PNG-BYTES"
JPEG = b"\xff\xd8\xff\xe0FAKE-JPEG-BYTES"
QUEUE_FULL = {"error": {"code": "video_queue_full", "message": "queue full"}}
RATE_LIMIT = {"error": {"code": "rate_limit_exceeded", "message": "rpm"}}

FAILS = []


def check(name, cond, detail=""):
    print("%s: %s%s" % ("ok" if cond else "FAIL", name,
                        (" (%s)" % detail) if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# ---------------------------------------------------------------------------
# fixtures

class FakeClock:
    """A clock the door itself moves: it only advances when the door sleeps."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += float(seconds)


class FakeAgnes:
    """A fake Agnes: scripted create/poll answers, no network, no key printed.

    ``create_answers`` / ``poll_answers`` are ``(status, payload)`` pairs;
    a payload of None means "a normal answer for this call".
    """

    def __init__(self, create_answers=None, poll_answers=None, media=MP4,
                 now=time.monotonic):
        self.create_answers = [tuple(a) for a in (create_answers or [])]
        self.poll_answers = [tuple(a) for a in (poll_answers or [])]
        self.media = media
        self.now = now
        self.posts = []
        self.poll_urls = []
        self.poll_times = []
        self.downloads = []
        self.keys_seen = []
        self.on_poll = None
        self._n = 0

    def __call__(self, method, url, key, body):
        method = str(method or "GET").upper()
        self.keys_seen.append(key)
        if method == "POST":
            self.posts.append(body)
            if self.create_answers:
                status, payload = self.create_answers.pop(0)
            else:
                status, payload = 200, None
            if payload is None:
                self._n += 1
                payload = {"video_id": "vid-%d" % self._n, "status": "queued",
                           "progress": 0}
            return status, payload
        if method == "GET":
            if self.on_poll:
                self.on_poll(len(self.poll_times))
            self.poll_urls.append(url)
            self.poll_times.append(self.now())
            if self.poll_answers:
                return self.poll_answers.pop(0)
            return 200, {"status": "completed", "progress": 100,
                         "metadata": {"url": VIDEO_URL}}
        if method == "DOWNLOAD":
            self.downloads.append(url)
            return 200, self.media
        raise AssertionError("unexpected transport method %r" % method)


class FakeQuota:
    """Stands in for unit W1-agnes-core-U2's agnes_quota (same release group)."""

    def __init__(self, answer=None, state_path=None):
        self.answer = {"outcome": "ok"} if answer is None else answer
        self.calls = []
        self._state = state_path

    def reserve(self, kind=None, units=None, run_id=None, logical_key=None):
        self.calls.append({"kind": kind, "units": units, "run_id": run_id,
                           "logical_key": logical_key})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def state_path(self):
        # never beside the test file: the door keeps its pacing stamp in the
        # quota folder, and a test must not write into the checkout
        if not self._state:
            self._state = os.path.join(
                tempfile.mkdtemp(prefix="agnes-fake-quota-"), "agnes-quota.sqlite3")
        return self._state


@contextlib.contextmanager
def workdir():
    with tempfile.TemporaryDirectory(prefix="agnes-u1-") as d:
        yield d


class Run:
    """One throwaway run: ledger, working folder and quota folder."""

    def __init__(self, root):
        self.root = root
        self.save = os.path.join(root, "work", "agnes")
        self.pool = os.path.join(root, "quota")
        os.makedirs(self.save, exist_ok=True)
        os.makedirs(self.pool, exist_ok=True)
        self.ledger = os.path.join(root, "control", "spend.sqlite3")
        os.makedirs(os.path.dirname(self.ledger), exist_ok=True)
        L.init_run(self.ledger, "run-t", 100)


def card_receipt(agnes="yes"):
    return {"answers": {"video_style": "2D Hand-Painted",
                        "audio_style": "Soul Ballad",
                        "length": "60 seconds",
                        "video_model": "MiniMax H3 768P"},
            "who": "trevor", "at": "2026-10-13T00:00:00Z",
            "agnes": {"answer": agnes, "at": "2026-10-13T00:00:00Z"}}


def approved_storyboard():
    return {"shots": [{"shot_id": "s1", "status": "storyboard_approved"},
                      {"shot_id": "s2", "status": "storyboard_approved"}],
            "review": {"outcome": "pass"}}


def request(video=True, agnes="yes", storyboard=True, extra=None):
    req = {"card_receipt": card_receipt(agnes)}
    if video and storyboard:
        req["storyboard"] = approved_storyboard()
    if extra:
        req.update(extra)
    return req


def jobs(ledger, logical_key=None):
    conn = sqlite3.connect(ledger)
    try:
        rows = conn.execute(
            "SELECT logical_key, attempt_id, state, final_outcome,"
            " remote_task_id, actual_cost, estimated_cost FROM jobs"
            + (" WHERE logical_key=?" if logical_key else ""),
            (logical_key,) if logical_key else ()).fetchall()
    finally:
        conn.close()
    return rows


def video(run, **kw):
    """One video dispatch with every test seam injected."""
    args = dict(save_dir=run.save, ledger_db=run.ledger, run_id="run-t",
                logical_key="seg-1", attempt_id="a1", prompt=BIG_PROMPT,
                quota=FakeQuota(), key=FAKE_KEY, pool_dir=run.pool,
                first_frame=START_URL, last_frame=END_URL)
    args.update(kw)
    return A.dispatch_video(request(), **args)


# ---------------------------------------------------------------------------
# Prove: image round trip at cost 0

def test_image_round_trip_at_cost_zero():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes(create_answers=[
            (200, {"data": [{"url": "https://cdn.example.invalid/still.png",
                             "b64_json": None}]})], media=PNG)
        quota = FakeQuota()
        env = A.dispatch_image(request(video=False), save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="still-1", attempt_id="a1",
                               prompt="Front-facing head-and-shoulders close-up.",
                               quota=quota, key=FAKE_KEY, transport=fake)
        check("image round trip is ok", env["outcome"] == "ok", json.dumps(env))
        check("image cost is 0", env["evidence"]["actual_cost"] == 0)
        check("image bytes saved", os.path.isfile(env["evidence"]["saved_paths"][0]))
        row = jobs(run.ledger, "still-1")
        check("image ledger row reconciled at 0",
              len(row) == 1 and row[0][2] == "reconciled"
              and row[0][5] == 0, repr(row))
        check("image reserved 1 unit of quota",
              quota.calls == [{"kind": "image", "units": 1, "run_id": "run-t",
                               "logical_key": "still-1"}], repr(quota.calls))
        check("image body carries the model, size, ratio and no n",
              fake.posts[0]["model"] == A.IMAGE_MODEL
              and fake.posts[0]["size"] == "2K"
              and fake.posts[0]["ratio"] == "9:16"
              and "n" not in fake.posts[0], repr(fake.posts[0]))


# ---------------------------------------------------------------------------
# Prove: video create -> polls >= 15 s apart -> mp4 saved

def test_video_create_polls_and_saves():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        quota = FakeQuota()
        fake = FakeAgnes(now=clock, poll_answers=[
            (200, {"status": "queued", "progress": 0}),
            (200, {"status": "running", "progress": 40}),
            (200, {"status": "completed", "progress": 100,
                   "metadata": {"url": VIDEO_URL}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock,
                    quota=quota,
                    first_frame="https://cdn.example.invalid/still.png")
        check("video round trip is ok", env["outcome"] == "ok", json.dumps(env))
        check("video saved as mp4", env["evidence"]["saved_paths"][0].endswith(".mp4")
              and os.path.isfile(env["evidence"]["saved_paths"][0]))
        check("video bytes match the download",
              open(env["evidence"]["saved_paths"][0], "rb").read() == MP4)
        check("video sha256 recorded", len(env["evidence"]["sha256"]) == 64)
        gaps = [b - a for a, b in zip(fake.poll_times, fake.poll_times[1:])]
        check("polls are at least 15 s apart",
              len(fake.poll_times) == 3 and all(g >= A.POLL_MIN_S - 1e-9 for g in gaps),
              repr(fake.poll_times))
        body = fake.posts[0]
        check("video body is the decided keyframe body",
              body["model"] == A.VIDEO_MODEL and body["mode"] == "keyframe"
              and body["last_frame"] == END_URL
              and body["seconds"] == "10" and body["size"] == "720P"
              and body["aspect_ratio"] == "9:16"
              and body["first_frame"] == "https://cdn.example.invalid/still.png"
              and "n" not in body, repr(body))
        check("poll URL names the video id and the model",
              "video_id=vid-1" in fake.poll_urls[0]
              and "model_name=" + A.VIDEO_MODEL in fake.poll_urls[0],
              repr(fake.poll_urls[0]))
        check("video ledger row reconciled at 0",
              jobs(run.ledger, "seg-1")[0][2:] == ("reconciled", "succeeded",
                                                   "vid-1", 0, 0),
              repr(jobs(run.ledger, "seg-1")))
        check("video reserved 10 seconds of quota",
              quota.calls == [{"kind": "video", "units": 10, "run_id": "run-t",
                               "logical_key": "seg-1"}], repr(quota.calls))
        receipt = os.path.join(run.save, "seg-1.a1.prompt-receipt.json")
        check("prompt receipt written for the ledger row", os.path.isfile(receipt))
        rec = json.load(open(receipt, encoding="utf-8"))
        check("prompt receipt matches qc_gate's row shape",
              rec["logical_key"] == "seg-1" and rec["attempt_id"] == "a1"
              and rec["check"]["verdict"] == "PASS"
              and len(rec["prompt_sha256"]) == 64, repr(rec))


def test_video_body_sends_first_and_last_frame():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, poll_answers=[
            (200, {"status": "completed", "metadata": {"url": VIDEO_URL}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        body = fake.posts[0]
        check("both frames are sent together in keyframe mode",
              env["outcome"] == "ok" and body["mode"] == "keyframe"
              and body["first_frame"] == START_URL
              and body["last_frame"] == END_URL, repr(body))
        check("evidence records both frames",
              env["evidence"]["first_frame_set"] is True
              and env["evidence"]["last_frame_set"] is True)


def test_video_refuses_missing_end_frame_before_reserve():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock)
        quota = FakeQuota()
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock,
                    quota=quota, last_frame=None)
        check("a clip with no end picture is refused by name",
              env["outcome"] == "rejected"
              and env["reason_code"] == "AGNES_END_FRAME_MISSING",
              json.dumps(env))
        check("no quota row, no ledger row and no transport call",
              quota.calls == [] and jobs(run.ledger) == [] and not fake.posts,
              repr((quota.calls, fake.posts)))
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock,
                    quota=quota, first_frame=None)
        check("a clip with no start picture is refused too",
              env["reason_code"] == "AGNES_END_FRAME_MISSING")


def test_cli_last_frame_flag():
    ap_src = open(A.__file__, encoding="utf-8").read()
    check("the command line carries --last-frame and passes it on",
          '"--last-frame"' in ap_src and "last_frame=args.last_frame" in ap_src)


def test_poll_s_under_fifteen_is_clamped():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, poll_answers=[
            (200, {"status": "queued"}),
            (200, {"status": "completed", "metadata": {"url": VIDEO_URL}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock, poll_s=3)
        check("a 3-second poll request still polls at >= 15 s",
              env["outcome"] == "ok"
              and all(b - a >= A.POLL_MIN_S - 1e-9
                      for a, b in zip(fake.poll_times, fake.poll_times[1:])),
              repr(fake.poll_times))


# ---------------------------------------------------------------------------
# Prove: a 3rd concurrent video waits for a slot

def test_third_video_waits_for_a_slot():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes()
        hold = threading.Event()
        fake.on_poll = lambda n: hold.wait(timeout=20)
        slept = []

        def sleep(seconds):
            slept.append((threading.current_thread().name, float(seconds)))
            time.sleep(0.002)

        results = {}

        def one(name):
            results[name] = video(run, logical_key=name, attempt_id="a1",
                                  transport=fake, sleep=sleep, clock=time.monotonic)

        threads = [threading.Thread(target=one, args=(n,), name=n)
                   for n in ("seg-1", "seg-2", "seg-3")]
        threads[0].start()
        threads[1].start()
        wait_until(lambda: len(fake.posts) == 2, "two jobs were created")
        threads[2].start()
        wait_until(lambda: any(n == "seg-3" for n, _ in slept),
                   "the third job waited for a slot")
        check("a third video does not create a job while two are in flight",
              len(fake.posts) == 2, repr(len(fake.posts)))
        hold.set()
        for t in threads:
            t.join(timeout=30)
        check("all three videos finished once slots freed",
              len(fake.posts) == 3
              and all(results[n]["outcome"] == "ok" for n in results),
              repr({n: r["outcome"] for n, r in results.items()}))
        check("every video row reconciled",
              len(jobs(run.ledger)) == 3
              and all(r[2] == "reconciled" for r in jobs(run.ledger)),
              repr(jobs(run.ledger)))


def wait_until(cond, what, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.005)
    raise AssertionError("timed out waiting until %s" % what)


# ---------------------------------------------------------------------------
# Prove: 503 x2 then 200 -> one submitted row; 429 then 200 -> one row

def test_503_twice_then_200_is_one_submitted_row():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, create_answers=[(503, QUEUE_FULL),
                                                    (503, QUEUE_FULL)])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        rows = jobs(run.ledger, "seg-1")
        check("503 twice then 200 is ok", env["outcome"] == "ok", json.dumps(env))
        check("503 was retried twice (3 attempts)",
              len(fake.posts) == 3, repr(len(fake.posts)))
        check("503 backoff was 60 s then 120 s", clock.t == 180.0, repr(clock.t))
        check("exactly one ledger row, submitted once",
              len(rows) == 1 and rows[0][2] == "reconciled"
              and rows[0][4] == "vid-1", repr(rows))
        check("the ok envelope reports the queue wait",
              env["evidence"]["retries"] == 2
              and env["evidence"]["queue_full_wait_s"] == 180,
              repr(env["evidence"]))


def test_429_then_200_is_one_row():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, create_answers=[(429, RATE_LIMIT)])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        rows = jobs(run.ledger, "seg-1")
        check("429 then 200 is ok", env["outcome"] == "ok", json.dumps(env))
        check("429 was resubmitted (2 attempts)",
              len(fake.posts) == 2, repr(len(fake.posts)))
        check("429 backed off 60 s", clock.t >= 60.0, repr(clock.t))
        check("exactly one row for the 429 job",
              len(rows) == 1 and rows[0][4] == "vid-1", repr(rows))


def test_six_503_tries_then_the_seventh_fails_by_name():
    """S75-049 step 5 replaced the old wait-forever rule: 503 is retried at most
    six times (60 s, then 120 s each) and the seventh answer fails by name."""
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock,
                         create_answers=[(503, QUEUE_FULL)] * 7)
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        rows = jobs(run.ledger, "seg-1")
        check("the seventh 503 fails by name, it never waits forever",
              env["outcome"] == "error"
              and env["reason_code"] == "AGNES_QUEUE_FULL", json.dumps(env))
        check("503 was tried exactly seven times",
              len(fake.posts) == 7, repr(len(fake.posts)))
        check("six back-offs ran before the seventh try (60 + 5 x 120)",
              clock.t == 660.0, repr(clock.t))
        check("the failed 503 row is closed and never submitted",
              len(rows) == 1 and rows[0][2] == "reconciled"
              and rows[0][4] is None, repr(rows))


def test_six_429_tries_then_the_seventh_fails_by_name():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock,
                         create_answers=[(429, RATE_LIMIT)] * 7)
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        check("the seventh 429 fails by name too",
              env["outcome"] == "error"
              and env["reason_code"] == "AGNES_RATE_LIMITED"
              and len(fake.posts) == 7, json.dumps(env))


# ---------------------------------------------------------------------------
# Prove: 402 / 401 -> the named codes and no submit

def test_402_is_quota_exhausted_with_no_submit():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, create_answers=[
            (402, {"error": {"code": "quota_exhausted",
                             "message": "Insufficient Token Plan quota"}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        rows = jobs(run.ledger, "seg-1")
        check("402 names AGNES_QUOTA_EXHAUSTED",
              env["outcome"] == "rejected"
              and env["reason_code"] == "AGNES_QUOTA_EXHAUSTED",
              json.dumps(env))
        check("402 keeps the vendor message",
              env["evidence"]["vendor_message"] == "Insufficient Token Plan quota",
              repr(env["evidence"]))
        check("402 was submitted once and never marked submitted",
              len(fake.posts) == 1 and len(rows) == 1
              and rows[0][4] is None and rows[0][2] == "reconciled"
              and rows[0][5] == 0, repr(rows))


def test_401_is_key_refused_with_no_submit():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, create_answers=[
            (401, {"error": {"code": "unauthorized",
                             "message": "This token status is unavailable"}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        rows = jobs(run.ledger, "seg-1")
        check("401 names AGNES_KEY_REFUSED",
              env["outcome"] == "rejected"
              and env["reason_code"] == "AGNES_KEY_REFUSED", json.dumps(env))
        check("401 was never marked submitted",
              len(fake.posts) == 1 and len(rows) == 1 and rows[0][4] is None,
              repr(rows))


def test_403_is_key_refused_too():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, create_answers=[
            (403, {"error": {"code": "forbidden", "message": "no permission"}})])
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        check("403 names AGNES_KEY_REFUSED",
              env["reason_code"] == "AGNES_KEY_REFUSED", json.dumps(env))


# ---------------------------------------------------------------------------
# Prove: seconds "12" refused locally; the prompt band; storyboard approval

def test_seconds_other_than_ten_is_refused_locally():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock)
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock,
                    seconds="12")
        check("seconds 12 is refused locally",
              env["reason_code"] == "AGNES_SECONDS_NOT_10"
              and env["outcome"] == "rejected", json.dumps(env))
        check("seconds 12 never reached Agnes or the ledger",
              len(fake.posts) == 0 and jobs(run.ledger) == [],
              repr((fake.posts, jobs(run.ledger))))
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(extra={"seconds": "12"}),
                               save_dir=run.save, ledger_db=run.ledger,
                               run_id="run-t", logical_key="seg-1",
                               attempt_id="a1", prompt=BIG_PROMPT,
                               quota=FakeQuota(), key=FAKE_KEY,
                               pool_dir=run.pool, transport=FakeAgnes())
        check("seconds carried by the request are refused too",
              env["reason_code"] == "AGNES_SECONDS_NOT_10", json.dumps(env))


def test_prompt_band():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes()
        env = video(run, transport=fake, prompt="x" * 21000)
        check("a 21,000-character prompt is refused",
              env["reason_code"] == "AGNES_PROMPT_OVER_BAND"
              and env["outcome"] == "rejected", json.dumps(env))
        check("the over-band prompt never reached Agnes",
              len(fake.posts) == 0 and jobs(run.ledger) == [])
    with workdir() as d:
        run = Run(d)
        env = video(run, transport=FakeAgnes(), prompt="x" * 4000)
        check("a 4,000-character prompt is FLAGged and still sent",
              env["outcome"] == "ok"
              and env["evidence"]["warnings"] == ["PROMPT_UNDER_BAND"]
              and env["evidence"]["prompt_verdict"] == "FLAG", json.dumps(env))
        receipt = json.load(open(os.path.join(run.save,
                                              "seg-1.a1.prompt-receipt.json"),
                                 encoding="utf-8"))
        check("the FLAG lands in the prompt receipt",
              receipt["check"]["verdict"] == "FLAG", repr(receipt))
    with workdir() as d:
        run = Run(d)
        env = video(run, transport=FakeAgnes(),
                    prompt="x" * A.PROMPT_MIN_CHARS)
        check("a 5,000-character prompt is PASS, not FLAG",
              env["outcome"] == "ok" and env["evidence"]["warnings"] == [])


def test_video_before_storyboard_approval_is_refused():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes()
        env = A.dispatch_video(request(storyboard=False), save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="seg-1", attempt_id="a1",
                               prompt=BIG_PROMPT, quota=FakeQuota(),
                               key=FAKE_KEY, pool_dir=run.pool, transport=fake)
        check("video before storyboard approval is refused",
              env["reason_code"] == "STORYBOARD_NOT_APPROVED", json.dumps(env))
        check("the storyboard refusal sent nothing",
              len(fake.posts) == 0 and jobs(run.ledger) == [])
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(storyboard=False, extra={
            "storyboard": {"shots": [{"shot_id": "s1",
                                      "status": "draft"}],
                           "review": {"outcome": "pass"}}}),
            save_dir=run.save, ledger_db=run.ledger, run_id="run-t",
            logical_key="seg-1", attempt_id="a1", prompt=BIG_PROMPT,
            quota=FakeQuota(), key=FAKE_KEY, pool_dir=run.pool)
        check("an unapproved shot card is refused",
              env["reason_code"] == "STORYBOARD_NOT_APPROVED", json.dumps(env))


# ---------------------------------------------------------------------------
# Prove: the fake key never appears in stdout, stderr, envelope or ledger

def test_fake_key_never_escapes():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            env = video(run, transport=fake, sleep=clock.sleep, clock=clock)
        blobs = [out.getvalue(), err.getvalue(), json.dumps(env, default=str),
                 open(run.ledger, "rb").read().decode("utf-8", "replace")]
        for name in os.listdir(run.save):
            blobs.append(open(os.path.join(run.save, name), "rb").read().decode(
                "utf-8", "replace"))
        check("the run succeeded (so every surface was exercised)",
              env["outcome"] == "ok", json.dumps(env))
        check("the key reached the transport header",
              fake.keys_seen and all(k == FAKE_KEY for k in fake.keys_seen))
        check("the fake key is nowhere in stdout, stderr, envelope or ledger",
              not any(FAKE_KEY in blob for blob in blobs),
              repr([b[:200] for b in blobs if FAKE_KEY in b]))


# ---------------------------------------------------------------------------
# Gate order: the placeholder is refused before anything is reserved

def test_placeholder_is_refused_before_anything_is_reserved():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes()
        env = A.dispatch_video(request(extra={"shot": {"note": "{{TODO}}"}}),
                               save_dir=run.save, ledger_db=run.ledger,
                               run_id="run-t", logical_key="seg-1",
                               attempt_id="a1", prompt=BIG_PROMPT,
                               quota=FakeQuota(), key=FAKE_KEY,
                               pool_dir=run.pool, transport=fake)
        check("an unfilled placeholder is refused first",
              env["reason_code"] == "REQUEST_PLACEHOLDER"
              and env["outcome"] == "rejected", json.dumps(env))
        check("the placeholder refusal reserved nothing",
              len(fake.posts) == 0 and jobs(run.ledger) == [])


# ---------------------------------------------------------------------------
# Gate order: on-screen text, song pick, script approval, card, AGNES choice

def test_gates_are_imported_and_applied_in_order():
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(agnes="no"), save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="seg-1", attempt_id="a1",
                               prompt=BIG_PROMPT, quota=FakeQuota(),
                               key=FAKE_KEY, pool_dir=run.pool,
                               transport=FakeAgnes())
        check("agnes.answer != yes is AGNES_NOT_CHOSEN",
              env["reason_code"] == "AGNES_NOT_CHOSEN"
              and env["evidence"]["agnes_answer"] == "no", json.dumps(env))
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(extra={"card_receipt": {
            "answers": {"video_style": "2D Hand-Painted"}}}),
            save_dir=run.save, ledger_db=run.ledger, run_id="run-t",
            logical_key="seg-1", attempt_id="a1", prompt=BIG_PROMPT,
            quota=FakeQuota(), key=FAKE_KEY, pool_dir=run.pool,
            transport=FakeAgnes())
        check("an unanswered card is CARD_UNANSWERED",
              env["reason_code"] == "CARD_UNANSWERED"
              and env["outcome"] == "waiting", json.dumps(env))
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(
            request(extra={"shot": {"on_screen_text": "SALE TODAY"}}),
            save_dir=run.save, ledger_db=run.ledger, run_id="run-t",
            logical_key="seg-1", attempt_id="a1", prompt=BIG_PROMPT,
            quota=FakeQuota(), key=FAKE_KEY, pool_dir=run.pool,
            transport=FakeAgnes())
        check("unchecked on-screen text is ONSCREEN_TEXT_NOT_CHECKED",
              env["reason_code"] == "ONSCREEN_TEXT_NOT_CHECKED", json.dumps(env))
    with workdir() as d:
        run = Run(d)
        # key=None means "look it up": the lookup is replaced by one that finds
        # nothing, and a fake transport stands in for the network, so this test
        # can never reach a real key or the real Agnes host.
        real_lookup = A.resolve_key
        A.resolve_key = lambda key=None: None
        try:
            env = A.dispatch_video(request(), first_frame=START_URL,
                                   last_frame=END_URL, save_dir=run.save,
                                   ledger_db=run.ledger, run_id="run-t",
                                   logical_key="seg-1", attempt_id="a1",
                                   prompt=BIG_PROMPT, quota=FakeQuota(),
                                   key=None, pool_dir=run.pool,
                                   transport=FakeAgnes())
        finally:
            A.resolve_key = real_lookup
        check("no key at all is AGNES_KEY_MISSING",
              env["reason_code"] == "AGNES_KEY_MISSING", json.dumps(env))
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(), first_frame=START_URL,
                               last_frame=END_URL, save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="seg-1", attempt_id="a1",
                               prompt=BIG_PROMPT,
                               quota=FakeQuota({"outcome": "waiting",
                                                "reason_code":
                                                    "agnes-quota-next-day"}),
                               key=FAKE_KEY, pool_dir=run.pool)
        check("a closed quota gate waits, it never sends",
              env["reason_code"] == "agnes-quota-next-day"
              and env["outcome"] == "waiting", json.dumps(env))
    with workdir() as d:
        run = Run(d)
        env = A.dispatch_video(request(), first_frame=START_URL,
                               last_frame=END_URL, save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="seg-1", attempt_id="a1",
                               prompt=BIG_PROMPT, quota=FakeQuota(NotImplementedError(
                                   "no quota module")), key=FAKE_KEY,
                               pool_dir=run.pool)
        check("a broken quota module stops the door before any network call",
              env["reason_code"] == "agnes-quota-unavailable"
              and env["outcome"] == "error", json.dumps(env))


def test_unknown_after_timeout_is_polled_never_resubmitted():
    with workdir() as d:
        run = Run(d)
        clock = FakeClock()
        fake = FakeAgnes(now=clock, poll_answers=[(200, {"status": "running"})] * 5)
        env = video(run, transport=fake, sleep=clock.sleep, clock=clock,
                    timeout_s=40)
        rows = jobs(run.ledger, "seg-1")
        check("a job still unknown after the wait budget is held, not retried",
              env["reason_code"] == "unknown-outcome-no-retry"
              and env["outcome"] == "waiting"
              and len(fake.posts) == 1, json.dumps(env))
        check("the unknown row keeps the remote task id",
              rows[0][2] == "unknown" and rows[0][4] == "vid-1", repr(rows))


# ---------------------------------------------------------------------------

def _picks_only_agnes_request():
    return {"card_receipt": {"agnes": {"answer": "yes"},
                             "storyboard_approval": True}}


def _write_block(run_dir):
    os.makedirs(os.path.join(run_dir, "control"), exist_ok=True)
    with open(os.path.join(run_dir, "control", "card-receipt-block.json"), "w") as fh:
        json.dump({"answers": {"video_style": "Lifelike 3D",
                               "audio_style": "Soul Rise", "length": 90,
                               "video_model": "MiniMax H3"},
                   "who": "client", "at": "2026-11-30T23:29:00Z"}, fh)


def test_agnes_yes_with_minimax_h3_passes_the_card_gate_from_the_run_folder():
    for kind in ("image", "video"):
        with workdir() as d:
            run = Run(d)
            _write_block(d)
            req = _picks_only_agnes_request()
            if kind == "video":
                req["storyboard"] = approved_storyboard()
            ids = A._ids("run-t", "k", "a1")
            refused = A.gate_chain(kind, req, BIG_PROMPT, run.save, d, ids)
            check("%s: Agnes yes + MiniMax H3 opens every gate" % kind,
                  refused is None, json.dumps(refused))


def test_card_without_picks_and_without_block_still_waits():
    with workdir() as d:
        run = Run(d)
        ids = A._ids("run-t", "k", "a1")
        refused = A.gate_chain("image", _picks_only_agnes_request(), "p",
                               run.save, d, ids)
        check("no picks anywhere: CARD_UNANSWERED, waiting",
              refused is not None and refused["reason_code"] == "CARD_UNANSWERED"
              and refused["outcome"] == "waiting", json.dumps(refused))


def _write_card_receipt(run_dir, agnes):
    """control/card-receipt.json: the run folder's own recorded AGNES answer."""
    os.makedirs(os.path.join(run_dir, "control"), exist_ok=True)
    body = {"brand": "Example Brand Co"}
    if agnes is not None:
        body["agnes"] = {"answer": agnes}
    with open(os.path.join(run_dir, "control", "card-receipt.json"), "w") as fh:
        json.dump(body, fh)


def test_empty_request_takes_the_agnes_yes_from_the_run_folder():
    with workdir() as d:
        run = Run(d)
        _write_block(d)
        _write_card_receipt(d, "yes")
        ids = A._ids("run-t", "k", "a1")
        refused = A.gate_chain("image", {}, BIG_PROMPT, run.save, d, ids)
        check("empty request + run folder agnes yes + four picks: all open",
              refused is None, json.dumps(refused))


def test_a_recorded_no_in_the_request_still_refuses():
    with workdir() as d:
        run = Run(d)
        _write_block(d)
        _write_card_receipt(d, "yes")      # the folder says yes ...
        ids = A._ids("run-t", "k", "a1")
        req = {"card_receipt": {"agnes": {"answer": "no"}}}
        refused = A.gate_chain("image", req, BIG_PROMPT, run.save, d, ids)
        check("... the request's own no wins: AGNES_NOT_CHOSEN",
              refused is not None
              and refused["reason_code"] == "AGNES_NOT_CHOSEN"
              and refused["evidence"]["agnes_answer"] == "no",
              json.dumps(refused))


def test_run_folder_without_an_answer_refuses_agnes_not_chosen():
    with workdir() as d:
        run = Run(d)
        _write_block(d)
        _write_card_receipt(d, None)
        ids = A._ids("run-t", "k", "a1")
        refused = A.gate_chain("image", {}, BIG_PROMPT, run.save, d, ids)
        check("run folder with no agnes answer: AGNES_NOT_CHOSEN",
              refused is not None
              and refused["reason_code"] == "AGNES_NOT_CHOSEN"
              and refused["evidence"]["agnes_answer"] is None,
              json.dumps(refused))


# ---------------------------------------------------------------------------
# Prove: every Agnes image reply shape saves the picture; no picture errors loudly

PIC_URL = "https://platform-outputs.agnes-ai.space/img/still.png"


class FakeResp:
    def __init__(self, raw, code=200):
        self._raw, self._code = raw, code

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._raw

    def getcode(self):
        return self._code


class ImageFake:
    """Fake transport: one POST answer, scripted GET (poll) answers, downloads."""

    def __init__(self, post, polls=(), media=PNG, dl_status=200):
        self.post, self.polls = post, [tuple(p) for p in polls]
        self.media, self.dl_status = media, dl_status
        self.calls = []

    def __call__(self, method, url, key, body):
        method = str(method or "GET").upper()
        self.calls.append((method, url))
        if method == "POST":
            return 200, self.post
        if method == "GET":
            return self.polls.pop(0) if self.polls else (200, {"status": "pending"})
        if method == "DOWNLOAD":
            return self.dl_status, (self.media if self.dl_status == 200 else b"")
        raise AssertionError(method)


def image_env(fake, logical_key="still-x", sleep=None, clock=None, **kw):
    with workdir() as d:
        run = Run(d)
        extra = {}
        if sleep:
            extra = {"sleep": sleep, "clock": clock}
        env = A.dispatch_image(request(video=False), save_dir=run.save,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key=logical_key, attempt_id="a1",
                               prompt="A still.", quota=FakeQuota(),
                               key=FAKE_KEY, transport=fake, **extra, **kw)
        saved = env["evidence"].get("saved_paths") or []
        env["_saved"] = [(os.path.basename(x), open(x, "rb").read())
                         for x in saved if os.path.isfile(x)]
        env["_jobs"] = jobs(run.ledger, logical_key)
        return env


def test_download_goes_out_as_get_with_no_authorization_header():
    seen = []
    orig = A.urllib.request.urlopen
    A.urllib.request.urlopen = lambda req, timeout=None: (
        seen.append(req) or FakeResp(PNG))
    try:
        status, data = A.default_transport("DOWNLOAD", PIC_URL, FAKE_KEY, None)
        api_status, api_data = A.default_transport(
            "DOWNLOAD", A.API_BASE + "/files/x.png", FAKE_KEY, None)
    finally:
        A.urllib.request.urlopen = orig
    req = seen[0]
    check("download is a real GET", req.get_method() == "GET", req.get_method())
    check("download carries no Authorization header",
          not req.has_header("Authorization"), repr(req.header_items()))
    check("download has no body", req.data is None)
    check("download returns the bytes and status 200",
          status == 200 and data == PNG)
    check("the key never reaches a non-Agnes host",
          FAKE_KEY not in repr(req.header_items()))
    check("the Agnes API host still gets the key on a download",
          seen[1].get_header("Authorization") == "Bearer %s" % FAKE_KEY)


def test_download_failure_status_comes_back_real():
    import urllib.error
    import io as _io

    def boom(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {},
                                     _io.BytesIO(b"denied"))
    orig = A.urllib.request.urlopen
    A.urllib.request.urlopen = boom
    try:
        status, data = A.default_transport("DOWNLOAD", PIC_URL, FAKE_KEY, None)
    finally:
        A.urllib.request.urlopen = orig
    check("a refused download returns its real status", status == 401, status)


def test_empty_b64_falls_through_to_the_url():
    fake = ImageFake({"data": [{"url": PIC_URL, "b64_json": "",
                                "revised_prompt": ""}],
                      "created": 1, "task_id": "task_abc"})
    env = image_env(fake)
    check("empty b64_json + url saves the picture",
          env["outcome"] == "ok" and env["reason_code"] == "AGNES_IMAGE_OK",
          json.dumps(env, default=str)[:400])
    check("the picture came from the download",
          ("DOWNLOAD", PIC_URL) in fake.calls
          and env["_saved"] and env["_saved"][0][1] == PNG)
    check("a png is saved as .png",
          env["_saved"] and env["_saved"][0][0].endswith(".png"))


def test_invalid_nonempty_b64_falls_through_to_the_url():
    fake = ImageFake({"data": [{"url": PIC_URL, "b64_json": "!!not base64!!",
                                "revised_prompt": ""}],
                      "created": 1, "task_id": "task_abc"})
    env = image_env(fake)
    check("a non-empty b64_json that does not decode falls through to the url",
          env["outcome"] == "ok" and env["reason_code"] == "AGNES_IMAGE_OK",
          json.dumps(env, default=str)[:400])
    check("the picture came from the download after the bad b64_json",
          ("DOWNLOAD", PIC_URL) in fake.calls
          and env["_saved"] and env["_saved"][0][1] == PNG)


def test_data_entry_is_read_before_top_level_keys():
    mine, other = "https://cdn.example.invalid/mine.png", \
        "https://cdn.example.invalid/other.png"
    got = A.parse_image_reply({"url": other, "data": [{"url": mine}]})
    check("data[0] wins over a top-level url",
          got == {"kind": "url", "url": mine}, repr(got))
    got = A.parse_image_reply({"image_url": other,
                               "images": [{"image_url": mine}]})
    check("images[0] wins over a top-level image_url",
          got == {"kind": "url", "url": mine}, repr(got))
    got = A.parse_image_reply({"url": other})
    check("a top-level url still works when there is no data entry",
          got == {"kind": "url", "url": other}, repr(got))


def test_the_key_does_not_follow_a_redirect():
    import urllib.request as ur
    seen = []
    orig = A.urllib.request.urlopen
    A.urllib.request.urlopen = lambda req, timeout=None: (
        seen.append(req) or FakeResp(b"{}"))
    try:
        A.default_transport("POST", A.API_BASE + "/images/generations",
                            FAKE_KEY, {"a": 1})
        A.default_transport("DOWNLOAD", A.API_BASE + "/files/x.png",
                            FAKE_KEY, None)
    finally:
        A.urllib.request.urlopen = orig
    for req in seen:
        check("the Agnes host call carries the key",
              req.get_header("Authorization") == "Bearer %s" % FAKE_KEY)
        moved = ur.HTTPRedirectHandler().redirect_request(
            req, None, 302, "Found", {}, "https://other.example.invalid/x")
        check("a redirect to another host does not carry the key",
              moved is not None and not moved.has_header("Authorization")
              and FAKE_KEY not in repr(moved.header_items()),
              repr(moved.header_items() if moved else None))


def test_a_real_network_connect_is_refused_by_the_guard():
    import socket
    s = socket.socket()
    try:
        try:
            s.connect(("203.0.113.9", 80))     # TEST-NET-3: never routable
            reached = True
        except AssertionError:
            reached = False
        except OSError:
            reached = True                     # the guard did not stop it
    finally:
        s.close()
    check("the socket guard refuses a non-local connect", not reached)


def test_every_reply_shape_saves_the_picture():
    import base64 as b64
    enc = b64.b64encode(PNG).decode()
    shapes = {
        "data-list-b64": {"data": [{"b64_json": enc}]},
        "data-list-b64-prefixed": {"data": [{"b64_json":
                                             "data:image/png;base64," + enc}]},
        "data-list-url": {"data": [{"url": PIC_URL}]},
        "data-list-image_url": {"data": [{"image_url": PIC_URL}]},
        "data-list-image_url-object": {"data": [{"image_url": {"url": PIC_URL}}]},
        "data-skips-empty-first": {"data": [{"b64_json": ""}, {"url": PIC_URL}]},
        "data-object-images": {"data": {"images": [{"url": PIC_URL}]}},
        "data-object-data": {"data": {"data": [{"b64_json": enc}]}},
        "top-images": {"images": [{"url": PIC_URL}]},
        "top-level-url": {"url": PIC_URL},
        "output-data": {"output": {"data": [{"url": PIC_URL}]}},
        "result-images": {"result": {"images": [{"b64_json": enc}]}},
        "result-top-keys": {"result": {"image_url": PIC_URL}},
    }
    for name, post in shapes.items():
        env = image_env(ImageFake(post), logical_key="s-" + name)
        check("shape %s saves the picture" % name,
              env["outcome"] == "ok" and env["_saved"]
              and env["_saved"][0][1] == PNG,
              json.dumps(env, default=str)[:300])
        check("shape %s settles the ledger row" % name,
              env["_jobs"] and env["_jobs"][0][2] == "reconciled",
              repr(env["_jobs"]))


def test_a_jpeg_is_saved_as_jpg():
    env = image_env(ImageFake({"data": [{"url": PIC_URL}]}, media=JPEG))
    check("a jpeg is saved with the .jpg extension",
          env["outcome"] == "ok" and env["_saved"]
          and env["_saved"][0][0].endswith(".jpg"), json.dumps(env, default=str)[:300])


def test_a_jpeg_keyframe_saved_by_dispatch_image_is_found_by_the_readers():
    """The whole chain: a JPEG reply goes through dispatch_image into the clip's
    folder under the keyframe's logical key; the file name it gets is the one
    every reader looks for (frame_picture_path, the approved-picture binding)."""
    from pathlib import Path
    from frame_support import approved_frames as AF
    with workdir() as d:
        run = Run(d)
        seg = os.path.join(d, "generation", "segments", "segment-2")
        env = A.dispatch_image(request(video=False), save_dir=seg,
                               ledger_db=run.ledger, run_id="run-t",
                               logical_key="keyframe-seg-2-start", attempt_id="a1",
                               prompt="A still.", quota=FakeQuota(), run_dir=d,
                               key=FAKE_KEY,
                               transport=ImageFake({"data": [{"url": PIC_URL}]},
                                                   media=JPEG))
        saved = (env["evidence"].get("saved_paths") or [None])[0]
        check("the keyframe still is saved", env["outcome"] == "ok" and saved,
              json.dumps(env, default=str)[:300])
        check("the exact file name is keyframe-seg-2-start.jpg",
              saved and os.path.basename(saved) == "keyframe-seg-2-start.jpg"
              and os.path.dirname(saved) == seg, repr(saved))
        found = A.frame_picture_path(d, 2, "start")
        check("frame-urls' picture lookup finds the saved file",
              saved and Path(found) == Path(saved), "%r vs %r" % (found, saved))
        check("the approved-picture binding names the same file",
              saved and Path(AF.segment_path(d, 2, "start")) == Path(saved),
              repr(AF.segment_path(d, 2, "start")))


def test_pending_task_is_polled_then_parsed_again():
    clock = FakeClock()
    clock.t = 0.0
    done = {"status": "completed", "data": [{"url": PIC_URL}]}
    fake = ImageFake({"task_id": "task_9", "status": "queued"},
                     polls=[(200, {"status": "processing"}), (200, done)])
    env = image_env(fake, sleep=clock.sleep, clock=clock)
    gets = [c for c in fake.calls if c[0] == "GET"]
    check("a pending task is polled twice", len(gets) == 2, repr(fake.calls))
    check("the poll names the task id", "task_9" in gets[0][1])
    check("the poll names the image model", "model_name=%s" % A.IMAGE_MODEL in gets[0][1],
          gets[0][1])
    check("polls are at least 15 s apart", clock.t >= A.POLL_MIN_S, clock.t)
    check("the finished poll answer is parsed and saved",
          env["outcome"] == "ok" and env["_saved"]
          and env["_saved"][0][1] == PNG, json.dumps(env, default=str)[:300])


def test_a_pending_task_that_never_finishes_fails_by_name():
    clock = FakeClock()
    clock.t = 0.0
    fake = ImageFake({"id": "task_1", "status": "pending"})
    env = image_env(fake, sleep=clock.sleep, clock=clock, timeout_s=40)
    check("a never-finishing task is held as unknown, never retried",
          env["outcome"] == "waiting"
          and env["reason_code"] == "unknown-outcome-no-retry"
          and env["evidence"].get("task_id") == "task_1"
          and env["evidence"].get("resubmitted") is False,
          json.dumps(env, default=str)[:300])
    check("the ledger row is unknown, not failed (a retry cannot submit again)",
          env["_jobs"] and env["_jobs"][0][2] == "unknown"
          and env["_jobs"][0][3] != "failed", repr(env["_jobs"]))
    check("nothing is saved", not env["_saved"])


def test_a_poll_timeout_does_not_give_the_quota_unit_back():
    closed = []
    orig = A._close_quota
    A._close_quota = lambda q, row, outcome: closed.append(outcome)
    try:
        clock = FakeClock()
        clock.t = 0.0
        image_env(ImageFake({"id": "task_1", "status": "pending"}),
                  sleep=clock.sleep, clock=clock, timeout_s=40)
    finally:
        A._close_quota = orig
    check("a timed-out poll never settles the quota row as failed",
          closed == [None], repr(closed))


def test_a_refused_status_check_goes_through_the_vendor_stop():
    for code, reason in ((402, "AGNES_QUOTA_EXHAUSTED"),
                         (401, "AGNES_KEY_REFUSED"),
                         (403, "AGNES_KEY_REFUSED")):
        clock = FakeClock()
        clock.t = 0.0
        marked = []
        orig = A._record_vendor_402
        A._record_vendor_402 = lambda q: marked.append(1) or "2026-12-01"
        try:
            fake = ImageFake({"task_id": "task_4", "status": "pending"},
                             polls=[(code, {"error": {"code": "x",
                                                      "message": "m"}})])
            env = image_env(fake, sleep=clock.sleep, clock=clock,
                            logical_key="refused-%d" % code)
        finally:
            A._record_vendor_402 = orig
        check("a %d on the status check names %s" % (code, reason),
              env["outcome"] == "rejected" and env["reason_code"] == reason,
              json.dumps(env, default=str)[:300])
        check("a 402 marks the quota day exhausted, others do not",
              bool(marked) == (code == 402), repr(marked))
        check("it is not reported as a download failure",
              env["reason_code"] != "AGNES_IMAGE_DOWNLOAD_FAILED")
        check("nothing is saved", not env["_saved"])


def test_a_pending_task_that_fails_is_named():
    clock = FakeClock()
    clock.t = 0.0
    fake = ImageFake({"task_id": "task_7", "status": "queued"},
                     polls=[(200, {"status": "failed", "error": "x"})])
    env = image_env(fake, sleep=clock.sleep, clock=clock)
    check("a failed task -> AGNES_IMAGE_TASK_FAILED",
          env["outcome"] == "error"
          and env["reason_code"] == "AGNES_IMAGE_TASK_FAILED",
          json.dumps(env, default=str)[:300])
    check("nothing is saved", not env["_saved"])


def test_a_200_download_that_is_not_a_picture_fails_by_name():
    env = image_env(ImageFake({"data": [{"url": PIC_URL}]},
                              media=b"<html>not a picture</html>"))
    check("200 bytes that are no PNG or JPEG -> AGNES_IMAGE_DOWNLOAD_FAILED",
          env["outcome"] == "error"
          and env["reason_code"] == "AGNES_IMAGE_DOWNLOAD_FAILED"
          and env["evidence"].get("not_an_image") is True,
          json.dumps(env, default=str)[:300])
    check("nothing is saved", not env["_saved"])


def test_b64_decoding_is_strict():
    import base64 as b64
    enc = b64.b64encode(PNG).decode()
    dirty = enc[:12] + "!!" + enc[12:]
    # A lenient decoder would drop the two stray characters and save a picture.
    check("the dirty b64 would decode to the picture if decoding were lenient",
          b64.b64decode(dirty) == PNG)
    env = image_env(ImageFake({"data": [{"b64_json": dirty}]}),
                    logical_key="b64-dirty")
    check("stray characters in b64_json -> AGNES_IMAGE_B64_INVALID",
          env["outcome"] == "error"
          and env["reason_code"] == "AGNES_IMAGE_B64_INVALID",
          json.dumps(env, default=str)[:300])
    check("nothing is saved", not env["_saved"])


def test_a_refused_or_broken_download_fails_by_name():
    for code in (401, 502):
        fake = ImageFake({"data": [{"url": PIC_URL, "b64_json": ""}]},
                         dl_status=code)
        env = image_env(fake, logical_key="dl-%d" % code)
        ev = env["evidence"]
        check("download HTTP %d -> AGNES_IMAGE_DOWNLOAD_FAILED" % code,
              env["outcome"] == "error"
              and env["reason_code"] == "AGNES_IMAGE_DOWNLOAD_FAILED"
              and ev.get("http_status") == code
              and ev.get("host") == "platform-outputs.agnes-ai.space",
              json.dumps(env, default=str)[:400])
        check("failed download saves nothing and fails the ledger row",
              not env["_saved"] and env["_jobs"][0][3] == "failed",
              repr(env["_jobs"]))
        check("the vague message is gone",
              "carried no image bytes" not in env.get("next_action", "")
              and "carried no image bytes" not in json.dumps(env, default=str))


def test_a_reply_with_no_picture_errors_loudly_with_its_shape():
    env = image_env(ImageFake({"data": [{"revised_prompt": "x"}], "created": 5,
                               "secret_note": "do-not-echo-this-value"}))
    check("no picture -> AGNES_IMAGE_SHAPE_UNKNOWN",
          env["outcome"] == "error"
          and env["reason_code"] == "AGNES_IMAGE_SHAPE_UNKNOWN",
          json.dumps(env, default=str)[:300])
    blob = json.dumps(env, default=str)
    check("evidence names key paths, types and lengths",
          "$.data array len=1" in blob and "$.created int" in blob)
    check("evidence never echoes a reply value",
          "do-not-echo-this-value" not in blob)
    check("nothing is saved", not env["_saved"])


def test_a_bad_b64_errors_by_name():
    env = image_env(ImageFake({"data": [{"b64_json": "!!!not base64!!!"}]}))
    check("bad b64_json -> AGNES_IMAGE_B64_INVALID",
          env["outcome"] == "error"
          and env["reason_code"] == "AGNES_IMAGE_B64_INVALID",
          json.dumps(env, default=str)[:300])
    import base64 as b64
    env = image_env(ImageFake({"data": [{"b64_json":
                                         b64.b64encode(b"not a picture").decode()}]}),
                    logical_key="b64-nonimage")
    check("decoded bytes that are no picture -> AGNES_IMAGE_B64_INVALID",
          env["reason_code"] == "AGNES_IMAGE_B64_INVALID",
          json.dumps(env, default=str)[:300])


def test_video_download_failure_names_the_status():
    with workdir() as d:
        run = Run(d)
        fake = FakeAgnes()
        orig = fake.__call__

        def dl(method, url, key, body):
            if str(method).upper() == "DOWNLOAD":
                return 401, b""
            return orig(method, url, key, body)
        clock = FakeClock()
        env = video(run, transport=dl, sleep=clock.sleep, clock=clock)
        check("a refused clip download names the HTTP status",
              env["outcome"] == "error" and "401" in env["next_action"],
              json.dumps(env, default=str)[:300])


def test_no_check_failed():
    """Last, so both runners see every FAIL the checks above recorded."""
    assert not FAILS, "failed checks: %s" % FAILS


TESTS = sorted((globals()[n] for n in list(globals())
                if n.startswith("test_") and callable(globals()[n])),
               key=lambda f: f.__code__.co_firstlineno)


def _arm_guard():
    """The pytest autouse guard (conftest.py), for a script-style run."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "agnes_dispatch_conftest", os.path.join(HERE, "conftest.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.arm()


def main():
    _arm_guard()
    for name in TESTS:
        try:
            name()
        except Exception as exc:                          # noqa: BLE001
            check("%s raised" % name.__name__, False,
                  "%s: %s" % (type(exc).__name__, exc))
    print("\n%d checks failed" % len(FAILS))
    if FAILS:
        for f in FAILS:
            print("  FAILED: %s" % f)
        return 1
    print("all %d tests passed" % len(TESTS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
