#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: artifact replacement (audit fix 25)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB: throwaway file DBs with the
# real shipped schema, driven through the real CLI.
#
# A new version of a recorded artifact replaces the old one with its history
# kept: the row moves to the new content and revision + 1, while every
# superseded version stays in podcast_step_artifact_history.
#
# Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_podcast_state_artifact_supersede.py
# =============================================================================
"""Deterministic tests for superseding an artifact version with history kept."""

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


class ArtifactSupersedeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="podcast-artifact-supersede-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "state.db")
        self.env = dict(os.environ)
        self.env["PODCAST_DB_PATH"] = self.db
        conn = sqlite3.connect(self.db)
        conn.executescript(PS.SCHEMA)
        conn.commit()
        conn.close()
        payload = os.path.join(self.tmp, "payload.json")
        with open(payload, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"preset": "interview"}))
        created = self._ps("create", "--client-id", "c", "--location-id", "l",
                           "--contact-id", "ct", "--mode", "interview_style_podcast",
                           "--style", "vulnerable", "--payload-file", payload)
        self.assertEqual(created.returncode, 0, created.stderr)
        conn = sqlite3.connect(self.db)
        self.jid = conn.execute("SELECT job_id FROM podcast_jobs").fetchone()[0]
        conn.close()

    def _ps(self, *args):
        return subprocess.run([sys.executable, str(_SCRIPT), "--json", *args],
                              capture_output=True, text=True, timeout=60,
                              env=self.env)

    def _record(self, step, kind, body, name):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(body))
        r = self._ps("artifact", "--job-id", self.jid, "--step", step,
                     "--kind", kind, "--file", path)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def _rows(self, sql):
        conn = sqlite3.connect(self.db)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, (self.jid,)).fetchall()
        conn.close()
        return [dict(row) for row in rows]

    def test_new_version_replaces_old_one_with_history_kept(self):
        first = self._record("6", "draft", {"text": "draft one"}, "v1.json")
        self.assertEqual(first["disposition"], "recorded")
        self.assertEqual(first["revision"], 1)
        same = self._record("6", "draft", {"text": "draft one"}, "v1b.json")
        self.assertEqual(same["disposition"], "already_recorded")
        self.assertEqual(same["revision"], 1)
        second = self._record("6", "draft", {"text": "draft two"}, "v2.json")
        self.assertEqual(second["disposition"], "superseded")
        self.assertEqual(second["revision"], 2)
        self.assertNotEqual(second["sha256"], first["sha256"])
        self.assertEqual(second["previous_sha256"], first["sha256"])
        current = self._rows(
            "SELECT sha256, content_json, revision FROM podcast_step_artifacts "
            "WHERE job_id = ? AND step = '6' AND kind = 'draft'")
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["revision"], 2)
        self.assertEqual(current[0]["sha256"], second["sha256"])
        self.assertEqual(json.loads(current[0]["content_json"]),
                         {"text": "draft two"})
        history = self._rows(
            "SELECT revision, sha256, content_json FROM podcast_step_artifact_history "
            "WHERE job_id = ? AND step = '6' AND kind = 'draft' ORDER BY revision")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["revision"], 1)
        self.assertEqual(history[0]["sha256"], first["sha256"])
        self.assertEqual(json.loads(history[0]["content_json"]),
                         {"text": "draft one"})
        third = self._record("6", "draft", {"text": "draft three"}, "v3.json")
        self.assertEqual(third["revision"], 3)
        history = self._rows(
            "SELECT revision FROM podcast_step_artifact_history "
            "WHERE job_id = ? AND step = '6' AND kind = 'draft' ORDER BY revision")
        self.assertEqual([row["revision"] for row in history], [1, 2])

    def test_old_artifacts_table_gains_the_revision_column(self):
        db = os.path.join(self.tmp, "old.db")
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE podcast_step_artifacts (job_id TEXT, step TEXT, kind TEXT, "
            "sha256 TEXT, content_json TEXT, recorded_at TEXT NOT NULL "
            "DEFAULT (datetime('now')), PRIMARY KEY (job_id, step, kind))")
        conn.commit()
        conn.close()
        migrated = PS.connect(db)
        try:
            cols = [r["name"] for r in migrated.execute(
                "PRAGMA table_info(podcast_step_artifacts)").fetchall()]
            self.assertIn("revision", cols)
            tables = [r["name"] for r in migrated.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()]
            self.assertIn("podcast_step_artifact_history", tables)
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()
