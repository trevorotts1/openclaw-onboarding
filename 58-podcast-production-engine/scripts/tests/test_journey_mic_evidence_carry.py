#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: handoff 6 mic evidence carry (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: a throwaway file DB. Covers
# journey.py sweep preserving the mic-permission refusal keys recorded on
# handoff 6 (mic_permission_refused, refusals, count, screen, day, contact_id)
# in every branch that rewrites the handoff 6 row.
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_journey_mic_evidence_carry.py
# =============================================================================
"""Deterministic tests for handoff 6 mic refusal evidence surviving the sweep."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve()
_SCRIPT = _HERE.parent.parent / "journey.py"

def _load_module():
    spec = importlib.util.spec_from_file_location("journey", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

J = _load_module()

MIC_KEYS = ("mic_permission_refused", "refusals", "count", "screen", "day", "contact_id")

class JourneyMicEvidenceCarryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-journey-mic-")
        self.db = os.path.join(self.tmp.name, "podcast-engine.db")
        self.ledger = os.path.join(self.tmp.name, "intake-ledger")
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.ledger, exist_ok=True)
        os.makedirs(self.state, exist_ok=True)
        conn = J._connect(self.db)
        conn.execute(
            "CREATE TABLE podcast_jobs (job_id TEXT PRIMARY KEY, client_id TEXT, "
            "contact_id TEXT, submission_fingerprint TEXT, status TEXT, product TEXT, "
            "gate TEXT, cover_image_url TEXT, mp3_media_url TEXT, mp3_media_key TEXT, "
            "failed_step TEXT, attempt_count INTEGER, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE podcast_speakers (speaker_id TEXT, job_id TEXT, "
            "contact_id TEXT, speaker_index INTEGER, role TEXT, included INTEGER, "
            "answers_state TEXT, sample_state TEXT)"
        )
        conn.close()
        self.addCleanup(self.tmp.cleanup)

    def _job(self, job_id, status="producing_audio", mp3=None, failed_step=None):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_jobs (job_id, client_id, contact_id, "
            "submission_fingerprint, status, product, gate, cover_image_url, "
            "mp3_media_url, mp3_media_key, failed_step, attempt_count, created_at, "
            "updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (job_id, "cl1", "c1", "pd-" + job_id, status, "basic", "none",
             "https://example.invalid/cover.jpg", mp3, None,
             None if failed_step is None else str(failed_step),
             None if failed_step is None else 1,
             "2027-01-01T00:00:00Z", "2027-01-01T01:00:00Z"),
        )
        conn.close()

    def _passing_judge(self, job_id):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
            "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
            (job_id, "9", "judge", "x", json.dumps({"pass": True}),
             "2027-01-01T00:30:00Z"),
        )
        conn.close()

    def _waiting_guest(self, job_id):
        conn = J._connect(self.db)
        conn.execute(
            "INSERT INTO podcast_speakers (speaker_id, job_id, contact_id, "
            "speaker_index, role, included, answers_state, sample_state) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("spk_1", job_id, "guest-c1", 1, "guest", 1, "finished", "uploaded"),
        )
        conn.close()

    def _record_mic_refusal(self, job_id):
        refusals = [{"contact_id": "c1", "screen": "voice", "day": "2027-01-01"}]
        evidence = {
            "proof": "mic_permission_refused",
            "mic_permission_refused": True,
            "contact_id": "c1",
            "screen": "voice",
            "day": "2027-01-01",
            "count": 1,
            "refusals": refusals,
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "record", "--job-id", job_id,
                           "--handoff", "6", "--state", "waiting_on_person",
                           "--owner", "guest", "--evidence", json.dumps(evidence)])
        self.assertEqual(code, 0, buf.getvalue())

    def _sweep(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = J.main(["--db-path", self.db, "--ledger-dir", self.ledger,
                           "--state-dir", self.state, "sweep"])
        self.assertEqual(code, 0, buf.getvalue())

    def _handoff6(self, job_id):
        conn = J._connect(self.db)
        row = conn.execute(
            "SELECT state, evidence FROM podcast_journey WHERE job_id = ? AND handoff = 6",
            (job_id,),
        ).fetchone()
        conn.close()
        return dict(row)

    def _assert_mic_keys_kept(self, evidence):
        self.assertIs(evidence.get("mic_permission_refused"), True)
        self.assertEqual(evidence.get("count"), 1)
        self.assertEqual(evidence.get("screen"), "voice")
        self.assertEqual(evidence.get("day"), "2027-01-01")
        self.assertEqual(evidence.get("contact_id"), "c1")
        self.assertEqual(evidence.get("refusals"),
                         [{"contact_id": "c1", "screen": "voice", "day": "2027-01-01"}])

    def test_ok_audio_output_branch_keeps_mic_keys(self):
        self._job("job-ok", mp3="https://example.invalid/audio.mp3")
        self._passing_judge("job-ok")
        self._record_mic_refusal("job-ok")
        self._sweep()
        ev = json.loads(self._handoff6("job-ok")["evidence"])
        self.assertEqual(ev["proof"], "audio_output")
        self._assert_mic_keys_kept(ev)

    def test_in_progress_branch_keeps_mic_keys(self):
        self._job("job-prog")
        self._record_mic_refusal("job-prog")
        self._sweep()
        row = self._handoff6("job-prog")
        ev = json.loads(row["evidence"])
        self.assertIn(row["state"], ("unknown", "late"))
        self.assertEqual(ev["proof"], "in_progress")
        self._assert_mic_keys_kept(ev)

    def test_guest_pending_branch_keeps_mic_keys(self):
        self._job("job-guest")
        self._passing_judge("job-guest")
        self._waiting_guest("job-guest")
        self._record_mic_refusal("job-guest")
        self._sweep()
        row = self._handoff6("job-guest")
        ev = json.loads(row["evidence"])
        self.assertEqual(row["state"], "waiting_on_person")
        self.assertEqual(ev["proof"], "guest_pending")
        self._assert_mic_keys_kept(ev)

    def test_failed_branch_keeps_mic_keys(self):
        self._job("job-fail", status="failed", failed_step=11)
        self._record_mic_refusal("job-fail")
        self._sweep()
        row = self._handoff6("job-fail")
        ev = json.loads(row["evidence"])
        self.assertEqual(row["state"], "failed")
        self.assertEqual(ev["proof"], "job_failed")
        self._assert_mic_keys_kept(ev)

    def test_sweep_without_recorded_refusal_adds_no_mic_keys(self):
        self._job("job-clean", mp3="https://example.invalid/audio.mp3")
        self._passing_judge("job-clean")
        self._sweep()
        ev = json.loads(self._handoff6("job-clean")["evidence"])
        self.assertEqual(ev["proof"], "audio_output")
        for key in MIC_KEYS:
            self.assertNotIn(key, ev)


if __name__ == "__main__":
    unittest.main()
