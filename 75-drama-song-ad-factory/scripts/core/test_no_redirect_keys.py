"""A redirect never carries a drama tool's key, token or signature to another address.

Two made-up servers on 127.0.0.1: the first answers every call with a redirect to the
second, and the second must receive nothing. No real network, no real key.
"""
# --- s75 test isolation: the one shared entry (tests/s75_isolation.py) ---
import importlib.util as _s75u, os as _s75o
_s75p = _s75o.path.abspath(__file__)
while _s75p != _s75o.path.dirname(_s75p) and not _s75o.path.isfile(_s75o.path.join(_s75p, "tests", "s75_isolation.py")):
    _s75p = _s75o.path.dirname(_s75p)
_s75f = _s75o.path.join(_s75p, "tests", "s75_isolation.py")
if _s75o.path.isfile(_s75f):
    _s75s = _s75u.spec_from_file_location("s75_isolation_entry", _s75f)
    _s75m = _s75u.module_from_spec(_s75s)
    _s75s.loader.exec_module(_s75m)
    _s75m.ensure_armed()
del _s75u, _s75o
# --- end s75 test isolation ---
import contextlib
import http.server
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest.mock import patch

CORE = pathlib.Path(__file__).resolve().parent
SKILL = CORE.parents[1]
APP = SKILL / "mini-app"
sys.path[:0] = [str(CORE), str(SKILL / "shared-bridge")]
import cc_sync  # noqa: E402
import studio_bridge  # noqa: E402
from engine import deliver, eyes  # noqa: E402

KEY = "0123456789abcdef" * 4        # made up; the page only accepts this shape

# Every page and Worker sender, run in Node against the first server. Each prints one
# "<name>|<what the person is shown>" line.
NODE = r"""
import { readFileSync, existsSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
const [app, base, KEY] = process.argv.slice(1);
const real = globalThis.fetch;
globalThis.fetch = (at, init) => real(new URL(at, base), init);
globalThis.location = { hash: `#k=${KEY}`, origin: base };
const load = (file) => import(pathToFileURL(`${app}/${file}`).href);
const words = async (name, run) => {
  let said;
  try { said = await run(); } catch (why) { said = why.message; }
  console.log(`${name}|${typeof said === 'string' ? said : JSON.stringify(said)}`);
};
const page = await load('ui/service-client.js');
const file = `/api/studio/orders/o1/approvals/song/1/${'a'.repeat(64)}/file/a.mp3`;
await words('get', () => globalThis.studioService.getSession());
await words('post', () => globalThis.studioService.saveDraft({ replies: [], upload_ids: [] }));
await words('questions', () => globalThis.studioService.getQuestions());
await words('media', () => page.fetchApprovalMedia(file));
const cards = readFileSync(`${app}/ui/approvals-view.js`, 'utf8');
const reader = cards.slice(cards.indexOf('function named('), cards.indexOf('async function mediaUrl('));
const install = globalThis.studioService;
delete globalThis.studioService;             // the approval cards' own way, without the page's service
await words('cards', () => new Function('keyedFetch', 'linkKey', 'MEDIA_ROUTE', `${reader}; return fetchMedia;`)(
  page.keyedFetch, page.linkKey, /./)({ url: file }));
const shot = cards.slice(cards.indexOf('async function answerWithUpload('), cards.indexOf('function decisionControls('));
await words('photo', () => new Function('keyedFetch', 'linkKey', 'named', `${shot}; return answerWithUpload;`)(
  page.keyedFetch, page.linkKey, (m, c) => { const e = new Error(m); e.code = c; return e; })(
  { orderId: 'o1' }, { stage: 'song', version: 1 }, '1', 'up1'));
globalThis.studioService = install;

await load('ui/admin/lib/admin_client.js');
const parts = {};
const part = (id) => (parts[id] ||= { value: '', on: {}, setAttribute() {},
  addEventListener(kind, run) { this.on[kind] = run; } });
globalThis.document = { getElementById: part, querySelector: () => null, querySelectorAll: () => [1, 2, 3].map((n) => part(`opt-${n}`)),
  addEventListener() {} };
(0, eval)(readFileSync(`${app}/ui/admin/lib/admin_page.js`, 'utf8'));
part('admin-key').value = part('check-key').value = KEY;
part('pair-client').value = 'c-1';
for (const [button, line] of [['mint', 'mint-error'], ['check', 'key-error']]) {
  await words(`admin-${button}`, async () => {
    part(button).on.click();
    for (let n = 0; n < 200 && !part(line).textContent; n += 1) await new Promise((go) => { setTimeout(go, 10); });
    return part(line).textContent;
  });
}

const studio = readFileSync(`${app}/ui/studio.js`, 'utf8');
if (studio.includes('function readTheirPage(')) {
  const body = studio.slice(studio.indexOf('const COULD_NOT_READ'), studio.indexOf('function pageReading('));
  await words('read-page', () => new Promise((told) => {
    new Function('state', 'announce', 'render', 'byId', 'readHash', `${body}; readTheirPage('https://a.test/');`)(
      { pages: {} }, told, () => {}, () => null, () => ({ key: KEY }));
  }));
}
if (existsSync(`${app}/service/src/page-read.js`)) {
  const { readPage } = await load('service/src/page-read.js');
  const through = globalThis.fetch;
  globalThis.fetch = async (at, init) => (String(at).startsWith('https://a.test')
    ? new Response('<p>A page about bread.</p>', { headers: { 'content-type': 'text/html' } }) : through(at, init));
  await words('writer', () => readPage('https://a.test/', ['Buy'],
    { DS_WRITER_URL: `${base}/v1/chat`, DS_WRITER_MODEL: 'm', DS_WRITER_KEY: KEY }));
}
"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        self.server.calls.append("%s %s\n%s\n%s" % (self.command, self.path, self.headers, body))
        out = b'{"ok": true}'
        self.send_response(self.server.status)
        if self.server.status != 200:
            self.send_header("Location", self.server.target + self.path)
        self.send_header("content-length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_PUT = do_PATCH = do_POST

    def log_message(self, *args):
        pass


class NoRedirectKeys(unittest.TestCase):
    def serve(self, status=200, target=""):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.status, server.target, server.calls = status, target, []
        server.url = "http://127.0.0.1:%d" % server.server_address[1]
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def refused(self, run):
        """`run(first)` for each redirect status; the second address must stay unvisited."""
        second = self.serve()
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                second.calls.clear()
                first = self.serve(status, second.url)
                try:
                    run(first)
                finally:
                    self.assertEqual("".join(second.calls), "", "the second address was called")

    def test_drama_studio_bridge(self):
        def run(first):
            for method, body in (("POST", {"orders": True}), ("GET", None)):
                status, out = studio_bridge._http(method, first.url + "/api/studio/checkin", key=KEY, body=body)
                self.assertEqual((status, out), (first.status, {
                    "code": "REDIRECT_REFUSED", "message": getattr(studio_bridge, "REDIRECT_SENTENCE", "?")}))
            self.assertEqual([KEY in call for call in first.calls], [True, True])
        self.refused(run)

    def test_command_center_sender_keeps_the_row(self):
        def run(first):
            with patch.dict(os.environ, MC_API_TOKEN=KEY, WEBHOOK_SECRET="TEST-ONLY-NOT-A-SECRET"):
                box = cc_sync.Outbox(db_path=":memory:", workspace="default", base_url=first.url)
                err = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(err):
                    for method, payload in (("POST", {"a": 1}), ("PATCH", {"a": 1}), ("GET", None)):
                        with self.assertRaises(cc_sync.TransportOutage) as caught:
                            box._http_sender(method, "/api/ad-campaigns/j", payload)
                        self.assertEqual(str(caught.exception), cc_sync.REDIRECT_SENTENCE)
                        self.assertTrue(caught.exception.dispatched)      # reconciled before any resend
                self.assertIn(cc_sync.REDIRECT_SENTENCE, err.getvalue())
                self.assertNotIn(KEY, err.getvalue())
            self.assertEqual([KEY in call for call in first.calls], [True] * 3)
            self.assertIn("x-webhook-signature", first.calls[0].lower())
        self.refused(run)

    def test_vision_look(self):
        def run(first):
            with patch.dict(os.environ, TEST_EYES_KEY=KEY), self.assertRaises(eyes._Again) as caught:
                eyes._ask({"url": first.url, "model": "m", "key_env": "TEST_EYES_KEY"}, "Look.", [])
            self.assertEqual(str(caught.exception), eyes.REDIRECT_SENTENCE)
            self.assertIn(KEY, first.calls[0])
        self.refused(run)

    def test_media_library_upload(self):
        tools = next((SKILL.parent / n / "tools" for n in ("06-ghl-install-pages", "ghl-install-pages")
                      if (SKILL.parent / n / "tools" / "ghl_media.py").is_file()), None)
        if tools is None:
            self.skipTest("no media library tools beside this skill")
        sys.path[:0] = [str(tools)]
        import ghl_media
        from ghl_sender import ghl_sender

        def run(first):
            env = {name: KEY if name in ghl_sender.TOKEN_ENV_ALIASES else "made-up-location-1234567890"
                   for name in ghl_sender.TOKEN_ENV_ALIASES[:1] + ghl_sender.LOCATION_ENV_ALIASES[:1]}
            with tempfile.TemporaryDirectory() as folder:
                film = pathlib.Path(folder) / "video.mp4"
                film.write_bytes(b"film")
                with patch.dict(os.environ, env), \
                        patch.object(ghl_media, "GHL_SERVICES_ORIGIN", first.url), \
                        patch.object(ghl_media, "_GHL_ENV_STORES", ()):
                    for name in ghl_sender.TOKEN_ENV_ALIASES + ghl_sender.LOCATION_ENV_ALIASES:
                        if name not in env:
                            os.environ.pop(name, None)
                    with self.assertRaises(urllib.error.HTTPError) as caught:
                        deliver.media_library(film)
                self.assertEqual(caught.exception.code, first.status)
                self.assertNotIn(KEY, str(caught.exception))   # the operator's log line stays token-free
            self.assertEqual([KEY in call for call in first.calls], [True])
        self.refused(run)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_every_page_and_worker_sender(self):
        def run(first):
            done = subprocess.run(["node", "--input-type=module", "-e", NODE, str(APP), first.url, KEY],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            said = dict(line.split("|", 1) for line in done.stdout.splitlines())
            self.assertEqual([KEY in call for call in first.calls], [True] * len(said), said)
            self.assertNotIn(KEY, done.stdout)
            for name in ("get", "post", "questions", "media", "cards", "photo", "admin-mint", "admin-check"):
                self.assertIn("tried to send this on to another address", said[name], name)
            self.assertEqual(said.get("writer", "null"), "null")      # the page then says it could not read
            self.assertIn("could not read that page", said.get("read-page", "could not read that page"))
        self.refused(run)


if __name__ == "__main__":
    unittest.main()
