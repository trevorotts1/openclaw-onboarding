"""F80-A5: the visit that takes a placed page's picture never opens an address that is not allowed.

A real headless Chromium, started by Skill 6's own browser code, on pages served by this machine under every name.
Needs Playwright, openssl and UFA_HEADLESS_SHELL (a headless Chromium).
"""
import importlib.util
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1])]

from ufa.adapters.skill06 import bridge, placed  # noqa: E402

SHELL = os.environ.get("UFA_HEADLESS_SHELL")
BARE, WWW, OUTSIDE = "example.com", "www.example.com", "other.example.net"
RED, GREEN = (255, 0, 0), (0, 255, 0)
AWAY = f"https://{OUTSIDE}/red"


def page(color, inside=""):
    return f"<!doctype html><title>t</title><body style='margin:0;height:100vh;background:rgb{color}'>{inside}".encode()


def script(code):
    return page(GREEN, f"<script>{code}</script>")


PAGES = {  # path: a page, or the address a 302 sends on to
    "/solo": page(GREEN),
    "/red": page(RED),
    "/script-now": script(f"location.replace('{AWAY}')"),
    "/script-at-load": script(f"onload = () => setTimeout(() => location.replace('{AWAY}'), 0)"),
    "/script-later": script(f"onload = () => setTimeout(() => location.replace('{AWAY}'), 60)"),
    "/meta": page(GREEN, f"<meta http-equiv=refresh content='0;url={AWAY}'>"),
    "/302": AWAY,
    "/chain": f"https://{BARE}/chain-2",
    "/chain-2": f"https://{WWW}/302",
    "/script-to-chain": script("onload = () => setTimeout(() => location.replace('/chain'), 0)"),
    "/frame": page(GREEN, f"<iframe src='{AWAY}' style='border:0;width:100vw;height:100vh'></iframe>"),
    "/frame-chain": page(GREEN, "<iframe sandbox src='/chain' style='border:0;width:100vw;height:100vh'></iframe>"),
    "/window": script(f"window.open('{AWAY}')"),
    "/window-chain": script("window.open('/chain', '_blank', 'noopener')"),
    "/to-www": f"https://{WWW}/solo",
    "/to-bare": f"https://{BARE}/solo",
    "/script-to-www": script(f"location.replace('https://{WWW}/solo')"),
    "/sends": script("fetch('/count', {method: 'POST', body: 'x'}).catch(() => {}); navigator.sendBeacon('/count', 'x')"),
}


class Web(BaseHTTPRequestHandler):
    asked = []

    def log_message(self, *args):
        return

    def do_GET(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Web.asked.append((self.command, self.headers["Host"].split(":")[0], self.path))
        found = PAGES.get(self.path)
        moved = isinstance(found, str)
        body = b"" if moved else found or b"Not here."
        self.send_response(302 if moved else 200 if found else 404)
        if moved:
            self.send_header("Location", found)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


@unittest.skipUnless(SHELL and importlib.util.find_spec("playwright"), "needs Playwright and a headless Chromium")
class VisitStaysHome(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        box = cls.box = Path(tempfile.mkdtemp(prefix="vh"))
        cls.addClassCleanup(shutil.rmtree, box, True)
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={WWW}",
                        "-keyout", str(box / "key.pem"), "-out", str(box / "cert.pem")], check=True, capture_output=True)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Web)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(box / "cert.pem", box / "key.pem")
        server.socket = tls.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        shell = box / "browser"  # every name leads to this machine; nothing of the skill is changed for it
        shell.write_text(f'#!/bin/sh\nexec "{SHELL}" --no-sandbox --ignore-certificate-errors '
                         f'--host-resolver-rules="MAP * 127.0.0.1:{server.server_address[1]}, EXCLUDE 127.0.0.1" "$@"\n')
        shell.chmod(0o755)
        from playwright._impl._driver import compute_driver_executable
        listed = json.loads((Path(compute_driver_executable()[1]).parent / "browsers.json").read_text())["browsers"]
        revision = next(b["revision"] for b in listed if b["name"] == "chromium-headless-shell")
        found = box / f"browsers/chromium_headless_shell-{revision}" / Path(SHELL).parent.name
        found.mkdir(parents=True)
        (found / Path(SHELL).name).symlink_to(shell)

    def visit(self, path, host=WWW):
        """What the engine's child answers, and the colours in the middle of the pictures it handed over."""
        from PIL import Image
        Web.asked = []
        folder = tempfile.mkdtemp(dir=self.box)
        done = subprocess.run([sys.executable, "-c", bridge._CHILD], capture_output=True, text=True, timeout=200, input=json.dumps({
            "skill_folder": str(HERE.parents[2] / "06-ghl-install-pages"), "op": "visit",
            "args": {"address": f"https://{host}{path}", "allowed": placed.places(WWW), "folder": folder}}),
            env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(self.box / "browsers"), "TMPDIR": str(self.box)})
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout.splitlines()[-1])
        colors = set()
        for file in (answer.get("value") or {}).values():
            with Image.open(file) as picture:
                colors.add(picture.convert("RGB").getpixel((picture.width // 2, picture.height // 2)))
        return answer, colors

    def assert_outside_never_asked(self):
        self.assertIn(WWW, [host for _, host, _ in Web.asked], "the page itself was opened")
        self.assertEqual([asked for asked in Web.asked if asked[1] not in (BARE, WWW)], [])

    def assert_sent_away(self, path):
        answer, colors = self.visit(path)
        self.assert_outside_never_asked()
        self.assertEqual((answer["ok"], colors), (False, set()), answer)
        self.assertEqual(answer["message"], "the page sends its visitors to another site")

    def assert_own_picture_only(self, path):
        answer, colors = self.visit(path)
        self.assertTrue(answer["ok"], answer)
        self.assert_outside_never_asked()
        self.assertEqual(sorted(answer["value"]), ["desktop", "phone"])
        self.assertEqual(colors, {GREEN})

    def test_an_immediate_script_redirect(self):
        self.assert_sent_away("/script-now")

    def test_a_script_redirect_at_load(self):
        self.assert_sent_away("/script-at-load")

    def test_a_delayed_script_redirect(self):
        self.assert_sent_away("/script-later")

    def test_a_meta_refresh(self):
        self.assert_sent_away("/meta")

    def test_a_302(self):
        self.assert_sent_away("/302")

    def test_a_chain_that_starts_allowed_and_leaves(self):
        self.assert_sent_away("/chain")
        self.assertEqual([path for _, _, path in Web.asked if path != "/favicon.ico"], ["/chain", "/chain-2", "/302"])

    def test_a_script_redirect_into_such_a_chain(self):
        self.assert_sent_away("/script-to-chain")

    def test_a_frame_to_outside(self):
        self.assert_own_picture_only("/frame")

    def test_a_frame_that_is_sent_on_to_outside(self):
        self.assert_own_picture_only("/frame-chain")

    def test_a_new_window_to_outside(self):
        self.assert_own_picture_only("/window")

    def test_a_new_window_that_is_sent_on_to_outside(self):
        self.assert_own_picture_only("/window-chain")

    def test_moves_between_allowed_addresses_still_work(self):
        for path, host in (("/to-www", BARE), ("/to-bare", WWW), ("/script-to-www", BARE)):
            with self.subTest(path):
                answer, colors = self.visit(path, host)
                self.assertTrue(answer["ok"], answer)
                self.assertEqual(colors, {GREEN})
                self.assertIn("/solo", [asked[2] for asked in Web.asked])

    def test_the_page_still_sends_nothing(self):
        self.assert_own_picture_only("/sends")
        self.assertEqual([asked for asked in Web.asked if asked[0] != "GET"], [])


if __name__ == "__main__":
    unittest.main()
