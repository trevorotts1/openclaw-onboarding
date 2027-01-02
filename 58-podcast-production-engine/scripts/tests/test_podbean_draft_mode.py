#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: podcast dry-run / publish-draft (U044)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network: a mock curl on PATH scripts the HTTP
# responses AND captures the `status=` form field of the episode-create call,
# so the test can prove the draft path creates with status=draft (and verifies
# + deletes the draft) while the normal path still publishes with
# status=publish. Proves:
#   1. --draft creates the episode with status=draft, fetches it back, deletes
#      it, and reports status=draft-verified (never goes live).
#   2. Without --draft, the normal publish path is unchanged (status=publish,
#      result status=published, no delete call).
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podbean_draft_mode.py
# =============================================================================
"""Deterministic tests for the podcast --draft verification mode (U044)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podbean_publish.sh"

# A real show-notes description meeting the Step 12.5 floor (>= 200 chars).
# A real (non-draft) publish now requires it (U048); draft runs exercise the
# title-stub fallback.
VALID_DESCRIPTION = (
    "In this episode we explore how conviction becomes a competitive edge. "
    "Our guest shares the decisions, the false starts, and the one turning "
    "point that reshaped everything. We unpack the framework, the research "
    "behind it, and the practical first step you can take this week. "
    "A full conversation with real takeaways for leaders who build. " * 2
)

# Mock curl: parses the -K config for method + url, captures any `status=`
# --data-urlencode field, logs each call, and prints "<json body>\n<status>".
MOCK_CURL = r'''#!/usr/bin/env bash
url=""; method=""; prev=""; statusfield=""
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
    status=*) statusfield="$a" ;;
  esac
  prev="$a"
done
[ -n "${MOCK_CALL_LOG:-}" ] && printf '%s|%s|%s|%s\n' "$(date +%s)" "$method" "$url" "$statusfield" >> "$MOCK_CALL_LOG"
status=""
if [ -n "${MOCK_SCRIPT:-}" ] && [ -f "$MOCK_SCRIPT" ]; then
  status="$(head -1 "$MOCK_SCRIPT" 2>/dev/null)"
  sed -i.bak '1d' "$MOCK_SCRIPT" 2>/dev/null; rm -f "$MOCK_SCRIPT.bak"
fi
status="${status:-200}"
body="{}"
case "$method $url" in
  'POST '*oauth/token*)     body='{"access_token":"mock-token"}' ;;
  'GET '*'/podcasts?'*)     body='{"podcasts":[{"id":"12345"}]}' ;;
  'GET '*'/episodes/'*)     body='{"episode":{"status":"'"${MOCK_DRAFT_STATUS:-draft}"'"}}' ;;
  'DELETE '*'/episodes/'*)  body='{}' ;;
  'GET '*'/episodes?'*)     body='{"count":0}' ;;
  'GET '*uploadAuthorize*)  body='{"presigned_url":"http://mock.invalid/presigned","file_key":"mock-key"}' ;;
  'PUT '*)                  body='' ;;
  'POST '*'/episodes'*)     body='{"episode":{"permalink_url":"https://mock.podbean.com/ep/1","id":"ep-1"}}' ;;
esac
printf '%s\n%s' "$body" "$status"
'''


class TestPodbeanDraftMode(unittest.TestCase):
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
        # Cover is REQUIRED in broker/local mode (unit 1.4.5). Use a tiny valid
        # JPEG so the upload path is exercised end-to-end without a real image.
        self.cover = self.dir / "cover.jpg"
        self.cover.write_bytes(
            b"\xff\xd8\xff\xe0" + b"\x00" * 32 + b"\xff\xd9"  # minimal JPEG SOI/EOI
        )
        self.call_log = self.dir / "calls.log"
        self.status_file = self.dir / "statuses.txt"
        self.status_file.write_text("\n")  # all calls default to 200

    def run_publish(self, extra_args, env_extra=None):
        # Isolate HOME so the script's secrets-env sourcing can never reach the
        # real ~/.openclaw/secrets/.env of the test machine (which would set
        # publish-proxy vars and divert the run to proxy mode). Every test that
        # needs proxy/broker/local env vars passes them explicitly.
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
        })
        if env_extra:
            env.update(env_extra)
        for k in ("PODBEAN_PUBLISH_WEBHOOK_URL", "PODBEAN_PUBLISH_TOKEN",
                  "PODBEAN_BROKER_WEBHOOK_URL", "PODBEAN_BROKER_TOKEN"):
            env.pop(k, None)
        return subprocess.run(
            ["bash", str(_SCRIPT), "--audio", str(self.audio),
             "--cover", str(self.cover),
             "--title", "Test Episode",
             # A real show-note description meeting the Step 12.5 floor
             # (>= 200 chars). A real (non-draft) publish now requires it (U048);
             # draft runs still exercise the title-stub fallback.
             "--description", VALID_DESCRIPTION,
             *extra_args],
            env=env, capture_output=True, text=True, timeout=120,
        )

    def calls(self):
        if not self.call_log.exists():
            return []
        out = []
        for ln in self.call_log.read_text().splitlines():
            if not ln.strip():
                continue
            parts = ln.split("|")
            out.append({"ts": parts[0], "method": parts[1], "url": parts[2],
                        "status": parts[3] if len(parts) > 3 else ""})
        return out

    def create_call(self):
        for c in self.calls():
            if c["method"] == "POST" and "/episodes" in c["url"] and "oauth" not in c["url"]:
                return c
        return None

    def test_draft_creates_draft_verifies_and_deletes(self):
        """AC#2 + AC#3 + AC#4: --draft creates with status=draft, fetches it
        back, deletes it, and reports draft-verified (never goes live)."""
        r = self.run_publish(["--draft"])
        self.assertEqual(r.returncode, 0, f"stderr: {r.stderr}")
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["status"], "draft-verified")
        self.assertTrue(out["draft"])
        self.assertEqual(out["publish_status"], "draft")
        self.assertTrue(out["deleted"], "the verification draft must be deleted")

        # The create call must carry status=draft (not publish).
        cc = self.create_call()
        self.assertIsNotNone(cc, "no episode-create call was made")
        self.assertEqual(cc["status"], "status=draft",
                         "draft mode must create the episode with status=draft")

        # A fetch-back (GET /episodes/<id>) and a DELETE /episodes/<id> happened.
        methods_urls = [(c["method"], c["url"]) for c in self.calls()]
        self.assertTrue(any(m == "GET" and "/episodes/ep-1" in u for m, u in methods_urls),
                        "draft must be fetched back for verification")
        self.assertTrue(any(m == "DELETE" and "/episodes/ep-1" in u for m, u in methods_urls),
                        "draft must be deleted after verification")

    def test_without_draft_normal_publish_unchanged(self):
        """AC#5: without --draft the normal publish path is used (status=publish,
        result published, and NO delete call)."""
        r = self.run_publish([])
        self.assertEqual(r.returncode, 0, f"stderr: {r.stderr}")
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["status"], "published")
        self.assertNotIn("draft", out.get("status", ""))

        cc = self.create_call()
        self.assertIsNotNone(cc)
        self.assertEqual(cc["status"], "status=publish",
                         "normal mode must create the episode with status=publish")

        # No DELETE call in the normal path.
        self.assertFalse(any(c["method"] == "DELETE" for c in self.calls()),
                         "normal publish must not delete anything")

    def test_draft_wins_over_status_override(self):
        """--draft wins over an explicit --status publish (a draft can never go
        live by accident)."""
        r = self.run_publish(["--draft", "--status", "publish"])
        self.assertEqual(r.returncode, 0, f"stderr: {r.stderr}")
        cc = self.create_call()
        self.assertEqual(cc["status"], "status=draft")

    def test_draft_fetch_back_not_draft_exits_nonzero(self):
        """A draft run whose fetch-back does not prove status=draft is not a
        verified run: report draft-failed and exit nonzero."""
        r = self.run_publish(["--draft"], env_extra={"MOCK_DRAFT_STATUS": "publish"})
        self.assertNotEqual(r.returncode, 0)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["status"], "draft-failed")
        self.assertEqual(out["reason"], "draft_not_verified")
        self.assertEqual(out["draft_status"], "publish")
        self.assertTrue(out["deleted"])

    def test_draft_delete_failure_exits_nonzero_and_reports_not_deleted(self):
        """A draft run whose DELETE fails must not claim draft-verified."""
        self.status_file.write_text("\n".join(["200"] * 9 + ["403"]) + "\n")
        r = self.run_publish(["--draft"])
        self.assertNotEqual(r.returncode, 0)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["status"], "draft-failed")
        self.assertEqual(out["reason"], "draft_delete_failed")
        self.assertFalse(out["deleted"])
        self.assertTrue(any(c["method"] == "DELETE" for c in self.calls()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
