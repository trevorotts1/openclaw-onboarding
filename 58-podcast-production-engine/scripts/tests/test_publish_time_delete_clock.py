#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: publish time travels with the link
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: loopback mock for the publish proxy, the mock
# curl on PATH for local mode, and a stub state writer that logs every call.
# Proves an immediate, a scheduled and a failed publish each record (or do not
# record) the confirmed publish time together with the episode link, and that
# the guest-sample delete clock counts a job live only when the link AND a
# publish time at or before now are both on the job row.
# Run: python3 -m unittest 58-podcast-production-engine/scripts/tests/test_publish_time_delete_clock.py
# =============================================================================
"""Publish time with the episode link; the delete clock needs both."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_TESTS = _HERE.parent
_SCRIPTS = _TESTS.parent
_SCRIPT = _SCRIPTS / "podbean_publish.sh"
sys.path.insert(0, str(_TESTS))
from test_podbean_publish_proxy import (  # noqa: E402
    FIXTURE_TOKEN, MockN8n, VALID_DESCRIPTION, _canonical_utc)
from test_podbean_publish_job_marker import MOCK_CURL  # noqa: E402


def _load_delete_module():
    spec = importlib.util.spec_from_file_location(
        "delete_guest_samples", str(_SCRIPTS / "delete_guest_samples.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DS = _load_delete_module()

STATE_WRITER_STUB = (
    "#!/usr/bin/env python3\n"
    "import json, os, sys\n"
    "if sys.argv[1] == 'get':\n"
    "    print(json.dumps({'job_id': sys.argv[3], 'events': []}))\n"
    "else:\n"
    "    log = os.environ.get('STATE_CALL_LOG')\n"
    "    if log:\n"
    "        open(log, 'a', encoding='utf-8').write(json.dumps(sys.argv[1:]) + '\\n')\n"
    "    print('stub-writer-called:' + ' '.join(sys.argv[1:]))\n"
)


def _utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class _StateCallsMixin:
    """Stub state writer whose `output` calls are logged for assertions."""

    def _write_state_writer(self):
        self.state_writer = os.path.join(self.tmp, "podcast_state.py")
        with open(self.state_writer, "w", encoding="utf-8") as fh:
            fh.write(STATE_WRITER_STUB)
        os.chmod(self.state_writer, 0o755)
        self.call_log = os.path.join(self.tmp, "state-calls.jsonl")

    def _calls(self):
        if not os.path.isfile(self.call_log):
            return []
        return [json.loads(line) for line in
                open(self.call_log, encoding="utf-8").read().splitlines() if line]

    def _written(self, field):
        values = []
        for argv in self._calls():
            if argv and argv[0] == "output" and "--field" in argv:
                if argv[argv.index("--field") + 1] == field:
                    values.append(argv[argv.index("--value") + 1])
        return values

    def _assert_now_recorded(self, value, before, after):
        self.assertTrue(value, "publish_timestamp was not recorded")
        parsed = _parse_utc(value)
        slack = timedelta(seconds=2)
        self.assertGreaterEqual(parsed, before - slack)
        self.assertLessEqual(parsed, after + slack)


class ProxyPublishTimeTest(_StateCallsMixin, unittest.TestCase):
    """publish-proxy mode: the confirmed publish time rides with the link."""

    def setUp(self):
        self.mock = MockN8n()
        self.addCleanup(self.mock.close)
        self.tmp = tempfile.mkdtemp(prefix="publish-time-proxy-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._write_state_writer()
        self.audio = os.path.join(self.tmp, "episode.mp3")
        with open(self.audio, "wb") as fh:
            fh.write(b"not-real-audio-bytes")

    def _run(self, extra_args, response):
        self.mock.route("/webhook/podbean-publish", [response])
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
            "STATE_CALL_LOG": self.call_log,
        }
        return subprocess.run(
            ["bash", str(_SCRIPT), "--audio", self.audio,
             "--title", "Test Episode", "--description", VALID_DESCRIPTION,
             "--audio-url", "https://media.example.test/a.mp3",
             "--image-url", "https://media.example.test/i.jpg",
             "--job-id", "pd-publish-time",
             "--state-writer", self.state_writer] + extra_args,
            env=env, capture_output=True, text=True, timeout=30)

    def _happy(self, scheduled):
        return (200, {
            "ok": True,
            "permalink_url": "https://example.podbean.com/e/test-episode/",
            "episode_id": "ep-1", "episode_number": 7,
            "scheduled": scheduled, "idempotent_replay": False,
        })

    def test_immediate_publish_records_the_confirmed_time_with_the_link(self):
        before = datetime.now(timezone.utc)
        proc = self._run([], self._happy(scheduled=False))
        after = datetime.now(timezone.utc)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._written("podbean_permalink"),
                         ["https://example.podbean.com/e/test-episode/"])
        times = self._written("publish_timestamp")
        self.assertEqual(len(times), 1)
        self._assert_now_recorded(times[0], before, after)

    def test_scheduled_publish_records_the_scheduled_live_time_with_the_link(self):
        release_date = "2031-03-04T09:30:00"
        proc = self._run(["--release-date", release_date],
                         self._happy(scheduled=True))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._written("podbean_permalink"),
                         ["https://example.podbean.com/e/test-episode/"])
        self.assertEqual(self._written("publish_timestamp"),
                         [_canonical_utc(release_date)])

    def test_failed_publish_records_no_link_and_no_publish_time(self):
        proc = self._run([], (500, {"ok": False, "reason": "publish_failed"}))
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(self._written("podbean_permalink"), [])
        self.assertEqual(self._written("publish_timestamp"), [])


class LocalPublishTimeTest(_StateCallsMixin, unittest.TestCase):
    """Local/broker mode: the same recording on the direct Podbean path."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="publish-time-local-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = Path(self.tmp)
        bindir = self.dir / "bin"
        bindir.mkdir()
        mock = bindir / "curl"
        mock.write_text(MOCK_CURL)
        mock.chmod(0o755)
        self.bindir = bindir
        self.audio = self.dir / "episode.mp3"
        self.audio.write_bytes(b"fake mp3 bytes" * 100)
        self.cover = self.dir / "cover.jpg"
        self.cover.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9")
        self.status_file = self.dir / "statuses.txt"
        self.status_file.write_text("\n")
        self.episodes_file = self.dir / "episodes.json"
        self.episodes_file.write_text(json.dumps({"count": 0, "episodes": []}))
        self._write_state_writer()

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
               "STATE_CALL_LOG": self.call_log}
        return subprocess.run(
            ["bash", str(_SCRIPT), "--audio", str(self.audio),
             "--cover", str(self.cover), "--title", "Test Episode",
             "--description", VALID_DESCRIPTION, "--job-id", "job-77",
             "--state-writer", str(self.state_writer)] + list(extra_args or []),
            env=env, capture_output=True, text=True, timeout=120)

    def test_local_immediate_publish_records_the_confirmed_time_with_the_link(self):
        before = datetime.now(timezone.utc)
        proc = self._run()
        after = datetime.now(timezone.utc)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._written("podbean_permalink"),
                         ["https://mock.podbean.com/ep/new"])
        times = self._written("publish_timestamp")
        self.assertEqual(len(times), 1)
        self._assert_now_recorded(times[0], before, after)

    def test_local_scheduled_publish_records_the_scheduled_live_time_with_the_link(self):
        release_date = "2031-03-04T09:30:00"
        proc = self._run(["--release-date", release_date])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self._written("podbean_permalink"),
                         ["https://mock.podbean.com/ep/new"])
        self.assertEqual(self._written("publish_timestamp"),
                         [_canonical_utc(release_date)])

    def test_local_failed_publish_records_no_link_and_no_publish_time(self):
        # 7 setup calls succeed; the 8th (episode create) returns a transient 503.
        self.status_file.write_text("\n".join(["200"] * 7 + ["503"]) + "\n")
        proc = self._run()
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(self._written("podbean_permalink"), [])
        self.assertEqual(self._written("publish_timestamp"), [])


class DeleteClockNeedsLinkAndTimeTest(unittest.TestCase):
    """delete_guest_samples counts a job live only with link + time."""

    LINK = "https://example.podbean.com/e/test-episode/"

    def test_immediate_publish_link_and_past_time_is_live(self):
        now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
        published = now - timedelta(hours=1)
        job = {"podbean_permalink": self.LINK, "publish_timestamp": _utc(published)}
        self.assertTrue(DS._is_published_job(job, now))
        self.assertEqual(DS._publish_time(job, now), published)

    def test_scheduled_publish_goes_live_only_once_its_time_passes(self):
        now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
        live_at = now + timedelta(days=3)
        job = {"podbean_permalink": self.LINK, "publish_timestamp": _utc(live_at)}
        self.assertFalse(DS._is_published_job(job, now))
        self.assertIsNone(DS._publish_time(job, now))
        after = live_at + timedelta(seconds=1)
        self.assertTrue(DS._is_published_job(job, after))
        self.assertEqual(DS._publish_time(job, after), live_at)

    def test_failed_publish_planned_time_without_a_link_is_not_live(self):
        now = datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc)
        job = {"publish_timestamp": _utc(now - timedelta(hours=1))}
        self.assertFalse(DS._is_published_job(job, now))
        self.assertIsNone(DS._publish_time(job, now))
        # A link without a recorded publish time does not start the clock either.
        self.assertFalse(DS._is_published_job(
            {"podbean_permalink": self.LINK}, now))


if __name__ == "__main__":
    unittest.main(verbosity=2)
