#!/usr/bin/env python3
"""The senders outside shared-utils and the numbered skills: their key never follows a redirect.

Each one calls a first server on 127.0.0.1 that names a second one. The first gets the key, the second
must get no call at all. No real network, no real key.
"""
import contextlib
import importlib.util
import io
import os
import pathlib
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
KEY = "MADE-UP-KEY-abcdef"

def load(path):
    spec = importlib.util.spec_from_file_location(pathlib.Path(path).stem.replace("-", "_"), ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        health = self.path == "/api/health"
        if not health:
            self.server.calls.append(str(self.headers))
        self.send_response(200 if health else self.server.status)
        if self.server.target and not health:
            self.send_header("Location", self.server.target + self.path)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST

    def log_message(self, *args):
        pass

class ScriptsKeepTheirKey(unittest.TestCase):
    def setUp(self):
        self.second = self.serve(200, "")
        self.first = self.serve(302, self.second.url)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def serve(self, status, target):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.status, server.target, server.calls = status, target, []
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def stopped(self):
        self.assertIn(KEY, self.first.calls[0])
        self.assertEqual(self.second.calls, [])

    def test_rescue_admission_is_a_failed_attempt_that_is_tried_again(self):
        client = load("scripts/lib/rescue_admission.py")
        for self.first.status in (301, 302, 303, 307, 308):
            with self.subTest(status=self.first.status), mock.patch.dict(os.environ, {client.SECRET_ENV: KEY}):
                with self.assertRaises(client.AdmissionTransportError):
                    client.urllib_transport(self.first.url, b"{}", timeout=5)
                self.stopped()

    def test_ready_check_alert_is_not_sent(self):
        check = load("scripts/ready-check.py")
        with mock.patch.dict(os.environ, {"RESCUE_RANGERS_WEBHOOK_URL": self.first.url,
                                          "FLEET_STANDING_BOX_SLUG": "made-up-box",
                                          "RESCUE_RANGERS_WEBHOOK_SECRET": KEY}):
            self.assertIs(check._ph_send_rescue("words", None), False)
        self.stopped()

    def test_consolidation_proof_names_the_redirect(self):
        proof = load("scripts/consolidation-proof.py")
        route = self.folder / "src/app/api/tasks/ingest/route.ts"
        route.parent.mkdir(parents=True)
        route.write_text("searchParams.get('dry')")
        (self.folder / ".env.local").write_text("PORT=%d\n" % self.first.server_port)
        with mock.patch.object(proof, "_cc_live_secret", return_value=KEY), \
                mock.patch.object(proof, "_cc_host_header", return_value={}):
            verdict, detail = proof.routing_dry_check(self.folder)
        self.assertEqual(verdict, "fail")
        self.stopped()
        self.assertIn("HTTP 302", detail)

    def test_intake_acceptance_model_call(self):
        harness = load("tests/acceptance/intake/run_intake_acceptance.py")
        with mock.patch.dict(os.environ, {"MADE_UP_KEY": KEY}), contextlib.suppress(urllib.error.HTTPError):
            harness.post_json({"name": "made-up", "base_url": self.first.url, "api_key_env": "MADE_UP_KEY"}, {}, 5)
        self.stopped()

    def test_host_dispatch_probe(self):
        probe = load("tests/s75-capability-control/tools/probe_host_dispatch.py")
        router = self.folder / "router.sqlite"
        with contextlib.closing(sqlite3.connect(router)) as db, db:
            db.execute("CREATE TABLE apiKeys (key, name, isActive)")
            db.execute("INSERT INTO apiKeys VALUES (?, ?, 1)", (KEY, probe.KEY_NAME))
            db.execute("CREATE TABLE requestDetails (id, timestamp, provider, model, status)")
        with mock.patch.multiple(probe, ROUTER_DB=str(router), HOST_BASE=self.first.url), \
                mock.patch.object(sys, "argv", ["probe", "--model", "made-up", "--out", str(self.folder)]), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(probe.main(), 1)
        self.stopped()
        self.assertIn("status=302", said.getvalue())

    def test_drive_broker_proof(self):
        broker = load("ledgers/evidence/U64-GK-02/broker_live_test.py")
        with contextlib.redirect_stdout(io.StringIO()):
            code, _ = broker.call("capabilities", {}, "made-up", base=self.first.url, token=KEY)
        self.stopped()
        self.assertEqual(code, 302)

if __name__ == "__main__":
    unittest.main()
