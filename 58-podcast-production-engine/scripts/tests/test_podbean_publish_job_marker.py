#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: same-job episode lookup (ID53)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network: a mock curl on PATH scripts every Podbean
# response and logs each call. Proves:
#   1. A broker/local publish writes a job marker into the episode description.
#   2. Before creating, the script finds an existing live episode carrying this
#      job's marker in the channel and reuses its permalink instead of creating
#      a duplicate.
#   3. A marker match that is not live (draft) refuses; nothing is created.
#   4. A transient failure on episode create is not retried inside the call.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podbean_publish_job_marker.py
# =============================================================================
"""Deterministic tests for the same-job episode lookup before create (ID53)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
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

MOCK_CURL = r'''#!/usr/bin/env bash
url=""; method=""; prev=""; contentfield=""
for a in "$@"; do
  if [ "$prev" = "-K" ] && [ -r "$a" ]; then
    while IFS= read -r line; do
      case "$line" in
        'url = '*)     url="${line#url = \"}"; url="${url%\"}" ;;
        'request = '*) method="${line#request = \"}"; method="${method%\"}" ;;
      esac
    done < "$a"
  fi
  case "$a" in
    content=*) contentfield="$a" ;;
  esac
  prev="$a"
done
status=""
if [ -n "${MOCK_SCRIPT:-}" ] && [ -f "$MOCK_SCRIPT" ]; then
  status="$(head -1 "$MOCK_SCRIPT" 2>/dev/null)"
  sed -i.bak '1d' "$MOCK_SCRIPT" 2>/dev/null; rm -f "$MOCK_SCRIPT.bak"
fi
status="${status:-200}"
body="{}"
case "$method $url" in
  'POST '*oauth/token*)    body='{"access_token":"mock-token"}' ;;
  'GET '*'/podcasts?'*)    body='{"podcasts":[{"id":"12345"}]}' ;;
  'GET '*'/episodes?'*)
    if [ -n "${MOCK_EPISODES_JSON:-}" ] && [ -f "$MOCK_EPISODES_JSON" ]; then
      body="$(cat "$MOCK_EPISODES_JSON")"
    else
      body='{"count":0,"episodes":[]}'
    fi ;;
  'GET '*uploadAuthorize*) body='{"presigned_url":"http://mock.invalid/presigned","file_key":"mock-key"}' ;;
  'PUT '*)                 body='' ;;
  'POST '*'/episodes'*)    body='{"episode":{"permalink_url":"https://mock.podbean.com/ep/new","id":"ep-new"}}' ;;
esac
if [ "$method" = "POST" ] && [ "${url%%\?*}" = "http://mock.invalid/v1/episodes" ]; then
  status="${status:-200}"
fi
contentflat="$(printf '%s' "$contentfield" | tr '\n' ' ')"
[ -n "${MOCK_CALL_LOG:-}" ] && printf '%s|%s|%s|%s|%s\n' "$(date +%s)" "$method" "$url" "$status" "$contentflat" >> "$MOCK_CALL_LOG"
printf '%s\n%s' "$body" "$status"
'''


class TestJobMarkerLookup(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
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
        self.call_log = self.dir / "calls.log"
        self.status_file = self.dir / "statuses.txt"
        self.status_file.write_text("\n")
        self.episodes_file = self.dir / "episodes.json"
        # Clean, resolvable job state: the waiver gate must not fail closed.
        self.state_writer = self.dir / "podcast_state.py"
        self.state_writer.write_text(
            "#!/usr/bin/env python3\nimport json, sys\n"
            "if sys.argv[1] == 'get':\n"
            "    print(json.dumps({'job_id': sys.argv[3], 'events': []}))\n"
            "else:\n"
            "    print('stub-writer-called:' + ' '.join(sys.argv[1:]))\n")
        self.state_writer.chmod(0o755)

    def run_publish(self, extra_args=None, episodes=None):
        if episodes is not None:
            self.episodes_file.write_text(json.dumps(episodes))
        env = {"PATH": f"{self.bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
               "HOME": str(self.dir)}
        env.update({
            "PODBEAN_API_BASE": "http://mock.invalid/v1",
            "PODBEAN_PODCAST_ID": "12345",
            "PODBEAN_CLIENT_ID": "test-client-id",
            "PODBEAN_CLIENT_SECRET": "test-client-secret",
            "PODBEAN_LOCAL_MODE_OK": "1",
            "PODBEAN_RETRY_BASE_DELAY": "1",
            "MOCK_SCRIPT": str(self.status_file),
            "MOCK_CALL_LOG": str(self.call_log),
            "MOCK_EPISODES_JSON": str(self.episodes_file),
        })
        for k in ("PODBEAN_PUBLISH_WEBHOOK_URL", "PODBEAN_PUBLISH_TOKEN",
                  "PODBEAN_BROKER_WEBHOOK_URL", "PODBEAN_BROKER_TOKEN"):
            env.pop(k, None)
        args = ["bash", str(_SCRIPT), "--audio", str(self.audio),
                "--cover", str(self.cover), "--title", "Test Episode",
                "--description", VALID_DESCRIPTION, "--job-id", "job-77",
                "--state-writer", str(self.state_writer)]
        return subprocess.run(args + list(extra_args or []), env=env,
                              capture_output=True, text=True, timeout=120)

    def calls(self):
        if not self.call_log.exists():
            return []
        out = []
        for ln in self.call_log.read_text().splitlines():
            if not ln.strip():
                continue
            parts = ln.split("|")
            out.append({"method": parts[1], "url": parts[2],
                        "status": parts[3] if len(parts) > 3 else "",
                        "content": parts[4] if len(parts) > 4 else ""})
        return out

    def episode_creates(self):
        return [c for c in self.calls()
                if c["method"] == "POST" and c["url"].startswith("http://mock.invalid/v1/episodes")]

    def test_create_carries_the_job_marker_in_an_html_comment(self):
        r = self.run_publish(episodes={"count": 0, "episodes": []})
        self.assertEqual(r.returncode, 0, r.stderr)
        creates = self.episode_creates()
        self.assertEqual(len(creates), 1)
        self.assertIn("<!-- podcast-job:job-77 -->", creates[0]["content"])

    def test_existing_live_job_episode_is_reused_not_duplicated(self):
        episodes = {"count": 4, "episodes": [
            {"id": "ep-other", "status": "publish", "episode_number": 2,
             "permalink_url": "https://mock.podbean.com/ep/other",
             "content": "another job's notes", "title": "Something else"},
            {"id": "ep-old", "status": "publish", "episode_number": 4,
             "permalink_url": "https://mock.podbean.com/ep/existing",
             "content": "show notes\n\n<!-- podcast-job:job-77 -->", "title": "Test Episode"},
        ]}
        r = self.run_publish(episodes=episodes)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.episode_creates(), [],
                         "an existing episode for this job must never be created again")
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["status"], "published")
        self.assertEqual(out["permalink_url"], "https://mock.podbean.com/ep/existing")
        self.assertEqual(out["episode_id"], "ep-old")
        self.assertEqual(out["episode_number"], 4)
        self.assertIs(out["idempotent_skip"], True)

    def test_non_live_marker_match_refuses_and_creates_nothing(self):
        episodes = {"count": 1, "episodes": [
            {"id": "ep-draft", "status": "draft", "episode_number": 1,
             "permalink_url": "", "content": "<!-- podcast-job:job-77 -->",
             "title": "Test Episode"},
        ]}
        r = self.run_publish(episodes=episodes)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.episode_creates(), [])
        self.assertIn("ep-draft", r.stderr)

    def test_episode_create_transient_failure_is_not_retried(self):
        # 7 setup calls succeed; the 8th (episode create) returns a transient 503.
        self.status_file.write_text("\n".join(["200"] * 7 + ["503"]) + "\n")
        r = self.run_publish(episodes={"count": 0, "episodes": []})
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertEqual(len(self.episode_creates()), 1,
                         "episode create must not be retried blindly inside the call")


if __name__ == "__main__":
    unittest.main(verbosity=2)
