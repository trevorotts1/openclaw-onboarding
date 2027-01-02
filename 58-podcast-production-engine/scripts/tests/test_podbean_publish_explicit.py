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
import unittest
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
