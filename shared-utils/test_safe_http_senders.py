#!/usr/bin/env python3
"""Every sender in shared-utils that carries a key stops at a redirect (safe_http.py).

Two servers on 127.0.0.1: the first answers every call with a redirect to the second. Each sender is
really called: the first server must have got the key, the second must not have got any call at all.
No real network, no real key.
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

SU = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SU))
KEY = "MADE-UP-KEY-abcdef"
TOKEN = json.dumps({"access_token": KEY, "expires_in": 3600, "token_type": "Bearer"}).encode()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        self.server.calls.append("%s %s\n%s\n%s" % (self.command, self.path, self.headers, body))
        self.send_response(self.server.status)
        if self.server.target:
            self.send_header("Location", self.server.target + self.path)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(TOKEN)))
        self.end_headers()
        self.wfile.write(TOKEN)

    do_GET = do_PATCH = do_POST

    def log_message(self, *args):
        pass


def load(rel, swap=None):
    """The file as a fresh module; `swap` puts another address in the place of a service's own."""
    text = (SU / rel).read_text(encoding="utf-8")
    for old, new in (swap or {}).items():
        assert old in text, (rel, old)
        text = text.replace(old, new)
    module = types.ModuleType("sender_" + re.sub(r"\W", "_", rel))
    module.__file__ = str(SU / rel)
    sys.modules[module.__name__] = module          # dataclasses look their module up while it loads
    exec(compile(text, module.__file__, "exec"), module.__dict__)
    return module


def has(name):
    try:
        return importlib.util.find_spec(name) is not None
    except ImportError:
        return False


class Senders(unittest.TestCase):
    def setUp(self):
        self.second = self.serve(200, "")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = pathlib.Path(home.name)
        env = {"HOME": home.name, "PATH": os.environ["PATH"], "OWNER_APPROVAL_STATE_DIR": home.name}
        env.update(dict.fromkeys(("MC_API_TOKEN", "WEBHOOK_SECRET", "GITHUB_TOKEN", "DEEPSEEK_API_KEY", "GOOGLE_API_KEY",
                                  "OPENAI_API_KEY", "OPENROUTER_API_KEY"), KEY))
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(time, "sleep")):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, status, target):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.status, server.target, server.calls = status, target, []
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def stops(self, call, sent=KEY):
        """call(address) as the sender does it; `sent` must reach the first server. Returns its answer to a 307."""
        for status in (302, 307):
            with self.subTest(status=status):
                self.second.calls.clear()
                first, answer = self.serve(status, self.second.url), None
                with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                    try:
                        answer = call(first.url)
                    except (Exception, SystemExit) as why:  # noqa: BLE001 - its own way to say no
                        answer = why
                if isinstance(answer, urllib.error.HTTPError):
                    self.addCleanup(answer.close)
                self.assertTrue(first.calls and sent in first.calls[0], (answer, first.calls))
                self.assertEqual(self.second.calls, [], answer)
        return answer

    def test_command_center_senders(self):
        def owner(url):
            os.environ["MISSION_CONTROL_URL"] = url
            return load("owner_approval/owner_approval.py")._call("GET", "/x")
        why = self.stops(owner)
        self.assertEqual((type(why).__name__, why.args[0]),
                         ("ApprovalHTTPError", "Command Center answered HTTP 307 for GET /x."))

        def record(url):
            env = {"MISSION_CONTROL_URL": url, "MC_API_TOKEN": KEY}
            return load("signature_launch_contract/approval_record.py")._fetch("made-up-id", env)
        self.assertIn("Command Center answered HTTP 307", str(self.stops(record)))

        def welcome(url):
            os.environ["MISSION_CONTROL_URL"] = url
            return load("zhc_welcome/zhc_welcome.py").write_cc_card("made-up", "Made Up")
        self.assertIs(self.stops(welcome), False)

        bridge = {"token": KEY, "secret": KEY, "timeout": 5}
        self.assertEqual(self.stops(lambda url: load("devils-advocate-bridge.py")._post_json(url, {}, bridge))[0], 307)
        self.assertEqual(self.stops(lambda url: load("signature_launch/launch_events.py")._post(url, KEY, [], 5)), 307)
        why = self.stops(lambda url: load("hq_activity.py").HqHttpTransport(url)(b"{}", {}))
        self.assertEqual((type(why), why.code), (urllib.error.HTTPError, 307))

    def test_convert_and_flow_senders(self):
        self.assertEqual(self.stops(lambda url: load("ghl_creds.py")._http_get(url, KEY)), (307, ""))
        products = lambda url: load("ghl/products_prices.py").UrllibTransport(KEY, url)  # noqa: E731
        self.assertEqual(self.stops(lambda url: products(url).request("GET", "/x")).status, 307)
        self.assertEqual(self.stops(lambda url: products(url).request("POST", "/x", {})).status, 307)

        def recipe(url):
            sys.path.insert(0, str(SU / "ghl"))
            try:
                module = load("ghl/recipe_transport.py")
            finally:
                sys.path.remove(str(SU / "ghl"))
            route = types.SimpleNamespace(route="GET /x", capability_id="made-up")
            ask = module.OperationRequest(op_class=None, location="made-up", target="made-up")
            with mock.patch.object(module.ci, "REST_BASE", url):
                return module.RestExecutor(KEY, 5).dispatch(route, ask)
        answer = self.stops(recipe)
        self.assertEqual((answer.status, answer.http_status), ("http_error", 307))

    def test_model_senders(self):
        chat = lambda url: load("llm_score.py")._post_chat(url, {"Authorization": KEY}, {}, 5)  # noqa: E731
        self.assertEqual(self.stops(chat).code, 307)
        for provider, name in (("openrouter", "OPENROUTER_API_KEY"), ("ollama-cloud", "OLLAMA_CLOUD_API_KEY")):
            page = lambda url: load("page_qc.py")._call_chat(provider, url, "m", "p", env={name: KEY})  # noqa: E731,B023
            self.assertEqual(self.stops(page).code, 307)
        self.assertEqual(self.stops(lambda url: load("fleet_preflight.py")._get_json(url, KEY)), (307, None, ""))
        direct = lambda url: load("decision_engine/providers/typesafe_direct.py")._default_http_post(  # noqa: E731
            url, b"{}", {"Authorization": KEY}, 5)
        self.assertEqual(self.stops(direct)[0], 307)
        router = lambda url: load("decision_engine/providers/openrouter_decisions.py")._urllib_transport(  # noqa: E731
            url, {"Authorization": KEY}, b"{}", 5)
        self.assertEqual(self.stops(router)[0], 307)

        def deepseek(url):
            adapter = load("provider_adapters.py").get_adapter("deepseek")
            adapter.base_url = url
            return adapter.invoke("made-up", [])
        self.assertEqual(type(self.stops(deepseek)).__name__, "AdapterError")
        for host, name in (("https://generativelanguage.googleapis.com", "_smoke_embed_google"),
                           ("https://api.openai.com", "_smoke_embed_openai"),
                           ("https://openrouter.ai", "_smoke_embed_openrouter")):
            answer = self.stops(lambda url: getattr(load("embedding_health.py", {host: url}), name)(KEY))  # noqa: B023
            self.assertFalse(answer[0])
            self.assertNotIn(KEY, answer[1])

    def test_fleet_senders(self):
        def alert(url):
            module = load("fleet_notify.py")
            with mock.patch.object(module, "alert_target", return_value=(url, "X-Made-Up", KEY)):
                return module.send_telegram("words")
        self.assertEqual(self.stops(alert), (False, "alert webhook HTTP 307", None))

        github = lambda url: load("fleet_refresh_runner.py",  # noqa: E731
                                  {"https://api.github.com": url}).wave5_deploy_preflight()
        self.assertEqual(self.stops(github).code, 1)
        (self.home / "openclaw.json").write_text(json.dumps({"channels": {"telegram": {"botToken": KEY}}}))
        telegram = lambda url: load("fleet_refresh_runner.py",  # noqa: E731
                                    {"https://api.telegram.org": url}).hc_telegram_getme({"root": self.home}, tries=1)
        self.assertEqual(self.stops(telegram), {"status": "fail", "detail": "token#1: HTTP 307"})

    def test_python_inside_the_tunnel_guard(self):
        text = (SU / "tunnel-takeover-guard.sh").read_text(encoding="utf-8")
        code = re.search(r"python3 -c '\n(import json, os, sys, urllib\.request\n.*?)' \"\$@\"", text, re.S).group(1)

        def guard(url):
            env = {**os.environ, "CLOUDFLARE_API_TOKEN": KEY, "TTG_NEW_ID": "made-up"}
            return subprocess.run([sys.executable, "-c", code.replace("https://api.cloudflare.com", url), "a.example.com"],
                                  env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(self.stops(guard).returncode, 0)

    @unittest.skipUnless(has("google.genai") and has("numpy"), "google-genai or numpy is not installed")
    def test_gemini_sdk(self):
        def embed(url):
            os.environ["GOOGLE_GEMINI_BASE_URL"] = url
            engine = load("embedding_engine.py")
            engine.get_embedding(engine.get_embedder("gemini"), "words", retries=1)
        self.stops(embed)

        def fallback(url):
            os.environ["GOOGLE_GEMINI_BASE_URL"] = url
            engine = load("embedding_engine.py")
            with mock.patch.object(engine, "get_db_index_provider", return_value=("gemini", engine.GEMINI_MODEL)), \
                    mock.patch.object(engine, "get_embedder", return_value=None), \
                    mock.patch.object(engine, "fallback_google_key", return_value=KEY):
                return engine._search_gemini_fallback("words", 1, "made-up.sqlite", "text")
        self.assertIsNone(self.stops(fallback))
        for timeout in (None, 5000):
            def fit(url):
                os.environ["GOOGLE_GEMINI_BASE_URL"] = url
                return load("semantic_task_fit.py")._embed_text("words", KEY, timeout)  # noqa: B023
            self.assertIsNone(self.stops(fit))

    @unittest.skipUnless(has("openai") and has("numpy"), "openai or numpy is not installed")
    def test_openai_sdk(self):
        def embed(url):
            os.environ["OPENAI_BASE_URL"] = url
            engine = load("embedding_engine.py")
            engine.get_embedding(engine.get_embedder("openai"), "words", retries=1)
        self.stops(embed)

    @unittest.skipUnless(has("google.auth") and has("requests") and has("cryptography"), "google-auth is not installed")
    def test_operator_google(self):
        from cryptography.hazmat.primitives import serialization as form
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            form.Encoding.PEM, form.PrivateFormat.PKCS8, form.NoEncryption()).decode()

        def google(url, token_url):
            module = load("operator_google.py", {"https://gmail.googleapis.com": url,
                                                 "https://www.googleapis.com/drive/": url + "/drive/",
                                                 "https://www.googleapis.com/upload/": url + "/upload/"})
            module.SA_PATH = self.home / "made-up.json"
            module.SA_PATH.write_text(json.dumps({"client_email": KEY + "@example.com", "private_key": pem,
                                                  "token_uri": token_url + "/token"}))
            return module
        token = self.serve(200, "")
        self.assertEqual(self.stops(lambda url: google(url, token.url).send_email("s", "b")),
                         (False, "gmail send failed: TooManyRedirects"))
        for call in (lambda g: g.find_sheet("made-up"), lambda g: g.upsert_sheet("made-up", "a,b", "made-up-id"),
                     lambda g: g.export_sheet_csv("made-up-id")):
            self.assertEqual(type(self.stops(lambda url: call(google(url, token.url)))).__name__,  # noqa: B023
                             "TooManyRedirects")

        def create(url):
            module = google(url, token.url)
            with mock.patch.object(module, "find_sheet", return_value=(None, "")):
                return module.upsert_sheet("made-up", "a,b")
        self.assertEqual(type(self.stops(create)).__name__, "TooManyRedirects")
        # The token call itself: its body is the signed proof.
        signed = lambda url: google(self.second.url, url).send_email("s", "b")  # noqa: E731
        self.assertFalse(self.stops(signed, "assertion=")[0])


if __name__ == "__main__":
    unittest.main()
