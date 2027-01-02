#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: QC revision resets old results (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# Going back to writing (in_qc -> writing) replaces the old script, quality and
# audio results and never reuses them: artifacts and receipts for steps 6-9 and
# 11 are cleared, the old writing model and audio outputs are cleared, and the
# frozen research, sizing and blueprint rows (steps 3-5) stay.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_qc_revision_reset.py
# =============================================================================
"""Deterministic tests for clearing old results on the in_qc -> writing return."""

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

OLD_STEPS = ("6", "7", "8", "9", "11")
KEPT_STEPS = ("3", "4", "5")


class QcRevisionResetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-qc-revision-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.payload = os.path.join(self.tmp, "payload.json")
        with open(self.payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview"}))
        self.env = dict(os.environ)
        self.env["PODCAST_DB_PATH"] = self.db
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _walk_to(self, target):
        created = self._ps("create", "--client-id", "c", "--location-id", "l",
                           "--contact-id", "ct", "--mode", "interview_style_podcast",
                           "--style", "vulnerable", "--payload-file", self.payload)
        self.assertEqual(created.returncode, 0, created.stderr)
        conn = sqlite3.connect(self.db)
        jid = conn.execute("SELECT job_id FROM podcast_jobs").fetchone()[0]
        conn.close()
        path = ["researching", "writing", "in_qc"]
        for st in path[:path.index(target) + 1]:
            r = self._ps("advance", "--job-id", jid, "--to", st)
            self.assertEqual(r.returncode, 0, r.stderr)
        return jid

    def _seed_results(self, jid):
        conn = sqlite3.connect(self.db)
        for step in KEPT_STEPS + OLD_STEPS:
            conn.execute(
                "INSERT INTO podcast_step_artifacts (job_id, step, kind, sha256, "
                "content_json, recorded_at) VALUES (?,?,?,?,?,?)",
                (jid, step, "kind-" + step, "sha-" + step, "{}",
                 "2027-01-01T00:00:00Z"),
            )
            conn.execute(
                "INSERT INTO podcast_step_receipts (job_id, step, action, state, "
                "idempotency_key, begun_at, completed_at) VALUES (?,?,?,?,?,?,?)",
                (jid, step, "action-" + step, "complete",
                 "podcast:%s:%s:action-%s" % (jid, step, step),
                 "2027-01-01T00:00:00Z", "2027-01-01T00:01:00Z"),
            )
        conn.execute(
            "UPDATE podcast_jobs SET writing_model = ?, mp3_media_url = ?, "
            "mp3_media_key = ? WHERE job_id = ?",
            ("model-router:old", "https://x/old.mp3", "mp3-key-old", jid),
        )
        conn.commit()
        conn.close()

    def _steps(self, table, jid):
        conn = sqlite3.connect(self.db)
        rows = conn.execute("SELECT step FROM %s WHERE job_id = ?" % table,
                            (jid,)).fetchall()
        conn.close()
        return sorted(row[0] for row in rows)

    def test_in_qc_to_writing_clears_old_script_quality_and_audio_results(self):
        jid = self._walk_to("in_qc")
        self._seed_results(jid)
        r = self._ps("advance", "--job-id", jid, "--to", "writing")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._steps("podcast_step_artifacts", jid),
                         sorted(KEPT_STEPS))
        self.assertEqual(self._steps("podcast_step_receipts", jid),
                         sorted(KEPT_STEPS))
        conn = sqlite3.connect(self.db)
        row = conn.execute(
            "SELECT status, attempt_count, writing_model, mp3_media_url, "
            "mp3_media_key FROM podcast_jobs WHERE job_id = ?", (jid,)).fetchone()
        conn.close()
        self.assertEqual(row[0], "writing")
        self.assertEqual(row[1], 1)
        self.assertIsNone(row[2])
        self.assertIsNone(row[3])
        self.assertIsNone(row[4])

    def test_forward_advance_keeps_results(self):
        jid = self._walk_to("writing")
        self._seed_results(jid)
        r = self._ps("advance", "--job-id", jid, "--to", "in_qc")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._steps("podcast_step_artifacts", jid),
                         sorted(KEPT_STEPS + OLD_STEPS))
        conn = sqlite3.connect(self.db)
        row = conn.execute(
            "SELECT writing_model, mp3_media_url FROM podcast_jobs WHERE job_id = ?",
            (jid,)).fetchone()
        conn.close()
        self.assertEqual(row[0], "model-router:old")
        self.assertEqual(row[1], "https://x/old.mp3")


if __name__ == "__main__":
    unittest.main()
