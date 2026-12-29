"""Route entry renewal on a fake clock. Synthetic files and board rows only, no network."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ghl_ingress import live_routes
import route_keep

HOUR = 3600
START = 1_800_000_000


class RouteKeepTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(volume.cleanup)
        self.root = Path(volume.name).resolve()
        self.now = START
        for patcher in (patch.dict(os.environ, {}, clear=True), patch("time.time", lambda: self.now)):
            patcher.start()
            self.addCleanup(patcher.stop)
        identity = {"origin": "https://invalid.example", "tenantId": "lab", "companyId": "lab-co",
                    "installationId": "synthetic-install", "workspaceId": "sample", "locationId": "lab",
                    "permissionRevision": "original"}
        sync = {"locationId": "lab", "provider": "ghl", "campaignId": "offer", "pilot": True}
        self.settings = {
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"]),
            "AD_TO_TEXT_PROVIDER": "ghl", "CC_PUBLIC_URL": identity["origin"],
            "AD_TO_TEXT_TENANT_ID": "lab", "AD_TO_TEXT_COMPANY_ID": "lab-co",
            "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install", "AD_TO_TEXT_WORKSPACE_ID": "sample",
            "AD_TO_TEXT_LOCATION_ID": "lab", "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original",
            "AD_TO_TEXT_SYNC_SCOPES": str(self.put("scopes.json", json.dumps([sync]))),
            "AD_TO_TEXT_GHL_ROUTES": str(self.root / "routes.json")}
        os.environ.update(self.settings)
        entry = {"campaignId": "offer", "revision": 1, "number": "+12025550100", "prefix": "ABCD",
                 "locationId": "lab", "pilot": True, "enabled": True, "observedAt": START,
                 "expiresAt": START + 23 * HOUR, "evidenceRef": "synthetic", "messageRead": "message"}
        # Hand formatting and a field this tool does not own: none of it may move.
        self.original = ('{ "scope": %s,\n  "campaigns": [ %s, "adText": "Caf\\u00e9 \u2014 \\"observedAt\\": 5",\n'
                         '    "extra": {"expiresAt": 7, "ratio": 1.50} } ]\n}\n'
                         % (json.dumps(identity), json.dumps(entry)[:-1]))
        self.routes = self.put("routes.json", self.original)
        self.board = self.root / "board.db"
        self.run_job = {"command": "install", "revision": 1}
        self.sql("""CREATE TABLE ats_campaign(id TEXT, company TEXT, location TEXT, workspace TEXT, live TEXT);
                    CREATE TABLE ats_run(id TEXT, campaign TEXT, status TEXT, job TEXT, bindings TEXT);
                    CREATE TABLE ats_events(runId TEXT, eventId TEXT);
                    INSERT INTO ats_campaign VALUES('offer','lab-co','lab','sample','run1');
                    INSERT INTO ats_run VALUES('run1','offer','Published','%s','{}');
                    INSERT INTO ats_events VALUES('run1','gate::deployment-open');""" % json.dumps(self.run_job))

    def put(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
        return path

    def sql(self, script):
        with closing(sqlite3.connect(self.board)) as db:
            db.executescript(script)

    def renew(self, hours):
        self.now = START + hours * HOUR
        return route_keep.renew(self.board, "offer")

    def live_at(self, hours):
        self.now = START + hours * HOUR
        return [r["campaignId"] for r in live_routes()] == ["offer"]

    def refused(self, outcome, hours=20):
        before = self.routes.read_bytes()
        self.assertEqual(self.renew(hours), outcome)
        self.assertEqual(self.routes.read_bytes(), before)
        self.assertFalse(self.live_at(23.1))

    def test_renewals_every_twenty_hours_keep_the_entry_live(self):
        for renewal, checked in ((20, 23.1), (40, 48), (60, 72)):
            self.assertEqual(self.renew(renewal), "renewed")
            self.assertTrue(self.live_at(checked), checked)

    def test_control_without_renewal_the_entry_is_gone(self):
        self.assertTrue(self.live_at(22.9))
        self.assertFalse(self.live_at(23.1))

    def test_an_expired_entry_of_a_live_campaign_recovers_after_an_outage(self):
        self.assertEqual(self.renew(50), "renewed")
        self.assertTrue(self.live_at(51))

    def test_paused_or_stopped_campaign_is_not_renewed(self):
        self.sql("UPDATE ats_campaign SET live=NULL")  # what Command Center does the moment pause is pressed
        self.refused("not-live")
        self.assertEqual(self.renew(48), "not-live")
        self.assertFalse(self.live_at(48))

    def test_disabled_entry_is_never_turned_on(self):
        self.routes.write_text(self.original.replace('"enabled": true', '"enabled": false'), encoding="utf-8")
        self.refused("disabled")
        self.assertFalse(self.live_at(20))

    def test_changed_revision_is_not_renewed(self):
        self.sql("UPDATE ats_run SET job='%s'" % json.dumps(dict(self.run_job, revision=2)))
        self.refused("not-live")

    def test_unpublished_ungated_or_foreign_campaign_is_not_renewed(self):
        for change in ("UPDATE ats_run SET status='Needs attention'", "DELETE FROM ats_events",
                       "UPDATE ats_campaign SET company='other'"):
            with self.subTest(change=change):
                self.setUp()
                self.sql(change)
                self.refused("not-live")

    def test_adopted_and_transferred_runs_use_their_own_gate(self):
        self.sql("UPDATE ats_run SET job='%s', bindings='{\"transferId\":\"t1\"}';"
                 "UPDATE ats_events SET eventId='gate:t1:c2:deployment-open'"
                 % json.dumps(dict(self.run_job, adoptionCycle="c2")))
        self.assertEqual(self.renew(20), "renewed")

    def test_only_the_two_stamps_change_byte_for_byte(self):
        self.assertEqual(self.renew(20), "renewed")
        now = START + 20 * HOUR
        expected = self.original.replace('"observedAt": %d' % START, '"observedAt": %d' % now, 1).replace(
            '"expiresAt": %d' % (START + 23 * HOUR), '"expiresAt": %d' % (now + 23 * HOUR), 1)
        self.assertEqual(self.routes.read_bytes(), expected.encode())
        self.assertEqual(self.routes.stat().st_mode & 0o777, 0o600)

    def test_crash_mid_write_leaves_the_old_file_whole(self):
        for step in ("os.fsync", "os.replace"):
            with self.subTest(step=step), patch(step, side_effect=OSError("crash")):
                with self.assertRaises(OSError):
                    self.renew(20)
                self.assertEqual(self.routes.read_bytes(), self.original.encode())
                self.assertEqual(list(self.root.glob(".route-*")), [])

    def test_a_disable_written_during_renewal_is_not_undone(self):
        off = self.original.replace('"enabled": true', '"enabled": false')

        def disable_meanwhile(_):
            self.routes.write_text(off, encoding="utf-8")

        with patch("os.fsync", disable_meanwhile):
            self.assertEqual(self.renew(20), "changed")
        self.assertEqual(self.routes.read_text(encoding="utf-8"), off)

    def test_missing_board_renews_nothing(self):
        self.board.unlink()
        with self.assertRaises(FileNotFoundError):
            self.renew(20)
        self.assertEqual(self.routes.read_bytes(), self.original.encode())
        self.assertFalse(self.board.exists())

    def test_command_loads_the_receiver_settings_file(self):
        settings = self.put("receiver.json", json.dumps(self.settings))
        os.environ.clear()
        self.now = START + 20 * HOUR
        self.assertEqual(route_keep.main([str(settings), str(self.board), "offer"]), 0)
        self.sql("UPDATE ats_campaign SET live=NULL")
        self.assertEqual(route_keep.main([str(settings), str(self.board), "offer"]), 1)


if __name__ == "__main__":
    unittest.main()
