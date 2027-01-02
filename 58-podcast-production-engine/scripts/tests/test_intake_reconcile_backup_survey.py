#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: lost-survey check ignores backups
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB. The F13 dated backups are named
# "ZHC Podcast Intake - ... - backup <date>", which matched the engine's survey
# name prefix; a submission to a backup copy would have been counted as an
# intake. intake_reconcile._select_submissions keeps the real intake surveys
# and leaves out every survey whose name marks it as a backup.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_reconcile_backup_survey.py
# =============================================================================
"""The lost-survey check ignores surveys whose name marks them as a backup."""

from __future__ import annotations

import datetime as dt
import importlib.util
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


IR = _load("intake_reconcile", _SCRIPTS / "intake_reconcile.py")

NOW = dt.datetime(2027, 1, 1, 12, 0, tzinfo=dt.timezone.utc)
NOW_S = "2027-01-01T12:00:00Z"
WINDOW_START = NOW - dt.timedelta(days=3)


def _row(survey_id, name, submission_id, contact_id):
    return {
        "id": submission_id,
        "surveyId": survey_id,
        "surveyName": name,
        "contactId": contact_id,
        "submittedAt": "2027-01-01T10:00:00Z",
        "completed": True,
    }


class BackupSurveyTests(unittest.TestCase):
    """A submission to a backup survey is never selected as an intake."""

    def test_backup_survey_is_skipped_and_real_survey_kept(self):
        rows = [
            _row("sv-real", "ZHC Podcast Intake - Interview Style", "sub-1", "contact-1"),
            _row("sv-old", "ZHC Podcast Intake - Interview Style - backup 2026-12-31",
                 "sub-2", "contact-2"),
            _row("sv-old-2", "ZHC Podcast Intake - Personal Podcast - Backup 2026-12-31",
                 "sub-3", "contact-3"),
        ]
        selected, why = IR._select_submissions(None, rows, WINDOW_START, NOW, NOW_S)
        self.assertEqual(why, "")
        self.assertEqual([item["submission_id"] for item in selected], ["sub-1"])
        self.assertEqual(selected[0]["survey_name"], "ZHC Podcast Intake - Interview Style")

    def test_only_backup_submissions_select_nothing(self):
        rows = [
            _row("sv-old", "ZHC Podcast Intake - Interview Style - backup 2026-12-31",
                 "sub-2", "contact-2"),
        ]
        selected, why = IR._select_submissions(None, rows, WINDOW_START, NOW, NOW_S)
        self.assertEqual(why, "")
        self.assertEqual(selected, [])

    def test_mapped_survey_name_is_checked_for_backup_too(self):
        rows = [{
            "id": "sub-4",
            "surveyId": "sv-old",
            "contactId": "contact-4",
            "submittedAt": "2027-01-01T10:00:00Z",
            "completed": True,
        }]
        survey_rows = [{
            "id": "sv-old",
            "name": "ZHC Podcast Intake - Interview Style - backup 2026-12-31",
        }]
        with mock.patch.object(IR, "_fetch_rows", return_value=(survey_rows, "")):
            selected, why = IR._select_submissions(None, rows, WINDOW_START, NOW, NOW_S)
        self.assertEqual(why, "")
        self.assertEqual(selected, [])

    def test_backup_name_marks(self):
        for name in (
            "ZHC Podcast Intake - Interview Style - backup 2026-12-31",
            "ZHC Podcast Intake - Personal Podcast - Backup copy",
            "ZHC Podcast Intake - back-up 2026-12-31",
        ):
            self.assertTrue(IR._backup_survey_name(name), name)
        for name in (
            "ZHC Podcast Intake - Interview Style",
            "ZHC Podcast Intake - Personal Podcast",
        ):
            self.assertFalse(IR._backup_survey_name(name), name)


if __name__ == "__main__":
    unittest.main()
