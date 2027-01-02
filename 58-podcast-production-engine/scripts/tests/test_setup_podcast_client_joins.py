#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: client setup kit joins (audit fix 6)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live account, no client box: throwaway
# folders only. Covers the joins the client setup kit was missing:
#   1. The client help phone is written to PODCAST_GUEST_HELP_PHONE in the
#      Command Center .env.local and read back.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_setup_podcast_client_joins.py
# =============================================================================
"""Deterministic tests for the client setup kit joins (audit fix 6)."""

from __future__ import annotations

import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SF = _load("setup_podcast_client", _SCRIPTS / "setup-podcast-client.py")

PHONE = "unit-test help line 01"


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-setup-joins-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.receipts = os.path.join(self.dir, "receipts")
        os.makedirs(self.receipts)


class GuestHelpPhoneTests(_Case):
    """PODCAST_GUEST_HELP_PHONE is written to the Command Center env and read back."""

    def setUp(self):
        super().setUp()
        self.app = Path(self.dir) / "cc"
        self.app.mkdir()
        self.envf = self.app / ".env.local"
        self.envf.write_text(
            "# Command Center env\nMC_API_TOKEN='keep-me'\nDATABASE_PATH=/srv/cc.db\n",
            encoding="utf-8",
        )
        patcher = mock.patch.dict(os.environ, {"CC_APP_DIR": str(self.app)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ctx(self):
        return {"values": {"brand": {"help_phone": PHONE}}, "receipts": self.receipts}

    def test_writes_and_reads_back_help_phone(self):
        status, note = SF._run_guest_help_phone(self._ctx())
        self.assertEqual(status, "OK")
        self.assertIn("read back", note)
        text = self.envf.read_text(encoding="utf-8")
        self.assertIn("PODCAST_GUEST_HELP_PHONE=" + PHONE, text)
        self.assertIn("MC_API_TOKEN='keep-me'", text)
        self.assertIn("DATABASE_PATH=/srv/cc.db", text)
        self.assertEqual(stat.S_IMODE(os.stat(self.envf).st_mode), 0o600)

    def test_equal_value_is_read_back_and_not_rewritten(self):
        SF._run_guest_help_phone(self._ctx())
        status, note = SF._run_guest_help_phone(self._ctx())
        self.assertEqual(status, "OK")
        self.assertIn("already matched", note)
        self.assertEqual(
            self.envf.read_text(encoding="utf-8").count("PODCAST_GUEST_HELP_PHONE="), 1
        )

    def test_existing_different_value_is_replaced_once(self):
        self.envf.write_text(
            "PODCAST_GUEST_HELP_PHONE=000\nOTHER=1\n", encoding="utf-8"
        )
        status, _note = SF._run_guest_help_phone(self._ctx())
        self.assertEqual(status, "OK")
        text = self.envf.read_text(encoding="utf-8")
        self.assertEqual(text.count("PODCAST_GUEST_HELP_PHONE="), 1)
        self.assertIn("PODCAST_GUEST_HELP_PHONE=" + PHONE, text)
        self.assertIn("OTHER=1", text)
        self.assertNotIn("=000", text)

    def test_missing_env_file_fails_and_names_the_setting(self):
        self.envf.unlink()
        status, note = SF._run_guest_help_phone(self._ctx())
        self.assertEqual(status, "FAIL")
        self.assertIn("PODCAST_GUEST_HELP_PHONE", note)

    def test_missing_command_center_fails(self):
        with mock.patch.object(SF, "_cc_app_dir", return_value=None):
            status, note = SF._run_guest_help_phone(self._ctx())
        self.assertEqual(status, "FAIL")
        self.assertIn("PODCAST_GUEST_HELP_PHONE", note)

    def test_step_runs_right_after_releases(self):
        steps = SF.build_steps({
            "client": {
                "slug": "unit-test-client",
                "email": "unit-test-client-email",
                "time_zone": "America/New_York",
                "location_id": "unit-test-location-0001",
            },
            "shows": [{"slug": "UNIT_TEST", "expected_channel": "unit-test-channel-01"}],
        })
        self.assertEqual(
            [step["id"] for step in steps][:3],
            ["releases", "guest_help_phone", "preflight_roster"],
        )
        self.assertEqual(steps[1]["kind"], "auto")


class ShareFieldsTests(_Case):
    """The three share kit contact fields must exist before the client is ready."""

    def _ctx(self):
        return {
            "values": {"client": {"location_id": "unit-test-location-0001"}},
            "receipts": self.receipts,
        }

    def _run(self, raw_fields):
        with mock.patch.object(
            SF, "_location_contact_fields", return_value=raw_fields
        ):
            return SF._run_share_fields(self._ctx())

    def test_bare_field_key_also_counts(self):
        status, _note = self._run([
            {"id": "f1", "fieldKey": "podcast_share_square"},
            {"id": "f2", "fieldKey": "contact.podcast_share_story"},
            {"id": "f3", "fieldKey": "podcast_share_caption"},
        ])
        self.assertEqual(status, "OK")

    def test_unreadable_field_list_fails(self):
        status, note = self._run(None)
        self.assertEqual(status, "FAIL")
        self.assertIn("contact fields", note)

    def test_all_three_fields_present_passes(self):
        status, note = self._run([
            {"id": "f1", "fieldKey": "contact.podcast_share_square"},
            {"id": "f2", "fieldKey": "contact.podcast_share_story"},
            {"id": "f3", "fieldKey": "contact.podcast_share_caption"},
        ])
        self.assertEqual(status, "OK")
        self.assertIn("podcast_share_caption", note)

    def test_missing_share_field_stops_with_its_name(self):
        status, note = self._run([
            {"id": "f1", "fieldKey": "contact.podcast_share_square"},
            {"id": "f2", "fieldKey": "contact.podcast_share_story"},
        ])
        self.assertEqual(status, "FAIL")
        self.assertIn("contact.podcast_share_caption", note)

    def test_missing_all_share_fields_names_all_three(self):
        status, note = self._run([{"id": "f9", "fieldKey": "contact.podcast_host_name"}])
        self.assertEqual(status, "FAIL")
        for key in ("podcast_share_square", "podcast_share_story", "podcast_share_caption"):
            self.assertIn(key, note)

    def test_step_runs_right_after_invite_hooks(self):
        steps = SF.build_steps({
            "client": {
                "slug": "unit-test-client",
                "email": "unit-test-client-email",
                "time_zone": "America/New_York",
                "location_id": "unit-test-location-0001",
            },
            "shows": [{"slug": "UNIT_TEST", "expected_channel": "unit-test-channel-01"}],
        })
        ids = [step["id"] for step in steps]
        self.assertEqual(
            ids[ids.index("invite_hooks"):ids.index("invite_hooks") + 2],
            ["invite_hooks", "share_fields"],
        )


if __name__ == "__main__":
    unittest.main()
