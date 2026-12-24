"""Synthetic eligibility responses; no network or live messages."""
import unittest
from unittest.mock import patch
from crm.guard import claim_inbound
from crm.journal import InstallationBlocked

class PilotRestartGuardTests(unittest.TestCase):
    def test_native_owner_requires_scoped_restart_proof(self):
        job = {"locationId":"loc", "campaignId":"campaign", "revision":2,
               "number":"+12025550123", "prefix":"TEST", "pilot":True}
        event = {"locationId":"loc", "messageId":"m", "contactId":"c", "conversationId":"t",
                 "to":job["number"], "channel":"SMS", "direction":"inbound", "owner":"native_ghl",
                 "activeAgentId":"agent", "replyPermitted":True, "suppressed":False, "optOut":False, "pilot":True, "body":"TEST-A-6QX9T4K2MP"}
        result = {"decision":"claimed", "campaignId":"campaign", "revision":2,
                  "code":"TEST-A-6QX9T4K2MP", "pilotRestart":True, "restartAgentId":"agent"}
        with patch('connection.post', return_value=result):
            self.assertEqual(claim_inbound(job,event)["decision"], "claimed")
            for bad_job, bad_event in (({**job,"pilot":False},event),(job,{**event,"pilot":False}),
                                       (job,{**event,"owner":"human"}), (job,{**event,"activeAgentId":""}), (job,{**event,"activeAgentId":"other"}), (job,{**event,"to":"+12025550124"})):
                with self.assertRaises(InstallationBlocked): claim_inbound(bad_job,bad_event)
        with patch('connection.post', return_value={k:v for k,v in result.items() if k != 'pilotRestart'}):
            with self.assertRaises(InstallationBlocked): claim_inbound(job,event)
