"""K-proof statement 12: fake full runs - image, video, speech, a special route, lip-sync,
a long task, one real downstream skill.

Every test is offline: fake transport / loopback stub and fake KIE answers, no external
network, no key, no paid call. One named test per clause:
  - image        createTask -> recordInfo -> save
  - video        createTask -> recordInfo -> save
  - speech       createTask -> recordInfo -> save
  - special      schema-declared sync endpoint (/api/v1/omni/audio/create), no createTask
  - lip-sync     createTask -> recordInfo -> save
  - long task    many generating polls with backoff, one submit, then success
  - downstream   Skill 59 cover_render drives the real Skill 74 CLI (submit/wait/save)
                 against a loopback stub
"""
import http.server
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fakes import K, KEY, MODEL, fx, make, slurp
from test_request_checks_k4 import create_schema

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.abspath(os.path.join(HERE, ".."))
REPO = os.path.abspath(os.path.join(SKILL, ".."))
COVER = os.path.join(REPO, "59-anthology-engine", "scripts", "cover_render.py")

TTS = ["Text to Speech"]
VIDEO = "wan/3-0-video"
SPEECH = "elevenlabs/text-to-speech-turbo-2-5"
SYNC = "gemini-omni-audio"
SYNC_PATH = "/api/v1/omni/audio/create"
LIPSYNC = "volcengine/video-to-video-lip-sync"

PNG = b"\x89PNG\r\n\x1a\n" + b"image-bytes"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"video-bytes"
MP3 = b"ID3" + b"audio-bytes"


def cat(*rows):
    return (200, {"code": 200, "data": {"total": len(rows), "models": [
        {"model": m, "title": m, "provider": "x", "taskType": tt, "pricingDesc": pr}
        for m, tt, pr in rows]}})


def info(task, state, **kw):
    d = {"taskId": task, "state": state}
    d.update(kw)
    return (200, {"code": 200, "data": d})


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.tmp = self._t.name
        self.addCleanup(self._t.cleanup)
        self.empty_reg = os.path.join(self.tmp, "none.json")

    def adapter(self, routes, env=None, clock=None):
        e = {"KIE_LIVE_REGISTRY": self.empty_reg,
             "OPENCLAW_SKILLS_DIR": os.path.join(self.tmp, "skills"),
             "KIE_LIVE_MIN_SPACING": "0"}
        e.update(env or {})
        return make(self.tmp, routes, mode="active", extra_env=e, clock=clock)

    def run_model(self, a, model, payload, name, timeout=None):
        req = {"model": model, "input": payload}
        if timeout is not None:
            req["timeout"] = timeout
        return a.cmd_run(req, os.path.join(self.tmp, "out-" + name))

    def assert_saved(self, r, filename, data):
        self.assertEqual(r["state"], "success", r.get("error"))
        self.assertEqual([os.path.basename(p) for p in r["saved_paths"]], [filename])
        self.assertTrue(os.path.isfile(r["saved_paths"][0]))
        self.assertEqual(slurp(r["saved_paths"][0], "rb"), data)


class FakeFullRuns(Base):
    def test_kproof12_image_full_run(self):
        routes = [
            ["GET", "/api/v1/models/%s/schema" % MODEL, [(200, fx("schema_image.json"))]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "IMG-1"}})]],
            ["GET", "recordInfo", [info("IMG-1", "success", model=MODEL, creditsConsumed=6,
                                        response={"resultUrls": ["https://tempfile.aiquickdraw.com/a.png"]})]],
            ["GET", "tempfile.aiquickdraw.com/a.png", [(200, PNG)]],
        ]
        a, tr, c = self.adapter(routes)
        r = self.run_model(a, MODEL, {"prompt": "a red fox in snow", "resolution": "1K"}, "image")
        self.assert_saved(r, "IMG-1_0.png", PNG)
        self.assertEqual((r["task_id"], r["model_id"], r["raw_family"]), ("IMG-1", MODEL, "market"))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST")["body"])
        self.assertEqual(body, {"model": MODEL, "input": {"prompt": "a red fox in snow", "resolution": "1K"}})

    def test_kproof12_video_full_run(self):
        schema = create_schema({"prompt": {"type": "string", "maxLength": 20000},
                                "resolution": {"type": "string", "enum": ["480P", "720P", "1080P"]},
                                "duration": {"type": "integer", "minimum": 1, "maximum": 15}}, ["prompt"])
        routes = [
            ["GET", "/api/v1/models/%s/schema" % VIDEO, [schema]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "VID-1"}})]],
            ["GET", "recordInfo", [info("VID-1", "success", model=VIDEO, creditsConsumed=80,
                                        response={"resultUrls": ["https://tempfile.aiquickdraw.com/v.mp4"]})]],
            ["GET", "tempfile.aiquickdraw.com/v.mp4", [(200, MP4)]],
        ]
        a, tr, c = self.adapter(routes)
        inp = {"prompt": "a city flyover at dawn", "resolution": "720P", "duration": 5}
        r = self.run_model(a, VIDEO, inp, "video")
        self.assert_saved(r, "VID-1_0.mp4", MP4)
        self.assertEqual((r["task_id"], r["model_id"]), ("VID-1", VIDEO))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST")["body"])
        self.assertEqual(body, {"model": VIDEO, "input": inp})

    def test_kproof12_speech_full_run(self):
        schema = create_schema({"text": {"type": "string", "maxLength": 5000},
                                "voice": {"type": "string"}}, ["text"])
        routes = [
            ["GET", "/api/v1/models/%s/schema" % SPEECH, [schema]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "TTS-1"}})]],
            ["GET", "recordInfo", [info("TTS-1", "success", model=SPEECH, creditsConsumed=6,
                                        response={"resultUrls": ["https://tempfile.aiquickdraw.com/voice.mp3"]})]],
            ["GET", "tempfile.aiquickdraw.com/voice.mp3", [(200, MP3)]],
        ]
        a, tr, c = self.adapter(routes)
        inp = {"text": "Hello from the fake KIE voice.", "voice": "pNInz6obpgDQGcFmaJgB"}
        r = self.run_model(a, SPEECH, inp, "speech")
        self.assert_saved(r, "TTS-1_0.mp3", MP3)
        self.assertEqual((r["task_id"], r["model_id"]), ("TTS-1", SPEECH))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST")["body"])
        self.assertEqual(body, {"model": SPEECH, "input": inp})

    def test_kproof12_special_route_full_run(self):
        props = {"name": {"type": "string", "maxLength": 50}, "audio_id": {"type": "string"},
                 "example_dialogue": {"type": "string", "maxLength": 100},
                 "gain": {"type": "integer", "minimum": 0, "maximum": 10}}
        url = "https://tempfile.aiquickdraw.com/omni.mp3"
        routes = [
            ["GET", "/api/v1/models/%s/schema" % SYNC,
             [create_schema(props, ["name", "audio_id"], path=SYNC_PATH)]],
            ["POST", SYNC_PATH, [(200, {"code": 200, "msg": "success",
                                        "data": {"resultUrls": [url], "audioId": "a"}})]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "NEVER"}})]],
            ["GET", "tempfile.aiquickdraw.com/omni.mp3", [(200, MP3)]],
            ["GET", "/api/v1/models", [cat((SYNC, TTS, "5 credits"))]],
        ]
        a, tr, c = self.adapter(routes)
        r = self.run_model(a, SYNC, {"name": "n", "audio_id": "a"}, "special")
        self.assertEqual((r["state"], r["raw_family"], r["result_urls"]), ("success", "sync", [url]))
        self.assertEqual(len(r["saved_paths"]), 1)
        self.assertTrue(r["task_id"].startswith("sync-"))
        self.assertTrue(os.path.basename(r["saved_paths"][0]).endswith("_0.mp3"))
        self.assertEqual(slurp(r["saved_paths"][0], "rb"), MP3)
        self.assertEqual(tr.n("POST", K.JOB_PATH), 0, "a special endpoint never goes to createTask")
        self.assertEqual(tr.n("POST", SYNC_PATH), 1)
        post = next(x for x in tr.calls if x["method"] == "POST")
        self.assertTrue(post["url"].endswith(SYNC_PATH))
        body = json.loads(post["body"])
        self.assertEqual((body["model"], body["name"], body["audio_id"]), (SYNC, "n", "a"))
        # the registry names this route as its own sync endpoint, and the catalog says so too
        with open(os.path.join(SKILL, "references", "kie-model-registry.json")) as fh:
            reg = json.load(fh)
        entry = next(m for m in reg["models"] if m["id"] == SYNC)
        self.assertEqual(entry["endpoint"], {"path": SYNC_PATH, "method": "post", "envelope": "sync"})
        rec = a.cmd_catalog(model=SYNC)["data"]["models"][0]
        self.assertEqual((rec["endpoint"]["path"], rec["envelope"]), (SYNC_PATH, "sync"))

    def test_kproof12_lipsync_full_run(self):
        props = {"mode": {"type": "string", "enum": ["lite", "basic"]},
                 "video_url": {"type": "string", "format": "uri"},
                 "audio_url": {"type": "string", "format": "uri"},
                 "align_audio": {"type": "boolean"}}
        schema = create_schema(props, ["audio_url", "mode", "video_url"])
        routes = [
            ["GET", "/api/v1/models/%s/schema" % LIPSYNC, [schema]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "LIP-1"}})]],
            ["GET", "recordInfo", [info("LIP-1", "success", model=LIPSYNC, creditsConsumed=40,
                                        response={"resultUrls": ["https://tempfile.aiquickdraw.com/lip.mp4"]})]],
            ["GET", "tempfile.aiquickdraw.com/lip.mp4", [(200, MP4)]],
        ]
        a, tr, c = self.adapter(routes)
        inp = {"audio_url": "https://files.invalid/line.mp3", "video_url": "https://files.invalid/face.mp4",
               "mode": "lite", "align_audio": True}
        r = self.run_model(a, LIPSYNC, inp, "lipsync")
        self.assert_saved(r, "LIP-1_0.mp4", MP4)
        self.assertEqual((r["task_id"], r["model_id"]), ("LIP-1", LIPSYNC))
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1)
        body = json.loads(next(x for x in tr.calls if x["method"] == "POST")["body"])
        self.assertEqual(body, {"model": LIPSYNC, "input": inp})

    def test_kproof12_long_task_poll_loop(self):
        schema = create_schema({"prompt": {"type": "string", "maxLength": 20000}}, ["prompt"])
        pending = [info("LONG-1", "generating", model=VIDEO) for _ in range(8)]
        done = info("LONG-1", "success", model=VIDEO, creditsConsumed=40,
                    response={"resultUrls": ["https://tempfile.aiquickdraw.com/long.mp4"]})
        routes = [
            ["GET", "/api/v1/models/%s/schema" % VIDEO, [schema]],
            ["POST", K.JOB_PATH, [(200, {"code": 200, "data": {"taskId": "LONG-1"}})]],
            ["GET", "recordInfo", pending + [done]],
            ["GET", "tempfile.aiquickdraw.com/long.mp4", [(200, MP4)]],
        ]
        a, tr, c = self.adapter(routes)
        t0 = c.t
        r = self.run_model(a, VIDEO, {"prompt": "a long slow shot"}, "long", timeout=300)
        self.assert_saved(r, "LONG-1_0.mp4", MP4)
        self.assertEqual(r["task_id"], "LONG-1")
        self.assertEqual(tr.n("GET", "recordInfo"), 9, "the poll loop kept asking until the task finished")
        self.assertEqual(tr.n("POST", K.JOB_PATH), 1, "a long wait never resubmits")
        self.assertEqual(c.slept, [3.0, 3.0, 4.5, 6.75, 10.125, 15.0, 15.0, 15.0, 15.0])
        self.assertGreater(c.t - t0, 60.0)


class _CoverStub(http.server.BaseHTTPRequestHandler):
    """Loopback fake KIE for the real Skill 74 CLI driven by Skill 59."""

    def log_message(self, *a):
        pass

    def _send(self, obj, status=200, raw=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        srv = self.server
        path = self.path.split("?")[0]
        srv.seen.append(("GET", path))
        if path == "/api/v1/models/%s/schema" % MODEL:
            return self._send(srv.schema)
        if path == "/api/v1/jobs/recordInfo":
            return self._send({"code": 200, "data": {
                "taskId": "COV-1", "state": "success", "creditsConsumed": 6,
                "response": {"resultUrls": [srv.result_url]}}})
        if path == "/files/cover.png":
            return self._send(None, raw=cover_png())
        return self._send({"code": 404, "msg": "no"}, 404)

    def do_POST(self):
        srv = self.server
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        path = self.path.split("?")[0]
        srv.seen.append(("POST", path, self.headers.get("Authorization")))
        if path == K.JOB_PATH:
            srv.creates.append(json.loads(raw or b"{}"))
            return self._send({"code": 200, "data": {"taskId": "COV-1"}})
        return self._send({"code": 404, "msg": "no"}, 404)


def cover_png():
    return (b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
            + (1024).to_bytes(4, "big") + (1536).to_bytes(4, "big")
            + b"\x08\x02\x00\x00\x00" + b"X" * 32)


class DownstreamSkill(Base):
    def test_kproof12_real_downstream_skill(self):
        if not os.path.isfile(COVER):
            self.skipTest("Skill 59 cover_render not beside Skill 74 in this checkout")
        prompt = ("Portrait book cover illustration in warm light. " * 500)[:19500]
        self.assertEqual(len(prompt), 19500)
        spec = importlib.util.spec_from_file_location("kproof12_cover_render", COVER)
        cover = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cover)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CoverStub)
        srv.seen, srv.creates = [], []
        srv.result_url = "http://127.0.0.1:%d/files/cover.png" % srv.server_port
        srv.schema = create_schema({"prompt": {"type": "string", "maxLength": 20000},
                                    "aspect_ratio": {"type": "string"},
                                    "output_format": {"type": "string"}}, ["prompt"])[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".openclaw"))
        old_hosts = cover.KIE_RESULT_HOSTS
        cover.KIE_RESULT_HOSTS = ("127.0.0.1",)
        self.addCleanup(setattr, cover, "KIE_RESULT_HOSTS", old_hosts)
        env = {"HOME": home, "KIE_API_KEY": KEY, "KIE_LIVE_REGISTRY": self.empty_reg,
               "KIE_LIVE_MIN_SPACING": "0", "KIE_LIVE_POLL_INITIAL": "0.01",
               "OPENCLAW_ROOT": os.path.join(home, ".openclaw"),
               "DSAF_GOVERNOR_DIR": os.path.join(self.tmp, "governor"),
               "PYTHONDONTWRITEBYTECODE": "1"}
        out = Path(self.tmp) / "cover.png"
        with mock.patch.dict(os.environ, env):
            for k in ("OPENCLAW_DATA_ROOT", "OC_ROOT", "KIE_LIVE_ADAPTER_PATH",
                      "KIE_PROMPT_POLICY_TEST_OFF", "OPENCLAW_SKILLS_DIR"):
                os.environ.pop(k, None)
            code, man = cover.render(prompt, out, base_url="http://127.0.0.1:%d" % srv.server_port,
                                     key_labels=("KIE_API_KEY",), poll_interval_s=0.1, poll_ceiling_s=30)
        self.assertEqual(code, cover.EX_OK, man)
        self.assertEqual((man["status"], man["task_id"]), ("rendered", "COV-1"))
        self.assertEqual(man["dimensions"], {"width": 1024, "height": 1536, "portrait": True})
        self.assertTrue(out.is_file())
        self.assertEqual(out.read_bytes(), cover_png())
        self.assertEqual(len(srv.creates), 1)
        self.assertEqual(srv.creates[0]["model"], cover.COVER_MODEL)
        self.assertEqual(srv.creates[0]["input"]["aspect_ratio"], "2:3")
        posts = [x for x in srv.seen if x[0] == "POST"]
        self.assertEqual([p[1] for p in posts], [K.JOB_PATH])
        self.assertEqual(posts[0][2], "Bearer " + KEY)
        gets = [x[1] for x in srv.seen if x[0] == "GET"]
        self.assertIn("/api/v1/models/%s/schema" % MODEL, gets)
        self.assertIn("/api/v1/jobs/recordInfo", gets)
        self.assertIn("/files/cover.png", gets)


if __name__ == "__main__":
    unittest.main()
