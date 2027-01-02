#!/usr/bin/env python3
"""
test_rollout_record_versions.py -- hermetic tests for the engine, onboarding,
Command Center version fields and cc_update in rollout_record.py. Stdlib
unittest only; no network, no real box files.

Run:  python3 -m unittest 58-podcast-production-engine/scripts/tests/test_rollout_record_versions.py
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
sys.path.insert(0, str(PARENT))
import rollout_record  # noqa: E402


class RolloutVersionsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._orig_skills = rollout_record._skills_dirs
        self._orig_cc_dirs = rollout_record._cc_app_dirs

    def tearDown(self):
        rollout_record._skills_dirs = self._orig_skills
        rollout_record._cc_app_dirs = self._orig_cc_dirs
        self._tmp.cleanup()

    def test_engine_version_reads_skill_version_file(self):
        self.assertRegex(rollout_record._engine_version(), r"^v\d+\.\d+\.\d+$")

    def test_onboarding_version_reads_release_stamp(self):
        skills = self.root / "skills"
        skills.mkdir()
        (skills / ".onboarding-version").write_text("v28.0.28\n", encoding="utf-8")
        rollout_record._skills_dirs = lambda: [str(skills)]
        self.assertEqual(rollout_record._onboarding_version(), "v28.0.28")

    def test_cc_version_prefers_version_file_then_package_json(self):
        cc_dir = self.root / "command-center"
        cc_dir.mkdir()
        (cc_dir / "package.json").write_text(json.dumps({
            "name": "mission-control", "version": "8.0.111"}), encoding="utf-8")
        rollout_record._cc_app_dirs = lambda: [str(cc_dir)]
        self.assertEqual(rollout_record._cc_version(), "v8.0.111")
        (cc_dir / "version").write_text("v8.0.109\n", encoding="utf-8")
        self.assertEqual(rollout_record._cc_version(), "v8.0.109")

    def test_cc_version_ignores_unrelated_checkout(self):
        other = self.root / "other-app"
        other.mkdir()
        (other / "package.json").write_text(json.dumps({
            "name": "unrelated", "version": "9.9.9"}), encoding="utf-8")
        (other / "version").write_text("v1.0.0\n", encoding="utf-8")
        rollout_record._cc_app_dirs = lambda: [str(other)]
        self.assertEqual(rollout_record._cc_version(), "")

    def test_cc_update_reads_last_run_record(self):
        skills = self.root / "skills"
        skills.mkdir()
        (skills / ".onboarding-last-run.json").write_text(json.dumps({
            "state": "finished",
            "exit_code": 2,
            "finished_at": "2027-01-01T05:00:00Z",
            "steps": {"command-center": "failed"},
        }), encoding="utf-8")
        rollout_record._skills_dirs = lambda: [str(skills)]
        self.assertEqual(rollout_record._cc_update(), {
            "state": "failed",
            "exit_code": 2,
            "finished_at": "2027-01-01T05:00:00Z",
        })

    def test_cc_update_empty_without_run_record(self):
        skills = self.root / "empty-skills"
        skills.mkdir()
        rollout_record._skills_dirs = lambda: [str(skills)]
        self.assertEqual(rollout_record._cc_update(), {
            "state": "", "exit_code": None, "finished_at": "",
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
