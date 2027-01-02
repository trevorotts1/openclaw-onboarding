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

import contextlib
import datetime as dt
import importlib.util
import io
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
        "intake_surveys": {
            "personal_podcast_style": {
                "name": "Unit Personal Intake",
                "survey_id": "sv-unit-personal",
            },
            "interview_style_podcast": {
                "name": "Unit Interview Intake",
                "survey_id": "sv-unit-interview",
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
            "be_featured_link": "https://unit-test-survey.example.invalid/intake",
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

    def _valid_sheet(self):
        images = []
        for slot in ("welcome", "style_choice", "story_step", "cover_picture", "finish", "background"):
            path = os.path.join(self.dir, "valid-%s.png" % slot)
            Path(path).write_bytes(_png(1800, 720))
            images.append({"slot": slot, "file": path, "alt_text": "alt %s" % slot})
        sheet = _values()
        sheet["sheet_version"] = "1.0"
        sheet["brand"]["images"] = images
        return sheet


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


class _FakeCustomValues:
    def __init__(self, entries=None, stuck=False):
        self.location_id = "unit-test-location-0001"
        self.entries = [dict(entry) for entry in (entries or [])]
        self.stuck = stuck

    def request(self, method, path, body=None):
        if method == "GET":
            if self.stuck:
                return {"customValues": [
                    {"id": "cv-1", "name": "be_featured_link", "value": ""}
                ]}
            return {"customValues": [dict(entry) for entry in self.entries]}
        if method == "PUT":
            target = path.rsplit("/", 1)[-1]
            for entry in self.entries:
                if str(entry.get("id")) == target:
                    entry.update(body or {})
            return {}
        if method == "POST":
            entry = dict(body or {})
            entry["id"] = "cv-%d" % (len(self.entries) + 1)
            self.entries.append(entry)
            return {}
        return {}


class BeFeaturedLinkTests(_Case):
    """be_featured_link is set and read back so the Facebook reminder texts carry a link."""

    def test_blank_sheet_carries_be_featured_link(self):
        blank = json.loads(
            (_ENGINE / "config" / "client-setup.blank.json").read_text(encoding="utf-8")
        )
        self.assertEqual(blank["facebook"]["be_featured_link"], "")

    def test_missing_be_featured_link_is_refused_by_plain_label(self):
        sheet = self._valid_sheet()
        sheet["facebook"]["be_featured_link"] = ""
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(sheet)
        self.assertIn("Facebook reminder survey link (be_featured_link)", str(caught.exception))

    def test_invite_hooks_sets_be_featured_link_even_when_no_product_is_used(self):
        values = _values()
        fake = _FakeCustomValues([
            {"id": "cv-1", "name": "be_featured_link", "value": ""}
        ])
        with mock.patch.object(SF, "_ghl_custom_values_client", return_value=fake):
            status, note = SF._run_invite_hooks({"values": values, "receipts": self.receipts})
        self.assertEqual(status, "OK")
        self.assertIn("be_featured_link", note)
        entry = next(e for e in fake.entries if e["name"] == "be_featured_link")
        self.assertEqual(entry["value"], values["facebook"]["be_featured_link"])

    def test_be_featured_link_that_does_not_read_back_fails_the_step(self):
        values = _values()
        fake = _FakeCustomValues(stuck=True)
        with mock.patch.object(SF, "_ghl_custom_values_client", return_value=fake):
            status, note = SF._run_invite_hooks({"values": values, "receipts": self.receipts})
        self.assertEqual(status, "FAIL")
        self.assertIn("be_featured_link", note)


class FacebookStepTests(_Case):
    """The sheet Facebook values reach the steps that need them and no env switch publishes."""

    def test_provision_env_has_no_facebook_switch(self):
        values = _values()
        ctx = {
            "values": values,
            "receipts": self.receipts,
            "provision_cmd": ["bash", "provision-podcast-client.sh"],
        }
        captured = {}

        def fake_run(cmd, timeout_seconds, env=None):
            captured["env"] = env
            return 0, "ok"

        with mock.patch.dict(os.environ, {
            "PODCAST_FB_ADS_READY": "1",
            "PODCAST_FB_LOCATION": "unit-test-other-location",
            "PODCAST_FB_ACCOUNT": "act_other",
            "PODCAST_FB_TOKEN_ENV": "OTHER_TOKEN_VAR",
            "PODCAST_FB_WORKFLOW_IDS": "{}",
            "KEEP_ME": "yes",
        }), mock.patch.object(SF, "_roster_rows", side_effect=[
            SF.RosterError("roster read failed"), _matched_rows(values),
        ]), mock.patch.object(SF, "_run", side_effect=fake_run):
            status, _note = SF._run_provision(ctx)
        self.assertEqual(status, "OK")
        self.assertFalse(
            [key for key in captured["env"] if key.startswith("PODCAST_FB_")],
            "a Facebook switch stayed in the provision environment",
        )
        self.assertEqual(captured["env"].get("KEEP_ME"), "yes")

    def test_fb_inspect_passes_sheet_values_without_execute_or_token(self):
        values = _values()
        captured = {}

        def fake_run(cmd, timeout_seconds, env=None):
            captured["cmd"] = list(cmd)
            captured["env"] = env
            return 0, "report"

        with mock.patch.dict(os.environ, {"PODCAST_FB_ADS_READY": "1"}), \
                mock.patch.object(SF, "_run", side_effect=fake_run):
            status, _note = SF._run_fb_inspect({"values": values, "receipts": self.receipts})
        self.assertEqual(status, "OK")
        cmd = captured["cmd"]
        self.assertIn(values["facebook"]["ad_account"], cmd)
        self.assertEqual(cmd[cmd.index("--fb-account") + 1], values["facebook"]["ad_account"])
        self.assertEqual(cmd[cmd.index("--fb-audience") + 1], values["facebook"]["audience"])
        self.assertEqual(cmd[cmd.index("--fb-pixel") + 1], values["facebook"]["pixel"])
        self.assertNotIn("--execute", cmd)
        self.assertNotIn("--fb-token", cmd)
        self.assertNotIn("PODCAST_FB_ADS_READY", captured["env"])

    def test_facebook_triggers_step_names_the_sheet_fields(self):
        steps = SF.build_steps(_values())
        step = next(s for s in steps if s["id"] == "facebook_triggers")
        text = " ".join([step["title"], step["does"], step["readback"], step["undo"]])
        self.assertIn("facebook.page", text)
        self.assertIn("facebook.lead_form", text)


class PreviewRedactionTests(_Case):
    """The preview prints no client email, location id or channel."""

    def _run_preview(self, values):
        path = os.path.join(self.dir, "sheet.json")
        Path(path).write_text(json.dumps(values), encoding="utf-8")
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = SF.main(["--values", path, "--receipts-dir", self.receipts])
        return code, out.getvalue(), err.getvalue()

    def test_preview_hides_email_location_and_channel(self):
        values = self._valid_sheet()
        code, out, _err = self._run_preview(values)
        self.assertEqual(code, SF.EXIT_OK)
        self.assertNotIn(values["client"]["email"], out)
        self.assertNotIn(values["client"]["location_id"], out)
        for show in values["shows"]:
            self.assertNotIn(show["expected_channel"], out)
        self.assertIn("<client-email>", out)
        self.assertIn("<location-id>", out)
        self.assertIn("<SHOW_SLUG>:<CHANNEL_ID>", out)

    def test_snapshot_detail_redacts_ledger_identifiers(self):
        values = _values()
        ledger_dir = os.path.join(self.dir, "ledger")
        os.makedirs(ledger_dir)
        detail = (
            "snapshot push not accepted; import into location %s by hand for %s on channel %s"
            % (
                values["client"]["location_id"],
                values["client"]["email"],
                values["shows"][0]["expected_channel"],
            )
        )
        Path(os.path.join(ledger_dir, values["client"]["slug"] + ".json")).write_text(
            json.dumps({"steps": [{"step": "snapshot", "status": "PENDING", "detail": detail}]}),
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"PODCAST_LEDGER_DIR": ledger_dir}):
            printed = SF._snapshot_detail({"values": values})
        self.assertNotIn(values["client"]["location_id"], printed)
        self.assertNotIn(values["client"]["email"], printed)
        self.assertNotIn(values["shows"][0]["expected_channel"], printed)
        self.assertIn("<location-id>", printed)


class _FakeResponse:
    def __init__(self, payload):
        self.status = 200
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class RosterAndListStrictnessTests(_Case):
    """A roster or list that comes back cut short stops the step."""

    def _roster(self, responses):
        with mock.patch.dict(os.environ, {
            "N8N_API_URL": "https://unit-test-n8n.example.invalid",
            "N8N_API_KEY": "unit-test-key",
        }), mock.patch.object(
            SF.urllib.request, "urlopen", side_effect=[_FakeResponse(p) for p in responses]
        ):
            return SF._roster_rows()

    def test_pages_follow_next_cursor_to_the_end(self):
        rows = self._roster([
            {"data": [{"id": 1}], "nextCursor": "c2"},
            {"data": [{"id": 2}], "nextCursor": None},
        ])
        self.assertEqual([row["id"] for row in rows], [1, 2])

    def test_non_object_row_stops_the_roster_step(self):
        with self.assertRaises(SF.RosterError) as caught:
            self._roster([{"data": [{"id": 1}, "cut-short"], "nextCursor": None}])
        self.assertIn("malformed row", str(caught.exception))

    def test_malformed_cursor_stops_the_roster_step(self):
        with self.assertRaises(SF.RosterError) as caught:
            self._roster([{"data": [{"id": 1}], "nextCursor": 7}])
        self.assertIn("malformed next cursor", str(caught.exception))

    def test_repeated_cursor_stops_the_roster_step(self):
        with self.assertRaises(SF.RosterError) as caught:
            self._roster([
                {"data": [{"id": 1}], "nextCursor": "same"},
                {"data": [{"id": 2}], "nextCursor": "same"},
            ])
        self.assertIn("repeated a cursor", str(caught.exception))

    def test_malformed_custom_values_list_stops_the_step(self):
        fake = mock.Mock()
        fake.request.return_value = {"customValues": ["not-an-object"]}
        fake.location_id = "unit-test-location-0001"
        with self.assertRaises(SF.GhlError) as caught:
            SF._custom_values_by_name(fake)
        self.assertIn("malformed entry", str(caught.exception))

    def test_malformed_contact_fields_list_stops_the_share_step(self):
        ctx = {
            "values": {"client": {"location_id": "unit-test-location-0001"}},
            "receipts": self.receipts,
        }
        with mock.patch.object(SF, "_location_contact_fields", return_value=["not-an-object"]):
            status, note = SF._run_share_fields(ctx)
        self.assertEqual(status, "FAIL")
        self.assertIn("malformed", note)


class SnapshotDocTests(unittest.TestCase):
    """The guide states truthfully when a snapshot is sent to the sheet location."""

    def test_doc_states_the_one_snapshot_request_to_the_sheet_location(self):
        text = (_ENGINE / "CLIENT-SETUP.md").read_text(encoding="utf-8")
        self.assertNotIn("never pushes a snapshot", text)
        self.assertNotIn("No snapshot push, no account push", text)
        self.assertIn("STEP 0", text)
        self.assertIn("client.location_id", text)
        self.assertIn("only snapshot action", text)


class IntakeSurveysSetupTests(_Case):
    """The sheet's intake surveys are validated and written beside the job database."""

    def test_blank_sheet_carries_both_intake_survey_modes(self):
        blank = json.loads(
            (_ENGINE / "config" / "client-setup.blank.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            set(blank["intake_surveys"]),
            {"personal_podcast_style", "interview_style_podcast"},
        )
        for entry in blank["intake_surveys"].values():
            self.assertEqual(set(entry), {"name", "survey_id"})

    def test_missing_required_survey_name_is_named(self):
        sheet = self._valid_sheet()
        sheet["intake_surveys"]["interview_style_podcast"]["name"] = ""
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(sheet)
        self.assertIn("interview show intake survey name", str(caught.exception))

    def test_missing_required_survey_id_is_named(self):
        sheet = self._valid_sheet()
        sheet["intake_surveys"]["interview_style_podcast"]["survey_id"] = ""
        with self.assertRaises(SF.Refused) as caught:
            SF.validate_sheet(sheet)
        self.assertIn("interview show intake survey id", str(caught.exception))

    def test_unused_show_mode_survey_is_not_required(self):
        sheet = self._valid_sheet()
        sheet["intake_surveys"]["personal_podcast_style"] = {"name": "", "survey_id": ""}
        SF.validate_sheet(sheet)

    def test_writes_and_reads_back_the_intake_survey_record(self):
        state = os.path.join(self.dir, "state")
        os.makedirs(state)
        values = _values()
        with mock.patch.dict(os.environ, {
            "PODCAST_DB_PATH": os.path.join(state, "podcast-engine.db"),
        }):
            status, note = SF._run_intake_surveys({"values": values, "receipts": self.receipts})
            path = os.path.join(state, "intake-surveys.json")
            self.assertTrue(os.path.isfile(path))
            record = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(status, "OK")
        self.assertIn("read back", note)
        self.assertEqual(len(record["surveys"]), 1)
        entry = record["surveys"][0]
        self.assertEqual(entry["mode"], "interview_style_podcast")
        self.assertEqual(entry["show_slug"], "UNIT_TEST")
        self.assertEqual(entry["name"], "Unit Interview Intake")
        self.assertEqual(entry["survey_id"], "sv-unit-interview")

    def test_step_runs_right_after_survey_reads(self):
        steps = SF.build_steps(_values())
        ids = [step["id"] for step in steps]
        start = ids.index("survey_reads")
        self.assertEqual(ids[start:start + 2], ["survey_reads", "intake_surveys"])


if __name__ == "__main__":
    unittest.main()
