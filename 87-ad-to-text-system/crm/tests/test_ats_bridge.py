import copy,importlib.util,os,sys,unittest
from pathlib import Path
from unittest.mock import patch
skill=Path(__file__).resolve().parents[2];sys.path.insert(0,str(skill))
from crm.provider import workflow_digest
from crm.journal import InstallationBlocked
from crm import skill44
spec=importlib.util.spec_from_file_location('crm.ats_bridge',skill/'crm/ats_bridge.py');bridge=importlib.util.module_from_spec(spec);spec.loader.exec_module(bridge)
spec=importlib.util.spec_from_file_location('graph_fixture',skill/'crm/tests/test_production.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
class TestBridge(unittest.TestCase):
 def setUp(self):
  f=fixture.ClaimGraphTests();f.setUp();self.f=f
  self.bindings={**f.bindings,'workflowId':'workflow','workflowFolderId':'folder','workflowApi':'managed','workflowDigest':workflow_digest(f.graph)}
  self.obs={'id':'workflow','status':'draft','workflowFolderId':'folder','definition':f.graph}
  self.trigger={'kind':'ats.customer-replied.v1','channel':'SMS','direction':'inbound','operator':'contains','prefix':'TEST-','reentry':'once-per-campaign','scope':{k:v for k,v in f.guard['scope'].items() if k!='revision'},'revision':4}
  class Client:
   scope=f.guard['scope'];routes={'workflowDriver':'skill44-draft'}
   def check_location(self):pass
   def workflow_capture(self,plan,bindings):return f.capture
   def _section(self,section):return f.guard
  self.client=Client()
 def call(self,trigger=None,readback=None,obs=None):
  result=copy.deepcopy(self.obs if readback is None else readback)
  class Reader:
   def __init__(self,client):pass
   def observed(self,identifier):assert identifier=='workflow';return result
  with patch.object(skill44,'Workflow',side_effect=AssertionError('bridge must not issue provider calls')):return bridge.saved_graph_check(self.client,self.f.plan,self.bindings,result if obs is None else obs)(trigger or self.trigger)
 def test_matching_real_verifier(self):self.assertIs(self.call(),True)
 def test_wrong_scope_and_bool_revision(self):
  for t in ({**self.trigger,'prefix':'EVIL-'},{**self.trigger,'revision':True}):
   with self.assertRaises(InstallationBlocked):self.call(trigger=t)
 def test_changed_readback_and_wrong_workflow_rejected(self):
  for obj in ({**self.obs,'id':'other'},{**self.obs,'definition':{**self.obs['definition'],'targetActionId':'assignment'}}):
   with self.assertRaises(InstallationBlocked):self.call(readback=obj)
 def test_guard_bypass_fails_even_if_digests_match(self):
  bad=copy.deepcopy(self.obs);bad['definition']['edges'][1]['to']='assignment';self.bindings['workflowDigest']=workflow_digest(bad['definition'])
  with self.assertRaises(InstallationBlocked):self.call(obs=bad,readback=bad)
if __name__=='__main__':unittest.main(verbosity=2)
