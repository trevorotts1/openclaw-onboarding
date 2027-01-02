#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: delete_guest_samples.py retry tests
# -----------------------------------------------------------------------------
# Stdlib unittest only, offline: the real podcast_state.py and journey.py
# against a temp database. No Google Drive, no network, no home database.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_delete_guest_samples_retry.py
# =============================================================================
"""A delete that failed in one place is tried again and escalated even though
the source clip is already gone (F31 card step 4). A sample is finished only
when every place has its ok proof."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_STATE = _SCRIPTS / "podcast_state.py"
_TARGET = _SCRIPTS / "delete_guest_samples.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("delete_guest_samples", str(_TARGET))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DS = _load_module()


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class DeleteGuestSamplesRetryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="dg-sample-retry-")
        self.root = Path(self.tmp.name)
        self.db = self.root / "podcast-engine.db"
        self.env = dict(
            os.environ,
            PODCAST_DB_PATH=str(self.db),
            PODCAST_ENGINE_STATE_DIR=str(self.root / "engine-state"),
        )
        self._orig_delete_transcript = DS._delete_transcript
        self._saved_env = {k: os.environ.get(k)
                           for k in ("PODCAST_DB_PATH", "PODCAST_ENGINE_STATE_DIR")}
        os.environ["PODCAST_DB_PATH"] = str(self.db)
        os.environ["PODCAST_ENGINE_STATE_DIR"] = self.env["PODCAST_ENGINE_STATE_DIR"]
        self.assertEqual(self._state("init").returncode, 0)

    def tearDown(self):
        DS._delete_transcript = self._orig_delete_transcript
        for key, value in self._saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _state(self, *args):
        return subprocess.run(
            [sys.executable, str(_STATE), "--db-path", str(self.db), "--json"]
            + [str(a) for a in args],
            capture_output=True, text=True, env=self.env, check=False,
        )

    def _data(self, result):
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def _seed_sample(self, uploaded_at, transcript="fixture transcript"):
        payload = self.root / "payload.json"
        if not payload.exists():
            payload.write_text(
                json.dumps({"preset": "interview", "_test": True,
                            "show_name": "Fixture Show"}),
                encoding="utf-8",
            )
        if not hasattr(self, "_job_id"):
            self._job_id = self._data(self._state(
                "create", "--client-id", "fixture-client",
                "--location-id", "fixture-location", "--contact-id", "guest-one",
                "--mode", "interview_style_podcast", "--style", "provocative",
                "--payload-file", str(payload), "--show-name", "Fixture Show",
                "--product", "roundtable"))["job_id"]
            self._permission_id = self._data(self._state(
                "permission", "grant", "--job-id", self._job_id,
                "--client-id", "fixture-client", "--show-name", "Fixture Show",
                "--contact-id", "guest-one", "--wording-version", "v1",
                "--scope", "interview"))["permission_id"]
        sample = self._data(self._state(
            "sample", "add", "--permission-id", self._permission_id,
            "--contact-id", "guest-one", "--transcript", transcript,
            "--uploaded-at", _stamp(uploaded_at)))
        self._data(self._state(
            "speaker", "add", "--job-id", self._job_id, "--role", "guest",
            "--contact-id", "guest-one", "--display-name", "Guest One",
            "--sample-id", sample["sample_id"]))
        return sample

    def _set_deleted_proof(self, sample_id, proof, at):
        self._data(self._state(
            "sample", "set", "--sample-id", sample_id, "--state", "deleted",
            "--deleted-at", _stamp(at), "--delete-proof", json.dumps(proof)))

    def _read_sample(self, sample_id):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT * FROM podcast_voice_samples WHERE sample_id = ?",
                (sample_id,)).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def _case_rows(self, job_id, kind):
        conn = sqlite3.connect(str(self.db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM podcast_cases WHERE job_id = ? AND kind = ?",
                (job_id, kind)).fetchall()]
        finally:
            conn.close()

    def test_deleted_sample_with_failed_place_is_retried_until_every_place_has_proof(self):
        now_dt = DS._now_dt()
        sample = self._seed_sample(datetime(2020, 1, 1, tzinfo=timezone.utc))
        sid = sample["sample_id"]
        stamp = _iso(now_dt)
        # The state guest_sample_store.py delete leaves: the source clip is
        # gone and the row is already deleted, but the transcript clear failed.
        self._set_deleted_proof(sid, {
            "source_clip": {"ok": True, "at": stamp, "detail": "source clip deleted"},
            "transcript": {"ok": False, "at": stamp, "detail": "transcript clear failed"},
            "converted_clip": {"ok": True, "at": stamp, "detail": "none found"},
            "temp_upload": {"ok": True, "at": stamp, "detail": "none found"},
        }, now_dt)

        before = self._read_sample(sid)
        self.assertEqual(before["state"], "deleted")
        self.assertTrue(before["transcript"])

        result = subprocess.run(
            [sys.executable, str(_TARGET), "--due", "--db-path", str(self.db),
             "--state-dir", self.env["PODCAST_ENGINE_STATE_DIR"]],
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        out = json.loads(result.stdout)
        self.assertEqual([d["sample_id"] for d in out["deleted"]], [sid])
        self.assertIn("delete_incomplete", out["deleted"][0]["reasons"])
        self.assertEqual(out["failed"], [])
        self.assertEqual(out["escalated"], [])

        after = self._read_sample(sid)
        self.assertEqual(after["state"], "deleted")
        self.assertIsNone(after["transcript"])
        proof = json.loads(after["delete_proof"])
        for place in DS.PLACES:
            self.assertIs(proof[place]["ok"], True, place)
        self.assertIn(DS.COMPLETION_KEY, proof)
        self.assertTrue(after["deleted_at"])

        # The finished sample is skipped on the next run.
        again = subprocess.run(
            [sys.executable, str(_TARGET), "--due", "--db-path", str(self.db),
             "--state-dir", self.env["PODCAST_ENGINE_STATE_DIR"]],
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(again.returncode, 0, again.stderr or again.stdout)
        self.assertEqual(json.loads(again.stdout)["deleted"], [])
        self.assertEqual(json.loads(again.stdout)["escalated"], [])

    def test_deleted_sample_still_failing_is_escalated_before_its_deadline(self):
        now_dt = DS._now_dt()
        rules = DS._voice_rule_numbers()
        # expires_at lands one hour from now, inside the 2 hour escalation window.
        uploaded = now_dt + timedelta(hours=1) - timedelta(days=rules["unpublished_days"])
        sample = self._seed_sample(uploaded)
        sid = sample["sample_id"]
        stamp = _iso(now_dt)
        self._set_deleted_proof(sid, {
            "source_clip": {"ok": True, "at": stamp, "detail": "source clip deleted"},
            "transcript": {"ok": False, "at": stamp, "detail": "transcript clear failed"},
            "converted_clip": {"ok": True, "at": stamp, "detail": "none found"},
            "temp_upload": {"ok": True, "at": stamp, "detail": "none found"},
        }, now_dt)

        def forced_failure(_sample, when):
            return {"ok": False, "at": _iso(when), "detail": "forced failure"}

        DS._delete_transcript = forced_failure
        state = DS._load_state(str(self.db))
        out = DS._run_due(state, rules, str(self.db),
                          self.env["PODCAST_ENGINE_STATE_DIR"], now_dt)
        self.assertEqual([f["sample_id"] for f in out["failed"]], [sid])
        self.assertEqual(len(out["escalated"]), 1)
        escalation = out["escalated"][0]
        self.assertTrue(escalation["case_opened"])
        self.assertEqual(escalation["failed_places"], ["transcript"])

        cases = self._case_rows(self._job_id, "voice_delete_overdue")
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["state"], "open")
        self.assertEqual(cases[0]["owner"], "operator")
        evidence = json.loads(cases[0]["outcome"])
        self.assertIs(evidence["escalated"], True)

        # A second run reuses the open case instead of opening another one.
        state = DS._load_state(str(self.db))
        again = DS._run_due(state, rules, str(self.db),
                            self.env["PODCAST_ENGINE_STATE_DIR"], now_dt)
        self.assertEqual(len(again["escalated"]), 1)
        self.assertIs(again["escalated"][0]["case_created"], False)
        self.assertEqual(len(self._case_rows(self._job_id, "voice_delete_overdue")), 1)

    def test_future_publish_timestamp_does_not_start_the_keep_clock(self):
        now_dt = datetime.now(timezone.utc)
        sample = self._seed_sample(now_dt - timedelta(days=1))
        sid = sample["sample_id"]
        future = _iso(now_dt + timedelta(days=10))
        self._data(self._state(
            "output", "--job-id", self._job_id,
            "--field", "podbean_permalink",
            "--value", "https://example.podbean.com/e/fixture/"))
        self._data(self._state(
            "output", "--job-id", self._job_id,
            "--field", "publish_timestamp", "--value", future))
        state = DS._load_state(str(self.db))
        out = DS._first_pass(state, now_dt)
        self.assertEqual(out["updated"], [])
        self.assertIsNone(self._read_sample(sid)["first_published_at"])

    def test_live_publish_timestamp_starts_the_keep_clock(self):
        now_dt = datetime.now(timezone.utc)
        sample = self._seed_sample(now_dt - timedelta(days=1))
        sid = sample["sample_id"]
        published = now_dt - timedelta(hours=1)
        self._data(self._state(
            "output", "--job-id", self._job_id,
            "--field", "podbean_permalink",
            "--value", "https://example.podbean.com/e/fixture/"))
        self._data(self._state(
            "output", "--job-id", self._job_id,
            "--field", "publish_timestamp", "--value", _iso(published)))
        state = DS._load_state(str(self.db))
        out = DS._first_pass(state, now_dt)
        self.assertEqual([item["sample_id"] for item in out["updated"]], [sid])
        after = self._read_sample(sid)
        self.assertIsNotNone(after["first_published_at"])
        stored = DS._parse_ts(after["first_published_at"])
        self.assertEqual(stored.replace(microsecond=0),
                         published.replace(microsecond=0))

    def test_due_deletes_rendered_turns_with_its_own_proof(self):
        sample = self._seed_sample(datetime(2020, 1, 1, tzinfo=timezone.utc))
        sid = sample["sample_id"]
        state_dir = Path(self.env["PODCAST_ENGINE_STATE_DIR"])
        turns_dir = state_dir / "jobs" / self._job_id / "turns"
        turns_dir.mkdir(parents=True, exist_ok=True)
        turn = turns_dir / "turn-0001.wav"
        turn.write_bytes(b"RIFFfake-turns")
        result = subprocess.run(
            [sys.executable, str(_TARGET), "--due", "--db-path", str(self.db),
             "--state-dir", str(state_dir)],
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        after = self._read_sample(sid)
        proof = json.loads(after["delete_proof"])
        self.assertIs(proof["rendered_turns"]["ok"], True)
        self.assertIn("removed 1 rendered turn", proof["rendered_turns"]["detail"])
        self.assertFalse(turn.exists())

    def test_request_removes_temp_upload_folder_without_sample_row(self):
        payload = self.root / "payload-guest-two.json"
        payload.write_text(json.dumps({"preset": "interview", "show_name": "Fixture Show"}),
                           encoding="utf-8")
        job = self._data(self._state(
            "create", "--client-id", "fixture-client",
            "--location-id", "fixture-location", "--contact-id", "guest-two",
            "--mode", "interview_style_podcast", "--style", "provocative",
            "--payload-file", str(payload), "--show-name", "Fixture Show",
            "--product", "duo"))["job_id"]
        inv = self._data(self._state(
            "invitation", "create", "--job-id", job,
            "--contact-id", "guest-two"))["invitation_id"]
        tmp_dir = self.root / "guest-voice-tmp" / inv
        tmp_dir.mkdir(parents=True, exist_ok=True)
        (tmp_dir / "meta.json").write_text(
            json.dumps({"invitation_id": inv, "sha256": "abc"}), encoding="utf-8")
        (tmp_dir / "voice.webm").write_bytes(b"fake clip")
        result = subprocess.run(
            [sys.executable, str(_TARGET), "--request", "--contact-id", "guest-two",
             "--db-path", str(self.db),
             "--state-dir", self.env["PODCAST_ENGINE_STATE_DIR"]],
            capture_output=True, text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        out = json.loads(result.stdout)
        receipt = out["receipt"]
        self.assertFalse(tmp_dir.exists())
        self.assertEqual(len(receipt["temp_uploads"]), 1)
        self.assertIs(receipt["temp_uploads"][0]["ok"], True)
        self.assertIn("Removed 1 temporary upload folder", receipt["message"])


if __name__ == "__main__":
    unittest.main()
