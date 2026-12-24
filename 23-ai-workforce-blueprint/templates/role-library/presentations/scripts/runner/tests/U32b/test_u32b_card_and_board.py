"""U32b — the onboarding side of the card: start from a card; close without a
certificate when the ledger says done; the board never blocks the run.

Every board call and every chat send is a fake. No network, no paid call, no
real gateway, no real watchdog. Rows: AT41 and AT43.
"""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[2]
sys.path[:0] = [str(SCRIPTS)]

import cc_board  # noqa: E402
from runner.run_folder import RunFolder  # noqa: E402

ENV = {
    "COMMAND_CENTER_URL": "https://cc.example.test/",
    "CC_API_TOKEN": "test-api-token",
    "WEBHOOK_SECRET": "test-webhook-secret",
}
LINK = "https://interview.example.test/i/abc123"


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeResponse:
    def __init__(self, status, payload):
        self._status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def getcode(self):
        return self._status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeCC:
    """A fake Command Center: ingest makes a card, a deliverable is recorded,
    and PATCH done closes the card. The U32a gate accepts the ledger's done."""

    def __init__(self, task_id="task-u32b-1", clock=None, ingest_delay=0.0, refuse_done=False):
        self.task_id = task_id
        self.clock = clock
        self.ingest_delay = ingest_delay
        self.refuse_done = refuse_done
        self.status = "in_progress"
        self.requests = []

    def __call__(self, req, timeout=None):
        method = req.get_method()
        url = req.full_url
        raw = req.data.decode("utf-8") if req.data else ""
        body = json.loads(raw) if raw else {}
        self.requests.append({
            "method": method, "url": url, "body": body, "timeout": timeout,
            "headers": {k.lower(): v for k, v in req.header_items()},
        })
        if method == "POST" and url.endswith("/api/tasks/ingest"):
            if self.clock is not None:
                self.clock.advance(self.ingest_delay)
            return FakeResponse(201, {"ok": True, "task_id": self.task_id, "deduped": False})
        if method == "POST" and url.endswith(f"/api/tasks/{self.task_id}/deliverables"):
            return FakeResponse(201, {"id": "delivery-row-1"})
        if method == "PATCH" and url.endswith(f"/api/tasks/{self.task_id}"):
            status = body.get("status")
            if status == "done" and self.refuse_done:
                raise urllib.error.HTTPError(
                    url, 422, "refused", {},
                    io.BytesIO(json.dumps({"error": "refused"}).encode("utf-8")))
            self.status = status or self.status
            return FakeResponse(200, {"task": {"id": self.task_id, "status": self.status}})
        if method == "POST" and url.endswith(f"/api/tasks/{self.task_id}/status"):
            self.status = body.get("status") or self.status
            return FakeResponse(200, {"task": {"id": self.task_id, "status": self.status}})
        raise AssertionError(f"unexpected board call: {method} {url}")


def install_urlopen(monkeypatch, handler):
    monkeypatch.setattr(cc_board.urllib.request, "urlopen", handler)


def make_run(tmp_path, *, state="done", unit_state="done"):
    run_dir = tmp_path / "run-u32b"
    (run_dir / "copy").mkdir(parents=True)
    (run_dir / "copy" / "slide-001.json").write_text('{"slide": 1}', encoding="utf-8")
    (run_dir / "RUN.json").write_text(
        json.dumps({"run": "run-u32b", "title": "A small talk", "state": state}),
        encoding="utf-8")
    (run_dir / "units.json").write_text(json.dumps({
        "run": "run-u32b",
        "units": {"copy/slide-001": {
            "lane": "deck", "state": unit_state, "file": "copy/slide-001.json"}},
    }), encoding="utf-8")
    line = {"t": "2026-12-22T21:15:04-05:00", "lane": "deck", "unit": "copy/slide-001",
            "event": unit_state, "rung": 1}
    if unit_state == "done":
        line["file"] = "copy/slide-001.json"
    (run_dir / "ledger.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    return run_dir


# --------------------------------------------------------------------------
# AT41 — Create a card. The interview link is on the card and in the person's
# chat within 15 seconds.
# --------------------------------------------------------------------------

def test_at41_card_has_interview_link_and_chat_gets_it_within_15_seconds(tmp_path, monkeypatch):
    run_dir = tmp_path / "new run"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": LINK}), encoding="utf-8")
    clock = Clock()
    cc = FakeCC(task_id="task-start-1", clock=clock, ingest_delay=0.4)
    install_urlopen(monkeypatch, cc)
    sent = []

    def notify(chat_id, message, timeout):
        sent.append({"chat_id": chat_id, "message": message,
                     "timeout": timeout, "at": clock.now})
        return True

    tid = cc_board.start_card(run_dir, "Q1 launch talk", description="Build my launch talk",
                              person_chat_id="chat-42", env=ENV, notify=notify, clock=clock)
    assert tid == "task-start-1"
    assert len(cc.requests) == 1
    ingest = cc.requests[0]
    assert ingest["method"] == "POST"
    assert ingest["url"].endswith("/api/tasks/ingest")
    body = ingest["body"]
    assert body["department_slug"] == "presentations"
    assert body["requester_chat_id"] == "chat-42"
    assert LINK in body["description"]
    assert "Build my launch talk" in body["description"]
    assert len(sent) == 1
    assert sent[0]["chat_id"] == "chat-42"
    assert LINK in sent[0]["message"]
    assert sent[0]["at"] < 15
    assert 0 < sent[0]["timeout"] <= 15
    manifest = json.loads(
        (run_dir / "working" / "checkpoints" / "process_manifest.json").read_text(encoding="utf-8"))
    assert manifest["cc_task_id"] == "task-start-1"


def test_at41_link_from_the_call_and_chat_from_the_run(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-2"
    run_dir.mkdir()
    cc = FakeCC(task_id="task-start-2")
    install_urlopen(monkeypatch, cc)
    sent = []
    env = dict(ENV, PRESENTATION_REQUESTER_CHAT_ID="chat-env-7")

    def notify(chat_id, message, timeout):
        sent.append((chat_id, message, timeout))
        return True

    tid = cc_board.start_card(run_dir, "A talk", interview_url="https://interview.example.test/i/direct",
                              env=env, notify=notify, clock=Clock())
    assert tid == "task-start-2"
    assert "https://interview.example.test/i/direct" in cc.requests[0]["body"]["description"]
    assert sent[0][0] == "chat-env-7"
    assert "https://interview.example.test/i/direct" in sent[0][1]


def test_at41_without_a_link_nothing_is_created_or_sent(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-3"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": "   "}), encoding="utf-8")
    cc = FakeCC()
    install_urlopen(monkeypatch, cc)
    sent = []

    def notify(*args):
        sent.append(args)
        return True

    assert cc_board.start_card(run_dir, "A talk", env=ENV, notify=notify, clock=Clock()) is None
    assert cc.requests == []
    assert sent == []


def test_at41_board_down_still_sends_the_link_to_chat(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-4"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": LINK}), encoding="utf-8")

    def down(req, timeout=None):
        raise urllib.error.URLError("board is down")

    install_urlopen(monkeypatch, down)
    sent = []

    def notify(chat_id, message, timeout):
        sent.append((chat_id, message))
        return True

    tid = cc_board.start_card(run_dir, "A talk", person_chat_id="chat-8",
                              env=ENV, notify=notify, clock=Clock())
    assert tid is None
    assert sent == [("chat-8", f"Here is your interview link: {LINK}")]


def test_at41_chat_failure_leaves_the_card_and_the_link(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-5"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": LINK}), encoding="utf-8")
    cc = FakeCC(task_id="task-start-3")
    install_urlopen(monkeypatch, cc)

    def broken(chat_id, message, timeout):
        raise RuntimeError("chat is down")

    tid = cc_board.start_card(run_dir, "A talk", person_chat_id="chat-9",
                              env=ENV, notify=broken, clock=Clock())
    assert tid == "task-start-3"
    assert LINK in cc.requests[0]["body"]["description"]


def test_at41_chat_gets_only_the_remaining_time_budget(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-6"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": LINK}), encoding="utf-8")
    clock = Clock()
    cc = FakeCC(task_id="task-start-4", clock=clock, ingest_delay=14.5)
    install_urlopen(monkeypatch, cc)
    waits = []

    def notify(chat_id, message, timeout):
        waits.append(timeout)
        return True

    tid = cc_board.start_card(run_dir, "A talk", person_chat_id="chat-10",
                              env=ENV, notify=notify, clock=clock)
    assert tid == "task-start-4"
    assert len(waits) == 1
    assert 0 < waits[0] <= 0.6
    assert clock.now < 15


def test_at41_no_chat_id_still_creates_the_card_with_the_link(tmp_path, monkeypatch):
    run_dir = tmp_path / "run-7"
    run_dir.mkdir()
    (run_dir / "session.json").write_text(json.dumps({"capability_url": LINK}), encoding="utf-8")
    cc = FakeCC(task_id="task-start-5")
    install_urlopen(monkeypatch, cc)
    sent = []

    def notify(*args):
        sent.append(args)
        return True

    tid = cc_board.start_card(run_dir, "A talk", env=ENV, notify=notify, clock=Clock())
    assert tid == "task-start-5"
    assert LINK in cc.requests[0]["body"]["description"]
    assert sent == []


# --------------------------------------------------------------------------
# AT43 — With the board address unset the run reaches `done`. With the board
# back, one sync brings the card to `done`.
# --------------------------------------------------------------------------

def test_at43_real_run_reaches_done_offline_then_one_sync_closes_the_card(tmp_path, monkeypatch):
    calls = []

    def never(req, timeout=None):
        calls.append(req.full_url)
        raise AssertionError("no board call expected while the board is unset")

    install_urlopen(monkeypatch, never)
    path = tmp_path / "real-run"
    RunFolder.create(path, run="run-u32b", title="A small talk", asked=["deck"])
    with RunFolder(path) as folder:
        folder.resume([("deck", "copy/slide-001")])
        (path / "copy" / "slide-001.json").write_text('{"slide": 1}', encoding="utf-8")
        folder.ledger.send("done", "deck", "copy/slide-001", file="copy/slide-001.json")
        folder.tick()
        folder.update(state="done")
    assert json.loads((path / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"
    assert cc_board.ledger_says_done(path) is True
    assert cc_board.sync_card(path, task_id="task-u32b-1", env={}) is False
    assert calls == []
    assert json.loads((path / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"

    cc = FakeCC(task_id="task-u32b-1")
    install_urlopen(monkeypatch, cc)
    assert cc_board.stamp_task_id(path, "task-u32b-1") is True
    assert cc.status == "in_progress"
    assert cc_board.sync_card(path, env=ENV) is True
    assert cc.status == "done"


def test_at43_board_down_never_raises_and_leaves_the_run_done(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)

    def down(req, timeout=None):
        raise urllib.error.URLError("connection refused")

    install_urlopen(monkeypatch, down)
    assert cc_board.sync_card(run_dir, task_id="task-u32b-1", env=ENV) is False
    assert json.loads((run_dir / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"
    assert cc_board.ledger_says_done(run_dir) is True


def test_at43_one_sync_closes_the_card_done_without_a_certificate(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    cc_board.stamp_task_id(run_dir, "task-u32b-1")
    cc = FakeCC(task_id="task-u32b-1", refuse_done=False)
    install_urlopen(monkeypatch, cc)
    assert cc.status == "in_progress"
    assert cc_board.sync_card(run_dir, env=ENV) is True
    assert cc.status == "done"
    patches = [r for r in cc.requests if r["method"] == "PATCH"]
    assert len(patches) == 1
    body = patches[0]["body"]
    assert body["status"] == "done"
    assert body["phase_id"] == "LEDGER"
    assert "process_certificate_sha" not in body
    assert body["note"] == "Every piece in the run is finished."
    deliveries = [r for r in cc.requests
                  if r["method"] == "POST" and r["url"].endswith("/deliverables")]
    assert len(deliveries) == 1
    assert deliveries[0]["body"]["deliverable_type"] == "file"
    assert Path(deliveries[0]["body"]["path"]).is_file()
    before = len(cc.requests)
    assert cc_board.sync_card(run_dir, env=ENV) is True
    assert len(cc.requests) == before


@pytest.mark.parametrize("state,unit_state", [("working", "started"), ("done", "started")])
def test_at43_a_run_not_done_in_the_ledger_is_not_closed(tmp_path, monkeypatch, state, unit_state):
    run_dir = make_run(tmp_path, state=state, unit_state=unit_state)
    cc = FakeCC()
    install_urlopen(monkeypatch, cc)
    assert cc_board.ledger_says_done(run_dir) is False
    assert cc_board.sync_card(run_dir, task_id="task-u32b-1", env=ENV) is False
    assert cc.requests == []


def test_at43_the_ledger_saying_done_decides_even_before_run_state_is_written(tmp_path):
    run_dir = make_run(tmp_path, state="working", unit_state="done")
    assert cc_board.ledger_says_done(run_dir) is True


def test_at43_certificate_is_recorded_when_present(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    cert = run_dir / "delivery" / "mydeck-FINAL" / "PROCESS-CERTIFICATE.json"
    cert.parent.mkdir(parents=True)
    cert.write_text(json.dumps({"certificate_sha": "a" * 64}), encoding="utf-8")
    cc_board.stamp_task_id(run_dir, "task-u32b-1")
    cc = FakeCC(task_id="task-u32b-1")
    install_urlopen(monkeypatch, cc)
    assert cc_board.sync_card(run_dir, env=ENV) is True
    patch = next(r for r in cc.requests if r["method"] == "PATCH")
    assert patch["body"]["process_certificate_sha"] == "a" * 64


def test_at43_refused_close_returns_false_and_leaves_the_run_done(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    cc_board.stamp_task_id(run_dir, "task-u32b-1")
    cc = FakeCC(task_id="task-u32b-1", refuse_done=True)
    install_urlopen(monkeypatch, cc)
    assert cc_board.sync_card(run_dir, env=ENV) is False
    assert cc.status == "in_progress"
    assert json.loads((run_dir / "RUN.json").read_text(encoding="utf-8"))["state"] == "done"


def test_at43_unknown_card_id_makes_no_call(tmp_path, monkeypatch):
    run_dir = make_run(tmp_path)
    cc = FakeCC()
    install_urlopen(monkeypatch, cc)
    assert cc_board.sync_card(run_dir, env=ENV) is False
    assert cc.requests == []


def test_at43_ledger_last_line_per_unit_decides_done(tmp_path):
    run_dir = tmp_path / "ledger-run"
    (run_dir / "copy").mkdir(parents=True)
    for n in (1, 2):
        (run_dir / "copy" / f"slide-{n:03d}.json").write_text("{}", encoding="utf-8")
    (run_dir / "RUN.json").write_text(
        json.dumps({"run": "r", "title": "t", "state": "done"}), encoding="utf-8")
    rows = [
        {"t": "t1", "lane": "deck", "unit": "copy/slide-001", "event": "done",
         "rung": 1, "file": "copy/slide-001.json"},
        {"t": "t2", "lane": "deck", "unit": "copy/slide-002", "event": "done",
         "rung": 1, "file": "copy/slide-002.json"},
    ]
    ledger = run_dir / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert cc_board.ledger_says_done(run_dir) is True
    rows.append({"t": "t3", "lane": "deck", "unit": "copy/slide-002",
                 "event": "failed", "rung": 1, "reason": "x"})
    ledger.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert cc_board.ledger_says_done(run_dir) is False
