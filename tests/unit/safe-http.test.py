#!/usr/bin/env python3
"""A key never follows a redirect (shared-utils/safe_http.py and the ways its README names).

Two servers on 127.0.0.1: the first answers with a redirect to the second, the second writes down what
it gets. No real network, no real key. Every way is run beside its unsafe form, so the test also shows
that the second address does get the key without the repair.
"""
import importlib.util
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

SHARED = pathlib.Path(__file__).resolve().parents[2] / "shared-utils"
sys.path.insert(0, str(SHARED))
import safe_http  # noqa: E402

KEY = "MADE-UP-KEY-0123456789"
CODES = (301, 302, 303, 307, 308)
FILE = b"the picture"
LOADER = re.search(r"```python\n(def _safe_http\(\):\n.*?\n)\n_open_keyed = ",
                   (SHARED / "README.md").read_text(encoding="utf-8"), re.S).group(1)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        self.server.calls.append("%s %s\n%s\n%s" % (self.command, self.path, self.headers, body))
        self.send_response(self.server.status)
        if self.server.target:
            self.send_header("Location", self.server.target + self.path)
        self.send_header("Content-Length", str(len(FILE)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(FILE)

    do_GET = do_HEAD = do_PUT = do_PATCH = do_DELETE = do_POST

    def log_message(self, *args):
        pass


class SafeHttp(unittest.TestCase):
    def setUp(self):
        self.second = self.serve(200, "")

    def serve(self, status, target):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.status, server.target, server.calls = status, target, []
        server.url = "http://127.0.0.1:%d" % server.server_port
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def first(self, status=302):
        self.second.calls.clear()
        return self.serve(status, self.second.url)

    def request(self, server, method="GET", body=None, path="/file.png"):
        return urllib.request.Request(server.url + path, data=body, method=method, headers={
            "Authorization": "Bearer " + KEY, "X-Api-Key": KEY, "User-Agent": "made-up/1", "Accept": "image/*"})

    def error(self, opener, request, timeout=5):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            opener(request, timeout=timeout)
        self.addCleanup(caught.exception.close)
        return caught.exception

    def refused(self, opener):
        for status in CODES:
            for method, body in (("GET", None), ("POST", KEY.encode()), ("PUT", KEY.encode()), ("DELETE", None)):
                with self.subTest(status=status, method=method):
                    first = self.first(status)
                    error = self.error(opener, self.request(first, method, body, "/x?key=" + KEY))
                    self.assertEqual((error.code, error.read()), (status, FILE))
                    self.assertNotIn(KEY, str(error))
                    self.assertIn(KEY, first.calls[0])
                    self.assertEqual(self.second.calls, [])

    def downloaded(self, opener, codes=CODES):
        for status in codes:
            with self.subTest(status=status):
                first = self.first(status)
                with opener(self.request(first), timeout=5) as answer:
                    self.assertEqual((answer.status, answer.read()), (200, FILE))
                self.assertIn(KEY, first.calls[0])
                self.assertEqual(len(self.second.calls), 1)
                self.assertNotIn(KEY, self.second.calls[0])
                self.assertIn("made-up/1", self.second.calls[0])
                self.assertIn("image/*", self.second.calls[0])

    def test_without_the_repair_the_second_address_gets_the_key(self):
        with urllib.request.urlopen(self.request(self.first()), timeout=5):
            self.assertEqual(self.second.calls[0].count(KEY), 2)

    def test_a_call_without_a_redirect_is_as_before(self):
        for opener in (safe_http.open_keyed, safe_http.open_download):
            for method, body in (("GET", None), ("POST", b"words"), ("PATCH", b"words")):
                self.second.calls.clear()
                with opener(self.request(self.second, method, body), timeout=5) as answer:
                    self.assertEqual((answer.status, answer.read()), (200, FILE))
                said = self.second.calls[0]
                self.assertTrue(said.startswith(method + " /file.png"))
                self.assertIn(KEY, said)
                self.assertTrue(said.endswith("words" if body else "\n"))
            error = self.error(opener, self.request(self.serve(404, "")))
            self.assertEqual((error.code, error.read()), (404, FILE))
            with socket.socket() as silent:             # takes the call and never answers
                silent.bind(("127.0.0.1", 0))
                silent.listen(1)
                with self.assertRaises(OSError) as caught:
                    opener("http://127.0.0.1:%d/" % silent.getsockname()[1], timeout=0.2)
                self.assertIn("timed out", str(caught.exception))

    def test_keyed_refuses_every_redirect(self):
        self.refused(safe_http.open_keyed)

    def test_download_arrives_without_the_key(self):
        with mock.patch.object(safe_http, "_public_https", return_value=True):
            self.downloaded(safe_http.open_download)

    def test_download_never_sends_a_body_on(self):
        with mock.patch.object(safe_http, "_public_https", return_value=True):
            for status in CODES:
                self.error(safe_http.open_download, self.request(self.first(status), "POST", KEY.encode()))
                self.assertEqual(self.second.calls, [])

    def test_download_goes_only_to_https_and_only_outside(self):
        error = self.error(safe_http.open_download, self.request(self.first()))
        self.assertIn("not https or not public", str(error))
        self.assertEqual(self.second.calls, [])
        for inside in ("127.0.0.1", "localhost", "[::1]", "[::ffff:127.0.0.1]", "0.0.0.0", "10.0.0.1", "172.17.0.1",
                       "192.168.1.1", "169.254.169.254", "100.64.0.1", "[fe80::1]", "[fd00::1]", "0x7f000001"):
            self.assertFalse(safe_http._public_https("https://%s:4000/x" % inside), inside)

        def names(*addresses):
            rows = [(2, 1, 6, "", (address, 443)) for address in addresses]
            return mock.patch.object(socket, "getaddrinfo", return_value=rows)
        with names("8.8.8.8", "2606:4700::1111"):
            self.assertTrue(safe_http._public_https("https://files.example.com/x"))
            self.assertFalse(safe_http._public_https("http://files.example.com/x"))
            self.assertFalse(safe_http._public_https("ftp://files.example.com/x"))
        with names("8.8.8.8", "10.0.0.1"):
            self.assertFalse(safe_http._public_https("https://files.example.com/x"))
        with mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror("no such name")), \
                self.assertRaises(urllib.error.URLError):
            safe_http._public_https("https://files.example.com/x")

    def load(self, code, folder, home):
        """The README's function, run as if it stood in `folder`, on a box whose home folder is `home`."""
        space = {"urllib": urllib}
        if folder:
            space["__file__"] = str(folder / "send.py")
        with mock.patch.dict("os.environ", HOME=str(home)):
            exec(code + "found = _safe_http()", space)
        return space["found"]

    def test_a_skill_finds_it_and_an_older_box_still_works(self):
        with tempfile.TemporaryDirectory() as box:
            box = pathlib.Path(box).resolve()
            home, beside = box / "home", box / "skills"
            for root in (home / ".openclaw" / "skills", beside):
                (root / "shared-utils").mkdir(parents=True)
                shutil.copy(SHARED / "safe_http.py", root / "shared-utils")
            skill = beside / "99-made-up" / "scripts"
            skill.mkdir(parents=True)
            found = self.load(LOADER, skill, box)                             # shared-utils beside the skill
            self.assertEqual(found.__file__, str(beside / "shared-utils" / "safe_http.py"))
            for folder in (box / "elsewhere", None):                          # copied away, or `python3 -` in a shell file
                found = self.load(LOADER, folder, home)
                self.assertEqual(found.__file__, str(home / ".openclaw" / "skills" / "shared-utils" / "safe_http.py"))
            (beside / "shared-utils" / "safe_http.py").unlink()               # shared-utils is there, but older
            older = self.load(LOADER, skill, box)
            self.assertFalse(hasattr(older, "__file__"))
            self.refused(older.open_keyed)
            # urllib itself follows 308 only since Python 3.11
            self.downloaded(older.open_download, CODES if sys.version_info >= (3, 11) else CODES[:4])
            with older.open_keyed(self.request(self.second), timeout=5, context=None) as answer:
                self.assertEqual(answer.read(), FILE)

    @unittest.skipUnless(importlib.util.find_spec("requests"), "requests is not installed")
    def test_requests(self):
        import requests
        for status in CODES:
            first, session = self.first(status), requests.Session()
            session.post(first.url, headers={"X-Api-Key": KEY}, data=KEY, timeout=5)
            self.assertIn(KEY, self.second.calls[0])
            self.second.calls.clear()
            session.max_redirects = 0
            with self.assertRaises(requests.TooManyRedirects):
                session.post(first.url, headers={"X-Api-Key": KEY}, data=KEY, timeout=5)
            self.assertEqual(self.second.calls, [])

    @unittest.skipUnless(shutil.which("curl"), "curl is not installed")
    def test_curl(self):
        first = self.first()
        call = ["curl", "-sS", "--header", "X-Api-Key: " + KEY, first.url]
        subprocess.run([*call, "--location"], capture_output=True, timeout=20)
        self.assertIn(KEY, self.second.calls[0])
        self.second.calls.clear()
        for flags, config in ((["--location", "--max-redirs", "0"], ""),
                              (["--config", "-"], "location\nmax-redirs = 0\n")):
            done = subprocess.run([*call, *flags], input=config, capture_output=True, text=True, timeout=20)
            self.assertEqual(done.returncode, 47, done.stderr)
            self.assertEqual(self.second.calls, [])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_fetch(self):
        script = ("fetch(process.argv[1], { method: 'POST', body: process.argv[2], redirect: process.argv[3],"
                  " headers: { 'x-api-key': process.argv[2] } }).then((r) => console.log(r.status),"
                  " () => console.log('refused'))")
        for how, said in (("follow", "200"), ("error", "refused"), ("manual", "307")):
            first = self.first(307)
            done = subprocess.run(["node", "-e", script, first.url, KEY, how], capture_output=True, text=True, timeout=30)
            self.assertEqual(done.stdout.strip(), said, done.stderr)
            self.assertEqual(KEY in "".join(self.second.calls), how == "follow")


if __name__ == "__main__":
    unittest.main()
