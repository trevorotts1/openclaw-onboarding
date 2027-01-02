#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: receipt events in wrapped webhook data
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: a throwaway database
# path gives the event door its events folder. Proves the intake event gate
# also reads an event wrapped in a known webhook container (customData, data),
# saves the unwrapped event, and never sends a wrapped event into survey logic.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_wrapped_event.py
# =============================================================================
"""The event gate reads wrapped webhook data too."""

import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_WEBHOOK = _SCRIPTS / "webhook"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


IH = _load("intake_handler", _WEBHOOK / "intake_handler.py")


class WrappedEventGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="intake-wrapped-event-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.db = os.path.join(self.tmp, "podcast-engine.db")
        self.events = os.path.join(self.tmp, "events")
        self.base = os.path.join(self.tmp, "base")
        self.env = mock.patch.dict(os.environ, {"PODCAST_DB_PATH": self.db})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.event = {
            "source": "podcast-event", "event_id": "wrapped_receipt_1",
            "event": "not_a_real_event", "at": "2027-01-02T01:00:00Z",
            "job_id": "job-1", "contact_id": "ct-1",
            "data": {"screen": "voice"},
        }

    def test_gate_reads_root_and_wrapped_containers(self):
        self.assertTrue(IH._is_event_body(self.event))
        self.assertTrue(IH._is_event_body({"customData": dict(self.event)}))
        self.assertTrue(IH._is_event_body({"data": {"customData": dict(self.event)}}))
        self.assertFalse(IH._is_event_body({"customData": {"mode": "Interview"}}))
        self.assertFalse(IH._is_event_body({"source": "podcast-event-other"}))

    def test_wrapped_event_never_enters_survey_logic(self):
        # No mode, style or answers: before the fix this became a survey
        # verdict (needs_input or tenant mismatch), never an event.
        verdict = IH.handle({"customData": dict(self.event),
                             "contact": {"id": "ct-1"}}, {"base": self.base})
        self.assertEqual(verdict.get("ack_http"), 200)
        self.assertEqual(verdict.get("event"), "not_a_real_event")
        self.assertEqual(verdict.get("status"), "unknown", verdict)
        saved = Path(self.events, "unknown", "wrapped_receipt_1.json")
        self.assertTrue(saved.is_file(), "the unwrapped event was saved and claimed")
        body = json.loads(saved.read_text(encoding="utf-8"))
        self.assertEqual(body["source"], "podcast-event")
        self.assertNotIn("customData", body)

    def test_wrapped_event_bad_shape_is_rejected_not_quarantined(self):
        bad = dict(self.event)
        bad.pop("event_id")
        verdict = IH.handle({"customData": bad}, {"base": self.base})
        self.assertEqual(verdict.get("status"), "rejected")
        self.assertEqual(verdict.get("invalid_field"), "event_id")


if __name__ == "__main__":
    unittest.main(verbosity=2)
