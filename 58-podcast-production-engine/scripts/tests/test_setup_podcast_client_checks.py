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

import datetime as dt
import importlib.util
import json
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


def _png(width, height):
    return (
        b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR"
        + width.to_bytes(4, "big") + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00\x00\x00\x00\x00"
    )


def _jpeg(width, height):
    return (
        b"\xff\xd8\xff\xc0" + (17).to_bytes(2, "big") + b"\x08"
        + height.to_bytes(2, "big") + width.to_bytes(2, "big") + b"\x03\x00\x00\x00"
    )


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


class MonitorRunTests(_Case):
    """monitor_run passes only on a fresh status whose tasks all passed."""

    def setUp(self):
        super().setUp()
        self.db_dir = os.path.join(self.dir, "state")
        os.makedirs(self.db_dir)
        self.status_path = os.path.join(self.db_dir, "monitor-status.json")
        patcher = mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": os.path.join(self.db_dir, "podcast-engine.db"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run_with(self, status, rc=0):
        if status is not None:
            Path(self.status_path).write_text(
                status if isinstance(status, str) else json.dumps(status),
                encoding="utf-8",
            )
        with mock.patch.object(SF, "_run", return_value=(rc, "")):
            return SF._run_monitor_run({"values": {}, "receipts": self.receipts})

    def _status(self, **overrides):
        now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        status = {
            "last_run": now,
            "tasks": {
                "intake_reconcile": {"ok": True},
                "journey_sweep": {"ok": True},
            },
            "daily": {"ok": True, "reason": "ok"},
        }
        status.update(overrides)
        return status

    def test_fresh_status_with_every_task_passed_is_ok(self):
        status, note = self._run_with(self._status())
        self.assertEqual(status, "OK")
        self.assertIn("fresh", note)

    def test_failed_task_fails_and_names_the_task(self):
        status, note = self._run_with(self._status(tasks={
            "intake_reconcile": {"ok": True},
            "delete_guest_samples_due": {"ok": False},
        }))
        self.assertEqual(status, "FAIL")
        self.assertIn("delete_guest_samples_due", note)

    def test_skipped_task_is_not_a_pass(self):
        status, note = self._run_with(self._status(tasks={
            "intake_reconcile": {"ok": True},
            "journey_sweep": {"ok": None},
        }))
        self.assertEqual(status, "FAIL")
        self.assertIn("journey_sweep", note)

    def test_stale_last_run_fails(self):
        status, note = self._run_with(self._status(last_run="2026-01-01T00:00:00Z"))
        self.assertEqual(status, "FAIL")
        self.assertIn("not fresh", note)

    def test_daily_sweep_not_passed_fails(self):
        status, note = self._run_with(self._status(daily={"ok": None, "reason": "journey.py missing"}))
        self.assertEqual(status, "FAIL")
        self.assertIn("daily sweep", note)

    def test_missing_status_file_fails(self):
        status, note = self._run_with(None)
        self.assertEqual(status, "FAIL")
        self.assertIn("monitor-status.json", note)


class ReceiptAndResumeTests(_Case):
    """A stored receipt is reused only for its own sheet and master; a started
    provision can be reconciled and continued through --confirm provision."""

    def _edited(self, values, **changes):
        edited = json.loads(json.dumps(values))
        for dotted, value in changes.items():
            node = edited
            parts = dotted.split(".")
            for part in parts[:-1]:
                node = node[part]
            node[parts[-1]] = value
        return edited

    def test_changed_sheet_or_master_never_reuses_a_stored_receipt(self):
        values = _values()
        fingerprint = SF._sheet_fingerprint(values)
        steps = SF.build_steps(values)
        SF._write_receipt(
            self.receipts, steps[0]["id"], {"status": "OK", "note": "confirmed"}, fingerprint
        )
        ok, _blocker = SF._preceding_ok(steps, "guest_help_phone", self.receipts, fingerprint)
        self.assertTrue(ok)

        new_master = self._edited(values, **{"master.checked_version": "v2"})
        ok, blocker = SF._preceding_ok(
            steps, "guest_help_phone", self.receipts, SF._sheet_fingerprint(new_master)
        )
        self.assertFalse(ok)
        self.assertEqual(blocker, steps[0]["id"])

        new_email = self._edited(values, **{"client.email": "other@example.invalid"})
        ok, blocker = SF._preceding_ok(
            steps, "guest_help_phone", self.receipts, SF._sheet_fingerprint(new_email)
        )
        self.assertFalse(ok)
        self.assertEqual(blocker, steps[0]["id"])

    def test_confirm_provision_is_allowed_only_while_started_is_current(self):
        values = _values()
        fingerprint = SF._sheet_fingerprint(values)
        steps = SF.build_steps(values)
        provision = next(s for s in steps if s["id"] == "provision")
        manual = next(s for s in steps if s["id"] == "snapshot_readback")
        models = next(s for s in steps if s["id"] == "models")
        self.assertTrue(SF._confirm_allowed(manual, self.receipts, values, fingerprint))
        self.assertFalse(SF._confirm_allowed(models, self.receipts, values, fingerprint))
        self.assertFalse(SF._confirm_allowed(provision, self.receipts, values, fingerprint))
        SF._write_receipt(
            self.receipts,
            "provision.started",
            {"status": "STARTED", "push_id": SF._push_identity(values)},
            fingerprint,
        )
        self.assertTrue(SF._confirm_allowed(provision, self.receipts, values, fingerprint))
        new_master = self._edited(values, **{"master.checked_version": "v2"})
        self.assertFalse(SF._confirm_allowed(
            provision, self.receipts, new_master, SF._sheet_fingerprint(new_master)
        ))

    def test_started_provision_pends_then_continues_after_operator_reconcile(self):
        values = _values()
        fingerprint = SF._sheet_fingerprint(values)
        ctx = {
            "values": values,
            "receipts": self.receipts,
            "fingerprint": fingerprint,
            "provision_cmd": ["bash", "provision-podcast-client.sh"],
        }
        SF._write_receipt(
            self.receipts,
            "provision.started",
            {"status": "STARTED", "push_id": SF._push_identity(values)},
            fingerprint,
        )
        calls = []
        with mock.patch.object(SF, "_roster_rows", side_effect=SF.RosterError("down")), \
                mock.patch.object(SF, "_run", side_effect=lambda *a, **k: calls.append(a)):
            status, note = SF._run_provision(ctx)
        self.assertEqual(status, "PENDING")
        self.assertIn("--confirm provision", note)
        self.assertEqual(calls, [])

        SF._write_receipt(
            self.receipts,
            "provision",
            {"status": "OK", "reconciled": True, "note": "operator checked"},
            fingerprint,
        )
        with mock.patch.object(SF, "_roster_rows", side_effect=SF.RosterError("down")), \
                mock.patch.object(SF, "_run", side_effect=lambda *a, **k: calls.append(a)):
            status, _note = SF._run_provision(ctx)
        self.assertEqual(status, "OK")
        self.assertEqual(calls, [])

    def test_started_provision_still_blocks_a_second_push_after_unrelated_edit(self):
        values = _values()
        fingerprint = SF._sheet_fingerprint(values)
        SF._write_receipt(
            self.receipts,
            "provision.started",
            {"status": "STARTED", "push_id": SF._push_identity(values)},
            fingerprint,
        )
        edited = self._edited(values, **{"brand.help_phone": "+1 555 0199"})
        ctx = {
            "values": edited,
            "receipts": self.receipts,
            "fingerprint": SF._sheet_fingerprint(edited),
            "provision_cmd": ["bash", "provision-podcast-client.sh"],
        }
        with mock.patch.object(SF, "_roster_rows", side_effect=SF.RosterError("down")), \
                mock.patch.object(SF, "_run") as run:
            status, _note = SF._run_provision(ctx)
        self.assertEqual(status, "PENDING")
        run.assert_not_called()


class BrandImageTests(_Case):
    """The sheet needs the background slot and real F13 image files."""

    SLOTS = ("welcome", "style_choice", "story_step", "cover_picture", "finish", "background")

    def _images(self, slots=SLOTS, dims=None, pad=None, swap=None, missing=None):
        dims = dims or {}
        swap = swap or {}
        images = []
        for slot in slots:
            if slot == missing:
                continue
            width, height = dims.get(slot, (1800, 720))
            name = "unit-test-%s.png" % slot
            path = os.path.join(self.dir, name)
            body = _jpeg(width, height) if swap.get(slot) == "jpeg" else _png(width, height)
            if pad and slot == pad[0]:
                body = body + b"\x00" * pad[1]
            Path(path).write_bytes(body)
            images.append({
                "slot": slot,
                "file": path,
                "alt_text": "unit test alt %s" % slot,
            })
        return images

    def _sheet(self, images):
        sheet = _values()
        sheet["sheet_version"] = "1.0"
        sheet["brand"]["images"] = images
        return sheet

    def test_six_slots_with_real_f13_files_validate(self):
        sheet = SF.validate_sheet(self._sheet(self._images()))
        self.assertEqual(len(sheet["brand"]["images"]), len(self.SLOTS))

    def test_missing_background_slot_is_refused_by_name(self):
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(self._sheet(self._images(slots=self.SLOTS[:5])))
        self.assertIn("background", str(caught.exception))

    def test_wrong_dimensions_are_refused(self):
        images = self._images(dims={"background": (1799, 720)})
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(self._sheet(images))
        self.assertIn("1800 by 720", str(caught.exception))
        self.assertIn("background", str(caught.exception))

    def test_oversized_file_is_refused(self):
        images = self._images(pad=("finish", 500 * 1024))
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(self._sheet(images))
        self.assertIn("under 500 KB", str(caught.exception))

    def test_contents_must_match_the_file_type(self):
        images = self._images(swap={"welcome": "jpeg"})
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(self._sheet(images))
        self.assertIn("not a real PNG", str(caught.exception))

    def test_unreadable_file_is_refused(self):
        images = self._images()
        images[0]["file"] = os.path.join(self.dir, "does-not-exist.png")
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(self._sheet(images))
        self.assertIn("cannot be read", str(caught.exception))


class GuestSampleSettingsTests(_Case):
    """The sheet folder and account reach the box openclaw.json env.vars and read back."""

    FOLDER = "unit-test-guest-folder-ref"
    ACCOUNT = "unit-test-guest-account-ref"

    def setUp(self):
        super().setUp()
        self.config = os.path.join(self.dir, "openclaw.json")
        Path(self.config).write_text(
            json.dumps({
                "gateway": {"port": 18789},
                "env": {"vars": {"OTHER_SETTING": "keep-me"}},
            }),
            encoding="utf-8",
        )
        patcher = mock.patch.dict(os.environ, {"PODCAST_OPENCLAW_CONFIG": self.config})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ctx(self):
        return {
            "values": {
                "private_recording_folder": {
                    "folder_reference": self.FOLDER,
                    "account_reference": self.ACCOUNT,
                }
            },
            "receipts": self.receipts,
        }

    def test_writes_both_settings_and_reads_them_back(self):
        status, note = SF._run_guest_sample_settings(self._ctx())
        self.assertEqual(status, "OK")
        self.assertIn("read back", note)
        data = json.loads(Path(self.config).read_text(encoding="utf-8"))
        self.assertEqual(data["env"]["vars"]["PODCAST_GUEST_SAMPLE_FOLDER_ID"], self.FOLDER)
        self.assertEqual(data["env"]["vars"]["PODCAST_GUEST_SAMPLE_ACCOUNT"], self.ACCOUNT)
        self.assertEqual(data["env"]["vars"]["OTHER_SETTING"], "keep-me")
        self.assertEqual(data["gateway"], {"port": 18789})
        self.assertNotIn(self.FOLDER, note)

    def test_equal_values_are_read_back_and_not_rewritten(self):
        SF._run_guest_sample_settings(self._ctx())
        status, note = SF._run_guest_sample_settings(self._ctx())
        self.assertEqual(status, "OK")
        self.assertIn("already matched", note)

    def test_missing_box_config_fails_naming_both_settings(self):
        os.environ["PODCAST_OPENCLAW_CONFIG"] = os.path.join(self.dir, "absent.json")
        status, note = SF._run_guest_sample_settings(self._ctx())
        self.assertEqual(status, "FAIL")
        self.assertIn("PODCAST_GUEST_SAMPLE_FOLDER_ID", note)
        self.assertIn("PODCAST_GUEST_SAMPLE_ACCOUNT", note)

    def test_unset_config_search_fails_naming_both_settings(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("PODCAST_OPENCLAW_CONFIG", None)
            with mock.patch.object(
                SF, "OPENCLAW_CONFIG_PATHS", (os.path.join(self.dir, "none.json"),)
            ):
                status, note = SF._run_guest_sample_settings(self._ctx())
        self.assertEqual(status, "FAIL")
        self.assertIn("PODCAST_GUEST_SAMPLE_FOLDER_ID", note)
        self.assertIn("PODCAST_GUEST_SAMPLE_ACCOUNT", note)


if __name__ == "__main__":
    unittest.main()
