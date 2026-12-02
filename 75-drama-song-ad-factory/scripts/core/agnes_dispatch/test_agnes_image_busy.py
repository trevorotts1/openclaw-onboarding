"""Agnes still: a busy refusal never uses up the attempt budget, and the door paces itself.

Seen live on a client box: Agnes answered a burst of picture calls with
``rate_limit_exceeded`` (HTTP 429, nothing created, nothing charged). Each
refusal was settled as a failed attempt, so after a few the logical key hit its
repair cap and the agent invented new keys (``segment-1-end-r2``) whose files
no reader finds. These tests pin the fix:

* a busy refusal (429 / 503 / a rate-limit code) is recorded as ``provider_busy``
  and is invisible to the attempt ordinal and the repair cap;
* a REAL failed attempt still counts (the cap is not removed);
* the door serializes its own still submits, backs off with jitter, honours
  Retry-After, and shares the wait with every lane on the key pool;
* the real transport carries the Retry-After header through.

stdlib only; every vendor call is a fake transport.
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
import http.server
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))                 # core/

import agnes_dispatch.agnes_dispatch as A   # noqa: E402
import spend_ledger as L                     # noqa: E402

FAKE_KEY = "cpk-FAKE-KEY-busy-never-a-real-key"
PNG = b"\x89PNG\r\n\x1a\nFAKE-PNG-BYTES"
RATE_LIMIT = {"error": {"code": "rate_limit_exceeded", "message": "rpm"}}
OK_REPLY = {"data": [{"url": "https://cdn.example.invalid/still.png"}]}
NO_JITTER = lambda span: 0.0                                  # noqa: E731


class Transport:
    """Scripted vendor: POST answers come off a list, then 200."""

    def __init__(self, answers=()):
        self.answers = list(answers)
        self.posts = 0
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def __call__(self, method, url, key, body):
        if method == "POST":
            with self._lock:
                self.posts += 1
                self.active += 1
                self.max_active = max(self.max_active, self.active)
            try:
                time.sleep(0.01)                  # a real overlap would show
                if self.answers:
                    return self.answers.pop(0)
                return 200, dict(OK_REPLY)
            finally:
                with self._lock:
                    self.active -= 1
        if method == "DOWNLOAD":
            return 200, PNG
        raise AssertionError("unexpected transport method %r" % method)


class Quota:
    def __init__(self, root):
        self.path = os.path.join(root, "quota", "agnes-quota.sqlite3")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.settled = []

    def reserve(self, kind=None, units=None, run_id=None, logical_key=None):
        return {"outcome": "ok", "row_id": len(self.settled) + 1}

    def state_path(self):
        return self.path

    def settle(self, row_id, outcome, seconds_used=None):
        self.settled.append((row_id, outcome))


def request():
    return {"card_receipt": {
        "answers": {"video_style": "2D Hand-Painted", "audio_style": "Soul Ballad",
                    "length": "60 seconds", "video_model": "MiniMax H3 768P"},
        "who": "trevor", "at": "2026-10-13T00:00:00Z",
        "agnes": {"answer": "yes", "at": "2026-10-13T00:00:00Z"}}}


class Run:
    def __init__(self, root, repair_cap=2):
        self.root = root
        self.save = os.path.join(root, "seg")
        self.ledger = os.path.join(root, "control", "spend.sqlite3")
        os.makedirs(self.save, exist_ok=True)
        os.makedirs(os.path.dirname(self.ledger), exist_ok=True)
        L.init_run(self.ledger, "run-t", 100, repair_cap=repair_cap)
        self.quota = Quota(root)
        self.sleeps = []

    def still(self, transport, logical_key="keyframe-seg-1-end", attempt_id="",
              sleep=None, **kw):
        return A.dispatch_image(
            request(), save_dir=self.save, ledger_db=self.ledger,
            run_id="run-t", logical_key=logical_key, attempt_id=attempt_id,
            prompt="A still.", quota=self.quota, key=FAKE_KEY,
            transport=transport, sleep=sleep or self.sleeps.append,
            jitter=NO_JITTER, **kw)

    def rows(self, logical_key="keyframe-seg-1-end"):
        conn = sqlite3.connect(self.ledger)
        try:
            return conn.execute(
                "SELECT attempt_id,attempt_no,state,final_outcome,outcome_class,"
                "auth_ref FROM jobs WHERE logical_key=? ORDER BY rowid",
                (logical_key,)).fetchall()
        finally:
            conn.close()


def _fresh():
    """Pace state is shared per quota folder; every test gets its own."""
    return tempfile.TemporaryDirectory(prefix="agnes-busy-")


# ---------------------------------------------------------------------------
# 1. a busy refusal never consumes the attempt budget

def test_busy_refusals_never_use_up_the_attempt_budget():
    with _fresh() as d:
        run = Run(d, repair_cap=2)
        for i in range(5):                       # far more than cap + 1
            env = run.still(Transport([(429, RATE_LIMIT)] * A.IMAGE_BUSY_TRIES))
            assert env["outcome"] == "waiting", env
            assert env["reason_code"] == A.AGNES_IMAGE_BUSY, env
            assert env["evidence"]["counted_against_attempt_budget"] is False
            assert env["evidence"]["outcome_class"] == "provider_busy"
            assert env["evidence"]["generated"] is False
        ok = run.still(Transport())              # the SAME logical key works
        assert ok["outcome"] == "ok", ok
        rows = run.rows()
        assert len(rows) == 6
        assert [r[4] for r in rows[:5]] == ["provider_busy"] * 5
        assert all(r[3] == "failed" for r in rows[:5])
        assert rows[5][1] == 1 and rows[5][2] == "reconciled" and rows[5][3] == "succeeded"
        assert len({r[0] for r in rows}) == 6    # every attempt id distinct
        assert os.path.isfile(os.path.join(run.save, "keyframe-seg-1-end.png"))


def test_the_busy_message_says_same_key_new_attempt_never_a_new_key():
    with _fresh() as d:
        run = Run(d)
        env = run.still(Transport([(429, RATE_LIMIT)] * A.IMAGE_BUSY_TRIES))
        text = env["next_action"]
        assert "SAME" in text and "keyframe-seg-1-end" in text
        assert "Never invent a new logical key" in text
        assert FAKE_KEY not in json.dumps(env)


def test_busy_unit_of_quota_is_given_back():
    with _fresh() as d:
        run = Run(d)
        run.still(Transport([(429, RATE_LIMIT)] * A.IMAGE_BUSY_TRIES))
        assert run.quota.settled == [(1, "failed")], run.quota.settled


def test_a_503_and_a_rate_limit_code_on_another_status_are_busy_too():
    with _fresh() as d:
        run = Run(d)
        assert A.is_busy_refusal(503, {})
        assert A.is_busy_refusal(400, RATE_LIMIT)
        assert not A.is_busy_refusal(402, {"error": {"code": "quota"}})
        assert not A.is_busy_refusal(400, {"error": {"code": "bad_request"}})
        env = run.still(Transport([(503, {})] * A.IMAGE_BUSY_TRIES))
        assert env["reason_code"] == A.AGNES_IMAGE_BUSY


def test_a_real_failed_attempt_still_counts_against_the_budget():
    """The cap is not removed: three real failures use the whole allowance."""
    with _fresh() as d:
        run = Run(d, repair_cap=2)
        bad = {"error": {"code": "bad_request", "message": "no"}}
        for _ in range(3):                       # attempts 1, 2, 3 (cap 2 repairs)
            env = run.still(Transport([(400, bad)]))
            assert env["reason_code"] == "bad_request", env
        env = run.still(Transport())
        assert env["outcome"] == "rejected" and env["reason_code"] == "REPAIR_CAP", env
        assert [r[1] for r in run.rows()] == [1, 2, 3]


def test_a_busy_refusal_between_real_attempts_does_not_shift_the_count():
    with _fresh() as d:
        run = Run(d, repair_cap=2)
        bad = {"error": {"code": "bad_request", "message": "no"}}
        run.still(Transport([(400, bad)]))                       # real 1
        run.still(Transport([(429, RATE_LIMIT)] * A.IMAGE_BUSY_TRIES))   # busy
        run.still(Transport([(400, bad)]))                       # real 2
        run.still(Transport([(429, RATE_LIMIT)] * A.IMAGE_BUSY_TRIES))   # busy
        env = run.still(Transport([(400, bad)]))                 # real 3
        assert env["reason_code"] == "bad_request", env
        assert run.still(Transport())["reason_code"] == "REPAIR_CAP"
        counted = [r for r in run.rows() if r[4] != "provider_busy"]
        assert [r[1] for r in counted] == [1, 2, 3]


def test_a_busy_refusal_gives_the_round_authorization_back():
    """An authorized retake that met a busy refusal is not spent."""
    with _fresh() as d:
        run = Run(d)
        first = run.still(Transport())
        assert first["outcome"] == "ok"
        digest = L.digest_request({"request": request(), "prompt": "A still."})
        planned = L.plan(run.ledger, "run-t", "keyframe-seg-1-end", "", digest, 0,
                         stage="agnes-image", auth_ref="auth-1", owner="t")
        assert planned["outcome"] == "ok", planned
        aid = planned["attempt_id"]
        L.reserve(run.ledger, "run-t", "keyframe-seg-1-end", aid, owner="t")
        fin = A._settle(run.ledger, "run-t", "keyframe-seg-1-end", aid, "t",
                        "reserved", "failed", 0, outcome_class="provider_busy")
        assert fin["outcome"] == "ok", fin
        again = L.plan(run.ledger, "run-t", "keyframe-seg-1-end", "", digest, 0,
                       stage="agnes-image", auth_ref="auth-1", owner="t")
        assert again["outcome"] == "ok", again   # not DUPLICATE_AUTHORIZATION
        assert again["attempt_id"] != aid


def test_provider_busy_cannot_be_a_success():
    with _fresh() as d:
        run = Run(d)
        planned = L.plan(run.ledger, "run-t", "k", "", "dig", 0, owner="t")
        out = L.reconcile(run.ledger, "run-t", "k", planned["attempt_id"],
                          "succeeded", 0, outcome_class="provider_busy")
        assert out["reason_code"] == "BAD_OUTCOME_CLASS"


# ---------------------------------------------------------------------------
# 2. the door paces its own still calls

def test_backoff_honours_retry_after_and_doubles_with_jitter():
    with _fresh() as d:
        run = Run(d)
        answers = [(429, dict(RATE_LIMIT, _retry_after_s=45))] + \
                  [(429, RATE_LIMIT)] * 2
        env = run.still(Transport(answers))
        assert env["outcome"] == "ok", env
        waits = [s for s in run.sleeps if s > 5]
        # never under Retry-After, then the doubling schedule (10 -> 20 -> 40)
        assert len(waits) == 3, waits
        for got, want in zip(waits, (45.0, 20.0, 40.0)):
            assert want - 0.5 <= got <= want, waits
    assert A._busy_wait_s(1, None, lambda span: span) == 10.0 * 1.25
    assert A._busy_wait_s(3, None, NO_JITTER) == 40.0
    assert A._busy_wait_s(9, None, NO_JITTER) == A.IMAGE_BACKOFF_MAX_S
    assert A._busy_wait_s(1, 90, NO_JITTER) == 90.0


def test_retry_after_is_read_from_the_body_forms_a_transport_can_carry():
    assert A.retry_after_s({"_retry_after_s": 7}) == 7.0
    assert A.retry_after_s({"error": {"retry_after": "12"}}) == 12.0
    assert A.retry_after_s({"retry_after": 0}) is None
    assert A.retry_after_s({"retry_after": True}) is None
    assert A.retry_after_s("nope") is None


def test_jitter_is_applied_so_lanes_do_not_return_in_step():
    seen = []

    def jitter(span):
        seen.append(span)
        return span / 2
    assert A._busy_wait_s(1, None, jitter) == 10.0 + 1.25
    assert seen == [2.5]


def test_parallel_stills_are_submitted_one_at_a_time():
    with _fresh() as d:
        run = Run(d)
        fake = Transport()
        out = []

        def lane(i):
            out.append(run.still(fake, logical_key="keyframe-seg-%d-end" % i,
                                 sleep=lambda s: None))
        threads = [threading.Thread(target=lane, args=(i,)) for i in range(1, 7)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert [e["outcome"] for e in out] == ["ok"] * 6, out
        assert fake.posts == 6 and fake.max_active == 1, fake.max_active


def test_lanes_in_separate_processes_are_serialized_by_the_file_lock():
    """Threads share a lock; separate PROCESSES (the real parallel lanes) only
    share the quota folder, so the file lock alone must keep them one at a time."""
    import subprocess
    script = (
        "import json, sys, time\n"
        "sys.path.insert(0, %r)\n"
        "import agnes_dispatch.agnes_dispatch as A\n"
        "pool, log = sys.argv[1], sys.argv[2]\n"
        "def transport(method, url, key, body):\n"
        "    with open(log, 'a') as f: f.write('start %%.4f\\n' %% time.time())\n"
        "    time.sleep(0.4)\n"
        "    with open(log, 'a') as f: f.write('end %%.4f\\n' %% time.time())\n"
        "    return 200, {}\n"
        "A._submit_image(transport, 'k', {}, pool, lambda s: None, lambda x: 0.0)\n"
    ) % os.path.dirname(HERE)
    with _fresh() as d:
        pool, log = os.path.join(d, "pool"), os.path.join(d, "events.log")
        procs = [subprocess.Popen([sys.executable, "-c", script, pool, log])
                 for _ in range(3)]
        for p in procs:
            assert p.wait(timeout=120) == 0
        events = sorted((float(t), kind) for kind, t in
                        (ln.split() for ln in open(log).read().splitlines()))
        depth = 0
        for _t, kind in events:
            depth += 1 if kind == "start" else -1
            assert depth <= 1, "two processes were in a submit at once: %s" % events
        assert len(events) == 6


def test_a_second_still_waits_the_minimum_gap():
    with _fresh() as d:
        run = Run(d)
        assert run.still(Transport(), logical_key="keyframe-seg-1-start")["outcome"] == "ok"
        run.sleeps.clear()
        assert run.still(Transport(), logical_key="keyframe-seg-1-end")["outcome"] == "ok"
        gap = [s for s in run.sleeps if s > 0]
        assert gap and 0 < gap[0] <= A.IMAGE_MIN_GAP_S, run.sleeps


def test_a_busy_answer_makes_every_lane_wait_not_just_the_one_that_met_it():
    with _fresh() as d:
        run = Run(d)
        run.still(Transport([(429, dict(RATE_LIMIT, _retry_after_s=60))]
                            * A.IMAGE_BUSY_TRIES))
        run.sleeps.clear()
        other = run.still(Transport(), logical_key="keyframe-seg-2-end")
        assert other["outcome"] == "ok"
        assert run.sleeps and max(run.sleeps) > 30, run.sleeps   # the shared stamp


def test_a_huge_retry_after_never_stalls_the_lanes_for_that_long():
    """Retry-After above the cap answers busy at once and holds lanes only for the cap."""
    with _fresh() as d:
        run = Run(d)
        fake = Transport([(429, dict(RATE_LIMIT, _retry_after_s=3600))] * 10)
        env = run.still(fake)
        assert env["outcome"] == "waiting", env
        assert env["reason_code"] == A.AGNES_IMAGE_BUSY, env
        assert fake.posts == 1, fake.posts          # no retry loop inside the lock
        assert not run.sleeps or max(run.sleeps) <= A.IMAGE_BACKOFF_MAX_S * 1.2
        run.sleeps.clear()
        other = run.still(Transport(), logical_key="keyframe-seg-2-end")
        assert other["outcome"] == "ok", other
        # the next lane waited the capped hold, never the vendor's 3600
        assert run.sleeps and max(run.sleeps) <= A.IMAGE_BACKOFF_MAX_S + 1, run.sleeps


def test_the_busy_tries_are_bounded():
    with _fresh() as d:
        run = Run(d)
        fake = Transport([(429, RATE_LIMIT)] * 50)
        run.still(fake)
        assert fake.posts == A.IMAGE_BUSY_TRIES


# ---------------------------------------------------------------------------
# 3. the real transport carries Retry-After (loopback server, no network)

def test_default_transport_carries_the_retry_after_header():
    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps(RATE_LIMIT).encode()
            self.send_response(429)
            self.send_header("Retry-After", "7")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        status, payload = A.default_transport(
            "POST", "http://127.0.0.1:%d/v1/images/generations" % server.server_port,
            FAKE_KEY, {"prompt": "x"})
    finally:
        server.shutdown()
        server.server_close()
    assert status == 429 and payload["_retry_after_s"] == 7.0, payload
    assert A.is_busy_refusal(status, payload)
    assert A.retry_after_s(payload) == 7.0


if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
