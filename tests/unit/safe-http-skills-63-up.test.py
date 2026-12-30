#!/usr/bin/env python3
"""The senders of the skills 63 and up (without 87): their key never follows a redirect.

Each one calls a first server on 127.0.0.1 that names a second one. The first gets the key, the second
must get no call at all. No real network, no real key. The TypeScript sender of Skill 77 is tested in its
own suite (runtime/tests/route-choice.test.ts).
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
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "86-ultimate-funnel-ai"))  # ufa package for the Skill 86 helpers
KEY = "MADE-UP-KEY-abcdef"
CODES = (301, 302, 303, 307, 308)
SENDERS = (
    "65-rescue-receiver/rr_escalate.py", "65-rescue-receiver/rr_tickets_prune.py", "69-archify/scripts/cc_board.py",
    "71-blackceo-signature-page/scripts/ship_run_events.py", "71-blackceo-signature-page/scripts/stage_gate.py",
    "72-motion-video-plus/scripts/tts.py", "74-kie-live-adapter/scripts/kie_live_adapter.py",
    "77-council-of-wise-elders/scripts/ghl-client-emails.py", "86-ultimate-funnel-ai/ufa/adapters/media/media_review.py",
    "86-ultimate-funnel-ai/ufa/adapters/skill06/bridge.py")


SKILL86_FORM = r'''def _safe_http():
    """shared-utils/safe_http.py: a key never follows a redirect. A box whose shared-utils is older gets the same in short."""
    import importlib.util, pathlib, types
    roots = [*pathlib.Path(globals().get("__file__") or "/").resolve().parents]
    for helper in (r / "shared-utils" / "safe_http.py" for r in roots):
        if helper.is_file():
            spec = importlib.util.spec_from_file_location("safe_http", helper)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

    class Refuse(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    def open_keyed(request, *args, context=None, **kwargs):
        https = urllib.request.HTTPSHandler(context=context)
        return urllib.request.build_opener(Refuse, https).open(request, *args, **kwargs)

    def open_download(request, *args, **kwargs):
        for name in set(request.headers) - {"User-agent", "Accept", "Range"}:
            request.add_unredirected_header(name, request.headers.pop(name))
        return urllib.request.urlopen(request, *args, **kwargs)
    return types.SimpleNamespace(open_keyed=open_keyed, open_download=open_download)'''

def load(path):
    spec = importlib.util.spec_from_file_location(pathlib.Path(path).stem.replace("-", "_"), ROOT / path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.calls.append(str(self.headers))
        self.send_response(self.server.status)
        if self.server.target:
            self.send_header("Location", self.server.target + self.path)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    do_GET = do_POST

    def log_message(self, *args):
        pass


class SkillsKeepTheirKey(unittest.TestCase):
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

    def every_redirect(self):
        for self.first.status in CODES:
            self.first.calls.clear()
            with self.subTest(status=self.first.status):
                yield self.first.status
                self.assertIn(KEY, self.first.calls[0])
                self.assertEqual(self.second.calls, [])

    def child(self, argv, said, **settings):
        done = subprocess.run([sys.executable, *argv], input=json.dumps(said), capture_output=True, text=True, timeout=60,
                              env={"PATH": os.environ["PATH"], "HOME": str(self.folder), **settings})
        self.assertEqual(done.stderr, "")
        return json.loads(done.stdout.splitlines()[-1])

    def test_every_sender_carries_the_readme_function_unchanged(self):
        function = re.search(r"```python\n(def _safe_http\(\):\n.*?)\n\n_open_keyed = ",
                             (ROOT / "shared-utils/README.md").read_text(encoding="utf-8"), re.S).group(1)
        # Skill 86 has its own approved form (a02643941: "keeps only the file's own parents so the
        # engine names no home folder"). Its two senders are held to it word for word.
        for path in SENDERS:
            with self.subTest(path=path):
                text = (ROOT / path).read_text(encoding="utf-8")
                wanted = SKILL86_FORM if path.startswith("86-ultimate-funnel-ai/") else function
                self.assertIn("\n" + wanted + "\n", text)
                self.assertNotIn("urllib.request.urlopen(", text.replace(wanted, ""))

    def test_65_rescue_escalation_waits_and_tries_again(self):
        escalate = load("65-rescue-receiver/rr_escalate.py")
        for status in self.every_redirect():
            answer = escalate.post(self.first.url, KEY, {})
            self.assertEqual((answer, escalate.classify(*answer)), ((status, {}), "queued_will_retry"))

    def test_65_ticket_prune_reads_nothing_and_names_the_code(self):
        prune = load("65-rescue-receiver/rr_tickets_prune.py")
        for status in self.every_redirect():
            self.assertEqual(prune.fetch_all(self.first.url, "tickets", KEY), ([], "GET rows -> HTTP %d" % status))

    def test_69_archify_board(self):
        board = load("69-archify/scripts/cc_board.py")
        for status in self.every_redirect():
            self.assertEqual(board._request("POST", self.first.url, {}, {"token": KEY, "secret": KEY, "timeout": 5}), (status, {}))

    def test_71_gate_event_goes_to_the_spool(self):
        gate = load("71-blackceo-signature-page/scripts/stage_gate.py")
        token, spool = self.folder / "token", self.folder / "spool"
        token.write_text(KEY)
        with mock.patch.dict(os.environ, {"SKILL71_RUNS_SHIP_URL": self.first.url, "SKILL71_RUNS_SHIP_TOKEN_FILE": str(token),
                                          "SKILL71_RUNS_SPOOL": str(spool)}), \
                mock.patch.object(gate, "load_state", return_value=({"run_id": "made-up"}, None)):
            for turn, _ in enumerate(self.every_redirect(), 1):
                gate.emit_event(self.folder, {"event_type": "stage_closed"})
                self.assertEqual(len((spool / "gate-spool.jsonl").read_text().splitlines()), turn)

    def test_71_shipper_keeps_the_line(self):
        ship = load("71-blackceo-signature-page/scripts/ship_run_events.py")
        for status in self.every_redirect():
            with contextlib.redirect_stderr(io.StringIO()) as said:
                self.assertIs(ship.post_events(self.first.url, KEY, [{}]), False)
            self.assertIn("HTTP %d" % status, said.getvalue())

    def test_72_voice(self):
        tts = load("72-motion-video-plus/scripts/tts.py")
        with mock.patch.object(tts, "API", self.first.url):
            for status in self.every_redirect():
                with self.assertRaisesRegex(RuntimeError, "HTTP %d" % status):
                    tts.tts_request(KEY, "made-up", "made-up", 1, "words")

    def test_74_kie_call_is_refused_and_a_result_download_still_follows(self):
        send = load("74-kie-live-adapter/scripts/kie_live_adapter.py").UrllibTransport().request
        for status in self.every_redirect():
            for method, body in (("GET", None), ("POST", b"{}")):
                self.assertEqual(send(method, self.first.url, {"Authorization": "Bearer " + KEY}, body, 5), (status, b"{}"))
        self.first.status = 302
        for guard in (None, lambda address: True):
            self.second.calls.clear()
            self.assertEqual(send("GET", self.first.url, {"User-Agent": "made-up/1"}, None, 5, guard=guard), (200, b"{}"))
            self.assertIn("made-up/1", self.second.calls[0])

    def test_77_client_emails(self):
        settings = self.folder / "settings"
        settings.write_text("GOHIGHLEVEL_API_KEY=%s\n" % KEY)
        for _ in self.every_redirect():
            said = self.child(["-I", str(ROOT / "77-council-of-wise-elders/scripts/ghl-client-emails.py")],
                              {"slug": "made-up-company", "seeds": ["a@example.com"], "operator": [], "location_id": "made-up"},
                              COUNCIL_GHL_ENV_FILE=str(settings), COUNCIL_GHL_API_BASE=self.first.url)
            self.assertEqual((said["status"], said["emails"]), ("error", []))

    def test_86_picture_review(self):
        for status in self.every_redirect():
            said = self.child([str(ROOT / "86-ultimate-funnel-ai/ufa/adapters/media/media_review.py")],
                              {"operation": "review", "wire_format": "openai_chat", "address": self.first.url, "model": "made-up",
                               "key_env": "MADE_UP", "image_b64": ""}, MADE_UP=KEY)
            self.assertEqual(said, {"error_code": "review_unavailable", "error": "the reviewer answered HTTP %d" % status})

    def test_86_picture_upload(self):
        tools, picture = self.folder / "tools", self.folder / "a.jpg"
        tools.mkdir()
        picture.write_bytes(b"\xff\xd8\xffpicture")
        (tools / "ghl_media.py").write_text(
            "GHL_SERVICES_ORIGIN, GHL_MEDIA_UPLOAD_PATH, GHL_MEDIA_VERSION = %r, '/upload', 'made-up'\n"
            "resolve_location_pit = lambda: %r\nverify_png = lambda path: False\n"
            "_multipart_encode = lambda fields, name, path: (b'body', 'made-up/form')\n" % (self.first.url, KEY))
        child = load("86-ultimate-funnel-ai/ufa/adapters/skill06/bridge.py")._CHILD
        for status in self.every_redirect():
            said = self.child(["-c", child], {"skill_folder": str(self.folder), "op": "upload_media",
                                              "args": {"path": str(picture), "location_id": "made-up", "name": "a.jpg"}})
            self.assertEqual((said["ok"], said["message"]), (False, "media upload HTTP %d: {}" % status))

    def test_64_agnes_commands_refuse_a_redirect(self):
        source = ROOT / "64-agnes-video"
        with zipfile.ZipFile(source / "agnes-video.skill") as package:
            for name, commands in (("EXAMPLES.md", 4), ("INSTALL.md", 1), ("agnes-video-full.md", 4)):
                text = (source / name).read_text(encoding="utf-8")
                self.assertEqual((text.count("--location"), text.count("--location --max-redirs 0 ")), (commands, commands), name)
                self.assertEqual(package.read(name).decode("utf-8"), text, name)


if __name__ == "__main__":
    unittest.main()
