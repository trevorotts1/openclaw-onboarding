#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: lost-survey check capability record
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live DB. The lost-survey check reads
# surveys through Skill 44's public adapter, which admits a read only for a
# tenant-bound capability record. The client setup kit writes that box record
# beside the job database; intake_reconcile must resolve the same file so the
# check can run on a client instead of reporting unknown.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_reconcile_capability_record.py
# =============================================================================
"""The lost-survey check reads the box capability record the setup kit writes."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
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


IR = _load("intake_reconcile", _SCRIPTS / "intake_reconcile.py")

LOCATION = "unit-test-location-0001"
OPS = ("surveys.list", "surveys.submissions.list")


class CapabilityRecordPathTests(unittest.TestCase):
    """The box record beside the job database is found; explicit config wins."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-intake-cap-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.db = os.path.join(self.dir, "podcast-engine.db")
        self.box = os.path.join(self.dir, "ghl-public-capabilities.json")

    def _env(self, **extra):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("GHL_PUBLIC_CAPABILITIES_FILE", None)
        os.environ["PODCAST_DB_PATH"] = self.db
        for key, value in extra.items():
            os.environ[key] = value

    def test_box_record_beside_the_database_is_used_when_present(self):
        self._env()
        self.assertIsNone(IR._capability_record_path())
        Path(self.box).write_text("{}", encoding="utf-8")
        self.assertEqual(IR._capability_record_path(), self.box)

    def test_explicit_capabilities_file_wins(self):
        explicit = os.path.join(self.dir, "explicit.json")
        Path(self.box).write_text("{}", encoding="utf-8")
        self._env(GHL_PUBLIC_CAPABILITIES_FILE=explicit)
        self.assertEqual(IR._capability_record_path(), explicit)

    def test_box_record_at_the_resolved_path_admits_both_survey_reads(self):
        self._env()
        record = {
            "record_version": 1,
            "tenant": LOCATION,
            "capabilities": {
                op: {
                    "contract_verified": True,
                    "adapter_built": True,
                    "offline_tests_passed": True,
                    "read_verified": True,
                    "canary_verified": False,
                    "enabled": True,
                    "activation": "VERIFIED",
                    "provisional": False,
                }
                for op in OPS
            },
        }
        Path(self.box).write_text(json.dumps(record), encoding="utf-8")
        root = IR._public_engine_root()
        self.assertIsNotNone(root)
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from cli_anything.gohighlevel.public.capability import load_capability_record

        gate = load_capability_record(tenant=LOCATION, path=IR._capability_record_path())
        for op in OPS:
            self.assertTrue(gate.get(op).enabled, op)
        other = load_capability_record(
            tenant="unit-test-other-tenant-02", path=IR._capability_record_path()
        )
        self.assertFalse(other.get("surveys.list").enabled)


if __name__ == "__main__":
    unittest.main()
