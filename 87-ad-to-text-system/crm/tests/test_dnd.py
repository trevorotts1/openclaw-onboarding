"""The arming proof and the live-test command, against a stand-in. No network, invented values."""
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from crm import dnd
from crm.journal import InstallationBlocked

NUMBER = "+12025550100"


class CRM:
    location = "lab"

    def __init__(self):
        self.record = {"id": "lead", "locationId": "lab", "dnd": False, "dndSettings": {}}

    def request(self, method, path, *, version="v3", body=None, **_):
        if method == "PUT":
            self.record["dndSettings"].update(body["dndSettings"])
        return {"contact": json.loads(json.dumps(self.record))}


class Proof(unittest.TestCase):
    def setUp(self):
        volume = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(volume.cleanup)
        self.root = Path(volume.name).resolve()
        env = patch.dict(os.environ, {
            "AD_TO_TEXT_CRM_STATE_DIR": str(self.root), "AD_TO_TEXT_PILOT_ONLY": "1",
            "AD_TO_TEXT_PILOT_CONTACT_IDS": '["lead"]'})
        env.start()
        self.addCleanup(env.stop)
        where = patch("provider_feed.state_dir", lambda: self.root)
        where.start()
        self.addCleanup(where.stop)
        self.crm, self.sent, self.second = CRM(), [], "refused"

    def call(self, api, method, path, body=None):
        if method == "GET":
            return {"message": {"status": self.second}}
        self.sent.append(body)
        if len(self.sent) == 2 and self.second == "refused":
            raise HTTPError(path, 400, "DND is active", {}, io.BytesIO())
        return {"messageId": "msg1"}

    def prove(self, answer="yes", contact="lead"):
        with patch.object(dnd, "_call", self.call):
            dnd.prove(self.crm, contact, NUMBER, ask=lambda _: answer, say=lambda _: None, wait=lambda _: None)

    def valid(self, location="lab", number=NUMBER, days=0):
        return dnd.valid_proof(location, number, time.time() + days * 86400)

    def test_a_refused_second_text_writes_a_private_proof_and_restores(self):
        self.prove()
        self.assertTrue(self.valid())
        self.assertEqual(dnd.proof_path().stat().st_mode & 0o777, 0o600)
        self.assertEqual((len(self.sent), self.crm.record["dndSettings"]["sms"]["status"]), (2, "inactive"))

    def test_accepted_then_failed_also_counts(self):
        self.second = "failed"
        self.prove()
        self.assertTrue(self.valid())

    def test_a_delivered_second_text_or_a_no_writes_no_proof_and_drops_the_old_one(self):
        self.prove()
        for second, answer in (("delivered", "yes"), ("pending", "yes"), ("refused", "no")):
            with self.subTest(second=second, answer=answer):
                self.sent, self.second = [], second
                with self.assertRaisesRegex(InstallationBlocked, "not proven"):
                    self.prove(answer)
                self.assertFalse(dnd.proof_path().exists())
                self.assertEqual(self.crm.record["dndSettings"]["sms"]["status"], "inactive")

    def test_only_the_pilot_contact_and_nothing_sent_otherwise(self):
        for contact, record in (("someone", {}), ("lead", {"dnd": True})):
            self.crm.record.update(record)
            with self.assertRaises(InstallationBlocked):
                self.prove(contact=contact)
        self.assertEqual(self.sent, [])

    def test_an_account_wide_block_keeps_the_contact_closed(self):
        self.crm.record.update(dnd=True, dndSettings={"sms": {"status": "active", "code": dnd.MARK}})
        self.assertEqual(dnd.release(self.crm, "lead"), "left-on")
        self.assertEqual(self.crm.record["dndSettings"]["sms"]["status"], "active")

    def test_f6_a_proof_is_for_one_location_number_and_month(self):
        self.assertFalse(self.valid())
        self.prove()
        self.assertTrue(self.valid(days=29))
        for over in ({"location": "other"}, {"number": "+12025550199"}, {"number": None}, {"days": 31}):
            self.assertFalse(self.valid(**over), over)
        good = json.loads(dnd.proof_path().read_text())
        for change in [{flag: False} for flag in dnd.FLAGS] + [{"schema": "x"}, {"observedAt": "now"}]:
            dnd.proof_path().write_text(json.dumps({**good, **change}))
            self.assertFalse(self.valid(), change)


if __name__ == "__main__":
    unittest.main()
