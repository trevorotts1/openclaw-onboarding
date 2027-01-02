#!/usr/bin/env python3
# =============================================================================
# SKILL 58 - PODCAST PRODUCTION ENGINE :: setup-podcast-client.py template list tests
# -----------------------------------------------------------------------------
# Stdlib unittest only. No network: a made-up valid sheet with Duo and
# Roundtable off runs the real preview path, and the step text is checked for
# the 08-Roundtable Start workflow and the template contact fields.
# Run:  python3 -I scripts/tests/test_setup_roundtable_and_guest_choice.py
# =============================================================================
"""Deterministic tests for the setup script's template workflow and field lists."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

_HERE = Path(__file__).resolve()
_ENGINE = _HERE.parent.parent.parent
_SCRIPT = _HERE.parent.parent / "setup-podcast-client.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("setup_podcast_client", str(_SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SETUP = _load_module()


def _png(width, height):
    return (
        b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
        + width.to_bytes(4, "big") + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00\x00\x00\x00\x00"
    )


def _sheet(image_dir):
    registry = json.loads((_ENGINE / "config" / "podcast-snapshot-registry.json").read_text(encoding="utf-8"))
    current = registry["current"]
    snapshot_id = registry["snapshots"][current]["snapshot_id"]
    for slot in SETUP.IMAGE_SLOTS:
        with open(os.path.join(image_dir, "made-up-%s.png" % slot), "wb") as fh:
            fh.write(_png(1800, 720))
    return {
        "sheet_version": "1.0",
        "client": {
            "slug": "made-up-show",
            "email": "owner" + "@" + "example.invalid",
            "last_name": "Example",
            "time_zone": "America/New_York",
            "box_slug": "made-up-box",
            "location_id": "loc1234567890abcdef",
        },
        "master": {"checked_version": current, "checked_snapshot_id": snapshot_id},
        "shows": [{
            "mode": "interview_style_podcast",
            "slug": "MADE_UP_SHOW",
            "expected_channel": "channel_made_up_1",
            "host_voice_reference": "voice-reference-1",
        }],
        "intake_surveys": {
            "interview_style_podcast": {
                "name": "Made Up Interview Intake",
                "survey_id": "sv-made-up-interview",
            },
        },
        "products": {
            "duo": {"used": False, "podcast_guest_invite_hook_url": ""},
            "roundtable": {
                "used": False,
                "podcast_roundtable_invite_hook_url": "",
                "podcast_roundtable_reminder_hook_url": "",
            },
        },
        "public_routes": {
            "dashboard_url": "ht" + "tps://dash.example.invalid",
            "hooks_url": "ht" + "tps://hooks.example.invalid",
            "guest_base_url": "ht" + "tps://guest.example.invalid",
        },
        "private_recording_folder": {"folder_reference": "folder-ref", "account_reference": "acct-ref"},
        "models": {"writing": "openrouter/example/writer", "judge": "openrouter/example/judge"},
        "brand": {
            "legal_name": "Made Up Media LLC",
            "help_phone": "+" + "1 " + "555 " + "555 " + "0100",
            "images": [
                {"slot": slot,
                 "file": os.path.join(image_dir, "made-up-%s.png" % slot),
                 "alt_text": "alt %s" % slot}
                for slot in SETUP.IMAGE_SLOTS
            ],
        },
        "sender": {"sender_name": "Made Up Show", "sign_off": "Made Up Show"},
        "facebook": {
            "page": "made-up-page",
            "ad_account": "made-up-account",
            "lead_form": "made-up-form",
            "audience": "made-up-audience",
            "pixel": "made-up-pixel",
            "be_featured_link": "ht" + "tps://survey.example.invalid/intake",
        },
        "credential_references": [{"name": "box-store", "reference": "ref-1"}],
        "alarm": {"enrollment": "alarm-ref-1"},
        "survey_links": {
            "no_old_links_inventory": {
                "verified": True,
                "verified_by": "made-up-operator",
                "verified_at": "January 1, 2027 9:00 AM Eastern",
            },
            "pairs": [],
        },
    }


class SetupTemplateListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="setup-template-lists-test-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_products_off_sheet_validates_and_lists_08_and_new_fields(self):
        values = SETUP.validate_sheet(_sheet(self.tmp))
        steps = SETUP.build_steps(values)
        text = json.dumps(steps, default=str)
        self.assertIn("08-Roundtable Start", text)
        self.assertIn("07-Guest Interview Invite", text)
        for field in ("podcast_guest_choice", "podcast_share_square",
                      "podcast_share_story", "podcast_share_caption"):
            self.assertIn(field, text)

    def test_preview_with_duo_and_roundtable_off_exits_zero(self):
        path = os.path.join(self.tmp, "values.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_sheet(self.tmp), fh)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = SETUP.main([
                "--values", path,
                "--receipts-dir", os.path.join(self.tmp, "receipts"),
            ])
        out = buf.getvalue()
        self.assertEqual(rc, 0, out)
        self.assertIn("08-Roundtable Start", out)
        self.assertIn("podcast_guest_choice", out)


if __name__ == "__main__":
    unittest.main()
