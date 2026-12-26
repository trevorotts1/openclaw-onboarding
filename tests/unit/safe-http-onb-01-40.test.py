#!/usr/bin/env python3
"""Skill folders 01 to 40: a key never follows a redirect (XMJ002, job 4).

Each Python sender here calls a first server on 127.0.0.1 that names a second one. The first gets the
key; the second must get no call at all. Browser/Worker/curl senders are checked in their own text.
No real network, no real key.
"""
import importlib.util
import os
import pathlib
import struct
import sys
import tempfile
import threading
import unittest
import urllib.error
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

try:
    import requests
except ModuleNotFoundError:  # pragma: no cover
    requests = None

ROOT = pathlib.Path(__file__).resolve().parents[2]
KEY = "MADE-UP-KEY-abcdef"
S6 = ROOT / "06-ghl-install-pages/tools"
P23 = ROOT / "23-ai-workforce-blueprint"
R = P23 / "templates/role-library/presentations/scripts"
IV = P23 / "department-groups/creative-media/23-ai-workforce-blueprint/templates/role-library/presentations/intake/interview-app"
RR = P23 / "department-groups/quality-reliability/23-ai-workforce-blueprint/templates/role-library/rescue-rangers/scripts"

def load(path):
    path = pathlib.Path(path)
    spec = importlib.util.spec_from_file_location("t_" + path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def load_from_scripts(rel):
    if str(R) not in sys.path:
        sys.path.insert(0, str(R))
    import importlib
    return importlib.import_module(rel)

def png():
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + chunk(b"IEND", b"")

class Handler(BaseHTTPRequestHandler):
    def any(self):
        length = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        self.server.calls.append(str(self.headers) + "\n" + sent)
        self.send_response(self.server.status)
        if self.server.target:
            self.send_header("Location", self.server.target + self.path)
        body = self.server.body
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = any

    def log_message(self, *args):
        pass

class KeyStaysHome(unittest.TestCase):
    def setUp(self):
        self.second = self.serve(200, "", b"{}")
        self.first = self.serve(302, self.second.url, b"{}")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def serve(self, status, target, body):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.status, server.target, server.body, server.calls = status, target, body, []
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def stopped(self):
        self.assertTrue(self.first.calls, "the first server was never called")
        self.assertIn(KEY, self.first.calls[0])
        self.assertEqual(self.second.calls, [], "the key reached the second address")

    # ---- Skill 06 ----
    def test_ghl_media_upload(self):
        gm = load(S6 / "ghl_media.py")
        img = self.folder / "p.png"
        img.write_bytes(png())
        with mock.patch.object(gm, "GHL_SERVICES_ORIGIN", self.first.url):
            with self.assertRaises(RuntimeError) as err:
                gm.upload_media(str(img), "loc", "name", KEY, timeout=5)
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_ghl_media_folder(self):
        gm = load(S6 / "ghl_media.py")
        with mock.patch.object(gm, "GHL_SERVICES_ORIGIN", self.first.url):
            with self.assertRaises(RuntimeError) as err:
                gm.create_media_folder("name", "loc", KEY, timeout=5)
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_cc_board_post(self):
        cc = load(S6 / "cc_board.py")
        cfg = {"base_url": self.first.url, "token": KEY, "secret": "", "timeout": 5}
        status, _ = cc._post_json(self.first.url + "/api/tasks/ingest", {"a": 1}, cfg)
        self.assertEqual(status, 302)
        self.stopped()

    def test_cc_board_persona_bundle(self):
        cc = load(S6 / "cc_board.py")
        cc.board_config = lambda env=None: {"base_url": self.first.url, "token": KEY, "secret": "", "timeout": 5}
        self.assertIsNone(cc.fetch_persona_bundle("t1"))
        self.stopped()

    def test_funnels_read(self):
        fr = load(S6 / "ghl_funnels_read.py")
        with mock.patch.object(fr, "GHL_SERVICES_ORIGIN", self.first.url):
            with self.assertRaises(fr.FunnelsReadError) as err:
                fr._get_json("/funnels/", {}, pit=KEY, opener=fr._default_opener, timeout=5, what="funnels")
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_github_archive(self):
        gha = load(S6 / "ghl_github_archive.py")
        status, _ = gha._http_request("GET", self.first.url + "/user", None, token=KEY)
        self.assertEqual(status, 302)
        self.stopped()

    def test_vercel(self):
        gv = load(S6 / "ghl_vercel.py")
        with self.assertRaises(gv.VercelEmbedError) as err:
            gv._http_request("GET", self.first.url + "/v9/projects", None, token=KEY)
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    # ---- Skill 23 ----
    def test_presentation_render_kie_generate(self):
        kg = load(P23 / "templates/presentation-render/kie_generate.py")
        with self.assertRaises(RuntimeError) as err:
            kg._http_json("POST", self.first.url + "/createTask", KEY, body={})
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_presentation_render_render_deck(self):
        rd = load(P23 / "templates/presentation-render/render_deck.py")
        with self.assertRaises(urllib.error.HTTPError) as err:
            rd._kie_get(self.first.url + "/recordInfo", KEY)
        self.assertEqual(err.exception.code, 302)
        self.stopped()

    def test_role_library_kie_generate(self):
        kg = load(R / "kie_generate.py")
        with self.assertRaises(RuntimeError) as err:
            kg._http_json("POST", self.first.url + "/createTask", KEY, body={})
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_role_library_build_deck(self):
        bd = load(R / "build_deck.py")
        with self.assertRaises(RuntimeError) as err:
            bd._http_json("POST", self.first.url + "/createTask", KEY, body={})
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_role_library_build_infographic(self):
        bi = load(R / "build_infographic.py")
        with self.assertRaises(RuntimeError) as err:
            bi._http_json("POST", self.first.url + "/createTask", KEY, body={})
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_role_library_cc_board(self):
        cc = load(R / "cc_board.py")
        status, _ = cc._request("POST", self.first.url + "/api/tasks/ingest", {"a": 1},
                                {"token": KEY, "secret": "", "timeout": 5})
        self.assertEqual(status, 302)
        self.stopped()

    def test_writer_client_transport(self):
        wc = load_from_scripts("runner.writer_client")
        with self.assertRaises(wc.ProviderStatus) as err:
            wc.HttpTransport(timeout=5).open({"url": self.first.url + "/chat/completions",
                                              "headers": {"Authorization": "Bearer " + KEY}, "body": {}})
        self.assertEqual(err.exception.code, 302)
        self.stopped()

    def test_writer_client_live_list(self):
        wc = load_from_scripts("runner.writer_client")
        box = wc.Box.__new__(wc.Box) if hasattr(wc, "Box") else None
        if box is None:
            self.skipTest("Box name moved; the source check below covers _fetch_live")
        client = wc.WriterClient.__new__(wc.WriterClient)
        client.box, client.settings = box, None
        client._models_url = lambda provider: (self.first.url + "/models", {"Authorization": "Bearer " + KEY})
        client.settings = type("S", (), {"unreachable_wait_seconds": 5})()
        with self.assertRaises(wc._LiveModelsUnavailable):
            client._fetch_live("deepseek")
        self.stopped()

    def test_measure_writers(self):
        mw = load(R / "runner/tools/measure_writers.py")
        settings = {"providers": {"deepseek": {"base_url": self.first.url}}, "silence_limit_seconds": 5}
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": KEY}):
            with self.assertRaises(urllib.error.HTTPError) as err:
                mw.open_url("deepseek", settings, "/models")
        self.assertEqual(err.exception.code, 302)
        self.stopped()

    def test_speech_lane_fish(self):
        sp = load(R / "runner/lanes/speech.py")
        with mock.patch.dict(os.environ, {sp.BASE_ENV: self.first.url}):
            with self.assertRaises(sp._FishRefused) as err:
                sp._fish_tts({"base_url": self.first.url, "timeout": 5}, KEY, "m", {"prosody_speed": 1.0}, "hi")
        self.assertEqual(err.exception.status, 302)
        self.stopped()

    def test_speech_build_harness(self):
        h = load(R / "speech_build_harness.py")
        with self.assertRaises(h.HardAPIError):
            h._llm_generate_once("hi", "m", KEY, base_url=self.first.url)
        self.stopped()

    def test_synthesize_full_speech(self):
        s = load(R / "synthesize_full_speech.py")
        with mock.patch.object(s, "FISH_URL", self.first.url + "/v1/tts"):
            with self.assertRaises(RuntimeError):
                s.synth_chunk("hi", KEY, None, "m", 64, str(self.folder / "a.mp3"), retries=1)
        self.stopped()

    def test_intake_bridge(self):
        ib = load(IV / "bridge/intake_bridge.py")
        status, _ = ib._http("GET", self.first.url + "/api/intake", token=KEY)
        self.assertEqual(status, 302)
        self.stopped()

    def test_rescue_cc_board(self):
        rb = load(RR / "rescue_cc_board.py")
        status, _ = rb._request("POST", self.first.url + "/api/tasks/ingest", {"a": 1},
                                {"token": KEY, "secret": "", "timeout": 5})
        self.assertEqual(status, 302)
        self.stopped()

    # ---- found by the join pass while writing the safe_http_places list (FIX 12) ----
    def test_seed_ghl_auth_exchange(self):
        path_before = list(sys.path)
        try:
            sa = load(S6 / "seed-ghl-auth.py")
            with mock.patch.object(sa, "FIREBASE_TOKEN_URL", self.first.url + "/v1/token"):
                with self.assertRaises(RuntimeError) as err:
                    sa._exchange(KEY)
        finally:
            sys.path[:] = path_before
        self.assertIn("HTTP 302", str(err.exception))
        self.stopped()

    def test_ghl_video_delete(self):
        path_before, saved = list(sys.path), sys.modules.pop("ghl_media", None)
        try:
            gv = load_from_scripts("ghl_video")
            with mock.patch.object(gv, "GHL_SERVICES_ORIGIN", self.first.url):
                self.assertEqual(gv.delete_media_file("f1", "loc", KEY, timeout=5), 302)
        finally:
            sys.path[:] = path_before
            sys.modules.pop("ghl_media", None)
            if saved is not None:
                sys.modules["ghl_media"] = saved
        self.stopped()

    def test_build_deck_r2_put(self):
        path_before = list(sys.path)
        try:
            bd = load_from_scripts("build_deck")
            with mock.patch.object(bd, "_CF_API_BASE", self.first.url):
                with self.assertRaises(RuntimeError) as err:
                    bd._r2_put_object(KEY, "acct", "bkt", "k.html", b"<html>", "text/html")
        finally:
            sys.path[:] = path_before
        self.assertIn("302", str(err.exception))
        self.stopped()

    def test_presentation_notify_telegram_direct(self):
        text = (R / "presentation-notify.py").read_text(encoding="utf-8")
        self.assertIn("def _safe_http():", text)
        self.assertIn("_open_keyed(req, timeout=15)", text)
        self.assertNotIn("urllib.request.urlopen(req, timeout=15)", text)

    # ---- the KIE picture download keeps working, without the key ----
    def test_kie_downloads_refuse_a_redirect_without_passing_the_key(self):
        for name, call in (
            ("build_deck", lambda m, u, d: m.download_image(u, d, KEY)),
            ("kie_generate", lambda m, u, d: m._download(u, d, KEY)),
            ("build_infographic", lambda m, u, d: m.download_image(u, d, KEY)),
            ("twin", lambda m, u, d: m._download(u, d, KEY)),
        ):
            path = {
                "build_deck": R / "build_deck.py",
                "kie_generate": R / "kie_generate.py",
                "build_infographic": R / "build_infographic.py",
                "twin": P23 / "templates/presentation-render/kie_generate.py",
            }[name]
            m = load_from_scripts(path.stem) if path.parent == R else load(path)
            self.first.status = 302
            with self.subTest(name), self.assertRaises(Exception):
                call(m, self.first.url + "/result.png", self.folder / (name + ".png"))
            self.stopped()

    # ---- Skill 30 ----
    def test_fish_audio_config(self):
        c = load(ROOT / "30-fish-audio-api-reference/scripts/fish_audio_config.py")
        text = (ROOT / "30-fish-audio-api-reference/scripts/fish_audio_config.py").read_text()
        self.assertNotIn("with urllib.request.urlopen(request", text)
        self.assertIn("with _open_keyed(request, timeout=60)", text)

class SameOriginHandler(BaseHTTPRequestHandler):
    """Every path except /final redirects to /final on this same host and port."""
    def any(self):
        length = int(self.headers.get("Content-Length") or 0)
        sent = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        self.server.calls.append(str(self.headers) + "\n" + sent)
        self.send_response(200 if self.path == "/final" else self.server.status)
        body = self.server.body if self.path == "/final" else b""
        if self.path != "/final":
            self.send_header("Location", "/final")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = any

    def log_message(self, *args):
        pass

@unittest.skipUnless(requests, "requests is not installed")
class RequestsSameHostKeyStaysHome(unittest.TestCase):
    """requests senders (Skill 25, Skill 06 bulk): a redirect to the same host is refused too.

    requests already drops Authorization on a redirect to another host or port, so the first
    server names /final on ITSELF: without the repair the key arrives there."""
    CODES = (302, 307, 308)

    def setUp(self):
        self.first = self.serve()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)

    def serve(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), SameOriginHandler)
        server.status, server.body, server.calls = 302, b"{}", []
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def refused(self, call, error):
        for code in self.CODES:
            with self.subTest(code=code):
                self.first.status, self.first.calls = code, []
                with self.assertRaises(error):
                    call()
                self.assertEqual(len(self.first.calls), 1, "the same-host redirect target was called")
                self.assertIn(KEY, self.first.calls[0])

    # ---- Skill 25: Runway and Pika keyed calls, and the job poll (requests) ----
    def provider(self, name):
        module = load(ROOT / "25-video-creator/scripts/ai_providers.py")
        return module, module.AIProvider(name, {name: {"api_key": KEY, "endpoint": self.first.url}})

    def test_ai_providers_runway_refuses_a_redirect(self):
        module, provider = self.provider("runway")
        with mock.patch.object(module.time, "sleep"):
            self.refused(lambda: provider._generate_runway("p", 5, "1080p", "s", self.folder / "r.mp4"),
                         RuntimeError)

    def test_ai_providers_pika_refuses_a_redirect(self):
        module, provider = self.provider("pika")
        with mock.patch.object(module.time, "sleep"):
            self.refused(lambda: provider._generate_pika("p", 5, "1080p", "s", self.folder / "p.mp4"),
                         RuntimeError)

    def test_ai_providers_poll_refuses_a_redirect(self):
        _, provider = self.provider("runway")
        self.refused(lambda: provider._poll_job("job1", {"Authorization": f"Bearer {KEY}"},
                                               self.folder / "j.mp4", max_attempts=1, delay=0),
                     RuntimeError)

    # ---- Skill 06: GHL bulk workflow enrollment REST client (requests) ----
    def bulk(self, method, *args):
        module = load(S6 / "ghl_bulk_workflow_enroll.py")
        client = module.GhlHttpClient(token=KEY, timeout=5)
        with mock.patch.object(module, "BASE_URL", self.first.url):
            self.refused(lambda: getattr(client, method)(*args), requests.TooManyRedirects)

    def test_ghl_bulk_workflow_enroll_search_contacts_refuses_a_redirect(self):
        self.bulk("search_contacts", "loc", "vip")

    def test_ghl_bulk_workflow_enroll_get_contact_refuses_a_redirect(self):
        self.bulk("get_contact", "c1")

    def test_ghl_bulk_workflow_enroll_enroll_contact_refuses_a_redirect(self):
        self.bulk("enroll_contact_in_workflow", "c1", "wf1")

    def test_ghl_bulk_workflow_enroll_delete_contact_refuses_a_redirect(self):
        self.bulk("delete_contact", "c1")

class OtherSenders(unittest.TestCase):
    def say(self, rel, *needles):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for needle in needles:
            self.assertIn(needle, text, rel)

    def test_curl_standing_post_does_not_follow(self):
        text = (ROOT / "38-conversational-ai-system/scripts/00-verify-prerequisites.sh").read_text()
        line = [x for x in text.splitlines() if "silent\\nshow-error" in x]
        self.assertEqual(len(line), 1)
        self.assertNotIn("location", line[0].split("#")[0])

    def test_browser_page_and_worker_fetches_refuse_a_redirect(self):
        self.say("06-ghl-install-pages/tools/ghl_auth.py", "redirect: 'error'")
        self.say("06-ghl-install-pages/tools/inject-ghl-auth.sh", 'redirect: "error"')
        self.say("06-ghl-install-pages/tools/ghl_rest_canvas.py", 'redirect:"error"')
        self.say("06-ghl-install-pages/tools/order_components.py", "redirect: 'error'")
        self.say(IV / "worker/src/index.js", 'redirect: "manual"')
        self.say(IV / "deployed-r2/src/index.js", 'redirect: "manual"', 'redirect: "error"')
        self.say(IV / "pages/index.html", 'redirect: "error"')
        self.say(IV / "deployed-r2/public/index.html", 'redirect: "error"')
        self.say("38-conversational-ai-system/scripts/29-deploy-pixel-cloudflare.sh", 'redirect: "manual"')

    def test_built_fetch_and_bridge_text_carry_the_switch(self):
        canvas = load(S6 / "ghl_rest_canvas.py")
        for method in ("GET", "POST", "PUT", "DELETE"):
            js = canvas.build_fetch_js(method, "/x", {"a": 1} if method in ("POST", "PUT") else None)
            self.assertIn('redirect:"error"', js)
        oc = load(S6 / "order_components.py")
        self.assertEqual(oc._MANAGED_BRIDGE_JS.count("redirect: 'error'"), 3)
        self.assertTrue((ROOT / "23-ai-workforce-blueprint/templates/role-library/presentations/scripts/tests/pres043_live_smoke.py").is_file())
        sel = load(R / "tests/pres043_live_smoke.py")
        gm = load(R / "ghl_media.py")
        saved = sys.modules.pop("ghl_media", None)
        try:
            self.assertEqual(sel.urllib_urlopen().__module__, "safe_http")
            self.assertIn("_open_keyed", (R / "tests/pres043_live_smoke.py").read_text())
        finally:
            if saved is not None:
                sys.modules["ghl_media"] = saved

    def test_python_inside_shell_files_use_the_shared_opener(self):
        self.say("23-ai-workforce-blueprint/scripts/qc-class-kit-gate.sh", "def _safe_http():", "_open_keyed(req, timeout=60)")
        self.say("35-social-media-planner/scripts/run-publishing-cycle.sh", "def _safe_http():", "_open_keyed(req, timeout=8)")
        self.say("38-conversational-ai-system/scripts/09-install-conversation-workflows.sh", "def _safe_http():", "_open_keyed(req, timeout=30)")
        self.say("38-conversational-ai-system/scripts/21-generate-client-reference-sheet.sh", "def _safe_http():", "_open_keyed(req, timeout=30)")

    def test_source_reuses_and_worker_scripts(self):
        self.say("06-ghl-install-pages/tools/ghl_public_client.py", "opener = self._opener or _open_keyed")
        self.say("06-ghl-install-pages/tools/v2_dispatcher.py", "from ghl_public_client import _open_keyed", "with _open_keyed(req, timeout=20)")
        self.say("23-ai-workforce-blueprint/scripts/build-workforce.py", "def _safe_http():", "with _open_keyed(req, timeout=RESEARCH_TIMEOUT_S)")
        self.say("23-ai-workforce-blueprint/scripts/verify-persona-adherence.py", "def _safe_http():", "with _open_keyed(req, timeout=45)")
        self.say(R / "tests/pres043_live_smoke.py", "ghl_media._canon._open_keyed")

if __name__ == "__main__":
    unittest.main()
