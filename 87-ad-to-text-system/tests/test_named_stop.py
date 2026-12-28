"""A STOP under the account's name is stored even when the owner statement cannot be used."""
from contextlib import closing
import shutil
import unittest
from unittest.mock import patch

import connection
import receiver
import test_app_account as app
from crm import owner_policy


class NamedStopTests(unittest.TestCase):
    def setUp(self):
        # The L1c harness, borrowed without rerunning its tests.
        self.app = app.AppAccountTests("test_an_app_text_is_claimed_with_the_shared_record")
        self.addCleanup(self.app.doCleanups)
        self.app.setUp()

    def assert_stop_recorded(self):
        posted = []

        def post(action, data, *args, **kwargs):
            posted.append((action, data["optOut"], data["suppressed"], data["replyPermitted"], data["to"]))
            return {"decision": "record-only"}

        self.app.new_text(body="STOP")
        raw, signature = self.app.callback()
        with patch.object(connection, "post", post):
            receiver.initialize()
            receiver.enqueue(raw, signature, app.KID)
            receiver.maintain()
        self.assertEqual(posted, [("events/inbound", True, True, False, app.LINE)])
        with closing(receiver.database()) as db:
            self.assertEqual(db.execute("SELECT state FROM webhook").fetchall(), [("record-only",)])

    def test_with_no_statement(self):
        shutil.rmtree(self.app.root / "owner-statements")
        self.assert_stop_recorded()

    def test_with_the_statement_withdrawn(self):
        owner_policy.withdraw("offer")
        self.assert_stop_recorded()

    def test_with_the_statement_expired(self):
        owner_policy.record("offer", 1, app.LINE, "lead", "Owner Name", "approval-1", now=app.NOW - 31 * 86400)
        self.assert_stop_recorded()

    def test_with_two_pilot_contacts(self):
        self.app.configure(pilot=True, contacts=("lead", "second"))
        self.assert_stop_recorded()


if __name__ == "__main__":
    unittest.main()
