#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: --explicit clean|explicit
# -----------------------------------------------------------------------------
# Stdlib unittest only. Proves podbean_publish.sh accepts the --explicit option
# the step driver emits, carries it into every publish request path, keeps
# clean as the default, and refuses any other value with a clear reason before
# any network call.
#   - proxy path: the v2 payload carries "explicit": "explicit" when asked and
#     "clean" when the option is absent (loopback-only mock webhook).
#   - direct (local OAuth) path: the episode create form carries
#     content_explicit=explicit when asked and content_explicit=clean by default
#     (mock curl on PATH, no network).
#   - a value that is neither clean nor explicit is refused with a clear reason.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podbean_publish_explicit.py
# =============================================================================
"""podbean_publish.sh --explicit reaches the proxy payload and the direct API."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podbean_publish.sh"

VALID_DESCRIPTION = (
    "In this episode we explore how conviction becomes a competitive edge. "
    "Our guest shares the decisions, the false starts, and the one turning "
    "point that reshaped everything. We unpack the framework, the research "
    "behind it, and the practical first step you can take this week. "
    "A full conversation with real takeaways for leaders who build. " * 2
)

FIXTURE_TOKEN = "test-fixture-publish-token-not-a-real-secret"

# Mock curl: parses the -K config for method + url, logs every argv, and prints
# "<json body>\n<status>". The episode create form is captured in the log.
MOCK_CURL = r'''#!/usr/bin/env bash
url=""; method=""; prev=""
for a in "$@"; do
  if [ "$prev" = "-K" ] && [ -r "$a" ]; then
    while IFS= read -r line; do
      case "$line" in
        'url = '*)     url="${line#url = \"}"; url="${url%\"}" ;;
        'request = '*) method="${line#request = \"}"; method="${method%\"}" ;;
      esac
    done < "$a"
  fi
  prev="$a"
done
if [ -n "${MOCK_CALL_LOG:-}" ]; then
  { printf '%s\t%s' "$method" "$url"; for a in "$@"; do printf '\t%s' "$a"; done; printf '\n'; } >> "$MOCK_CALL_LOG"
fi
body="{}"
case "$method $url" in
  'POST '*oauth/token*)     body='{"access_token":"mock-token"}' ;;
  'GET '*'/podcasts?'*)     body='{"podcasts":[{"id":"12345"}]}' ;;
  'GET '*'/episodes?'*)     body='{"count":0}' ;;
  'GET '*uploadAuthorize*)  body='{"presigned_url":"http://mock.invalid/presigned","file_key":"mock-key"}' ;;
  'PUT '*)                  body='' ;;
  'POST '*'/episodes'*)     body='{"episode":{"permalink_url":"https://mock.podbean.com/ep/1","id":"ep-1"}}' ;;
esac
printf '%s\n%s' "$body" "200"
'''


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            body = None
        self.server.requests.append({"path": self.path, "body": body})
        if self.path.endswith("/podcast-standing-check"):
            payload = {"good_standing": True}
        elif self.path.endswith("/podbean-publish"):
            payload = {
                "ok": True,
                "permalink_url": "https://example.podbean.com/e/test/",
                "episode_id": "ep-1",
                "episode_number": 7,
                "scheduled": False,
                "idempotent_replay": False,
            }
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class PodbeanExplicitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podbean-explicit-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.audio = self.dir / "episode.mp3"
        self.audio.write_bytes(b"not-real-audio-bytes")
        self.cover = self.dir / "cover.jpg"
        self.cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9")
        self.state_writer = self.dir / "podcast_state.py"
        self.state_writer.write_text(
            "#!/usr/bin/env python3\n"
            "import json, sys\n"
            "if sys.argv[1] == 'get':\n"
            "    print(json.dumps({'job_id': sys.argv[3], 'events': []}))\n"
            "else:\n"
            "    print('stub-writer-called')\n"
        )
        self.state_writer.chmod(0o755)

    # ---------------------------------------------------------- proxy path ---
    def _run_proxy(self, explicit_args):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        base = "http://127.0.0.1:%d" % server.server_address[1]
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.dir),
            "PODBEAN_SKIP_MEDIA_PROBE": "1",
            "PODBEAN_OPERATOR_FORCE": "1",
            "PODBEAN_PODCAST_ID": "chan-123",
            "PODBEAN_PUBLISH_WEBHOOK_URL": base + "/webhook/podbean-publish",
            "PODBEAN_PUBLISH_TOKEN": FIXTURE_TOKEN,
            "PODCAST_CLIENT_LAST_NAME": "Rivera",
            "PODCAST_CLIENT_EMAIL": "rivera@example.test",
        }
        proc = subprocess.run(
            ["bash", str(_SCRIPT), "--audio", str(self.audio),
             "--title", "Test Episode", "--description", VALID_DESCRIPTION,
             "--state-writer", str(self.state_writer),
             "--audio-url", "https://media.example.test/a.mp3",
             "--image-url", "https://media.example.test/i.jpg",
             "--job-id", "pd-explicit-proxy"] + explicit_args,
            env=env, capture_output=True, text=True, timeout=30,
        )
        return proc, server

    def test_proxy_payload_carries_explicit_and_defaults_clean(self):
        proc, server = self._run_proxy(["--explicit", "explicit"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hits = [r for r in server.requests if r["path"].endswith("/podbean-publish")]
        self.assertEqual(len(hits), 1, server.requests)
        self.assertEqual(hits[0]["body"].get("explicit"), "explicit")

        proc, server = self._run_proxy([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hits = [r for r in server.requests if r["path"].endswith("/podbean-publish")]
        self.assertEqual(len(hits), 1, server.requests)
        self.assertEqual(hits[0]["body"].get("explicit"), "clean",
                         "clean must stay the default when --explicit is not given")

    def test_value_that_is_not_clean_or_explicit_is_refused_with_a_reason(self):
        proc, server = self._run_proxy(["--explicit", "dirty"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--explicit", proc.stderr)
        self.assertIn("clean explicit", proc.stderr)
        self.assertEqual([r for r in server.requests
                          if r["path"].endswith("/podbean-publish")], [],
                         "an invalid value must be refused before any publish call")

    # --------------------------------------------------------- direct path ---
    def _run_local(self, explicit_args):
        bindir = self.dir / "bin"
        bindir.mkdir(exist_ok=True)
        mock = bindir / "curl"
        mock.write_text(MOCK_CURL)
        mock.chmod(0o755)
        log = self.dir / "calls.log"
        if log.exists():
            log.unlink()
        env = {
            "PATH": "%s:%s" % (bindir, os.environ.get("PATH", "/usr/bin:/bin")),
            "HOME": str(self.dir),
            "MOCK_CALL_LOG": str(log),
            "PODBEAN_API_BASE": "http://mock.invalid/v1",
            "PODBEAN_PODCAST_ID": "12345",
            "PODBEAN_CLIENT_ID": "fixture-client-id",
            "PODBEAN_CLIENT_SECRET": "fixture-client-secret",
            "PODBEAN_LOCAL_MODE_OK": "1",
            "PODBEAN_RETRY_BASE_DELAY": "1",
        }
        proc = subprocess.run(
            ["bash", str(_SCRIPT), "--audio", str(self.audio),
             "--cover", str(self.cover), "--title", "Test Episode",
             "--description", VALID_DESCRIPTION] + explicit_args,
            env=env, capture_output=True, text=True, timeout=60,
        )
        rows = []
        if log.exists():
            for line in log.read_text().splitlines():
                parts = line.split("\t")
                if len(parts) >= 2:
                    rows.append((parts[0], parts[1], parts[2:]))
        return proc, rows

    def _create_form(self, rows):
        for method, url, args in rows:
            if method == "POST" and "/episodes" in url and "oauth" not in url:
                return args
        self.fail("no episode create call was made: %r" % (rows,))

    def test_direct_create_form_carries_content_explicit_and_defaults_clean(self):
        proc, rows = self._run_local(["--explicit", "explicit"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("content_explicit=explicit", self._create_form(rows))

        proc, rows = self._run_local([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("content_explicit=clean", self._create_form(rows),
                      "clean must stay the default on the direct API path")


if __name__ == "__main__":
    unittest.main(verbosity=2)
