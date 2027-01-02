#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: Step 15 --explicit reaches Podbean
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: loopback mock for the publish proxy and the
# mock curl on PATH for local mode. The driver emits --explicit for an explicit
# survey; proves the script accepts the option (default clean), refuses any
# other value before a request, sends explicit in the proxy payload, and sends
# content_explicit in the broker/local episode create.
# Run: python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podbean_publish_explicit.py
# =============================================================================
"""The Step 15 --explicit option is accepted and reaches the publisher."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_HERE = Path(__file__).resolve()
_TESTS = _HERE.parent
_SCRIPTS = _TESTS.parent
_SCRIPT = _SCRIPTS / "podbean_publish.sh"
sys.path.insert(0, str(_TESTS))
from test_podbean_publish_proxy import (  # noqa: E402
    FIXTURE_TOKEN, MockN8n, VALID_DESCRIPTION)
from test_podbean_publish_job_marker import MOCK_CURL  # noqa: E402

STATE_WRITER_STUB = (
    "#!/usr/bin/env python3\n"
    "import json, sys\n"
    "if sys.argv[1] == 'get':\n"
    "    print(json.dumps({'job_id': sys.argv[3], 'events': []}))\n"
    "else:\n"
    "    print('stub-writer-called:' + ' '.join(sys.argv[1:]))\n"
)


class ProxyExplicitTest(unittest.TestCase):
    def setUp(self):
        self.mock = MockN8n()
        self.addCleanup(self.mock.close)
        self.tmp = tempfile.mkdtemp(prefix="publish-explicit-proxy-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state_writer = os.path.join(self.tmp, "podcast_state.py")
        with open(self.state_writer, "w", encoding="utf-8") as fh:
            fh.write(STATE_WRITER_STUB)
        os.chmod(self.state_writer, 0o755)
        self.audio = os.path.join(self.tmp, "episode.mp3")
        with open(self.audio, "wb") as fh:
            fh.write(b"not-real-audio-bytes")

    def _run(self, extra_args):
        self.mock.route("/webhook/podbean-publish", [(200, {
            "ok": True, "permalink_url": "https://example.podbean.com/e/x/",
            "episode_id": "ep-1", "episode_number": 7,
            "scheduled": False, "idempotent_replay": False,
        })])
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.tmp,
            "PODBEAN_SKIP_MEDIA_PROBE": "1",
            "PODBEAN_OPERATOR_FORCE": "1",
            "PODBEAN_PODCAST_ID": "chan-123",
            "PODBEAN_PUBLISH_WEBHOOK_URL": self.mock.publish_url,
            "PODBEAN_PUBLISH_TOKEN": FIXTURE_TOKEN,
            "PODCAST_CLIENT_LAST_NAME": "Rivera",
            "PODCAST_CLIENT_EMAIL": "rivera@example.test",
        }
        return subprocess.run(
            ["bash", str(_SCRIPT), "--audio", self.audio,
             "--title", "Test Episode", "--description", VALID_DESCRIPTION,
             "--audio-url", "https://media.example.test/a.mp3",
             "--image-url", "https://media.example.test/i.jpg",
             "--job-id", "pd-explicit",
             "--state-writer", self.state_writer] + list(extra_args),
            env=env, capture_output=True, text=True, timeout=30)

    def test_explicit_survey_sends_explicit_in_the_proxy_payload(self):
        proc = self._run(["--explicit", "explicit"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hits = self.mock.hits("/webhook/podbean-publish")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["body"]["explicit"], "explicit")

    def test_default_content_rating_stays_clean(self):
        proc = self._run([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hits = self.mock.hits("/webhook/podbean-publish")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["body"]["explicit"], "clean")

    def test_unknown_explicit_value_is_refused_before_any_request(self):
        proc = self._run(["--explicit", "maybe"])
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--explicit must be clean or explicit", proc.stderr)
        self.assertEqual(self.mock.hits("/webhook/podbean-publish"), [])


class LocalExplicitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="publish-explicit-local-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = Path(self.tmp)
        bindir = self.dir / "bin"
        bindir.mkdir()
        real = bindir / "curl.real"
        real.write_text(MOCK_CURL)
        real.chmod(0o755)
        self.args_log = self.dir / "curl-args.log"
        wrapper = bindir / "curl"
        wrapper.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> \"$CURL_ARGS_LOG\"\n"
            "exec \"$(dirname \"$0\")/curl.real\" \"$@\"\n")
        wrapper.chmod(0o755)
        self.bindir = bindir
        self.audio = self.dir / "episode.mp3"
        self.audio.write_bytes(b"fake mp3 bytes" * 100)
        self.cover = self.dir / "cover.jpg"
        self.cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9")
        self.status_file = self.dir / "statuses.txt"
        self.status_file.write_text("\n")
        self.episodes_file = self.dir / "episodes.json"
        self.episodes_file.write_text(json.dumps({"count": 0, "episodes": []}))
        self.state_writer = self.dir / "podcast_state.py"
        self.state_writer.write_text(STATE_WRITER_STUB)
        self.state_writer.chmod(0o755)

    def _run(self, extra_args=None):
        env = {"PATH": "%s:%s" % (self.bindir, os.environ.get("PATH", "/usr/bin:/bin")),
               "HOME": self.tmp,
               "PODBEAN_API_BASE": "http://mock.invalid/v1",
               "PODBEAN_PODCAST_ID": "12345",
               "PODBEAN_CLIENT_ID": "test-client-id",
               "PODBEAN_CLIENT_SECRET": "test-client-secret",
               "PODBEAN_LOCAL_MODE_OK": "1",
               "PODBEAN_RETRY_BASE_DELAY": "1",
               "MOCK_SCRIPT": str(self.status_file),
               "MOCK_EPISODES_JSON": str(self.episodes_file),
               "CURL_ARGS_LOG": str(self.args_log)}
        return subprocess.run(
            ["bash", str(_SCRIPT), "--audio", str(self.audio),
             "--cover", str(self.cover), "--title", "Test Episode",
             "--description", VALID_DESCRIPTION, "--job-id", "job-77",
             "--state-writer", str(self.state_writer)] + list(extra_args or []),
            env=env, capture_output=True, text=True, timeout=120)

    def test_local_explicit_survey_sends_content_explicit_on_create(self):
        proc = self._run(["--explicit", "explicit"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log = self.args_log.read_text(encoding="utf-8")
        self.assertIn("content_explicit=explicit", log)
        self.assertNotIn("content_explicit=clean", log)

    def test_local_episode_type_reaches_the_create_call(self):
        proc = self._run(["--episode-type", "trailer"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log = self.args_log.read_text(encoding="utf-8")
        self.assertIn("apple_episode_type=trailer", log)

    def test_local_episode_type_defaults_to_full(self):
        proc = self._run([])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        log = self.args_log.read_text(encoding="utf-8")
        self.assertIn("apple_episode_type=full", log)



# ---------------------------------------------------------------------------
# audit-fix-26 (705ccc393) direct-API and refusal tests, same behaviour, kept
# beside the Step 15 tests above so both members' suites run in one file.
# ---------------------------------------------------------------------------
# Mock curl: parses the -K config for method + url, logs every argv, and prints
# "<json body>\n<status>". The episode create form is captured in the log.
DIRECT_MOCK_CURL = r'''#!/usr/bin/env bash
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


class _ExplicitDirectHandler(BaseHTTPRequestHandler):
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
        server = ThreadingHTTPServer(("127.0.0.1", 0), _ExplicitDirectHandler)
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
        mock.write_text(DIRECT_MOCK_CURL)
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
