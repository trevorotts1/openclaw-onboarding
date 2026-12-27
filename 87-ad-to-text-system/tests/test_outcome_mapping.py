"""Goal observations use synthetic scopes and temporary local state only."""
import json
import os
from pathlib import Path
import secrets
import tempfile
import time
import unittest
from unittest.mock import patch

import provider_feed as feed
from outcome_bridge import validate_request
from crm.journal import InstallationBlocked
from crm.outcome_qualify import produce_qualification


class GoalMapping(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scope = dict(campaignId="camp", locationId="local", provider="ghl", pilot=False)
        self.target = dict(contact_id="person", conversation_id="thread")
        self.now = int(time.time()*1000)
        self.plan = dict(**self.scope, companyId="demo", workspaceId="example", revision=1,
                         entryAtMs=self.now-500, goal="qualify", answers=dict(
                             crmField="choice", qualifyPositiveValues="selected",
                             qualifyDisqualifyingValues="unavailable"))
        for m in (patch.object(feed,"installation",return_value={"companyId":"demo"}),
                  patch.object(feed,"state_dir",return_value=self.root),
                  patch.dict(os.environ,dict(AD_TO_TEXT_SOURCE_SECRET=secrets.token_hex(32),
                      AD_TO_TEXT_SOURCE_RETENTION_DAYS="7",AD_TO_TEXT_PILOT_ONLY="0",
                      AD_TO_TEXT_LOCATION_ID="local", AD_TO_TEXT_PILOT_CONTACT_IDS="[]"),clear=True)):
            m.start()
            self.addCleanup(m.stop)

    def test_requires_observed_field_change_after_claim(self):
        class Read:
            def location_contact_fields(self):
                return [{"id":"choice"}]
            def contact(inner, cid):
                return {"id":cid,"locationId":"local","customFields":inner.fields,"dateUpdated":inner.at}
        read = Read()
        def observe(value, offset):
            read.fields = [] if value is None else [{"id":"choice","fieldValue":value}]
            read.at = self.now+offset
            return produce_qualification(read,self.scope,self.plan,now_ms=read.at,**self.target)
        self.assertIsNone(observe(None,0))
        self.assertIsNone(observe("selected",1))
        self.assertIsNone(observe("unavailable",2))
        result = observe("selected",3)
        self.assertEqual(result["kind"],"qualified")
        self.assertIsNone(observe("selected",4))
        self.assertNotIn("selected",json.dumps(result))
        self.assertNotIn(b"person",(self.root/"source.sqlite").read_bytes())
        with self.assertRaises(InstallationBlocked):
            validate_request({"plan":self.plan,"contactId":"person","conversationId":"thread"})

    def test_backfill_does_not_store_untrusted_fields_or_block_the_cursor(self):
        event = dict(**self.scope,stream="outcome",eventId="prior",kind="qualified",objectId="person",
                     confirmed=True,contactId="person",conversationId="thread",atMs=self.now-200000,
                     fieldValue="never-save",evidence={"body":"never-save"})
        page = dict(**self.scope,complete=True,hasMore=False,previous=None,next="after",
                    evidenceRef="fixture",overlapSeconds=feed.DAY,events=[event])
        feed.store_page(self.scope,page)
        self.assertNotIn(b"never-save",(self.root/"source.sqlite").read_bytes())
        restored, = feed.read_changes(self.scope,None,feed.DAY)
        self.assertEqual(restored["next"],"after")
        self.assertEqual(restored["events"][0]["eventId"],"prior")
        self.assertNotIn("evidence",restored["events"][0])
