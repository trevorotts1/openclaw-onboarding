"""U24/D1: the bridge `new` command mints a session from pages/questions.json.

Runs the real cmd_new path against a fake worker (loopback HTTP only). On the
base the payload builder raises for curated ids that no longer exist in the
deleted bank, cmd_new returns 2 and no session record is written.
"""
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

ADMIN = "u24-d1-admin-token"


class FakeWorker:
    def __init__(self):
        self.bodies = []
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
                    raw = json.dumps({
                        "token": "tok-d1",
                        "session_id": "sess-d1",
                        "intake_session_id": "intake-d1",
                        "capability_url": "https://worker.test/s/tok-d1",
                        "dual_set_page": True,
                        "run_id": body.get("presentation_id"),
                    }).encode("utf-8")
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


def test_new_mints_a_session_with_has_look_stamped(tmp_path, monkeypatch):
    pages = json.loads((APP / "pages" / "questions.json").read_text(encoding="utf-8"))
    monkeypatch.setenv("INTAKE_ADMIN_TOKEN", ADMIN)
    monkeypatch.setenv("PRESENTATION_ENGINE", "old")
    worker = FakeWorker()
    try:
        runs = tmp_path / "runs"
        args = types.SimpleNamespace(
            worker_url=worker.url, company_id="acme", installation_id="inst-1",
            title="D1 deck", recipient_chat_id=None, confirm_code=False,
            runs_dir=str(runs))
        rc = ib.cmd_new(args)
    finally:
        worker.close()

    assert rc == 0, "cmd_new must mint a session from pages/questions.json"
    assert len(worker.bodies) == 1, worker.bodies
    payload = worker.bodies[0]["questions_payload"]
    assert payload["question_set"] == "standard"
    assert [q["id"] for q in payload["questions"]] == [q["id"] for q in pages["questions"]]
    assert payload["questions"] == pages["questions"]

    records = list(runs.glob("*/session.json"))
    assert len(records) == 1, records
    record = json.loads(records[0].read_text(encoding="utf-8"))
    assert payload["run_id"] == record["presentation_id"]
    assert record["has_look"] is True, record
