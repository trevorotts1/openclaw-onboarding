#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: a job that could not be started
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network and no live database: throwaway ledger and
# job database under a temp directory and a fake gateway transport. Proves
# that a trigger-flow job whose managed flow could not be created is reported
# with status flow_create_failed and advance false, never as accepted.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_intake_flow_create_failed.py
# =============================================================================
"""flow_create_failed is never reported as accepted."""

import importlib.util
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
FC = _load("flow_client", _WEBHOOK / "flow_client.py")

LOC = "LOC0000000000000000abcd"
ROUTE = "podcast-intake-fixture"


class FlowCreateFailedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="intake-flow-create-failed-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.env = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": os.path.join(self.tmp, "podcast-engine.db"),
            "PODCAST_LEDGER_DIR": os.path.join(self.tmp, "intake-ledger"),
            "PODCAST_JOBINDEX_DIR": os.path.join(self.tmp, "job-index"),
            IH.ENV_LOCATION: LOC,
            IH.ENV_ROUTE: ROUTE,
            IH.ENV_CONTROLLER: "webhooks/" + ROUTE,
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _payload(self):
        return {"data": {
            "mode": "Interview Style Podcast",
            "style": "Counter Intuitive (challenge the obvious)",
            "contactId": "CNTflowfailed000001", "locationId": LOC,
            "podcastId": "pb-77", "firstName": "Dana", "show_name": "Quiet Edge",
            "host_name": "Dana", "q1": "Silence is the strategy.",
            "podcast_interview_smiq": "I disclose the AI assist up front.",
        }}

    def test_failed_flow_create_is_not_accepted(self):
        transport_calls = []

        def failing_transport(action):
            transport_calls.append(action.get("action"))
            return 500, {"ok": False, "error": "gateway refused"}

        client = FC.FlowClient(route_id=ROUTE, transport=failing_transport,
                               sleep=lambda _s: None)
        config = {"expected_location_id": LOC, "route_id": ROUTE,
                  "controller_id": "webhooks/" + ROUTE,
                  "session_key": "podcast:intake:fixture",
                  "base": self.tmp, "mode": "trigger-flow", "flow_id": None}
        verdict = IH.handle(self._payload(), config, client=client)
        self.assertEqual(transport_calls, ["create_flow"])
        self.assertEqual(verdict["status"], "flow_create_failed", verdict)
        self.assertIs(verdict.get("advance"), False)
        self.assertEqual(verdict["operator_alert"]["condition"], "flow_create_failed")
        safe = IH._safe_verdict(verdict)
        self.assertEqual(safe["status"], "flow_create_failed")
        self.assertIs(safe["advance"], False)


if __name__ == "__main__":
    unittest.main(verbosity=2)
