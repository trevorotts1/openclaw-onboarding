#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: client setup kit checks (audit fix 23)
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network, no live account, no client box: throwaway
# folders only. Covers the setup kit checks:
#   1. The sheet last name reaches the provisioner environment.
#
# Run:
#   python3 -m unittest 58-podcast-production-engine/scripts/tests/test_setup_podcast_client_checks.py
# =============================================================================
"""Deterministic tests for the client setup kit checks (audit fix 23)."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve()
_SCRIPTS = _HERE.parent.parent
_ENGINE = _SCRIPTS.parent


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SF = _load("setup_podcast_client", _SCRIPTS / "setup-podcast-client.py")


def _values(**overrides):
    values = {
        "client": {
            "slug": "unit-test-client",
            "email": "unit-test-client@example.invalid",
            "last_name": "Unitlast",
            "time_zone": "America/New_York",
            "box_slug": "unit-test-client",
            "location_id": "unit-test-location-0001",
        },
        "master": {
            "checked_version": "v1",
            "checked_snapshot_id": "IEmFFkIngiskcfJk9MH6",
        },
        "shows": [{
            "mode": "interview_style_podcast",
            "slug": "UNIT_TEST",
            "expected_channel": "unit-test-channel-01",
            "host_voice_reference": "unit-test-voice-ref",
        }],
        "products": {
            "duo": {"used": False, "podcast_guest_invite_hook_url": ""},
            "roundtable": {
                "used": False,
                "podcast_roundtable_invite_hook_url": "",
                "podcast_roundtable_reminder_hook_url": "",
            },
        },
        "public_routes": {
            "dashboard_url": "https://unit-test-dash.example.invalid",
            "hooks_url": "https://unit-test-hooks.example.invalid",
            "guest_base_url": "https://unit-test-guest.example.invalid",
        },
        "private_recording_folder": {
            "folder_reference": "unit-test-folder-ref",
            "account_reference": "unit-test-account-ref",
        },
        "models": {
            "writing": "openrouter/unit-test/writer",
            "judge": "openrouter/unit-test/judge",
        },
        "brand": {"legal_name": "Unit Test LLC", "help_phone": "+1 555 0100", "images": []},
        "sender": {"sender_name": "Unit Sender", "sign_off": "Unit Signoff"},
        "facebook": {
            "page": "unit-test-fb-page",
            "ad_account": "act_unit_test",
            "lead_form": "unit-test-lead-form",
            "audience": "unit-test-audience",
            "pixel": "unit-test-pixel",
        },
        "credential_references": [{"name": "unit", "reference": "unit-test-ref"}],
        "alarm": {"enrollment": "unit-test-enrollment"},
        "survey_links": {
            "no_old_links_inventory": {
                "verified": True,
                "verified_by": "unit test",
                "verified_at": "unit test time",
            },
            "pairs": [],
        },
    }
    values.update(overrides)
    return values


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="podcast-setup-checks-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = self.tmp.name
        self.receipts = os.path.join(self.dir, "receipts")
        os.makedirs(self.receipts)


def _matched_rows(values):
    rows = []
    for show in values["shows"]:
        rows.append({
            "email": values["client"]["email"].lower(),
            "last_name": values["client"]["last_name"],
            "podbean_channel_id": show["expected_channel"],
            "good_standing": "YES",
        })
    return rows


class ProvisionLastNameTests(_Case):
    """The sheet last name is in the provisioner environment."""

    def test_sheet_last_name_reaches_the_provisioner_environment(self):
        values = _values()
        ctx = {
            "values": values,
            "receipts": self.receipts,
            "provision_cmd": ["bash", "provision-podcast-client.sh", "unit-test-client"],
        }
        seen = {}

        def fake_run(cmd, timeout_seconds, env=None):
            seen["cmd"] = cmd
            seen["env"] = env
            return 0, "ok"

        with mock.patch.object(SF, "_roster_rows", side_effect=[
            SF.RosterError("roster read failed"), _matched_rows(values),
        ]), mock.patch.object(SF, "_run", side_effect=fake_run):
            status, _note = SF._run_provision(ctx)
        self.assertEqual(status, "OK")
        self.assertIsNotNone(seen.get("env"))
        self.assertEqual(seen["env"].get("PODCAST_CLIENT_LAST_NAME"), "Unitlast")


if __name__ == "__main__":
    unittest.main()
