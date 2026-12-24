#!/usr/bin/env python3
"""U26 -- Instant start.

While an interview is open for this box the box asks the worker "anything
new?" every 5 seconds; otherwise every 60 seconds; the fast pace ends 30
minutes after the last answer. AT28: from Submit to the first unit `started`
is under 10 seconds on a box that is online (70 seconds when the box had no
open interview). All of it runs offline: a local HTTP server stands in for
the worker, a recording stub stands in for the engine launcher, and a fake
clock drives the watch loop. Nothing in the repository schedules a real
timer here.
"""
from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import pathlib
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import types
import urllib.parse
import uuid

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]                      # .../presentations/scripts
PRES = HERE.parents[3]                         # .../presentations
REPO = PRES.parents[3]                         # repo root
BRIDGE = PRES / "intake" / "interview-app" / "bridge"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(BRIDGE) not in sys.path:
    sys.path.insert(0, str(BRIDGE))

import intake_bridge as ib  # noqa: E402
import launch_ledger as _ll  # noqa: E402
import presentation_job.lease as real_lease  # noqa: E402

ADMIN = "u26-test-admin-token"
COMPANY = "acme"
INSTALL = "inst-1"
FAST_POLICY = {"backoff_base_s": 0.0, "backoff_cap_s": 0.0, "max_attempts": 10,
               "notify_thresholds": (50, 70), "claim_ttl_s": 120.0}


# --------------------------------------------------------------------------
# fixtures and fakes
# --------------------------------------------------------------------------

def intake_record(session_id: str) -> dict:
    """A complete signature intake (the interview is already done; the run
    dir carries working/copy/sp_intake.json, as in test_pres008)."""
    return {
        "intake_session_id": session_id,
        "deck_type": "signature_presentation",
        "presentation_type": "signature",
        "requester_chat_id": "12345",
        "answers": {"presentation_type": "signature", "offer_name": "X"},
        "deck_brief": {"OFFER_NAME": "X", "NAMED_METHODOLOGY": "Method",
                       "TRANSFORMATION_PROMISE": "Improve", "TIME_TO_RESULT": "8 weeks",
                       "AUDIENCE": "Founders", "CTA_ACTION": "Book", "TONE": "Clear",
                       "FINAL_PRICE": "$10"},
        "pre_presentation_capture": {"PRESENTATION_TYPE": "signature",
                                     "WANT_SALES_CHECKOUT": "no", "WANT_VSL_PAGE": "no",
                                     "WANT_EMAIL_SEQUENCES": "no", "WANT_MOTION_GRAPHICS": "no"},
    }


class FakeClock:
    """time.monotonic / time.time / time.sleep for the bridge module. sleep()
    runs any events scheduled inside the sleep interval at their exact time."""

    def __init__(self):
        self.now = 0.0
        self.wall0 = time.time()
        self.events: list = []
        self._seq = 0
        self.sleeps: list = []

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.wall0 + self.now

    def schedule(self, at: float, fn) -> None:
        self._seq += 1
        self.events.append((float(at), self._seq, fn))

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        end = self.now + max(0.0, float(seconds))
        while True:
            due = sorted((e for e in self.events if e[0] <= end), key=lambda e: (e[0], e[1]))
            if not due:
                break
            ev = due[0]
            self.events.remove(ev)
            self.now = max(self.now, ev[0])
            ev[2]()
        self.now = end


class FakeLauncher:
    """Stands in for presentation_job.launcher.dispatch_new."""

    def __init__(self, world):
        self.world = world
        self.calls: list = []
        self.error: str | None = None
        self.alive = True          # alive: writes .engine.pid naming this live process

    def dispatch_new(self, run_dir, client=None, deck_type=None, background=True,
                     requested_parallel=None, mode=None):
        self.calls.append({"run_dir": str(run_dir), "at": self.world.clock.now,
                           "client": client, "deck_type": deck_type})
        if self.error:
            raise RuntimeError(self.error)
        if self.alive:
            pathlib.Path(run_dir, ".engine.pid").write_text(str(os.getpid()), encoding="utf-8")
            return 4242
        return 5252  # a pid-shaped number that names no live worker


class FakeWorker:
    """A local HTTP server speaking the worker endpoints the bridge uses."""

    def __init__(self, clock: FakeClock):
        self.clock = clock
        self.lock = threading.Lock()
        self.intakes: dict = {}                 # session_id -> stored_at
        self.sessions: dict = {}                # token -> {"answered": [...], "state": str}
        self.session_of_sid: dict = {}          # session_id -> token
        self.list_times: list = []              # fake time of each list request
        self.list_auth_ok: list = []            # admin token present?
        self.session_look_times: list = []      # (fake time, token)
        self.fail_list = 0                      # answer 500 to next N list requests
        self.drop_list = 0                      # drop the connection on next N list requests
        self.mints: list = []
        self.renews: list = []
        worker = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):  # keep test output quiet
                return

            def do_GET(self):
                worker._get(self)

            def do_POST(self):
                worker._post(self)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    # -- request handling ---------------------------------------------------
    @staticmethod
    def _send(handler, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        try:
            handler.send_response(code)
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", str(len(body)))
            handler.end_headers()
            handler.wfile.write(body)
        except OSError:
            pass

    @staticmethod
    def _drop(handler) -> None:
        handler.close_connection = True
        try:
            handler.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            handler.connection.close()
        except OSError:
            pass

    @staticmethod
    def _body(handler) -> dict:
        n = int(handler.headers.get("content-length") or 0)
        raw = handler.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            return {}

    def _get(self, handler) -> None:
        parsed = urllib.parse.urlsplit(handler.path)
        if parsed.path == "/api/intake/list":
            drop = fail = False
            with self.lock:
                self.list_times.append(self.clock.now)
                self.list_auth_ok.append(handler.headers.get("authorization") == f"Bearer {ADMIN}")
                if self.drop_list > 0:
                    self.drop_list -= 1
                    drop = True
                elif self.fail_list > 0:
                    self.fail_list -= 1
                    fail = True
                else:
                    qs = urllib.parse.parse_qs(parsed.query)
                    for sid in qs.get("ack", []):
                        self.intakes.pop(sid, None)
                    rows = [{"session_id": sid, "stored_at": ts}
                            for sid, ts in sorted(self.intakes.items())]
                    out = {"intakes": rows, "truncated": False}
            if drop:
                self._drop(handler)
            elif fail:
                self._send(handler, 500, {"error": "boom"})
            else:
                self._send(handler, 200, out)
            return
        if parsed.path == "/api/intake":
            sid = (urllib.parse.parse_qs(parsed.query).get("id") or [""])[0]
            self._send(handler, 200, {"intake": intake_record(sid)})
            return
        if parsed.path.startswith("/api/sessions/"):
            token = parsed.path.rsplit("/", 1)[1]
            with self.lock:
                self.session_look_times.append((self.clock.now, token))
                state = dict(self.sessions[token]) if token in self.sessions else None
                expires = int(self.clock.time()) + 7 * 86400
            if state is None:
                self._send(handler, 404, {"error": "not found"})
            elif state["state"] == "expired":
                self._send(handler, 410, {"error": "expired"})
            elif state["state"] == "complete":
                self._send(handler, 409, {"error": "complete"})
            else:
                self._send(handler, 200, {"status": "open",
                                          "answered": list(state.get("answered") or []),
                                          "expires_at": expires})
            return
        self._send(handler, 404, {"error": "no such route"})

    def _post(self, handler) -> None:
        parsed = urllib.parse.urlsplit(handler.path)
        if handler.headers.get("authorization") != f"Bearer {ADMIN}":
            self._send(handler, 401, {"error": "unauthorized"})
            return
        body = self._body(handler)
        if parsed.path == "/api/sessions":
            token = "tok-" + uuid.uuid4().hex[:10]
            sid = "sess-" + uuid.uuid4().hex[:10]
            with self.lock:
                self.mints.append(body)
                self.sessions[token] = {"answered": [], "state": "open"}
                self.session_of_sid[sid] = token
            self._send(handler, 201, {
                "token": token, "session_id": sid, "intake_session_id": sid,
                "capability_url": f"{self.url}/s/{token}", "reused": False,
                "company_id": body.get("company_id"), "installation_id": body.get("installation_id"),
                "presentation_id": body.get("presentation_id")})
            return
        if parsed.path == "/api/sessions/renew":
            sid = body.get("session_id")
            with self.lock:
                self.renews.append(body)
                old = self.session_of_sid.get(sid)
                token = "tok-" + uuid.uuid4().hex[:10]
                self.sessions[token] = dict(self.sessions.get(old, {"answered": [], "state": "open"}))
                self.session_of_sid[sid] = token
            self._send(handler, 201, {"token": token, "session_id": sid,
                                      "capability_url": f"{self.url}/s/{token}"})
            return
        self._send(handler, 404, {"error": "no such route"})


class World:
    def __init__(self, tmp: pathlib.Path):
        self.tmp = tmp
        self.runs = tmp / "runs"
        self.runs.mkdir(parents=True)
        self.clock = FakeClock()
        self.worker = FakeWorker(self.clock)
        self.launcher = FakeLauncher(self)
        self.notices: list = []
        self.spawned: list = []
        self._children: list = []

    def close(self) -> None:
        for proc in self._children:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
        for proc in self.spawned:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        self.worker.close()

    # -- fake worker state ---------------------------------------------------
    def add_link(self, prefix: str = "") -> tuple[str, str]:
        """An interview `new` handed out: session.json in its run dir plus the
        worker's open session record."""
        token = "tok-" + (prefix + uuid.uuid4().hex[:8])
        sid = "sess-" + uuid.uuid4().hex[:10]
        self.worker.sessions[token] = {"answered": [], "state": "open"}
        self.worker.session_of_sid[sid] = token
        run = self.runs / sid
        run.mkdir(parents=True, exist_ok=True)
        (run / "session.json").write_text(json.dumps({
            "presentation_id": sid, "session_id": sid, "intake_session_id": sid,
            "token": token, "capability_url": f"{self.worker.url}/s/{token}",
            "title": "Deck", "company_id": COMPANY, "installation_id": INSTALL,
            "created_at": int(self.clock.time())}), encoding="utf-8")
        return token, sid

    def write_link(self, run_dir: pathlib.Path, token: str, sid: str, *,
                   company: str = COMPANY, installation: str = INSTALL) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "session.json").write_text(json.dumps({
            "presentation_id": sid, "session_id": sid, "intake_session_id": sid,
            "token": token, "company_id": company, "installation_id": installation,
            "created_at": int(self.clock.time())}), encoding="utf-8")

    def submit(self, sid: str | None = None) -> str:
        """The client presses Submit: the finished intake appears on the worker
        and the turn-gate file of its completed signature interview exists."""
        sid = sid or ("sess-" + uuid.uuid4().hex[:10])
        sp = self.runs / sid / "working" / "copy" / "sp_intake.json"
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text("{}", encoding="utf-8")
        with self.worker.lock:
            self.worker.intakes[sid] = int(self.clock.time())
        return sid

    def install(self, monkeypatch, *, policy: dict | None = FAST_POLICY) -> None:
        """Stub the bridge's loader boundaries: presentation_job (fake launcher
        + real lease), cc_board (fake card), retry policy, and the notifier."""
        pj = types.SimpleNamespace(launcher=self.launcher, lease=real_lease)
        cc = types.SimpleNamespace(
            ingest_deck_task=lambda run_dir, deck_slug=None, title=None, description=None,
            priority=None, requester_chat_id=None: "CC-FAKE-" + str(deck_slug))
        monkeypatch.setattr(ib, "_load_presentation_job", lambda: pj)
        monkeypatch.setattr(ib, "_load_cc_board", lambda: cc)
        if policy is not None:
            monkeypatch.setattr(ib, "_retry_policy", lambda: dict(policy))
        monkeypatch.setattr(ib, "_bridge_notify", lambda message: self.notices.append(message))


def _set_env(monkeypatch, tmp: pathlib.Path) -> None:
    monkeypatch.setenv("HOME", str(tmp / "home"))
    (tmp / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("OPENCLAW_ROOT", str(tmp / "oc"))
    (tmp / "oc").mkdir(exist_ok=True)
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    for name in ("INTAKE_COMPANY_ID", "INTAKE_INSTALLATION_ID", "PRESENTATIONS_RUNS_DIR",
                 "PRESENTATIONS_SCRIPTS", "PRESENTATION_ENV_STORE"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def world(tmp_path, monkeypatch):
    _set_env(monkeypatch, tmp_path)
    w = World(tmp_path)
    monkeypatch.setattr(ib, "time", w.clock)
    yield w
    w.close()


def poll_args(worker_url: str, run_dir, *, ledger="", company=COMPANY,
              installation=INSTALL, per_session_dirs=True) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        worker_url=worker_url, run_dir=str(run_dir), poll_ledger=str(ledger),
        company_id=company, installation_id=installation, per_session_dirs=per_session_dirs,
        max_pages=10, verbose=False, func=ib.cmd_poll)


def watch_args(worker_url: str, run_dir, *, ledger="", company=COMPANY,
               installation=INSTALL) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        worker_url=worker_url, run_dir=str(run_dir), poll_ledger=str(ledger),
        company_id=company, installation_id=installation, per_session_dirs=True,
        max_pages=10, verbose=False, func=ib.cmd_watch)


def run_watch(w: World, monkeypatch, *, end_at: float, ledger="", runs_root=None,
              company=COMPANY, installation=INSTALL, events=()):
    """Run cmd_watch under the fake clock until `end_at` (ticks run at
    0, 5, 10, ... strictly before end_at). At end_at another watch takes over,
    which ends this one on its next tick."""
    runs_root = w.runs if runs_root is None else runs_root
    for at, fn in events:
        w.clock.schedule(at, fn)
    state = ib._box_state(watch_args(w.worker.url, runs_root, ledger=ledger,
                                     company=company, installation=installation))
    w.clock.schedule(end_at, lambda: (state / ".watch").write_text("ended-by-test", encoding="utf-8"))
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = ib.cmd_watch(watch_args(w.worker.url, runs_root, ledger=ledger,
                                     company=company, installation=installation))
    return rc, out.getvalue(), err.getvalue()


def gaps(times) -> list:
    return [round(b - a, 6) for a, b in zip(times, times[1:])]


def asks(w: World) -> list:
    """The fake-clock time of each list poll (one poll can ask twice to flush
    its acknowledgements, so duplicates collapse)."""
    return sorted(set(w.worker.list_times))


def state_of(w: World, sid: str) -> dict:
    return _ll.load(w.runs / sid, sid) or {}


def calls_for(w: World, sid: str) -> list:
    return [c for c in w.launcher.calls if pathlib.Path(c["run_dir"]).name == sid]


def assert_single_start(w: World, sid: str, submitted_at: float, *, limit: float) -> float:
    calls = calls_for(w, sid)
    assert len(calls) == 1, w.launcher.calls
    latency = calls[0]["at"] - submitted_at
    assert 0 <= latency < limit, f"latency {latency}s (limit {limit}s)"
    return latency


# --------------------------------------------------------------------------
# AT28: Submit -> first unit `started` under 10 s while an interview is open
# --------------------------------------------------------------------------

def test_at28_open_interview_starts_within_10_seconds_including_a_2_hour_one(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    token, _ = w.add_link()
    submitted: dict = {}

    events = []
    # The client answers every 10 minutes for two hours, so the interview
    # stays open until 30 minutes after the last answer.
    for minute in range(10, 131, 10):
        def answer(q=f"q{minute}"):
            w.worker.sessions[token]["answered"].append(q)
        events.append((minute * 60.0, answer))
    # Submits at different points of the 5-second cycle, from t=0 to t=7199.9.
    for idx, at in enumerate((4.9, 603.7, 1205.1, 3602.5, 7199.9)):
        def submit(i=idx, t=at):
            submitted[i] = (t, w.submit())
        events.append((at, submit))

    rc, _, err = run_watch(w, monkeypatch, end_at=7210.0, events=events)
    assert rc == 0, err
    assert len(submitted) == 5
    latencies = []
    for _, (at, sid) in sorted(submitted.items()):
        latencies.append(assert_single_start(w, sid, at, limit=10.0))
        assert state_of(w, sid).get("state") == _ll.WORKER_ACKNOWLEDGED
    assert len(w.launcher.calls) == 5, "each submission started exactly once"
    assert all(gap == 5.0 for gap in gaps(asks(w))), gaps(asks(w))
    assert all(w.worker.list_auth_ok)
    # The box asked about the open link at most once a minute.
    looks = [t for t, tok in w.worker.session_look_times if tok == token]
    assert looks and min(gaps(looks)) >= 60.0
    assert max(latencies) <= 5.0, latencies


# --------------------------------------------------------------------------
# A box that had no open interview starts within 70 seconds
# --------------------------------------------------------------------------

def test_no_open_interview_polls_every_60_seconds_and_starts_within_70(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    submitted: dict = {}
    events = []
    for idx, at in enumerate((2.5, 59.9, 120.0, 180.5)):
        def submit(i=idx, t=at):
            submitted[i] = (t, w.submit())
        events.append((at, submit))

    rc, _, err = run_watch(w, monkeypatch, end_at=250.0, events=events)
    assert rc == 0, err
    assert asks(w) == [0.0, 60.0, 120.0, 180.0, 240.0], asks(w)
    assert not w.worker.session_look_times, "no open link: no session look-ups"
    latencies = []
    for _, (at, sid) in sorted(submitted.items()):
        latencies.append(assert_single_start(w, sid, at, limit=70.0))
        assert state_of(w, sid).get("state") == _ll.WORKER_ACKNOWLEDGED
    assert max(latencies) <= 60.0, latencies


# --------------------------------------------------------------------------
# 30 minutes after the last answer: slow again; a new answer: fast again
# --------------------------------------------------------------------------

def test_quiet_after_30_minutes_slows_to_60s_and_a_new_answer_returns_to_5s(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    token, _ = w.add_link()
    w.clock.schedule(2500.0, lambda: w.worker.sessions[token]["answered"].append("q2"))

    rc, _, err = run_watch(w, monkeypatch, end_at=2700.0)
    assert rc == 0, err
    times = asks(w)
    fast = [t for t in times if t < 1800.0]
    slow = [t for t in times if 1840.0 < t < 2500.0]
    after = [t for t in times if 2520.0 < t]
    assert fast and all(gap == 5.0 for gap in gaps(fast)), gaps(fast)
    # last fast poll 1795, first slow poll 1855; then every 60 seconds.
    assert times[times.index(1795.0) + 1] == 1855.0
    assert slow and all(gap == 60.0 for gap in gaps(slow)), gaps(slow)
    # The answer is seen at the 2520 look; the next tick puts it back on 5 s.
    assert times[times.index(2515.0) + 1] == 2525.0
    assert after and all(gap == 5.0 for gap in gaps(after)), gaps(after)


def test_closed_link_stops_the_fast_pace(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    token, _ = w.add_link()
    w.clock.schedule(100.0, lambda: w.worker.sessions[token].update(state="expired"))
    rc, _, err = run_watch(w, monkeypatch, end_at=400.0)
    assert rc == 0, err
    times = asks(w)
    # seen as expired at the 120 look; after the 120 poll the pace is 60 s
    idx = times.index(120.0)
    assert all(gap == 5.0 for gap in gaps(times[:idx + 1]))
    assert gaps(times[idx:]) == [60.0] * (len(times) - idx - 1), gaps(times[idx:])


def test_sent_session_stays_fast_until_picked_up_then_slows(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    token, sid = w.add_link()
    # the client sends at t=100: the worker marks the session complete but the
    # finished row only lands on the list at t=130 (a short worker delay)
    w.clock.schedule(100.0, lambda: w.worker.sessions[token].update(state="complete"))
    w.clock.schedule(130.0, lambda: w.submit(sid))
    rc, _, err = run_watch(w, monkeypatch, end_at=400.0)
    assert rc == 0, err
    calls = calls_for(w, sid)
    assert len(calls) == 1 and calls[0]["at"] == 130.0, w.launcher.calls
    times = asks(w)
    assert 130.0 in times
    # picked up at 130; the link is processed, so from 190 on the pace is 60 s
    idx = times.index(130.0)
    assert gaps(times[idx:]) == [60.0] * (len(times) - idx - 1), gaps(times[idx:])


# --------------------------------------------------------------------------
# One poll at a time; a newer watch replaces the older one
# --------------------------------------------------------------------------

LOCK_HOLDER = (
    "import fcntl, sys, time\n"
    "fh = open(sys.argv[1], 'a+')\n"
    "fcntl.flock(fh, fcntl.LOCK_EX)\n"
    "print('locked', flush=True)\n"
    "time.sleep(120)\n"
)


def hold_lock(w: World, path: pathlib.Path) -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, str(path)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    w._children.append(proc)
    assert proc.stdout.readline().strip() == "locked"
    return proc


def test_poll_does_nothing_while_another_poll_holds_the_lock(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    args = poll_args(w.worker.url, w.runs)
    hold_lock(w, ib._box_state(args) / ".lock")
    try:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ib.cmd_poll(args)
        assert rc == 0
        assert json.loads(out.getvalue().strip()) == {"status": "poll_already_running"}
        assert w.worker.list_times == [] and w.launcher.calls == []
        # _start_watch also refuses while a poll or watch holds the lock
        calls = []
        monkeypatch.setattr(ib.subprocess, "Popen", lambda *a, **k: calls.append(a))
        assert ib._start_watch(args, w.runs) is None
        assert calls == []
    finally:
        for proc in list(w._children):
            proc.kill()
            proc.wait(timeout=5)


def test_poll_started_inside_a_running_watch_says_already_running(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    args = poll_args(w.worker.url, w.runs)
    results = []

    def poll_during_watch():
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            results.append((ib.cmd_poll(args), buf.getvalue().strip()))

    rc, _, err = run_watch(w, monkeypatch, end_at=20.0, events=[(2.0, poll_during_watch)])
    assert rc == 0, err
    assert results == [(0, '{"status": "poll_already_running"}')]
    assert asks(w) == [0.0, 5.0, 10.0, 15.0]


def test_newer_watch_replaces_older_watch(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    state = ib._box_state(watch_args(w.worker.url, w.runs))
    # a newer watch writes its own name in .watch while this one sleeps
    w.clock.schedule(7.0, lambda: (state / ".watch").write_text("newer-watch", encoding="utf-8"))
    rc, _, err = run_watch(w, monkeypatch, end_at=60.0)
    assert rc == 0, err
    assert asks(w) == [0.0, 5.0], asks(w)
    assert (state / ".watch").read_text(encoding="utf-8") == "newer-watch"
    assert w.clock.now < 60.0, "the older watch ended on its own at the next tick"


def test_deleting_the_watch_file_stops_the_watch(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    state = ib._box_state(watch_args(w.worker.url, w.runs))
    w.clock.schedule(7.0, lambda: (state / ".watch").unlink())
    rc, _, err = run_watch(w, monkeypatch, end_at=60.0)
    assert rc == 0, err
    assert asks(w) == [0.0, 5.0]


# --------------------------------------------------------------------------
# A failed poll does not stop the next one
# --------------------------------------------------------------------------

def test_failed_polls_never_stop_the_next_one(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    submitted: dict = {}

    w.worker.fail_list = 1                                   # tick 0: HTTP 500
    w.clock.schedule(10.5, lambda: setattr(w.worker, "drop_list", 1))  # tick 15: dropped
    w.clock.schedule(1.0, lambda: submitted.__setitem__("a", (1.0, w.submit())))
    w.clock.schedule(11.0, lambda: submitted.__setitem__("b", (11.0, w.submit())))

    rc, out, err = run_watch(w, monkeypatch, end_at=40.0)
    assert rc == 0
    assert "poll_failed" in err, err                       # tick 0: HTTP 500 -> SystemExit(3)
    assert "poll_list_failed" in err, err                  # tick 15: dropped connection
    assert "RemoteDisconnected" in err, err
    a_at, a_sid = submitted["a"]
    b_at, b_sid = submitted["b"]
    assert_single_start(w, a_sid, a_at, limit=10.0)
    assert_single_start(w, b_sid, b_at, limit=10.0)
    assert gaps(asks(w)) == [5.0] * (len(asks(w)) - 1)


def test_a_raising_start_is_retried_after_60s_and_then_completes(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    w.launcher.error = "launcher blew up"
    sid_holder = {}
    w.clock.schedule(1.0, lambda: sid_holder.__setitem__("sid", w.submit()))
    w.clock.schedule(20.0, lambda: setattr(w.launcher, "error", None))

    rc, out, err = run_watch(w, monkeypatch, end_at=130.0)
    assert rc == 0, err
    sid = sid_holder["sid"]
    calls = [c["at"] for c in calls_for(w, sid)]
    assert calls == [5.0, 65.0], calls  # the failed attempt, one retry 60 s later
    assert "poll_list_failed" not in err and "poll_failed" not in err
    assert state_of(w, sid).get("state") == _ll.WORKER_ACKNOWLEDGED


# --------------------------------------------------------------------------
# A start that dies at once is retried at most once per 60 seconds
# --------------------------------------------------------------------------

def test_dead_start_is_retried_at_most_once_every_60s_while_polling_fast(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    w.add_link()
    w.launcher.alive = False               # returns a pid; no live worker appears
    sid_holder = {}
    w.clock.schedule(0.5, lambda: sid_holder.__setitem__("sid", w.submit()))

    rc, out, err = run_watch(w, monkeypatch, end_at=140.0)
    assert rc == 0, err
    sid = sid_holder["sid"]
    calls = [c["at"] for c in calls_for(w, sid)]
    assert calls == [5.0, 65.0, 125.0], calls
    assert gaps(asks(w)) == [5.0] * (len(asks(w)) - 1)
    assert state_of(w, sid).get("state") == _ll.LAUNCHING
    assert "poll_failed" not in err


# --------------------------------------------------------------------------
# `poll` and `new` start the watch; the token is never on the command line
# --------------------------------------------------------------------------

def test_poll_starts_the_watch_only_when_an_interview_is_open(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    starts = []

    def fake_start(args, root):
        starts.append({"root": pathlib.Path(root), "company": args.company_id,
                       "installation": args.installation_id, "worker_url": args.worker_url})

    monkeypatch.setattr(ib, "_start_watch", fake_start)
    ledger = w.tmp / "poll-checkpoint.jsonl"

    def run_poll(**kw):
        args = poll_args(w.worker.url, w.runs, ledger=ledger, **kw)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            assert ib.cmd_poll(args) == 0

    run_poll()                                    # nothing open
    assert starts == []
    token, sid = w.add_link()                     # an open interview for this tenant
    run_poll()
    assert len(starts) == 1 and starts[0]["root"] == w.runs
    assert starts[0]["company"] == COMPANY and starts[0]["installation"] == INSTALL
    run_poll(per_session_dirs=False)              # legacy layout: watch not used
    assert len(starts) == 1
    run_poll(company="other-company", installation="other-inst")   # another tenant's link
    assert len(starts) == 1
    ib._mark_processed(poll_args(w.worker.url, w.runs, ledger=ledger), sid)
    run_poll()                                    # picked up: no longer open
    assert len(starts) == 1


def test_new_and_resume_through_main_start_the_watch_with_no_token_in_argv(world, monkeypatch):
    w = world
    real_start = ib._start_watch
    w.install(monkeypatch)
    monkeypatch.setattr(ib, "_start_watch", real_start)
    spawned: list = []

    class Recorder:
        def __init__(self, argv, **kwargs):
            spawned.append({"argv": list(argv), "kwargs": kwargs})

    monkeypatch.setattr(ib.subprocess, "Popen", Recorder)
    monkeypatch.setattr(ib, "_build_questions_payload", lambda pid: {"questions": []})

    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        rc = ib.main(["new", "--worker-url", w.worker.url, "--company-id", COMPANY,
                      "--installation-id", INSTALL, "--title", "My Deck",
                      "--runs-dir", str(w.runs)])
    assert rc == 0
    assert len(spawned) == 1
    argv = spawned[0]["argv"]
    assert "watch" in argv
    assert f"--worker-url={w.worker.url}" in argv
    assert f"--run-dir={w.runs}" in argv
    assert f"--company-id={COMPANY}" in argv
    assert f"--installation-id={INSTALL}" in argv
    assert all(ADMIN not in part for part in argv), "the admin token must not be on the command line"
    assert spawned[0]["kwargs"].get("start_new_session") is True
    assert spawned[0]["kwargs"].get("stdin") == subprocess.DEVNULL
    assert str(w.runs / "intake-watch.log") == spawned[0]["kwargs"]["stdout"].name
    lines = out.getvalue().splitlines()
    pid = next(line.split(": ", 1)[1] for line in lines if line.startswith("presentation_id: "))
    record = json.loads((w.runs / pid / "session.json").read_text(encoding="utf-8"))

    spawned.clear()
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc = ib.main(["resume", "--worker-url", w.worker.url, "--presentation-id", pid,
                      "--runs-dir", str(w.runs)])
    assert rc == 0
    assert len(spawned) == 1
    argv = spawned[0]["argv"]
    assert "watch" in argv
    assert f"--company-id={COMPANY}" in argv and f"--installation-id={INSTALL}" in argv
    assert all(ADMIN not in part for part in argv)
    renewed = json.loads((w.runs / pid / "session.json").read_text(encoding="utf-8"))
    assert renewed["token"] != record["token"] and renewed["company_id"] == COMPANY


def test_start_watch_without_runs_folder_warns_and_starts_nothing(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    calls = []
    monkeypatch.setattr(ib.subprocess, "Popen", lambda *a, **k: calls.append(a))
    args = poll_args(w.worker.url, w.tmp / "missing-runs")
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert ib._start_watch(args, w.tmp / "missing-runs") is None
    assert calls == []
    text = err.getvalue()
    assert "background check" in text and "intake_bridge.py poll" in text


def test_watch_without_admin_token_exits_2_with_plain_words(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    monkeypatch.delenv("INTAKE_ADMIN_TOKEN", raising=False)
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = ib.cmd_watch(watch_args(w.worker.url, w.runs))
    assert rc == 2
    assert "INTAKE_ADMIN_TOKEN" in err.getvalue()
    assert w.worker.list_times == []


# --------------------------------------------------------------------------
# Open links are read from local files only
# --------------------------------------------------------------------------

def test_open_links_reads_local_session_records_only(world, monkeypatch):
    w = world
    w.install(monkeypatch)
    ledger = w.tmp / "l.jsonl"
    args = poll_args(w.worker.url, w.runs, ledger=ledger)
    token, sid = w.add_link()
    w.write_link(w.runs / "other", "tok-other", "sess-other",
                 company="someone-else", installation="other-inst")
    w.write_link(w.runs / "elder", "tok-elder", "sess-elder")
    ib._mark_processed(poll_args(w.worker.url, w.runs, ledger=ledger), "sess-marked")
    w.write_link(w.runs / "marked", "tok-marked", "sess-marked")
    old = w.clock.time() - ib.LINK_LIFE_S - 10
    os.utime(w.runs / "elder" / "session.json", (old, old))
    links = ib._open_links(args, w.runs)
    assert links == {token}, links
    assert w.worker.list_times == [] and w.worker.session_look_times == []


# --------------------------------------------------------------------------
# The ledger no longer grows on every read
# --------------------------------------------------------------------------

def test_legacy_ledger_is_upgraded_once_and_does_not_grow(world):
    w = world
    ledger = w.tmp / "legacy-poll-ledger.txt"
    ledger.write_text("sess-aaa sess-bbb\n", encoding="utf-8")
    args = poll_args(w.worker.url, w.runs, ledger=ledger)
    first = ib._processed_ledger(args)
    assert first == {"sess-aaa", "sess-bbb"}
    size1 = ledger.stat().st_size
    for _ in range(5):
        assert ib._processed_ledger(args) == {"sess-aaa", "sess-bbb"}
    assert ledger.stat().st_size == size1, "a legacy ledger must not grow per poll"
    json_lines = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()
                  if l.strip().startswith("{")]
    assert sorted(r["session_id"] for r in json_lines) == ["sess-aaa", "sess-bbb"]
    ib._processed_ledger(args)
    assert ledger.stat().st_size == size1


# --------------------------------------------------------------------------
# The Mac template: renders through the real installer and fires each minute
# --------------------------------------------------------------------------

def test_mac_template_renders_through_the_installer_and_fires_each_minute(tmp_path):
    template_path = PRES / "scripts" / "presentation-intake-poll.plist.template"
    installer_src = (REPO / "lib-presentation-schedules.sh").read_text(encoding="utf-8")
    function = ("install_intake_poll_schedule() {"
                + installer_src.split("install_intake_poll_schedule() {", 1)[1]
                  .split("\n    return \"$_rc\"\n}", 1)[0] + "\n    return \"$_rc\"\n}")
    function += ("\n_fix61_selected_workspace() {"
                 + installer_src.split("_fix61_selected_workspace() {", 1)[1].split("\n}", 1)[0] + "\n}")
    function += ("\n_pres35_resolve_interpreter() {"
                 + installer_src.split("_pres35_resolve_interpreter() {", 1)[1].split("\n}\n", 1)[0] + "\n}")

    home = tmp_path / "home"
    scripts_dir = home / "pres scripts"
    scripts_dir.mkdir(parents=True)
    for name in ("presentation-intake-poll.sh", "presentation-notify.py"):
        (scripts_dir / name).write_text("# fixture only\n", encoding="utf-8")
    pj = scripts_dir / "presentation_job"
    pj.mkdir()
    for mod in ("__init__.py", "pipeline_interp.py", "oc_paths.py"):
        (pj / mod).write_text(
            (SCRIPTS / "presentation_job" / mod).read_text(encoding="utf-8"), encoding="utf-8")
    (scripts_dir / template_path.name).write_text(template_path.read_text(encoding="utf-8"),
                                                  encoding="utf-8")
    dest = home / "Library/LaunchAgents/com.blackceo.presentation-intake-poll.plist"
    dest.parent.mkdir(parents=True)
    log = tmp_path / "launchctl.jsonl"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "launchctl"
    stub.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                    "open(os.environ['FIXTURE_LAUNCHCTL_LOG'], 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n",
                    encoding="utf-8")
    stub.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCLAW_", "OC_"))}
    env.update(HOME=str(home), PRESENTATIONS_SCRIPTS_SRC=str(scripts_dir), OPENCLAW_PLATFORM="mac",
               FIXTURE_LAUNCHCTL_LOG=str(log), PATH=f"{bin_dir}:{os.environ['PATH']}",
               PRESENTATION_PIPELINE_INTERPRETER=sys.executable)
    script = ("set -euo pipefail\nwarn() { echo \"$*\" >&2; }\nsuccess() { :; }\n"
              + function + "\ninstall_intake_poll_schedule\n")
    result = subprocess.run(["bash", "-c", script], env=env, text=True,
                            capture_output=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr

    data = plistlib.loads(dest.read_bytes())
    raw = dest.read_text(encoding="utf-8")
    # StartInterval stays at 300 because the installer refuses any other value;
    # an empty StartCalendarInterval matches every minute (a missing field
    # matches any value), so the job fires every minute and launchd never
    # starts a second copy while one runs.
    assert data["StartInterval"] == 300
    assert data["StartCalendarInterval"] == {}
    assert data["RunAtLoad"] is False
    assert data["ProgramArguments"] == ["/bin/bash", str(scripts_dir / "presentation-intake-poll.sh")]
    xml = raw.split("<?xml", 1)[1]
    for placeholder in ("POLL_SCRIPT_PATH", "LOG_PATH", "POLL_PATH",
                        "PRESENTATION_RUNS_DIR", "PRESENTATION_NOTIFY_CMD"):
        assert f"<{placeholder}>" not in xml and f"&lt;{placeholder}&gt;" not in xml
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert calls == [["unload", str(dest)], ["load", str(dest)]]
    tenant_env = data["EnvironmentVariables"]
    assert tenant_env["PRESENTATION_RUNS_DIR"] == str(
        home / ".openclaw/workspace/departments/Presentations/runs")


# --------------------------------------------------------------------------
# End to end: real `new` + a real background watch process + the fake worker
# --------------------------------------------------------------------------

FAKE_LAUNCHER = '''"""Stands in for presentation_job.launcher in the e2e run."""
import json, os, pathlib, time


def dispatch_new(run_dir, client=None, deck_type=None, background=True, requested_parallel=None, mode=None):
    pid = os.getpid()                      # this watch process plays the live worker
    log = pathlib.Path(os.environ["U26_FAKE_DISPATCH_LOG"])
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"run_dir": str(run_dir), "pid": pid, "at": time.time()}) + "\\n")
    (pathlib.Path(run_dir) / ".engine.pid").write_text(str(pid), encoding="utf-8")
    return pid
'''

FAKE_CC_BOARD = '''"""Stands in for cc_board in the e2e run."""


def ingest_deck_task(run_dir, deck_slug=None, title=None, description=None, priority=None,
                     requester_chat_id=None):
    return "CC-FAKE-" + str(deck_slug)
'''


def test_end_to_end_new_starts_a_real_watch_that_starts_the_unit_within_10s(world, monkeypatch):
    w = world
    _set_env(monkeypatch, w.tmp)
    w.add_link(prefix="stay-open")          # an open interview keeps the watch on its 5 s cycle
    staged = w.tmp / "staged-scripts"
    pj = staged / "presentation_job"
    pj.mkdir(parents=True)
    for name in ("__init__.py", "lease.py", "state.py", "env_store.py", "oc_paths.py"):
        (pj / name).write_text((SCRIPTS / "presentation_job" / name).read_text(encoding="utf-8"),
                               encoding="utf-8")
    (pj / "launcher.py").write_text(FAKE_LAUNCHER, encoding="utf-8")
    (staged / "cc_board.py").write_text(FAKE_CC_BOARD, encoding="utf-8")
    dispatch_log = w.tmp / "dispatch.jsonl"
    monkeypatch.setenv("PRESENTATIONS_SCRIPTS", str(staged))
    monkeypatch.setenv("U26_FAKE_DISPATCH_LOG", str(dispatch_log))
    monkeypatch.setattr(ib, "_build_questions_payload", lambda pid: {"questions": []})
    real_start = ib._start_watch
    procs: list = []

    def spy_start(args, runs_root):
        proc = real_start(args, runs_root)
        if proc is not None:
            procs.append(proc)
            w.spawned.append(proc)
        return proc

    monkeypatch.setattr(ib, "_start_watch", spy_start)

    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = ib.main(["new", "--worker-url", w.worker.url, "--company-id", COMPANY,
                          "--installation-id", INSTALL, "--title", "E2E Deck",
                          "--runs-dir", str(w.runs)])
        assert rc == 0, out.getvalue()
        assert len(procs) == 1 and procs[0].poll() is None
        pid = next(l.split(": ", 1)[1] for l in out.getvalue().splitlines()
                   if l.startswith("presentation_id: "))
        record = json.loads((w.runs / pid / "session.json").read_text(encoding="utf-8"))
        sid, token = record["session_id"], record["token"]

        def wait_for(predicate, timeout, what):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.02)
            raise AssertionError(f"timed out waiting for {what}")

        def dispatched():
            try:
                text = dispatch_log.read_text(encoding="utf-8") if dispatch_log.is_file() else ""
                return any(json.loads(l)["run_dir"].endswith("/" + sid)
                           for l in text.splitlines() if l.strip())
            except (OSError, ValueError):
                return False

        def completed():
            path = w.runs / sid / "working/checkpoints/intake_submission_state.json"
            try:
                return json.loads(path.read_text(encoding="utf-8")).get("state") == _ll.WORKER_ACKNOWLEDGED
            except (OSError, ValueError):
                return False

        # the child's first poll has happened: the watch is up and on the 5 s cycle
        wait_for(lambda: len(w.worker.list_times) >= 1, 60.0, "the watch's first list poll")
        wait_for(lambda: len(w.worker.session_look_times) >= 1, 60.0, "the watch's first look")
        assert procs[0].poll() is None

        w.worker.sessions[token]["answered"].append("q1")
        submitted_at = time.monotonic()
        w.submit(sid)
        wait_for(dispatched, 60.0, "the fake worker's start")
        started_at = time.monotonic()
        wait_for(completed, 60.0, "the handoff to complete")
        latency = started_at - submitted_at
        assert latency < 10.0, f"Submit to started took {latency:.2f}s"
        rows = [json.loads(l) for l in dispatch_log.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert len([r for r in rows if r["run_dir"].endswith("/" + sid)]) == 1
        log_text = (w.runs / "intake-watch.log").read_text(encoding="utf-8")
        assert "poll_failed" not in log_text and "Traceback" not in log_text, log_text
        # Removing the runs folder must happen at a quiescent point: the tick
        # that just ingested still writes its checkpoint tail into the folder,
        # and removing it mid-tail lets those writes resurrect the folder, so
        # the watch never sees it gone (the slow-runner failure). Once the
        # worker index is acked, no tick writes into the folder again.
        wait_for(lambda: not w.worker.intakes, 60.0, "the watch's ack flush")
        assert procs[0].poll() is None
    finally:
        # Removing the runs folder ends the watch on its next tick.
        shutil.rmtree(w.runs, ignore_errors=True)
        if procs:
            try:
                procs[0].wait(timeout=180)
            except subprocess.TimeoutExpired:
                procs[0].kill()
                try:
                    procs[0].wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                raise AssertionError(
                    "the watch process did not end within 180 seconds after the runs folder was removed") from None
    assert procs[0].returncode == 0, procs[0].returncode
