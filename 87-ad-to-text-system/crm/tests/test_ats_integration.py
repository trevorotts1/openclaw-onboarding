import copy,importlib.util,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).resolve().parents[3];sys.path.insert(0,str(root/'87-ad-to-text-system'))
from crm.managed import ManagedClient
from crm.provider import workflow_digest
from crm.journal import InstallationBlocked
from crm.ats_bridge import expected_ats_trigger
spec=importlib.util.spec_from_file_location('fixture',root/'87-ad-to-text-system/crm/tests/test_production.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
engpath=root/'38-conversational-ai-system/tools/playbook_engine.py'
if engpath.exists():
 spec=importlib.util.spec_from_file_location('eng',engpath);eng=importlib.util.module_from_spec(spec);spec.loader.exec_module(eng)
verifier=root/'44-convert-and-flow-operator'
@unittest.skipUnless(engpath.exists() and (verifier/'tools/validate_graph.py').exists(), 'Requires adjacent Skill 44 source')
class SavedWorkflowIntegration(unittest.TestCase):
 def setUp(self):
  f=fixture.ClaimGraphTests();f.setUp();self.f=f
  self.bindings={**f.bindings,'workflowId':'workflow','workflowFolderId':'folder','workflowApi':'managed','workflowDigest':workflow_digest(f.graph)}
  self.obs={'id':'workflow','status':'draft','workflowFolderId':'folder','definition':copy.deepcopy(f.graph)}
  trigger=expected_ats_trigger(f.plan)
  parsed=eng.parse_playbook('# Test\n\ndeclares\ntools-used: escalate_to_human\n\n### Phase 1 - Help\ntools: escalate_to_human\n')
  self.contract=eng.write_build_contract(parsed,'fixture','fixture.md',ats_trigger=trigger)
  self.proof={'scope':f.guard['scope'],'prefix':'TEST-','line':f.plan['number'],'formIds':[],'guardDominatesAssignment':True,'soleRoute':True,'captureEvidenceRef':'fixture','buildContract':self.contract,'dependencyManifest':{}}
  client=ManagedClient.__new__(ManagedClient);client.scope=f.guard['scope'];client.routes={'workflowDriver':'skill44-draft'}
  client._section=lambda name:self.proof if name=='skill44' else f.guard
  client.workflow_capture=lambda plan,bindings:f.capture
  self.client=client
 def run_check(self,draft=False,obs=None):
  with patch.dict(os.environ,{'AD_TO_TEXT_SKILL44_ROOT':str(verifier)}):return self.client.check_workflow_graph(self.f.plan,self.bindings,self.f.graph,draft=draft,saved_observed=obs)
 def test_full_draft_compiler_and_saved_handoff_use_the_same_graph(self):
  from crm import skill44
  self.f.plan['name']='Synthetic workflow';self.proof['workflowFolderId']='folder'
  self.f.capture.update(guardBinding=self.f.guard,driver='skill44-draft',trigger=skill44.TRIGGER)
  self.f.capture['nodes']['assignment']=skill44.ASSIGNMENT
  with patch.dict(os.environ,{'AD_TO_TEXT_SKILL44_ROOT':str(verifier)}):
   draft=skill44.compile_draft(self.client,self.f.plan,self.bindings)
   self.assertEqual(len(draft['templates']),6)
   graph=skill44.definition(draft['templates'],draft['trigger'],draft['allowMultiple'])
   self.bindings['workflowDigest']=workflow_digest(graph)
   observed={'id':'workflow','status':'draft','workflowFolderId':'folder','definition':graph}
   _,result=self.client.check_workflow_graph(self.f.plan,self.bindings,graph,saved_observed=observed)
   self.assertEqual((result['verdict'],result['ats_saved_trigger_guard']),('PASS','passed'))
 def test_skill44_callback_blocks_rehashed_assignment_metadata_drift(self):
  from crm import skill44
  from crm.ats_bridge import saved_graph_check
  spec=importlib.util.spec_from_file_location('validator',verifier/'tools/validate_graph.py')
  validator=importlib.util.module_from_spec(spec);spec.loader.exec_module(validator)
  self.f.plan['name']='Test workflow';self.proof['workflowFolderId']='folder'
  self.f.capture.update(guardBinding=self.f.guard,driver='skill44-draft',trigger=skill44.TRIGGER)
  self.f.capture['nodes']['assignment']=skill44.ASSIGNMENT
  draft=skill44.compile_draft(self.client,self.f.plan,self.bindings)
  graph=skill44.definition(draft['templates'],draft['trigger'],draft['allowMultiple'])
  for action_type,expected in (('INTERNAL',('PASS','passed')),('EXTERNAL',('FAIL','failed'))):
   with self.subTest(action_type=action_type):
    graph['actions'][3]['workflowsActionType']=action_type
    bound={**self.bindings,'workflowDigest':workflow_digest(graph)}
    observed={**self.obs,'definition':graph}
    callback=saved_graph_check(self.client,self.f.plan,bound,observed)
    result=validator.validate_build_contract(self.contract,{},False,'fixture',ats_saved_graph_check=callback)
    self.assertEqual((result['verdict'],result['ats_saved_trigger_guard']),expected)
 def test_older_skill44_fails_closed_with_clear_compatibility_error(self):
  with tempfile.TemporaryDirectory() as temp:
   tool=Path(temp)/'tools';tool.mkdir();(tool/'validate_graph.py').write_text('def validate_build_contract(contract, manifest, manifest_missing, contract_path): return {}\n')
   with patch.dict(os.environ,{'AD_TO_TEXT_SKILL44_ROOT':temp}):
    for draft,obs in ((True,None),(False,self.obs)):
     with self.subTest(draft=draft),self.assertRaisesRegex(InstallationBlocked,'lacks saved ATS graph verification'):
      self.client.check_workflow_graph(self.f.plan,self.bindings,self.f.graph,draft=draft,saved_observed=obs)
 def test_draft_unverified_and_saved_pass(self):
  graph,deps=self.run_check(draft=True);self.assertEqual(deps['verdict'],'UNVERIFIED');self.assertEqual(deps['ats_saved_trigger_guard'],'unverified')
  graph,deps=self.run_check(obs=self.obs);self.assertEqual(deps['verdict'],'PASS');self.assertEqual(deps['ats_saved_trigger_guard'],'passed')
 def test_missing_manifest_dependency_and_wrong_contract_fail(self):
  for change in ('manifest','dependency','legacy','wrongprefix'):
   old=copy.deepcopy(self.proof)
   if change=='manifest':self.proof.pop('dependencyManifest')
   elif change=='dependency':self.proof['buildContract']['tags']['applies']=['synthetic-missing']
   elif change=='legacy':self.proof['buildContract']['trigger']={'kind':None,'tag':None}
   else:self.proof['buildContract']['trigger']['prefix']='NOPE-'
   with self.subTest(change=change),self.assertRaises(InstallationBlocked):self.run_check(draft=True)
   self.proof=old
 def test_saved_missing_wrong_identity_or_changed_graph_fails(self):
  for obs in (None,{**self.obs,'id':'other'},{**self.obs,'definition':{**self.obs['definition'],'targetActionId':'assignment'}}):
   with self.subTest(obs=bool(obs)),self.assertRaises(InstallationBlocked):self.run_check(obs=obs)
if __name__=='__main__':unittest.main(verbosity=2)
