#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: lost-survey check reads setup surveys
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB. The client setup kit writes
# intake-surveys.json beside the job database; intake_reconcile must look only
# at the surveys named there, pair each submission only with a job of its own
# show, and never let one submission use up another submission's job.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_reconcile_setup_surveys.py
# =============================================================================
"""The lost-survey check reads the setup surveys and pairs each with its show."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import os
import sqlite3
import tempfile
import time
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
T0 = dt.datetime(2027, 1, 1, 8, 0, tzinfo=dt.timezone.utc)

PERSONAL = "personal_podcast_style"
INTERVIEW = "interview_style_podcast"
SURVEYS = [
    {"mode": PERSONAL, "show_slug": "PERS", "name": "Personal Intake", "survey_id": "sv-p"},
    {"mode": INTERVIEW, "show_slug": "INT", "name": "Interview Intake", "survey_id": "sv-i"},
]


def _sub_row(submission_id, contact_id, survey_id=None, name=None, at="2027-01-01T10:00:00Z"):
    row = {
        "id": submission_id,
        "contactId": contact_id,
        "submittedAt": at,
        "completed": True,
    }
    if survey_id:
        row["surveyId"] = survey_id
    if name:
        row["surveyName"] = name
    return row


def _sub(index, mode, at, contact="contact-1", key=None):
    return {
        "key": key or "key-%d" % index,
        "contact_id": contact,
        "survey_id": "sv-%s" % mode,
        "survey_name": "survey",
        "submission_id": "sub%d" % index,
        "invitation_id": "",
        "mode": mode,
        "time": at,
        "refs": set(),
    }


def _job(index, at, mode=PERSONAL, contact="contact-1"):
    return {
        "job_id": "job-%d" % index,
        "contact_id": contact,
        "created_at": at,
        "location_id": "unit-test-location-0001",
        "invitation_id": "",
        "submission_fingerprint": "",
        "mode": mode,
        "show_name": "",
    }


def _old_case_shape(case_id, survey_id, survey_name, refs=None):
    """An open case exactly as the pre-fix _make_case wrote it: no mode key."""
    return {
        "case_id": case_id,
        "kind": "missing",
        "contact_id": "contact-1",
        "survey_id": survey_id,
        "survey_name": survey_name,
        "submission_id": None,
        "invitation_id": None,
        "submitted_at": "2027-01-01T08:00:00Z",
        "refs": list(refs or []),
        "first_seen_at": "2027-01-01T08:05:00Z",
        "last_seen_at": "2027-01-01T09:00:00Z",
        "observed_job_ids": [],
    }


def _stored_job(job_id, at, mode, invitation_id=""):
    return {
        "job_id": job_id,
        "contact_id": "contact-1",
        "created_at": IR._fmt(at),
        "invitation_id": invitation_id,
        "mode": mode,
    }


class SetupSurveySelectionTests(unittest.TestCase):
    """Only the surveys named in the client setup are selected, bound to their show."""

    def test_setup_surveys_replace_the_hardcoded_prefix(self):
        rows = [
            _sub_row("sub-1", "contact-1", survey_id="sv-i",
                     name="Interview Intake (renamed in the builder)"),
            _sub_row("sub-2", "contact-2", survey_id="sv-p"),
            _sub_row("sub-3", "contact-3", survey_id="sv-other", name="ZHC Podcast Intake - old"),
        ]
        with mock.patch.object(
            IR, "_fetch_rows", side_effect=AssertionError("survey list read not needed")
        ):
            selected, why = IR._select_submissions(
                None, rows, WINDOW_START, NOW, NOW_S, surveys=SURVEYS
            )
        self.assertEqual(why, "")
        modes = {item["submission_id"]: item["mode"] for item in selected}
        self.assertEqual(modes, {"sub-1": INTERVIEW, "sub-2": PERSONAL})

    def test_name_matches_case_insensitively_when_id_is_absent(self):
        rows = [
            _sub_row("sub-1", "contact-1", name="  personal intake  "),
            _sub_row("sub-2", "contact-2", name="Some Other Survey"),
        ]
        selected, why = IR._select_submissions(
            None, rows, WINDOW_START, NOW, NOW_S, surveys=SURVEYS
        )
        self.assertEqual(why, "")
        self.assertEqual([item["submission_id"] for item in selected], ["sub-1"])
        self.assertEqual(selected[0]["mode"], PERSONAL)


class ShowAndJobPairingTests(unittest.TestCase):
    """Submissions pair only with their own show and never use another's job."""

    def test_job_of_the_other_show_is_never_paired(self):
        sub = _sub(0, PERSONAL, T0)
        jobs = IR._prepare_jobs([_job(0, T0 + dt.timedelta(hours=2), mode=INTERVIEW)])
        matched, missing, ambiguous, _used = IR._match_subs([sub], jobs)
        self.assertEqual(matched, [])
        self.assertEqual(ambiguous, [])
        self.assertEqual([item["submission_id"] for item in missing], ["sub0"])

    def test_each_show_pairs_with_its_own_job(self):
        sub_p = _sub(0, PERSONAL, T0, key="kp")
        sub_i = _sub(1, INTERVIEW, T0 + dt.timedelta(minutes=30), key="ki")
        jobs = IR._prepare_jobs([
            _job(0, T0 + dt.timedelta(hours=1), mode=PERSONAL),
            _job(1, T0 + dt.timedelta(hours=1, minutes=15), mode=INTERVIEW),
        ])
        matched, missing, ambiguous, _used = IR._match_subs([sub_p, sub_i], jobs)
        self.assertEqual(missing, [])
        self.assertEqual(ambiguous, [])
        self.assertEqual({index: job["_jid"] for index, job in matched}, {0: "job-0", 1: "job-1"})

    def test_one_submission_and_one_job_still_pair(self):
        sub = _sub(0, PERSONAL, T0)
        jobs = IR._prepare_jobs([_job(0, T0 + dt.timedelta(hours=2), mode=PERSONAL)])
        matched, missing, ambiguous, _used = IR._match_subs([sub], jobs)
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0][1]["_jid"], "job-0")
        self.assertEqual(missing, [])
        self.assertEqual(ambiguous, [])

    def test_lost_earlier_submission_never_takes_the_next_submissions_job(self):
        sub_lost = _sub(0, PERSONAL, T0, key="ka")
        sub_real = _sub(1, PERSONAL, T0 + dt.timedelta(hours=2), key="kb")
        jobs = IR._prepare_jobs([
            _job(0, T0 + dt.timedelta(hours=2, minutes=30), mode=PERSONAL),
        ])
        matched, missing, ambiguous, _used = IR._match_subs([sub_lost, sub_real], jobs)
        self.assertEqual(matched, [])
        self.assertEqual(missing, [])
        self.assertEqual({item["submission_id"] for item in ambiguous}, {"sub0", "sub1"})


class IntakeSurveyRecordTests(unittest.TestCase):
    """The setup record is required and read fail closed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-intake-surveys-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.record_path = os.path.join(self.dir, "intake-surveys.json")

    def test_missing_record_is_named(self):
        entries, why = IR._load_intake_surveys(self.record_path)
        self.assertIsNone(entries)
        self.assertIn("intake surveys", why)

    def test_malformed_record_is_an_error(self):
        Path(self.record_path).write_text(
            json.dumps({"surveys": [{"mode": PERSONAL, "name": "x"}]}), encoding="utf-8"
        )
        entries, why = IR._load_intake_surveys(self.record_path)
        self.assertIsNone(entries)
        self.assertIn("malformed", why)

    def test_valid_record_loads_each_show(self):
        Path(self.record_path).write_text(
            json.dumps({"record_version": 1, "surveys": SURVEYS}), encoding="utf-8"
        )
        entries, why = IR._load_intake_surveys(self.record_path)
        self.assertEqual(why, "")
        self.assertEqual(
            [(e["mode"], e["survey_id"], e["name"]) for e in entries],
            [(PERSONAL, "sv-p", "Personal Intake"), (INTERVIEW, "sv-i", "Interview Intake")],
        )

    def test_run_reports_unknown_when_setup_surveys_are_not_recorded(self):
        db_path = os.path.join(self.dir, "podcast-engine.db")
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT, contact_id TEXT, "
            "created_at TEXT, location_id TEXT, mode TEXT, show_name TEXT)"
        )
        conn.commit()
        conn.close()
        args = argparse.Namespace(days=3, stale_after_minutes=1560)
        with mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": db_path,
            "PODCAST_CLIENT_LOCATION_ID": "unit-test-location-0001",
        }):
            result, cases = IR._run(
                args, db_path, NOW, NOW_S, {},
                os.path.join(self.dir, "intake-open-cases.json"),
                time.monotonic() + 90,
            )
        self.assertIsNone(cases)
        self.assertFalse(result["checked"])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["coverage"], "partial")
        self.assertIn("intake surveys", result["reason"])


class PrefixedOpenCaseTests(unittest.TestCase):
    """Open cases saved before show binding close only on their own show or an exact reference."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-intake-old-cases-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db_path = os.path.join(self.dir, "podcast-engine.db")
        self.cases_path = os.path.join(self.dir, "intake-open-cases.json")
        Path(os.path.join(self.dir, "intake-surveys.json")).write_text(
            json.dumps({"record_version": 1, "surveys": SURVEYS}), encoding="utf-8"
        )

    def _kept_case_ids(self, jobs, cases):
        Path(self.cases_path).write_text(json.dumps(cases), encoding="utf-8")
        conn = sqlite3.connect(self.db_path)
        conn.execute("DROP TABLE IF EXISTS podcast_jobs")
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT, contact_id TEXT, "
            "created_at TEXT, location_id TEXT, invitation_id TEXT, mode TEXT, show_name TEXT)"
        )
        for job in jobs:
            conn.execute(
                "INSERT INTO podcast_jobs VALUES (?, ?, ?, ?, ?, ?, ?)",
                (job["job_id"], job["contact_id"], job["created_at"],
                 "unit-test-location-0001", job["invitation_id"], job["mode"], ""),
            )
        conn.commit()
        conn.close()
        args = argparse.Namespace(days=3, stale_after_minutes=1560)
        with mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": self.db_path,
            "PODCAST_CLIENT_LOCATION_ID": "unit-test-location-0001",
            "PODCAST_JOBINDEX_DIR": os.path.join(self.dir, "job-index"),
        }), mock.patch.object(IR, "_make_ctx", return_value=(object(), "")), \
                mock.patch.object(IR, "_fetch_rows", return_value=([], "")):
            _result, kept = IR._run(
                args, self.db_path, NOW, NOW_S, {}, self.cases_path,
                time.monotonic() + 90,
            )
        return [case.get("case_id") for case in kept]

    def test_prefixed_case_by_survey_id_never_closes_on_other_show_job(self):
        cases = [_old_case_shape("old-1", "sv-p", "Personal Intake")]
        jobs = [_stored_job("job-1", T0 + dt.timedelta(minutes=30), INTERVIEW)]
        self.assertEqual(self._kept_case_ids(jobs, cases), ["old-1"])

    def test_prefixed_case_by_survey_name_never_closes_on_other_show_job(self):
        cases = [_old_case_shape("old-2", None, "Personal Intake")]
        jobs = [_stored_job("job-2", T0 + dt.timedelta(minutes=30), INTERVIEW)]
        self.assertEqual(self._kept_case_ids(jobs, cases), ["old-2"])

    def test_prefixed_case_with_unrecorded_survey_never_closes_on_time_alone(self):
        cases = [_old_case_shape("old-3", "sv-gone", "Retired Intake")]
        jobs = [_stored_job("job-3", T0 + dt.timedelta(minutes=30), PERSONAL)]
        self.assertEqual(self._kept_case_ids(jobs, cases), ["old-3"])

    def test_prefixed_case_with_unrecorded_survey_closes_on_exact_reference(self):
        cases = [_old_case_shape("old-4", "sv-gone", "Retired Intake", refs=["inv-77"])]
        jobs = [_stored_job("job-4", T0 + dt.timedelta(minutes=30), PERSONAL,
                            invitation_id="inv-77")]
        self.assertEqual(self._kept_case_ids(jobs, cases), [])

    def test_prefixed_case_closes_on_its_own_show_job(self):
        cases = [_old_case_shape("old-5", "sv-p", "Personal Intake")]
        jobs = [_stored_job("job-5", T0 + dt.timedelta(minutes=30), PERSONAL)]
        self.assertEqual(self._kept_case_ids(jobs, cases), [])


if __name__ == "__main__":
    unittest.main()
