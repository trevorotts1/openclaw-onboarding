#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: guest_invite.py question set version
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway directory
# holds a job database path and an optional question-library/versions folder.
# Proves guest_invite.py create saves the highest v<N>.json version with each
# new invitation (same rule as questionSetVersionForNewInvitation in the
# Command Center) and sends no version flag before the first library save.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_guest_invite_question_version.py
# =============================================================================
"""guest_invite.py saves the question set version beside the job database."""

import argparse
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "guest_invite.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("guest_invite", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GI = _load_module()


class QuestionSetVersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guest-invite-version-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db_path = os.path.join(self.tmp, "podcast-engine.db")
        self.versions = os.path.join(self.tmp, "question-library", "versions")
        patcher = mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _write(self, name):
        os.makedirs(self.versions, exist_ok=True)
        with open(os.path.join(self.versions, name), "w", encoding="utf-8") as fh:
            fh.write("{}")

    def test_no_library_returns_none(self):
        self.assertIsNone(GI._question_set_version_for_new_invitation())

    def test_highest_version_file_wins(self):
        for name in ("v1.json", "v2.json", "v9.json", "v10.json", "notes.txt", "v0.json"):
            self._write(name)
        self.assertEqual(GI._question_set_version_for_new_invitation(), "10")

    def test_junk_only_returns_none(self):
        for name in ("notes.txt", "v0.json", "vx.json", "v1.json.tmp", "version.json"):
            self._write(name)
        self.assertIsNone(GI._question_set_version_for_new_invitation())


class InvitationCreateArgsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guest-invite-args-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db_path = os.path.join(self.tmp, "podcast-engine.db")
        self.versions = os.path.join(self.tmp, "question-library", "versions")
        patcher = mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db_path})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.args = argparse.Namespace(job_id="job-1", contact_id="ct-1",
                                       purpose="interview")

    def test_no_library_keeps_the_old_command(self):
        self.assertEqual(
            GI._invitation_create_args(self.args),
            ["invitation", "create", "--job-id", "job-1",
             "--contact-id", "ct-1", "--purpose", "interview"],
        )

    def test_saved_library_pins_the_highest_version(self):
        os.makedirs(self.versions, exist_ok=True)
        for name in ("v3.json", "v7.json", "v2.json"):
            with open(os.path.join(self.versions, name), "w", encoding="utf-8") as fh:
                fh.write("{}")
        argv = GI._invitation_create_args(self.args)
        self.assertEqual(argv[:8], ["invitation", "create", "--job-id", "job-1",
                                    "--contact-id", "ct-1", "--purpose", "interview"])
        self.assertEqual(argv[8:], ["--question-set-version", "7"])


if __name__ == "__main__":
    unittest.main()
