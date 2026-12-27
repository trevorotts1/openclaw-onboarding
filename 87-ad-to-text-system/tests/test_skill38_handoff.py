"""Synthetic local contracts only, no account, server or outbound connections."""
import sqlite3
import time
import unittest
from hashlib import sha256
from skill38_handoff import prepare_handoff, Refused


class Cases(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('BEGIN IMMEDIATE')
        base=dict(tenantId='example', installationId='install-test', locationId='location-test',
                  campaignId='walkthrough', revision=3, releaseDigest='a'*64, receivingNumber='+12025550101',
                  contactId='sample-contact', conversationId='sample-conversation', phone='+12025550102',
                  conversationResponder='openclaw')
        self.event=dict(base, decision='handoff', claimId='lease-test', expiresAtUnix=int(time.time())+60,
                        direction='inbound',channel='sms',messageId='m1', messageBody='Example priority',
                        activeClaim=True,permissionVerified=True, priorityCodeMatched=True,
                        receivingNumberVerified=True,ownershipVerified=True)
        path='conversation-workflows/example.md'
        self.route=dict(base, exclusiveOwner='openclaw_inbound',humanTakeover=False,suppressed=False,
                        permissionGranted=True, hookVerified=True,playbookActive=True,playbookId='example',
                        activeWorkflow=None,playbookText='synthetic only',registeredPlaybookPath=path,
                        hookPlaybookPath=path,approvedPlaybookSha256=sha256(b'synthetic only').hexdigest(),
                        hookPath='mock-route', mappedPath='mock-route',mappedId='mock-route',agentId='mock', mappedAgentId='mock',
                        resolvedModel='fake-only', name='Example',locationName='Example business')

    def prepare(self, token='test-proof'):
        return prepare_handoff(self.db,token,verify_claim=lambda proof: self.event if proof=='test-proof' else None,
                               resolve_route=lambda *scope:self.route)

    def test_shape_and_idempotency(self):
        handoff=self.prepare()
        self.assertEqual(len(handoff.body),24)
        self.assertEqual(handoff.body['to'],self.event['phone'])
        self.assertNotIn(self.event['phone'],repr(handoff))
        self.assertFalse(handoff.body['deliver'])
        self.assertIsNone(self.prepare())
        self.event.update(messageId='m2')
        self.assertNotEqual(self.prepare().event_key,handoff.event_key)
        self.db.rollback()
        self.db.execute('BEGIN IMMEDIATE')
        self.assertIsNotNone(self.prepare())

    def test_fail_closed(self):
        with self.assertRaises(Refused):self.prepare('unverified')
        for data,changes in [(self.event,dict(decision='claimed',permissionVerified=False,priorityCodeMatched=False,
                 activeClaim=False,direction='outbound',expiresAtUnix=0,conversationResponder='native_ghl',
                 messageId='',receivingNumberVerified=False,ownershipVerified=False)),
                 (self.route,dict(installationId='different', contactId='different', locationId='different',
                 conversationResponder='crm_sender_pro',exclusiveOwner='native_ghl',revision=4,humanTakeover=True,
                 suppressed=True,activeWorkflow='other',playbookActive=False,playbookText='changed',
                 mappedPath='unregistered',hookVerified=False,permissionGranted=False,hookPath='https://invalid.example'))]:
            for field, value in changes.items():
                old=data[field]
                data[field]=value
                with self.subTest(field=field),self.assertRaises(Refused):self.prepare()
                data[field]=old
        self.assertIsNotNone(self.prepare())


if __name__=='__main__':
    unittest.main()
