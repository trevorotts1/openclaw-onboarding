#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: _test payload flag contact scope (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# A stray `_test` flag in a real guest's payload must not turn that job into a
# test job that can never complete: the flag is honored only when the job's
# contact is the designated test contact in PODCAST_TEST_CONTACT_ID, the same
# rule the webhook layer's test gate uses.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_test_flag_contact.py
# =============================================================================
"""Deterministic tests for the contact-scoped `_test` flag in podcast_state.py."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "podcast_state.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("podcast_state", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PS = _load_module()


class TestFlagContactScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-test-flag-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.payload = os.path.join(self.tmp, "payload.json")
        with open(self.payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview", "_test": True}))
        self.env = dict(os.environ)
        self.env["PODCAST_DB_PATH"] = self.db

    def _ps(self, *args, env_extra=None, env_remove=None):
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        for name in env_remove or ():
            env.pop(name, None)
        return subprocess.run([sys.executable, str(_SCRIPT), *args],
                              capture_output=True, text=True, timeout=60, env=env)

    def _create_and_walk(self, contact_id, env_extra=None, env_remove=None):
        created = self._ps(
            "create", "--client-id", "c", "--location-id", "l",
            "--contact-id", contact_id, "--mode", "interview_style_podcast",
            "--style", "vulnerable", "--payload-file", self.payload,
            "--job-key", "k-" + contact_id,
            env_extra=env_extra, env_remove=env_remove)
        self.assertEqual(created.returncode, 0, created.stderr)
        conn = sqlite3.connect(self.db)
        jid = conn.execute("SELECT job_id FROM podcast_jobs").fetchone()[0]
        conn.close()
        for st in ("researching", "writing", "in_qc", "generating_art"):
            r = self._ps("advance", "--job-id", jid, "--to", st,
                         env_extra=env_extra, env_remove=env_remove)
            self.assertEqual(r.returncode, 0, r.stderr)
        for field, value in (
            ("cover_image_url", "https://x/c.png"),
            ("mp3_media_url", "https://x/a.mp3"),
            ("episode_package_url", "https://x/pkg"),
            ("podbean_permalink", "https://pb/ep"),
            ("book_teaser_url", "https://x/t.pdf"),
            ("episode_title", "Some Episode"),
            ("episode_description", "x" * 200),
        ):
            self.assertEqual(self._ps("output", "--job-id", jid, "--field", field,
                                      "--value", value).returncode, 0)
        for st in ("producing_audio", "publishing", "enrolling"):
            r = self._ps("advance", "--job-id", jid, "--to", st,
                         env_extra=env_extra, env_remove=env_remove)
            self.assertEqual(r.returncode, 0, r.stderr)
        return jid

    def _status(self, jid):
        conn = sqlite3.connect(self.db)
        row = conn.execute("SELECT status FROM podcast_jobs WHERE job_id = ?",
                           (jid,)).fetchone()
        conn.close()
        return row[0]

    def test_stray_test_flag_on_a_real_guest_does_not_block_completion(self):
        jid = self._create_and_walk(
            "real-guest-01",
            env_extra={"PODCAST_TEST_CONTACT_ID": "designated-test-contact"})
        r = self._ps("advance", "--job-id", jid, "--to", "complete",
                     env_extra={"PODCAST_TEST_CONTACT_ID": "designated-test-contact"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._status(jid), "complete")

    def test_unset_designated_contact_ignores_the_flag(self):
        jid = self._create_and_walk("real-guest-02",
                                    env_remove=("PODCAST_TEST_CONTACT_ID",))
        r = self._ps("advance", "--job-id", jid, "--to", "complete",
                     env_remove=("PODCAST_TEST_CONTACT_ID",))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._status(jid), "complete")

    def test_designated_test_contact_still_cannot_complete(self):
        jid = self._create_and_walk(
            "designated-test-contact",
            env_extra={"PODCAST_TEST_CONTACT_ID": "designated-test-contact"})
        r = self._ps("advance", "--job-id", jid, "--to", "complete",
                     env_extra={"PODCAST_TEST_CONTACT_ID": "designated-test-contact"})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("test", r.stderr.lower())
        self.assertEqual(self._status(jid), "enrolling")


if __name__ == "__main__":
    unittest.main()
