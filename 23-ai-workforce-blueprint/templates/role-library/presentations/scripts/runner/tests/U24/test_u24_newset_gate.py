"""U24 gate: `new` hands out a link for the new question set only when the
worker's mint answer says its served page can show both sets.

A main-like worker (old page, mint answer without the word) must give no
link and no run dir; the person gets the chat interview instead. A worker
answering like ours (word present, either switch) hands out the link as
today. After a roll-back to the old answer the next `new` gives chat again.
Loopback fake worker only."""
from __future__ import annotations

import http.server
import json
import pathlib
import sys
import threading
import types

HERE = pathlib.Path(__file__).resolve().parent
PRES = HERE.parents[3]
APP = PRES / "intake" / "interview-app"
BRIDGE = APP / "bridge"
if str(BRIDGE) not in sys.path:
    sys.path.insert(0, str(BRIDGE))

import intake_bridge as ib  # noqa: E402

ADMIN = "u24-gate-admin-token"


class FakeWorker:
    """`dual` is the word: True answers like ours, False like main's."""

    def __init__(self):
        self.bodies = []
        self.dual = False
        worker = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):
                return

            def do_POST(self):
                n = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}
                worker.bodies.append(body)
                if self.path.rstrip("/") == "/api/sessions":
                    ans = {
                        "token": "tok-gate",
                        "session_id": "sess-gate",
                        "intake_session_id": "intake-gate",
                        "capability_url": "https://worker.test/s/tok-gate",
                        "run_id": body.get("presentation_id"),
                    }
                    if worker.dual:
                        ans["dual_set_page"] = True
                    raw = json.dumps(ans).encode("utf-8")
                    self.send_response(201)
                else:
                    raw = b'{"error": "no such route"}'
                    self.send_response(404)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def _args(worker, runs):
    return types.SimpleNamespace(
        worker_url=worker.url, company_id="acme", installation_id="inst-1",
        title="Gate deck", recipient_chat_id=None, confirm_code=False,
        runs_dir=str(runs))


def test_main_like_worker_gets_no_link_and_chat_words(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    worker = FakeWorker()  # dual=False: answers like main's worker
    runs = tmp_path / "runs"
    try:
        rc = ib.cmd_new(_args(worker, runs))
    finally:
        worker.close()
    out = capsys.readouterr()
    text = out.out + out.err
    assert rc == 4, text
    assert "Interview link:" not in text and "capability_url" not in text, text
    assert "tok-gate" not in text, text
    assert "chat" in text.lower(), text
    assert "deck-intake-driver" in text, text
    assert not list(runs.glob("*/session.json")), list(runs.rglob("*"))


def test_our_worker_hands_out_link(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    worker = FakeWorker()
    worker.dual = True  # answers like ours (either switch: word is about the page)
    runs = tmp_path / "runs"
    try:
        rc = ib.cmd_new(_args(worker, runs))
    finally:
        worker.close()
    out = capsys.readouterr()
    assert rc == 0, out.out + out.err
    assert "Interview link: https://worker.test/s/tok-gate" in out.out
    assert len(list(runs.glob("*/session.json"))) == 1


def test_rollback_to_old_answer_gives_chat_again(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    worker = FakeWorker()
    worker.dual = True
    runs = tmp_path / "runs"
    try:
        rc1 = ib.cmd_new(_args(worker, runs))
        out1 = capsys.readouterr()
        assert rc1 == 0 and "Interview link:" in out1.out
        worker.dual = False  # rolled back: old worker answer again
        rc2 = ib.cmd_new(_args(worker, runs))
        out2 = capsys.readouterr()
    finally:
        worker.close()
    text2 = out2.out + out2.err
    assert rc2 == 4, text2
    assert "Interview link:" not in text2, text2
    assert "chat" in text2.lower(), text2
    assert len(list(runs.glob("*/session.json"))) == 1, "only the first link was handed out"
