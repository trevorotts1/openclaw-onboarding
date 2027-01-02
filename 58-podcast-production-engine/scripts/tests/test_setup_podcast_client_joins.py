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


class SurveyReadsTests(_Case):
    """The lost-survey reads are verified through Skill 44 before a record is written."""

    LOCATION = "unit-test-location-0001"

    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.dir, "state")
        os.makedirs(self.state)
        self.record_path = os.path.join(self.state, "box-capabilities.json")
        patcher = mock.patch.dict(os.environ, {
            "GHL_PUBLIC_CAPABILITIES_FILE": self.record_path,
            "PODCAST_DB_PATH": os.path.join(self.state, "podcast-engine.db"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ctx(self):
        return {
            "values": {"client": {"location_id": self.LOCATION}},
            "receipts": self.receipts,
        }

    def _verified_rows(self):
        return {
            operation_id: {
                "contract_verified": True,
                "adapter_built": True,
                "offline_tests_passed": True,
                "read_verified": True,
                "canary_verified": False,
                "enabled": True,
                "activation": "VERIFIED",
                "provisional": False,
            }
            for operation_id in SF.SURVEY_READ_OPS
        }

    def test_verified_reads_write_a_record_skill44_loads_for_this_location_only(self):
        rows = self._verified_rows()
        with mock.patch.object(SF, "_verify_survey_reads", return_value=(rows, "")):
            status, _note = SF._run_survey_reads(self._ctx())
        self.assertEqual(status, "OK")
        self.assertTrue(os.path.isfile(self.record_path))
        gate = SF._capability_gate(self.LOCATION, self.record_path)
        self.assertIsNotNone(gate)
        for operation_id in SF.SURVEY_READ_OPS:
            self.assertTrue(gate.get(operation_id).enabled, operation_id)
        other = SF._capability_gate("unit-test-other-tenant-02", self.record_path)
        self.assertIsNotNone(other)
        self.assertFalse(other.get("surveys.list").enabled)

    def test_second_run_reads_back_the_record_without_rewriting(self):
        rows = self._verified_rows()
        with mock.patch.object(SF, "_verify_survey_reads", return_value=(rows, "")):
            SF._run_survey_reads(self._ctx())
            status, note = SF._run_survey_reads(self._ctx())
        self.assertEqual(status, "OK")
        self.assertIn("already carries", note)

    def test_failed_verification_reports_the_check_not_working_and_writes_no_record(self):
        with mock.patch.object(
            SF, "_verify_survey_reads",
            return_value=(None, "surveys.list answered HTTP 403"),
        ):
            status, note = SF._run_survey_reads(self._ctx())
        self.assertEqual(status, "FAIL")
        self.assertIn("lost survey check is not working", note)
        self.assertFalse(os.path.exists(self.record_path))

    def test_missing_skill44_engine_is_a_verification_failure(self):
        with mock.patch.object(SF, "_public_engine_root", return_value=None):
            rows, why = SF._verify_survey_reads(self.LOCATION)
        self.assertIsNone(rows)
        self.assertIn("Skill 44", why)

    def test_record_path_defaults_beside_the_job_database(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("GHL_PUBLIC_CAPABILITIES_FILE", None)
            os.environ["PODCAST_DB_PATH"] = os.path.join(
                self.dir, "box", "podcast-engine.db"
            )
            self.assertEqual(
                SF._capability_record_path(),
                os.path.join(self.dir, "box", "ghl-public-capabilities.json"),
            )
        self.assertEqual(SF._capability_record_path(), os.path.abspath(self.record_path))

    def test_step_runs_right_after_share_fields(self):
        steps = SF.build_steps({
            "client": {
                "slug": "unit-test-client",
                "email": "unit-test-client-email",
                "time_zone": "America/New_York",
                "location_id": self.LOCATION,
            },
            "shows": [{"slug": "UNIT_TEST", "expected_channel": "unit-test-channel-01"}],
        })
        ids = [step["id"] for step in steps]
        start = ids.index("share_fields")
        self.assertEqual(ids[start:start + 2], ["share_fields", "survey_reads"])


class SurveyRemindersStepTests(_Case):
    """The partial-survey reminder step is one named manual step, off until activation."""

    def _steps(self):
        return SF.build_steps({
            "client": {
                "slug": "unit-test-client",
                "email": "unit-test-client-email",
                "time_zone": "America/New_York",
                "location_id": "unit-test-location-0001",
            },
            "shows": [{"slug": "UNIT_TEST", "expected_channel": "unit-test-channel-01"}],
        })

    def test_one_named_manual_step_right_after_facebook_triggers(self):
        steps = self._steps()
        ids = [step["id"] for step in steps]
        start = ids.index("facebook_triggers")
        self.assertEqual(ids[start:start + 2], ["facebook_triggers", "survey_reminders"])
        self.assertEqual(steps[ids.index("survey_reminders")]["kind"], "manual")
        self.assertEqual(ids.count("survey_reminders"), 1)

    def test_step_names_the_reminder_workflows_and_stays_off_until_activation(self):
        step = next(s for s in self._steps() if s["id"] == "survey_reminders")
        text = " ".join([step["title"], step["does"], step["readback"], step["undo"]])
        for token in (
            "02-Fb Podcast Lead That DID NOT COMPLETE INTERVIEW",
            "02a-2nd Fb Podcast Interview",
            "partial-survey entry trigger",
            "half done",
            "Draft",
            "inactive",
            "activation",
        ):
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
