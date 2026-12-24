"""U24 look samples, box side: fake KIE, fake writers and a fake worker only (one test talks to
the real worker over loopback). No real picture, no key, no network beyond this computer.

Rows: U24-AT70 (a) samples start within 5 s of the brand answer, (b) each picture lands on its
own and is uploaded as it lands, (d) more twice and never a fourth set, (e) the price line,
(f) every sample has a ledger line and is in the cost guess; R5/R6 (ledger first, saved id is
polled and never resent, an open tag gets possible_double_pay); R17/R18 (governor kind
look_sample, 429 goes to the front and never fails); U24-AT27 (no open style pick decision);
and the U45 helpers wired into the real bridge watch tick (drafts, cost guess, samples).
"""
from __future__ import annotations

import base64
import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import types
import urllib.parse
import urllib.request
import uuid
from datetime import date

import pytest

HERE = pathlib.Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]                      # .../presentations/scripts
PRES = HERE.parents[3]                         # .../presentations
BRIDGE = PRES / "intake" / "interview-app" / "bridge"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(BRIDGE) not in sys.path:
    sys.path.insert(0, str(BRIDGE))

import intake_bridge as ib  # noqa: E402
import launch_ledger as _ll  # noqa: E402
from runner import interview_helpers as ih  # noqa: E402
from runner.ledger import read_lines  # noqa: E402

ADMIN = "u24-admin-token"
KIE_KEY = "k9f3aQ7xR2mZ8pLw"     # fake key (not a placeholder shape, so build_deck's key reader takes it)
FAKE_CREDITS = 15.9          # what the fake picture service says a picture used


def _png_bytes() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (80, 45), (200, 50, 80)).save(buf, format="PNG")
    return buf.getvalue()


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def until(pred, timeout=10.0, what="condition", step=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(step)
    raise AssertionError("timed out waiting for " + what)


def _http_json(method, url, token=None, body=None):
    status, resp = ib._http(method, url, token=token, body=body, timeout=10)
    return status, resp


# -------------------------------------------------------------------------- fakes

class FakeGovernor:
    class GovernorTimeout(TimeoutError):
        pass

    class GovernorDailyCapReached(TimeoutError):
        pass

    def __init__(self):
        self.acquires = []
        self.answers = []
        self.releases = []

    def acquire(self, provider, n=1, timeout_s=None, poll=False, kind="slide", front=False, key=None, sleep=None):
        self.acquires.append({"provider": provider, "kind": kind, "front": front, "poll": poll, "key": key})
        return object()

    def release(self, lease):
        self.releases.append(lease)

    def kie_answer(self, code, key=None):
        self.answers.append(code)


class FakeKie:
    """A local picture service speaking KIE's createTask / recordInfo / result download."""

    def __init__(self, png: bytes):
        self.png = png
        self.lock = threading.Lock()
        self.create_posts = 0
        self.create_bodies = []
        self.create_times = []
        self.polls = []
        self.tasks = {}
        self.queue = []             # [{"http": 429} | {"code": 429} | {"http": 500}]
        self.on_create = None
        self.hold = True
        self.seq = 0
        kie = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):
                return

            def do_POST(self):
                kie._create(self)

            def do_GET(self):
                kie._get(self)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @staticmethod
    def _send(h, code, obj):
        raw = json.dumps(obj).encode("utf-8")
        h.send_response(code)
        h.send_header("content-type", "application/json")
        h.send_header("content-length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def _create(self, h):
        n = int(h.headers.get("content-length") or 0)
        body = json.loads(h.rfile.read(n).decode("utf-8") or "{}") if n else {}
        if h.headers.get("authorization") != "Bearer " + KIE_KEY:
            self._send(h, 401, {"code": 401, "msg": "bad key"})
            return
        callback = None
        with self.lock:
            self.create_posts += 1
            spec = self.queue.pop(0) if self.queue else None
            if spec and spec.get("http"):
                self._send(h, spec["http"], {"code": spec["http"], "msg": "slow"})
                return
            if spec and spec.get("code"):
                self._send(h, 200, {"code": spec["code"], "msg": "slow"})
                return
            if spec and spec.get("drop"):
                h.close_connection = True     # the answer is lost: the caller sees no response at all
                h.connection.close()
                return
            self.seq += 1
            task_id = "t%d" % self.seq
            prompt = str(((body.get("input") or {}).get("prompt")) or "")
            self.tasks[task_id] = {"state": "generating" if self.hold else "success", "prompt": prompt}
            self.create_bodies.append(body)
            self.create_times.append(time.monotonic())
            callback = self.on_create
        if callback:
            callback(body, task_id)
        self._send(h, 200, {"code": 200, "data": {"taskId": task_id}})

    def _get(self, h):
        parsed = urllib.parse.urlsplit(h.path)
        if parsed.path == "/api/v1/jobs/recordInfo":
            task_id = (urllib.parse.parse_qs(parsed.query).get("taskId") or [""])[0]
            with self.lock:
                self.polls.append(task_id)
                task = self.tasks.get(task_id)
                state = task["state"] if task else None
            if state is None:
                self._send(h, 404, {"code": 404, "msg": "no task"})
                return
            data = {"state": state, "taskId": task_id}
            if state == "success":
                data["resultJson"] = json.dumps({"resultUrls": [self.url + "/img/" + task_id + ".png"]})
                data["creditsConsumed"] = FAKE_CREDITS
            elif state in ("fail", "failed"):
                data["failCode"] = "500"
                data["failMsg"] = "no picture"
            self._send(h, 200, {"code": 200, "data": data})
            return
        if parsed.path.startswith("/img/"):
            h.send_response(200)
            h.send_header("content-type", "image/png")
            h.send_header("content-length", str(len(self.png)))
            h.end_headers()
            h.wfile.write(self.png)
            return
        self._send(h, 404, {"error": "no such route"})

    def add_task(self, task_id, state="success", prompt=""):
        with self.lock:
            self.tasks[task_id] = {"state": state, "prompt": prompt}

    def release(self, task_id=None):
        with self.lock:
            for tid, task in self.tasks.items():
                if task_id is None or tid == task_id:
                    if task["state"] in ("generating", "fail"):
                        task["state"] = "success"

    def fail(self, task_id):
        with self.lock:
            self.tasks[task_id]["state"] = "fail"


class FakeWorker:
    """The worker routes the look helper and U45's helpers use, on loopback."""

    def __init__(self):
        self.lock = threading.Lock()
        self.answers = {}
        self.status = "open"
        self.want, self.show, self.asked = 3, 1, 0
        self.answers_gets = 0
        self.look_posts = []
        self.helpers_posts = []
        self.helpers_doc = {}
        self.pictures = {}
        self.intakes = []
        self.intake = None
        worker = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):
                return

            def do_GET(self):
                worker._handle(self, "GET")

            def do_POST(self):
                worker._handle(self, "POST")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @staticmethod
    def _send(h, code, obj):
        raw = json.dumps(obj).encode("utf-8")
        h.send_response(code)
        h.send_header("content-type", "application/json")
        h.send_header("content-length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def _handle(self, h, method):
        parsed = urllib.parse.urlsplit(h.path)
        parts = [p for p in parsed.path.split("/") if p]
        body = {}
        if method == "POST":
            n = int(h.headers.get("content-length") or 0)
            try:
                body = json.loads(h.rfile.read(n).decode("utf-8") or "{}") if n else {}
            except ValueError:
                body = {}
        auth = h.headers.get("authorization")
        if parts[:2] == ["api", "sessions"] and len(parts) == 4 and parts[3] == "answers" and method == "GET":
            with self.lock:
                self.answers_gets += 1
                rows = [{"id": i + 1, "question_id": q, "value": v, "created_at": 0}
                        for i, (q, v) in enumerate(self.answers.items())]
                out = {"status": "ok", "session_id": "sid", "revision": 1,
                       "session_status": self.status, "cursor": len(rows), "answers": rows, "progress": {}}
            self._send(h, 200, out)
            return
        if parts[:2] == ["api", "sessions"] and len(parts) == 5 and parts[3] == "look":
            if auth != "Bearer " + ADMIN:
                self._send(h, 401, {"error": "unauthorized"})
                return
            if parts[4] == "state" and method == "GET":
                with self.lock:
                    self._send(h, 200, {"status": "ok", "state": "making", "want": self.want,
                                        "show": self.show, "asked": self.asked, "samples": []})
                return
            if parts[4] == "picture" and method == "POST":
                with self.lock:
                    self.pictures[(body.get("set"), body.get("key"))] = body.get("b64")
                self._send(h, 200, {"status": "stored"})
                return
        if parts[:2] == ["api", "sessions"] and len(parts) == 4 and parts[3] == "look" and method == "POST":
            if auth != "Bearer " + ADMIN:
                self._send(h, 401, {"error": "unauthorized"})
                return
            with self.lock:
                self.look_posts.append(body)
                want, show, asked = self.want, self.show, self.asked
            self._send(h, 200, {"status": "stored", "want": want, "show": show, "asked": asked})
            return
        if parts[:2] == ["api", "sessions"] and len(parts) == 4 and parts[3] == "helpers":
            if method == "POST":
                with self.lock:
                    self.helpers_posts.append(body)
                self._send(h, 200, {"status": "stored"})
            else:
                with self.lock:
                    self._send(h, 200, dict(self.helpers_doc))
            return
        if parsed.path == "/api/intake/list" and method == "GET":
            qs = urllib.parse.parse_qs(parsed.query)
            for sid in qs.get("ack", []):
                with self.lock:
                    self.intakes = [r for r in self.intakes if r["session_id"] != sid]
            with self.lock:
                rows = list(self.intakes)
            self._send(h, 200, {"intakes": rows, "truncated": False})
            return
        if parsed.path == "/api/intake" and method == "GET":
            with self.lock:
                self._send(h, 200, {"intake": self.intake})
            return
        self._send(h, 404, {"error": "no such route"})


class ManagerStub:
    def __init__(self, worker_url):
        self.worker_url = worker_url
        self.refreshes = []

    def admin(self):
        return ADMIN

    def profiles(self):
        return []

    def request_refresh(self, token, folder):
        self.refreshes.append(token)


# -------------------------------------------------------------------------- fixtures

@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir(exist_ok=True)
    monkeypatch.setenv("PRESENTATIONS_SCRIPTS", str(SCRIPTS))
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("KIE_API_KEY", KIE_KEY)
    for name in ("ZERO_HUMAN_COMPANY_DIR", "PRESENTATIONS_RUNS_DIR", "INTAKE_COMPANY_ID",
                 "INTAKE_INSTALLATION_ID", "KIE_LIVE_API_BASE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ib, "LOOK_POLL_S", 0.05)
    monkeypatch.setattr(ib, "LOOK_TASK_POLL_S", 0.05)
    monkeypatch.setattr(ib, "LOOK_COST_WAIT_S", 5.0)
    bd = ib._build_deck_module()
    kie = FakeKie(_png_bytes())
    gov = FakeGovernor()
    monkeypatch.setattr(bd, "CREATE_URL", kie.url + "/api/v1/jobs/createTask")
    monkeypatch.setattr(bd, "POLL_URL", kie.url + "/api/v1/jobs/recordInfo")
    monkeypatch.setattr(bd, "_governor", gov)
    yield types.SimpleNamespace(tmp=tmp_path, bd=bd, kie=kie, gov=gov, monkeypatch=monkeypatch)
    kie.close()


def make_folder(tmp_path, token, *, has_look=True, company="acme", installation="inst-1"):
    runs = tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    folder = runs / ("pres-" + uuid.uuid4().hex[:8])
    folder.mkdir()
    rec = {"presentation_id": folder.name, "session_id": "sess-" + uuid.uuid4().hex[:10],
           "intake_session_id": "intake-" + uuid.uuid4().hex[:10], "token": token,
           "capability_url": "", "title": "Deck", "company_id": company,
           "installation_id": installation, "created_at": int(time.time()), "has_look": has_look}
    (folder / "session.json").write_text(json.dumps(rec), encoding="utf-8")
    return folder, rec


def write_ledger(folder, rows):
    with open(folder / "ledger.jsonl", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row) + "\n")


def line_row(unit, event, **fields):
    row = {"t": "2026-12-24T10:00:00-05:00", "lane": "plan", "unit": unit, "event": event, "rung": 1}
    row.update(fields)
    return row


def start_look(worker_url, folder, rec, token):
    mgr = ManagerStub(worker_url)
    th = ib._LookThread(mgr, token, dict(rec, _folder=str(folder)))
    th.start()
    return th, mgr


def stop_look(th):
    th.stop.set()
    th.join(timeout=6)
    assert not th.is_alive(), "the look helper did not stop"


def unit_events(folder, unit):
    return [ln for ln in read_lines(folder / "ledger.jsonl") if ln.get("unit") == unit]


def done_count(folder):
    path = folder / "ledger.jsonl"
    if not path.is_file():
        return 0
    return len([ln for ln in read_lines(path) if ln.get("event") == "done"])


def pending_tags(folder):
    tags = {}
    for ln in read_lines(folder / "ledger.jsonl"):
        u, ev = ln.get("unit"), ln.get("event")
        if not str(u or "").startswith("look_sample/"):
            continue
        if ev == "submitting":
            tags[u] = ln.get("tag")
        elif ev in ("submitted", "resent", "found_by_tag", "failed") and ln.get("tag") == tags.get(u):
            tags.pop(u, None)
        elif ev == "done":
            tags.pop(u, None)
    return tags


def ledger_first_guard(folder):
    """Called by the fake KIE at every createTask: a paid start must already be on disk."""
    def check(_body, _task_id):
        assert pending_tags(folder), "createTask arrived with no submitting line written first (R5)"
    return check


# -------------------------------------------------------------------------- AT70 (a), (b), (e)

def test_at70_a_samples_start_within_5_seconds_of_the_brand_answer_with_the_ledger_line_first(world):
    w = world
    w.monkeypatch.setattr(ib, "LOOK_POLL_S", 1.0)          # the real pace, so 5 s means 5 s
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-timing")
        w.kie.on_create = ledger_first_guard(folder)
        th, _mgr = start_look(fw.url, folder, rec, "tok-timing")
        try:
            until(lambda: fw.answers_gets >= 1, 10, "the helper's first answer read")
            time.sleep(0.2)
            t0 = time.monotonic()
            with fw.lock:
                fw.answers["brand_primary"] = "none"
            until(lambda: w.kie.create_posts >= 3, 8, "3 sample starts")
            started_after = w.kie.create_times[0] - t0
            assert started_after < 5.0, "samples started %.2f s after the brand answer" % started_after
            # the queue: governor kind look_sample, default model, medium quality, 2K, 16:9
            assert [a["kind"] for a in w.gov.acquires] == ["look_sample"] * 3, w.gov.acquires
            t2i, _i2i = w.bd._resolve_image_models()
            for body in w.kie.create_bodies:
                assert body["model"] == t2i
                inp = body["input"]
                assert inp["quality"] == "medium" and inp["resolution"] == w.bd.RESOLUTION
                assert inp["aspect_ratio"] == w.bd.ASPECT_RATIO
                assert "LOOK SAMPLE" in inp["prompt"] and "DO-NOT BLOCK" in inp["prompt"]
            # every picture lands, is uploaded, and is on the ledger as done with its credits
            w.kie.release()
            until(lambda: done_count(folder) == 3, 8, "3 done lines")
            until(lambda: fw.look_posts and fw.look_posts[-1].get("state") == "ready"
                  and len(fw.look_posts[-1].get("samples") or []) == 3, 8, "the ready look state on the worker")
            for key, label in (("a", "Warm Ivory"), ("b", "Bold Crimson"), ("c", "Clean Gold")):
                events = [ln["event"] for ln in unit_events(folder, "look_sample/look-1-" + key)]
                assert events == ["submitting", "submitted", "done"], events
                done = unit_events(folder, "look_sample/look-1-" + key)[-1]
                assert done["file"] == "renders/look-1-%s.png" % key
                assert (folder / done["file"]).is_file()
                assert done["credits"] == FAKE_CREDITS
                assert (folder / "prompts" / ("look-1-%s.txt" % key)).is_file()
            assert ib._look_paid_count(folder) == 3
            assert len(fw.pictures) == 3
            # (e) the price line in plain words, read from Skill 74's written table at run time
            kie_mod = ih._kie()
            per = kie_mod.reference_table(kie_mod.load_price_evidence(),
                                          kie_mod.PINNED_DEFAULTS["Text to Image"])["medium"]["2K"]
            expected = "These samples use about %d of your picture credits." % max(1, int(round(per * 3)))
            first = fw.look_posts[0]
            assert re.match(r"^These samples use about \d+ of your picture credits\.$", first["price_line"])
            assert first["price_line"] == expected
            assert first["state"] == "making" and first["samples"] == []
            # (b) each picture shown as it lands: the posted sample count grows 1, 2, 3 (never set 2 before asked)
            seen = [len(p.get("samples") or []) for p in fw.look_posts]
            assert 1 in seen and 2 in seen and 3 in seen, seen
            assert all(all(s["set"] == 1 for s in (p.get("samples") or [])) for p in fw.look_posts)
        finally:
            stop_look(th)
    finally:
        fw.close()


def test_refs_go_to_the_image_to_image_model_with_https_links_only(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-refs")
        with fw.lock:
            fw.answers = {"brand_primary": "link: https://example.test/logo.png",
                          "image_links": "https://example.test/me.jpg\nhttp://not-secure.test/x.png\nhttps://example.test/team.png"}
        w.kie.on_create = ledger_first_guard(folder)
        th, _mgr = start_look(fw.url, folder, rec, "tok-refs")
        try:
            until(lambda: w.kie.create_posts >= 1, 8, "a sample start")
            _t2i, i2i = w.bd._resolve_image_models()
            first = w.kie.create_bodies[0]
            assert first["model"] == i2i
            assert first["input"]["input_urls"] == ["https://example.test/logo.png", "https://example.test/me.jpg", "https://example.test/team.png"]
            assert first["input"]["quality"] == "medium"
            # only 3 creates for the first set (b and c use the same refs)
            until(lambda: w.kie.create_posts == 3, 8, "3 starts")
            assert all(b["input"].get("input_urls") == first["input"]["input_urls"] for b in w.kie.create_bodies)
        finally:
            stop_look(th)
    finally:
        fw.close()


# -------------------------------------------------------------------------- R6, R5

def test_r6_a_saved_task_id_is_polled_and_never_sent_again(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-saved")
        write_ledger(folder, [
            line_row("look_sample/look-1-a", "submitting", tag="oldtag"),
            line_row("look_sample/look-1-a", "submitted", tag="oldtag", task_id="saved-task-1"),
        ])
        w.kie.add_task("saved-task-1", state="success", prompt="the saved one")
        w.kie.hold = False                                 # the two new starts finish on their first look
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-saved")
        try:
            until(lambda: done_count(folder) == 3, 8, "3 done lines")
            assert w.kie.create_posts == 2, "the saved unit was sent again"
            assert all("Warm Ivory" not in b["input"]["prompt"] for b in w.kie.create_bodies)
            assert "saved-task-1" in w.kie.polls, "the saved task id was never polled"
            events = [ln["event"] for ln in unit_events(folder, "look_sample/look-1-a")]
            assert events == ["submitting", "submitted", "done"], events
            assert [ln.get("task_id") for ln in unit_events(folder, "look_sample/look-1-a") if ln["event"] == "submitted"] == ["saved-task-1"]
            assert (folder / "renders" / "look-1-a.png").is_file()
        finally:
            stop_look(th)
    finally:
        fw.close()


def test_r5_an_open_tag_after_a_crash_writes_possible_double_pay_and_starts_once_more(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-crash")
        write_ledger(folder, [line_row("look_sample/look-1-a", "submitting", tag="oldtag")])
        w.kie.on_create = ledger_first_guard(folder)
        w.kie.hold = False
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-crash")
        try:
            until(lambda: done_count(folder) == 3, 8, "3 done lines")
            lines = unit_events(folder, "look_sample/look-1-a")
            events = [ln["event"] for ln in lines]
            assert events == ["submitting", "possible_double_pay", "submitting", "submitted", "done"], events
            assert lines[0]["tag"] == lines[1]["tag"] == "oldtag"
            assert lines[2]["tag"] != "oldtag"
            assert w.kie.create_posts == 3, "one more start only (plus the other two samples)"
            assert sum(1 for b in w.kie.create_bodies if "Warm Ivory" in b["input"]["prompt"]) == 1
        finally:
            stop_look(th)
        # a restart pays for nothing: every unit is done
        th2, _ = start_look(fw.url, folder, rec, "tok-crash")
        try:
            time.sleep(0.3)
            assert w.kie.create_posts == 3
            assert [ln["event"] for ln in unit_events(folder, "look_sample/look-1-a")][-1] == "done"
        finally:
            stop_look(th2)
    finally:
        fw.close()


def test_r18_a_429_goes_to_the_front_and_never_fails_a_sample(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-429")
        w.kie.queue = [{"code": 429}, {"http": 429}]     # body code 429, then HTTP 429; then normal
        w.kie.hold = False
        w.kie.on_create = ledger_first_guard(folder)
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-429")
        try:
            until(lambda: done_count(folder) == 3, 10, "3 done lines after two 429s")
            lines = read_lines(folder / "ledger.jsonl")
            slows = [ln for ln in lines if ln.get("event") == "provider_slow_down"]
            assert len(slows) == 2 and all(s.get("provider") == "kie" and s.get("tag") for s in slows), slows
            assert not [ln for ln in lines if ln.get("event") == "failed"]
            assert w.kie.create_posts == 5, "two refused starts went again, none was dropped"
            assert len(w.kie.create_bodies) == 3
            assert w.gov.answers.count(429) == 2 and w.gov.answers.count(200) == 3
            assert any(a["front"] for a in w.gov.acquires), "a 429 retry goes to the front of the line"
        finally:
            stop_look(th)
    finally:
        fw.close()


# -------------------------------------------------------------------------- AT70 (d), (f)

def test_more_twice_stops_at_nine_and_every_sample_is_on_the_ledger_and_in_the_cost_guess(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-more")
        w.kie.on_create = ledger_first_guard(folder)
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-more")
        try:
            until(lambda: w.kie.create_posts == 3, 8, "the first 3 starts")
            w.kie.release()
            until(lambda: done_count(folder) == 3 and fw.look_posts
                  and fw.look_posts[-1].get("state") == "ready", 8, "first set ready")
            assert ib._look_paid_count(folder) == 3

            # the cost guess counts every sample made (R7, AT70 f)
            answers = {"presentation_type": "from_scratch", "duration_min": "45", "deliverables": "script, workbook"}
            price = lambda: {"dollars": 1.0}
            last = w.tmp / "last-price.json"
            g0 = ih.cost_guess(answers, look_samples=0, reader=price, last_path=last, today="2026-12-24")
            g3 = ih.cost_guess(answers, look_samples=3, reader=price, last_path=last, today="2026-12-24")
            assert g3.guess - g0.guess == pytest.approx(3.0), (g0.guess, g3.guess)
            assert ih.cost_words(g3) != ih.cost_words(g0)

            # "Show me 3 more" once: set 2 starts, the price line follows the count
            for want, show, asked, labels in ((6, 2, 1, ("Soft Sage", "Sky Paper", "Warm Clay")),
                                              (9, 3, 2, ("Blush Light", "Cream Teal", "Paper Ink"))):
                with fw.lock:
                    fw.want, fw.show, fw.asked = want, show, asked
                until(lambda: w.kie.create_posts == want, 8, "starts for %d samples" % want)
                new = [b["input"]["prompt"] for b in w.kie.create_bodies[-3:]]
                for label in labels:
                    assert any(label in p for p in new), (label, [p[:80] for p in new])
                w.kie.release()
                until(lambda: done_count(folder) == want, 8, "%d done lines" % want)
                until(lambda: fw.look_posts[-1].get("state") == "ready"
                      and len(fw.look_posts[-1].get("samples") or []) == want, 8, "ready with %d samples" % want)
            time.sleep(0.3)
            assert w.kie.create_posts == 9, "a fourth set is never made"
            assert ib._look_paid_count(folder) == 9
            units = {ln["unit"] for ln in read_lines(folder / "ledger.jsonl") if ln.get("event") == "done"}
            assert units == {"look_sample/look-%d-%s" % (s, k) for s in (1, 2, 3) for k in "abc"}
            assert fw.look_posts[-1]["price_line"] == ib._look_price_line(9)
            assert fw.look_posts[-1]["price_line"] != ib._look_price_line(3)
            assert re.match(r"^These samples use about \d+ of your picture credits\.$", fw.look_posts[-1]["price_line"])
            assert len(fw.pictures) == 9
            g9 = ih.cost_guess(answers, look_samples=9, reader=price, last_path=last, today="2026-12-24")
            assert g9.guess - g0.guess == pytest.approx(9.0)
        finally:
            stop_look(th)
    finally:
        fw.close()


# -------------------------------------------------------------------------- old set / guards

def test_old_question_set_and_answered_look_spend_nothing(world):
    w = world
    fw = FakeWorker()
    try:
        # the old question bank has brand_primary but no look question: the watch never starts a helper
        folder_old, rec_old = make_folder(w.tmp, "tok-old", has_look=False)
        args = types.SimpleNamespace(worker_url=fw.url, run_dir=str(w.tmp / "runs"),
                                     company_id="acme", installation_id="inst-1")
        runs = w.tmp / "runs"
        mgr = ib._InterviewHelpers(args, runs)
        links = {rec_old["token"]: {"active": time.monotonic(), "looked": float("-inf"), "answered": [], "closed": False}}
        records = ib._open_link_records(args, runs)
        assert set(records) == {"tok-old"}
        mgr.sync(links, records)
        assert mgr.lookers == {} and mgr.refreshers == {}, "no helper for an interview without look"
        mgr.close()
        # a look that is already answered buys nothing
        folder_done, rec_done = make_folder(w.tmp, "tok-answered")
        with fw.lock:
            fw.answers = {"brand_primary": "none", "look": "a"}
        th, _mgr = start_look(fw.url, folder_done, rec_done, "tok-answered")
        try:
            until(lambda: fw.answers_gets >= 2, 8, "two answer reads")
            assert w.kie.create_posts == 0, "no sample after the look was picked"
        finally:
            stop_look(th)
        assert not (folder_done / "ledger.jsonl").is_file() or not read_lines(folder_done / "ledger.jsonl")
        assert ib._payload_has_look({"questions": [{"id": "look"}]}) is True
        assert ib._payload_has_look({"questions": [{"id": "brand_primary"}]}) is False
    finally:
        fw.close()


def test_a_failing_helper_never_stops_the_poll_or_the_interview(world, capsys):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-broken")
        args = types.SimpleNamespace(worker_url=fw.url, run_dir=str(w.tmp / "runs"),
                                     company_id="acme", installation_id="inst-1")
        mgr = ib._InterviewHelpers(args, w.tmp / "runs")

        class Broken:
            def refresh(self, *a, **k):
                raise RuntimeError("the helper is down")

        w.monkeypatch.setattr(ib, "_interview_helpers", lambda: Broken())
        mgr._refresh_once("tok-broken", str(folder))        # must not raise
        err = capsys.readouterr().err
        assert "helpers_failed" in err and "Traceback" not in err
        mgr.close()

        # the run-folder carry never raises either
        run_dir = w.tmp / "runs" / rec["intake_session_id"]
        run_dir.mkdir(parents=True)
        w.monkeypatch.setattr(ib, "_carry_look", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        ib._prepare_look_for_run(run_dir, {"answers": {}}, rec["intake_session_id"], False)
        assert "look_carry_failed" in capsys.readouterr().err

        # a worker that does not answer keeps the helper alive, quiet, and stoppable
        dead = types.SimpleNamespace(url="http://127.0.0.1:9")
        folder2, rec2 = make_folder(w.tmp, "tok-dead")
        th, _m = start_look(dead.url, folder2, rec2, "tok-dead")
        try:
            time.sleep(0.25)
            assert th.is_alive(), "the helper must keep trying, not die"
        finally:
            stop_look(th)
    finally:
        fw.close()


# -------------------------------------------------------------------------- real bridge tick

def _payload():
    rows = [
        ("presentation_type", 1, "enum", ["from_scratch"], "pre_presentation_capture.PRESENTATION_TYPE", "from_scratch"),
        ("topic", 2, "text", None, "intake.topic", "A calm home for busy families"),
        ("audience", 3, "text", None, "deck_brief.AUDIENCE", "busy parents, 30 to 50"),
        ("goal", 4, "enum", ["just_learn", "book_call"], "intake.goal", "just_learn"),
        ("cta_action", 5, "text", None, "deck_brief.CTA_ACTION", "Just learn"),
        ("tone", 6, "text", None, "deck_brief.TONE", "Teacher + Storyteller"),
        ("duration_min", 7, "integer", ["45"], "deck_brief.DURATION_MIN", "45"),
        ("people_in_pictures", 8, "enum", ["no_people"], "intake.people_in_pictures", "no_people"),
        ("brand_primary", 9, "text", None, "deck_brief.BRAND_PRIMARY", "none"),
        ("deliverables", 10, "text", None, "intake.deliverables", "script, workbook"),
        ("want_sales_checkout", 11, "enum", ["yes", "no"], "pre_presentation_capture.WANT_SALES_CHECKOUT", "no"),
        ("want_vsl_page", 12, "enum", ["yes", "no"], "pre_presentation_capture.WANT_VSL_PAGE", "no"),
        ("want_email_sequences", 13, "enum", ["yes", "no"], "pre_presentation_capture.WANT_EMAIL_SEQUENCES", "no"),
        ("want_motion_graphics", 14, "enum", ["yes", "no"], "pre_presentation_capture.WANT_MOTION_GRAPHICS", "no"),
        ("look", 15, "enum", ["a", "b", "c"], "intake.look", "b"),
    ]
    questions, values = [], {}
    for qid, order, kind, allowed, store_on, value in rows:
        q = {"id": qid, "order": order, "kind": kind, "required": True,
             "prompt": "Question %d?" % order, "storeOn": store_on}
        if allowed:
            q["allowed_values"] = allowed
        questions.append(q)
        values[qid] = value
    return {"question_set": "standard", "questions": questions}, values


def _start_worker_server(tmp_path):
    env = dict(os.environ)
    env.update(U24_ADMIN_TOKEN=ADMIN, U24_BOX_TOKEN="u24-box-token", U24_COMPANY="acme", U24_INSTALL="inst-u24")
    proc = subprocess.Popen([os.environ.get("NODE", "node"), str(HERE / "worker_server.mjs")],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
    line = proc.stdout.readline().strip()
    assert line.startswith("{"), line
    return proc, json.loads(line)["url"]


FAKE_LAUNCHER = '''"""Stands in for presentation_job.launcher in the U24 tick test."""
import os, pathlib


def dispatch_new(run_dir, client=None, deck_type=None, background=True, requested_parallel=None, mode=None):
    pid = os.getpid()
    (pathlib.Path(run_dir) / ".engine.pid").write_text(str(pid), encoding="utf-8")
    return pid
'''


def test_real_bridge_tick_drafts_cost_guess_and_samples_reach_the_worker_and_no_style_pick_decision(world):
    w = world
    from presentation_job import lease as real_lease
    fw = FakeWorker()
    proc, url = _start_worker_server(w.tmp)
    args = types.SimpleNamespace(
        worker_url=url, run_dir=str(w.tmp / "runs"), poll_ledger=str(w.tmp / "poll-ledger.jsonl"),
        company_id="acme", installation_id="inst-u24", per_session_dirs=True, max_pages=10,
        verbose=False, func=ib.cmd_watch)
    w.monkeypatch.setattr(ib, "FAST_POLL_S", 0.1)
    w.monkeypatch.setattr(ib, "SLOW_POLL_S", 0.1)
    w.monkeypatch.setattr(ib, "LOOK_POLL_S", 0.05)
    w.monkeypatch.setattr(ib, "LOOK_TASK_POLL_S", 0.15)
    w.kie.hold = False
    watch = None
    try:
        payload, values = _payload()
        status, minted = _http_json("POST", url + "/api/sessions", token=ADMIN, body={
            "run_id": "u24-deck", "box_id": "box1", "company_id": "acme", "installation_id": "inst-u24",
            "presentation_id": "pres-" + uuid.uuid4().hex[:8], "questions_payload": payload})
        assert status == 201, minted
        token = minted["token"]
        runs = w.tmp / "runs"
        folder = runs / ("pres-" + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True)
        (folder / "session.json").write_text(json.dumps({
            "presentation_id": folder.name, "session_id": minted["session_id"],
            "intake_session_id": minted["intake_session_id"], "token": token,
            "capability_url": "", "title": "Deck", "company_id": "acme",
            "installation_id": "inst-u24", "created_at": int(time.time()), "has_look": True}),
            encoding="utf-8")

        # fake writers (U45's fake_box) and a fake price; no real writer and no real price
        fb = _load("u24_fake_box", HERE.parent / "U45" / "fake_box.py")
        transport = fb.service()
        client = fb.writers(transport)
        w.monkeypatch.setattr(ib, "_helpers_writers", lambda: client)
        w.monkeypatch.setattr(ih, "picture_price", lambda adapter=None: {"dollars": 1.0})
        staged = w.tmp / "staged"
        pj = staged / "presentation_job"; pj.mkdir(parents=True)
        for name in ("__init__.py", "lease.py", "state.py", "env_store.py", "oc_paths.py"):
            (pj / name).write_text((SCRIPTS / "presentation_job" / name).read_text(encoding="utf-8"), encoding="utf-8")
        (pj / "launcher.py").write_text(FAKE_LAUNCHER, encoding="utf-8")
        cc = types.SimpleNamespace(ingest_deck_task=lambda run_dir, deck_slug=None, title=None, description=None,
                                   priority=None, requester_chat_id=None: "CC-FAKE-" + str(deck_slug))
        w.monkeypatch.setattr(ib, "_load_presentation_job",
                              lambda: types.SimpleNamespace(launcher=_pj_launcher(staged), lease=real_lease))
        w.monkeypatch.setattr(ib, "_load_cc_board", lambda: cc)
        w.monkeypatch.setattr(ib, "_retry_policy", lambda: {"backoff_base_s": 0.0, "backoff_cap_s": 0.0, "max_attempts": 10,
                                                            "notify_thresholds": (50, 70), "claim_ttl_s": 120.0})
        w.monkeypatch.setattr(ib, "_bridge_notify", lambda message: None)

        watch = threading.Thread(target=ib.cmd_watch, args=(args,), name="u24-watch", daemon=True)
        watch.start()
        # answer question by question; question 9 is the brand answer
        brand_at = None
        order = [q["id"] for q in payload["questions"]]
        for qid in order:
            if qid == "look":
                continue
            st, resp = _http_json("POST", url + "/api/sessions/" + token + "/answers",
                                  body={"question_id": qid, "value": values[qid]})
            assert st == 200, (qid, st, resp)
            if qid == "brand_primary":
                brand_at = time.monotonic()
        until(lambda: w.kie.create_posts >= 3, 8, "3 sample starts from the real watch tick")
        assert w.kie.create_times[0] - brand_at < 5.0
        assert [a["kind"] for a in w.gov.acquires[:3]] == ["look_sample"] * 3
        assert w.kie.create_bodies[0]["input"]["quality"] == "medium"
        # the samples reach the worker: ready state, three pictures, the price line
        until(lambda: _http_json("GET", url + "/api/sessions/" + token + "/look")[1].get("state") == "ready", 8,
              "the look ready on the worker")
        view = _http_json("GET", url + "/api/sessions/" + token + "/look")[1]
        assert [s["key"] for s in view["samples"]] == ["a", "b", "c"]
        assert view["samples"][0]["picture"] == "/api/sessions/" + token + "/look/picture?set=1&key=a"
        st, pic_status, pic_bytes = (_pic(url, token, 1, "a"))
        assert st == 200 and pic_bytes[:4] == b"\x89PNG"
        assert view["price_line"] == ib._look_price_line(3)
        # the drafts and the cost guess reach the worker (U45 helpers from the watch tick)
        answers_before_look = {qid: value for qid, value in values.items() if qid != "look"}
        last = pathlib.Path.home() / ".cache" / "presentation-dept" / "last-picture-price.json"
        today = date.today().isoformat()
        expect3 = ih.cost_guess(answers_before_look, look_samples=3, reader=lambda: {"dollars": 1.0},
                                last_path=last, today=today)
        expect0 = ih.cost_guess(answers_before_look, look_samples=0, reader=lambda: {"dollars": 1.0},
                                last_path=last, today=today)
        assert ih.cost_words(expect3) != ih.cost_words(expect0)

        def helpers_ok():
            st, h = _http_json("GET", url + "/api/sessions/" + token + "/helpers")
            if st != 200:
                return False
            drafts = (h.get("drafts") or {}).get("title") or []
            plan = (h.get("plan") or {}).get("cost_guess") or ""
            return len(drafts) == 3 and plan == ih.cost_words(expect3)

        until(helpers_ok, 15, "drafts and a cost guess that counts the 3 samples on the worker")
        h = _http_json("GET", url + "/api/sessions/" + token + "/helpers")[1]
        assert len(h["drafts"]["title"]) == 3 and h["plan"]["cost_guess"] == ih.cost_words(expect3)
        assert all(c["thinking"] and c["thinking"].get("type") == "enabled" for c in fb.seen(transport))

        # pick a look and finish: the look answer, the run folder, the carried look and the cost guess
        st, resp = _http_json("POST", url + "/api/sessions/" + token + "/answers",
                              body={"question_id": "look", "value": "b"})
        assert st == 200, resp
        st, done = _http_json("POST", url + "/api/sessions/" + token + "/complete", body={})
        assert st == 200, done
        run_dir = runs / minted["intake_session_id"]
        until(lambda: (run_dir / "plan" / "cost.json").is_file() and (run_dir / "plan" / "style.json").is_file()
              and (run_dir / "plan" / "look.json").is_file(), 15, "the run folder with the look and cost guess")
        until(lambda: (_ll.load(run_dir, minted["intake_session_id"]) or {}).get("state") == _ll.WORKER_ACKNOWLEDGED,
              10, "the handoff complete")
        style = json.loads((run_dir / "plan" / "style.json").read_text(encoding="utf-8"))
        b_def = [d for d in ib._look_definitions("") if d["set"] == 1 and d["key"] == "b"][0]
        assert style["look"] == "b" and style["palette"] == b_def["style"]["palette"]
        look_doc = json.loads((run_dir / "plan" / "look.json").read_text(encoding="utf-8"))
        assert look_doc["picked"] == "b" and look_doc["set"] == 1 and len(look_doc["samples"]) == 3
        cost = json.loads((run_dir / "plan" / "cost.json").read_text(encoding="utf-8"))
        assert cost["guess"] == round(expect3.guess, 4), (cost, expect3.guess)
        assert cost["guess"] > round(expect0.guess, 4)
        # every sample has a ledger line in the run and the interview; no open style pick decision anywhere
        for ledger_dir in (run_dir, folder):
            lines = read_lines(ledger_dir / "ledger.jsonl")
            look_lines = [ln for ln in lines if str(ln.get("unit") or "").startswith("look_sample/")]
            assert len(look_lines) == 9, [ln.get("event") for ln in look_lines]
            assert {"submitting", "submitted", "done"} <= {ln["event"] for ln in look_lines}
            assert not [ln for ln in lines if ln.get("event") == "decision_opened"], "no decision was opened"
            assert "style pick" not in json.dumps(lines).lower()
            if (ledger_dir / "decisions.jsonl").is_file():
                open_decisions = [d for d in (json.loads(x) for x in (ledger_dir / "decisions.jsonl").read_text().splitlines() if x.strip())
                                  if d.get("state") == "open"]
                assert not [d for d in open_decisions if "style" in json.dumps(d).lower()]
        for key in "abc":
            assert (run_dir / "renders" / ("look-1-%s.png" % key)).is_file()
        assert ib._look_paid_count(folder) == 3
    finally:
        if watch is not None and watch.is_alive():
            with contextlib.suppress(Exception):
                state = ib._box_state(args)
                (state / ".watch").write_text("ended-by-u24-test", encoding="utf-8")
            watch.join(timeout=10)
            assert not watch.is_alive(), "the watch did not stop"
        proc.terminate()
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)
        fw.close()


def _pj_launcher(staged):
    import importlib.util
    spec = importlib.util.spec_from_file_location("u24_fake_launcher", staged / "presentation_job" / "launcher.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pic(url, token, set_no, key):
    req = urllib.request.Request(url + "/api/sessions/" + token + "/look/picture?set=%d&key=%s" % (set_no, key))
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status, resp.headers.get("content-type"), resp.read()


# -------------------------------------------------------------------------- U24-D1: resends are capped

def test_r5_r6_a_lost_create_answer_gets_one_resend_then_the_sample_fails(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-lost")
        # create order is a, b, c, then a's one resend: a's two answers are lost, b and c are fine
        w.kie.queue = [{"drop": True}, {}, {}, {"drop": True}]
        w.kie.hold = False
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-lost")
        try:
            until(lambda: (folder / "ledger.jsonl").is_file()
                  and any(ln["event"] == "failed" for ln in unit_events(folder, "look_sample/look-1-a")),
                  8, "sample a failed after its one resend")
            time.sleep(0.5)                # many ticks: no further paid start may appear
            lines = unit_events(folder, "look_sample/look-1-a")
            assert [ln["event"] for ln in lines] == [
                "submitting", "possible_double_pay", "submitting", "failed"], lines
            assert sum(1 for ln in lines if ln["event"] == "possible_double_pay") == 1
            assert lines[-1]["reason"] == "The picture service did not answer. This sample was not made."
            assert w.kie.create_posts == 4, "a was sent twice (first try + one resend), b and c once"
            assert done_count(folder) == 2
            saved = json.loads((folder / "look.json").read_text(encoding="utf-8"))
            assert "look_sample/look-1-a" in saved["failed"]
        finally:
            stop_look(th)
    finally:
        fw.close()


def test_a_plain_refusal_is_not_resent_every_tick_and_stops_after_a_few_tries(world):
    w = world
    fw = FakeWorker()
    try:
        folder, rec = make_folder(w.tmp, "tok-400")
        w.monkeypatch.setattr(ib, "LOOK_REFUSED_BACKOFF_S", 0.15)
        w.kie.queue = [{"code": 400}] * 60      # every create is refused with no task made
        with fw.lock:
            fw.answers["brand_primary"] = "none"
        th, _mgr = start_look(fw.url, folder, rec, "tok-400")
        try:
            until(lambda: w.kie.create_posts >= 9, 8, "three tries per sample")
            until(lambda: (folder / "ledger.jsonl").is_file()
                  and all(any(ln["event"] == "failed" for ln in unit_events(folder, u))
                          for u in ("look_sample/look-1-a", "look_sample/look-1-b",
                                    "look_sample/look-1-c")), 8, "every sample stopped")
            time.sleep(0.5)                # many ticks: a bad request must not keep being resent
            assert w.kie.create_posts == 9, w.kie.create_posts
            for key in "abc":
                events = [ln["event"] for ln in unit_events(folder, "look_sample/look-1-" + key)]
                assert events == ["submitting", "failed"] * 3, (key, events)
            all_lines = read_lines(folder / "ledger.jsonl")
            assert not [ln for ln in all_lines if ln.get("event") == "possible_double_pay"]
            saved = json.loads((folder / "look.json").read_text(encoding="utf-8"))
            assert saved["failed"] == ["look_sample/look-1-a", "look_sample/look-1-b",
                                       "look_sample/look-1-c"], saved["failed"]
        finally:
            stop_look(th)
    finally:
        fw.close()


# -------------------------------------------------------------------------- R61 static

def test_no_model_id_price_or_limit_is_typed_in_the_bridge_look_code():
    src = (BRIDGE / "intake_bridge.py").read_text(encoding="utf-8")
    assert "sunburst-" not in src.lower(), "no model id typed"
    assert "api.kie.ai" not in src, "endpoints come from build_deck"
    assert "15.9" not in src and "0.0795" not in src, "no price typed"
    assert "gpt-image-2" not in src
    assert "deepseek-v4-" + "pro" not in src.lower()
    # the price line is read at run time from Skill 74's evidence table
    kie = ih._kie()
    per = kie.reference_table(kie.load_price_evidence(), kie.PINNED_DEFAULTS["Text to Image"])["medium"]["2K"]
    assert ib._look_price_line(3) == "These samples use about %d of your picture credits." % round(per * 3)
