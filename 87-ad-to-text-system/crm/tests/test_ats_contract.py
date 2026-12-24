"""Offline synthetic producer and existing graph-verifier integration checks."""
import copy, hashlib, unittest
from crm.ats_contract import produce_contract
from crm.journal import InstallationBlocked, digest
from crm.tests.test_ats_integration import SavedWorkflowIntegration


class ProducerTests(unittest.TestCase):
    def setUp(self):
        f = SavedWorkflowIntegration(); f.setUp(); self.f = f
        f.f.plan.update(goal='guide', prompt='Synthetic reviewed prompt', knowledgeVersion='synthetic-knowledge')
        f.bindings['translationReceipt'] = 'synthetic-reviewed-receipt'
        text = '# Test\n\ndeclares\ntools-used: escalate_to_human\n\n### Phase 1 - Help\ntools: escalate_to_human\n'
        sha = hashlib.sha256(text.encode()).hexdigest()
        scope = f.f.guard['scope']
        f.proof.pop('buildContract')
        f.proof['reviewedPlaybook'] = {'scope':scope, 'id':'fixture', 'ref':'fixture.md',
                                      'content':text, 'sha256':sha, 'evidenceRef':'synthetic-review'}
        self.capture = {'schema':'ats.ghl.actions-capture.v1', 'scope':scope, 'locationId':scope['locationId'],
                        'revision':scope['revision'], 'goal':'guide', 'knowledgeVersion':'synthetic-knowledge',
                        'promptDigest':digest(f.f.plan['prompt']), 'translationReceipt':'synthetic-reviewed-receipt',
                        'playbookRef':'fixture.md', 'playbookSha256':sha, 'buildPromptRef':'synthetic-prompt'}
        f.client.agent_action_capture = lambda plan, agent_id: self.capture

    def test_producer_flows_through_real_draft_and_saved_validator(self):
        contract = produce_contract(self.f.f.plan, self.f.proof, self.capture, self.f.bindings)
        self.assertEqual(contract['trigger']['prefix'], 'TEST-')
        self.assertIn('ats_saved_trigger_guard', contract['acceptance']['must_pass'])
        self.assertEqual(self.f.run_check(draft=True)[1]['verdict'], 'UNVERIFIED')
        self.assertEqual(self.f.run_check(obs=self.f.obs)[1]['verdict'], 'PASS')

    def test_mismatched_review_scope_content_receipt_and_prior_contract_block(self):
        for case in ('content', 'scope', 'receipt', 'legacy'):
            proof, capture = copy.deepcopy(self.f.proof), copy.deepcopy(self.capture)
            if case == 'content': proof['reviewedPlaybook']['content'] += ' altered'
            elif case == 'scope': capture['scope']['locationId'] = 'other'
            elif case == 'receipt': capture['translationReceipt'] = 'other'
            else: proof['buildContract'] = {'trigger': {'kind': None}}
            with self.subTest(case=case), self.assertRaises(InstallationBlocked):
                produce_contract(self.f.f.plan, proof, capture, self.f.bindings)

if __name__ == '__main__': unittest.main()
