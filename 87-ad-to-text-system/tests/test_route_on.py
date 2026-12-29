"""The product copies the approved ad message into the route. Synthetic files and board rows only, no network."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from crm.inbound import held_kind, verdict
from ghl_ingress import live_routes
import route_on

CODE = "Here's my priority code: ABCD-A-TEST234567"
QUESTIONS = ("How can I book a time?", "How can I find out if I qualify?", "Can you help me choose?",
             "How can I buy it?", "Can you tell me more?")
# Command Center's sampleDraft() for each offer and goal, and the three hand-written openings.
ADS = [f"Hi! I saw your ad about {offer}. {question}" for offer in
       ("your offer", "Free 15-minute brand review", "Brand review \u00b7 15 minutes") for question in QUESTIONS]
ADS += ["Hi! I saw your ad. How do I book a free brand review?",
        "Hi, I saw your ad. How do I book a free brand review?", "Hi! Can you tell me more?"]


class RouteOnTests(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(volume.cleanup)
        self.root = Path(volume.name).resolve()
        patcher = patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        sync = {"locationId": "lab", "provider": "ghl", "campaignId": "offer", "pilot": True}
        os.environ.update({
            "AD_TO_TEXT_PILOT_ONLY": "1", "AD_TO_TEXT_PILOT_CONTACT_IDS": json.dumps(["lead"]),
            "AD_TO_TEXT_PROVIDER": "ghl", "CC_PUBLIC_URL": "https://invalid.example", "AD_TO_TEXT_TENANT_ID": "lab",
            "AD_TO_TEXT_COMPANY_ID": "lab-co", "AD_TO_TEXT_INSTALLATION_ID": "synthetic-install",
            "AD_TO_TEXT_WORKSPACE_ID": "sample", "AD_TO_TEXT_LOCATION_ID": "lab",
            "AD_TO_TEXT_CRM_PERMISSION_REVISION": "original",
            "AD_TO_TEXT_SYNC_SCOPES": str(self.put("scopes.json", [sync])),
            "AD_TO_TEXT_GHL_ROUTES": str(self.root / "routes.json")})
        self.board = self.root / "board.db"
        with closing(sqlite3.connect(self.board)) as db, db:
            db.execute("CREATE TABLE ats_campaign(id TEXT, company TEXT, location TEXT, workspace TEXT)")
            db.execute("CREATE TABLE ats_run(id TEXT, campaign TEXT, revision INTEGER, job TEXT)")
            db.execute("INSERT INTO ats_campaign VALUES('offer','lab-co','lab','sample')")
        self.entry(enabled=False)

    def put(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return path

    def entry(self, **changes):
        identity = {"origin": "https://invalid.example", "tenantId": "lab", "companyId": "lab-co",
                    "installationId": "synthetic-install", "workspaceId": "sample", "locationId": "lab",
                    "permissionRevision": "original"}
        route = {"campaignId": "offer", "revision": 1, "number": "+12025550100", "prefix": "ABCD",
                 "locationId": "lab", "pilot": True, "enabled": True, "observedAt": int(time.time()),
                 "expiresAt": int(time.time()) + 3600, "evidenceRef": "synthetic", "messageRead": "message", **changes}
        return self.put("routes.json", {"scope": identity, "campaigns": [route]})

    def approve(self, draft, revision=1):
        with closing(sqlite3.connect(self.board)) as db, db:
            db.execute("DELETE FROM ats_run")
            db.execute("INSERT INTO ats_run VALUES('run','offer',?,?)",
                       (revision, json.dumps({"answers": {"draft": draft}})))

    def test_every_prepared_ad_text_is_answered_on_a_route_made_by_the_product(self):
        self.assertEqual(len(ADS), 18)
        for ad in ADS:
            with self.subTest(ad=ad):
                self.entry(enabled=False)
                self.approve(ad)
                self.assertTrue(route_on.switch_on(self.board, "offer", 1))
                routes = live_routes()
                self.assertEqual(routes[0]["adText"], ad)
                self.assertEqual(held_kind(f"{ad}\n{CODE}", routes), "ordinary")
        self.assertEqual((self.root / "routes.json").stat().st_mode & 0o777, 0o600)

    def test_a_route_without_the_message_does_not_stop_the_running_receiver(self):
        # A refusal here held every lead's text with no owner notice; route_on is where a missing message is refused.
        for missing in ({}, {"adText": ""}, {"adText": "  "}, {"adText": 7}):
            with self.subTest(missing=missing):
                self.entry(**missing)
                self.assertEqual([r["campaignId"] for r in live_routes()], ["offer"])
                self.assertEqual(held_kind(f"{ADS[1]}\n{CODE}", live_routes()), "unsure")

    def test_nothing_is_written_without_an_approved_message_for_that_revision(self):
        before = (self.root / "routes.json").read_bytes()
        self.assertFalse(route_on.switch_on(self.board, "offer", 1))  # no run
        self.approve(ADS[0], revision=2)
        self.assertFalse(route_on.switch_on(self.board, "offer", 1))
        self.approve("  ")
        self.assertFalse(route_on.switch_on(self.board, "offer", 1))
        self.assertEqual((self.root / "routes.json").read_bytes(), before)

    def test_the_command_reads_the_receiver_settings(self):
        self.approve(ADS[1])
        settings = self.put("receiver.json", dict(os.environ))
        os.environ.clear()
        self.assertEqual(route_on.main([str(settings), str(self.board), "offer", "1"]), 0)
        self.assertEqual(verdict(ADS[1]), "unsure")  # control: "find out" holds it without the route's copy
        self.assertEqual(held_kind(f"{ADS[1]}\n{CODE}", live_routes()), "ordinary")


if __name__ == "__main__":
    unittest.main()
