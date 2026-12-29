"""Synthetic offline principal binding tests; no live credentials or network."""
import copy,importlib.util,io,json,os,pathlib,sys,tempfile,time,types,unittest,urllib.request
from contextlib import redirect_stdout
from unittest.mock import Mock,patch
ROOT=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location('pilot_fixture',ROOT/'tests/test_pilot_grant.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from crm import principal_binding as pb, skill44, workflow_inventory as inventory
from crm.journal import InstallationBlocked
from pilot_grant import compile_grant
class PrincipalTests(unittest.TestCase):
 def setUp(self):
  self.fx=fixture.PilotGrantTests();self.fx.setUp();f=self.fx
  grant,_=compile_grant(f.owner,f.plan,f.account,f.contact,f.setup,f.permissions,f.routes,f.decision)
  self.binding=pb.prepare(f.owner,f.plan,f.account,f.contact,f.setup,f.permissions,f.routes,f.decision,grant)
  self.scope=grant['scope'];self.perm=grant['permissionRevision'];self.company='provider1'
  self.env={'GOHIGHLEVEL_LOCATION_ID':'location1','GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN':'synthetic-refresh',
    'GOHIGHLEVEL_FIREBASE_API_KEY':'synthetic-key','AD_TO_TEXT_SKILL44_ROOT':str(pathlib.Path.home()/'.openclaw/skills/44-convert-and-flow-operator'),
    'AD_TO_TEXT_TENANT_ID':'tenant1','AD_TO_TEXT_COMPANY_ID':'company1','AD_TO_TEXT_WORKSPACE_ID':'workspace1',
    'AD_TO_TEXT_INSTALLATION_ID':'installation1','AD_TO_TEXT_CRM_PERMISSION_REVISION':self.perm,'AD_TO_TEXT_PILOT_ONLY':'1',
    'AD_TO_TEXT_PILOT_GRANT_SHA256':pb.digest(grant)}
  p=patch.dict(os.environ,self.env,clear=True);p.start();self.addCleanup(p.stop)
  skill44.load_engine()
  from cli_anything.gohighlevel.internal.transport import InternalTransport
  self.transport=InternalTransport()
 def bind(self,binding=None):
  return pb.bind_transport(self.transport,self.binding if binding is None else binding,scope=self.scope,
    permission=self.perm,company=self.company,tenant='tenant1',installation='installation1')
 def opener(self,rows):
  calls=[]
  class Response:
   def __init__(self,record):self.raw=json.dumps(record).encode()
   def __enter__(self):return self
   def __exit__(self,*_):pass
   def read(self,n):return self.raw[:n]
  class Opener:
   def open(self,req,timeout):
    calls.append((req.get_method(),req.full_url.split('?')[0],timeout));return Response(rows.pop(0))
  return Opener(),calls
 def test_alias_session_stays_bound_across_cached_calls(self):
  os.environ.pop('GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN')
  os.environ['GHL_FIREBASE_REFRESH_TOKEN']='  synthetic-legacy  '
  skill44.load_engine()
  opener,calls=self.opener([{'user_id':'user1','id_token':'synthetic-paired-token'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   transport=self.bind()
   self.assertEqual(transport.get_token(),'synthetic-paired-token')
   os.environ['CAF_FIREBASE_REFRESH_TOKEN']='different-session'
   with self.assertRaises(InstallationBlocked):transport.get_token()
  self.assertEqual(len(calls),1)
 def test_real_sdk_accepts_only_paired_identity_and_token(self):
  opener,calls=self.opener([{'user_id':'user1','id_token':'synthetic-paired-token'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   transport=self.bind();self.assertEqual(transport.get_token(),'synthetic-paired-token');self.assertEqual(transport.get_token(),'synthetic-paired-token')
  self.assertEqual(calls,[('POST','https://securetoken.googleapis.com/v1/token',10)])
 def test_missing_wrong_conflicting_or_changed_principal_fails(self):
  for response in ({'id_token':'synthetic'}, {'user_id':'wrong','id_token':'synthetic'},
                   {'user_id':'user1','localId':'wrong','id_token':'synthetic'}, {'user_id':'user1'}):
   with self.subTest(responseKeys=sorted(response)):
    opener,_=self.opener([response]);t=type(self.transport)()
    with patch.object(urllib.request,'build_opener',return_value=opener):
     pb.bind_transport(t,self.binding,scope=self.scope,permission=self.perm,company=self.company,tenant='tenant1',installation='installation1')
     with self.assertRaises(InstallationBlocked):t.get_token()
  opener,_=self.opener([{'user_id':'user1','id_token':'first'}, {'user_id':'wrong','id_token':'second'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   t=self.bind();self.assertEqual(t.get_token(),'first');t._token_time=0
   with self.assertRaises(InstallationBlocked):t.get_token()
 def test_pilot_observation_lasts_two_hours(self):
  now=int(time.time())
  def check(age,life):
   b=copy.deepcopy(self.binding);stamp=now-age
   b['observedAt']=b['permissions']['independent']['observedAt']=stamp
   b['expiresAt']=b['grant']['expiresAt']=stamp+life
   b['grant']['permissionEvidenceSha256']=pb.digest(b['permissions'])
   with patch.dict(os.environ,{'AD_TO_TEXT_PILOT_GRANT_SHA256':pb.digest(b['grant'])}):
    pb.validate(b,scope=self.scope,permission=self.perm,company=self.company,tenant='tenant1',installation='installation1',now=now)
  check(45*60,2*60*60)
  for age,life in ((2*60*60+1,2*60*60),(-1,2*60*60),(45*60,2*60*60+1)):
   with self.subTest(age=age,life=life),self.assertRaises(InstallationBlocked):check(age,life)
 def test_missing_stale_modified_or_wrong_scope_fails_before_auth(self):
  for mutate in (lambda x:x.pop('observed'),lambda x:x.update(expiresAt=int(time.time())-1),
    lambda x:x['observed'].update(principalDigest='0'*64),lambda x:x.update(ownerSubject='other@example.test'),
    lambda x:x['scope'].update(campaignId='different')):
   b=copy.deepcopy(self.binding);mutate(b)
   with self.subTest(mutation=mutate),patch.object(urllib.request,'build_opener') as network:
    with self.assertRaises(InstallationBlocked):self.bind(b)
    network.assert_not_called()
 def test_grant_anchor_binds_permission_evidence_and_timestamps(self):
  variants=[]
  for change in (lambda x:x['permissions']['independent'].update(observedAt=x['observedAt']+1),
                 lambda x:x.update(observedAt=x['observedAt']+1),
                 lambda x:x['grant'].update(expiresAt=x['expiresAt']+1),
                 lambda x:x.update(expiresAt=x['expiresAt']+1),
                 lambda x:x['permissions'].update(principal='other'),
                 lambda x:x['grant'].update(releaseAuthorized=True)):
   candidate=copy.deepcopy(self.binding);change(candidate);variants.append(candidate)
  for candidate in variants:
   with self.subTest(keys=sorted(candidate)),patch.object(urllib.request,'build_opener') as network:
    with self.assertRaises(InstallationBlocked):self.bind(candidate)
    network.assert_not_called()
  for anchor in ('','0'*64):
   with patch.dict(os.environ,{'AD_TO_TEXT_PILOT_GRANT_SHA256':anchor}), self.assertRaises(InstallationBlocked):self.bind()
 def test_environment_credential_change_blocks_cached_token(self):
  opener,_=self.opener([{'user_id':'user1','id_token':'first'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   t=self.bind();self.assertEqual(t.get_token(),'first')
   with patch.dict(os.environ,{'GOHIGHLEVEL_FIREBASE_REFRESH_TOKEN':'other'}):
    with self.assertRaises(InstallationBlocked):t.get_token()
   with patch.dict(os.environ,{'AD_TO_TEXT_CRM_PERMISSION_REVISION':'managed-'+'0'*64}):
    with self.assertRaises(InstallationBlocked):t.get_token()
 def test_prepare_requires_exact_approved_grant_and_evidence(self):
  f=self.fx;grant,_=compile_grant(f.owner,f.plan,f.account,f.contact,f.setup,f.permissions,f.routes,f.decision)
  with self.assertRaises(InstallationBlocked):pb.prepare(f.owner,f.plan,f.account,f.contact,f.setup,f.permissions,f.routes,f.decision,{**grant,'ownerSubject':'other'})
  modified=copy.deepcopy(f.permissions);modified['principal']='other'
  with self.assertRaises((ValueError,InstallationBlocked)):pb.prepare(f.owner,f.plan,f.account,f.contact,f.setup,modified,f.routes,f.decision,grant)
 def test_inventory_child_uses_attested_real_sdk_and_scope(self):
  import requests
  observed=[]
  opener,_=self.opener([{'user_id':'user1','id_token':'inventory-token'}])
  def fake(method,url,**kw):
   observed.append((method,kw.get('allow_redirects'),kw['headers'].get('token-id')))
   return types.SimpleNamespace(status_code=200,headers={},content=json.dumps({'count':1,'rows':[{'id':'ref','name':'sample','locationId':'location1','type':'workflow','deleted':False}]}).encode())
  request={'location':'location1','company':'provider1','reference':'ref','binding':self.binding};out=io.StringIO()
  with patch.object(sys,'stdin',io.StringIO(json.dumps(request))),patch.object(urllib.request,'urlopen'),patch.object(urllib.request,'build_opener',return_value=opener),patch.object(requests,'request',side_effect=fake),redirect_stdout(out):
   inventory._child()
   with self.assertRaises(InstallationBlocked):requests.request('POST','https://backend.leadconnectorhq.com/workflow/location1/list?type=workflow')
   with self.assertRaises(InstallationBlocked):requests.request('GET','https://different.example/workflow/location1/list?type=workflow')
  self.assertEqual(json.loads(out.getvalue()),[{'id':'ref','name':'sample'}]);self.assertEqual(observed,[('GET',False,'inventory-token')]*2)
 def test_inventory_rejects_missing_and_wrong_managed_identity(self):
  import requests
  for bad in (None,'wrong'):
   request={'location':'location1','company':'provider1','reference':'ref','binding':self.binding}
   if bad is None:request.pop('binding')
   opener,_=self.opener([{'user_id':'wrong','id_token':'synthetic'}])
   with self.subTest(bad=bad),patch.object(sys,'stdin',io.StringIO(json.dumps(request))),patch.object(urllib.request,'urlopen'),patch.object(urllib.request,'build_opener',return_value=opener),patch.object(requests,'request') as network:
    with self.assertRaises(InstallationBlocked):inventory._child()
    network.assert_not_called()
 def test_writer_installs_bound_transport(self):
  client=types.SimpleNamespace(location='location1',scope=self.scope,profile={'permissionRevision':self.perm},routes={'installationId':'installation1'},_section=lambda name:{'target':{'providerCompanyId':'provider1'},'skill44':{'reference':{'workflowId':'ref'},'principalBinding':self.binding}}[name])
  opener,_=self.opener([{'user_id':'wrong','id_token':'synthetic'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   workflow=skill44.Workflow(client)
   with self.assertRaises(InstallationBlocked):workflow.op.transport.get_token()
 def test_approved_registry_roundtrip_and_tampering(self):
  from crm import registry
  capture={'reference':{'workflowId':'ref'},'principalBinding':self.binding}
  entry={'section':'skill44','value':capture,'evidenceRef':'synthetic-evidence','approvalRef':'synthetic-approval',
         'observedAt':time.time(),'approved':True}
  packet={'schema':registry.PATCH,'scope':self.scope,'permissionRevision':self.perm,'observations':[entry]}
  with tempfile.TemporaryDirectory() as folder:
   directory=pathlib.Path(folder);registry.assemble(directory,packet)
   profile,_=registry.profile(directory,self.scope,self.perm)
   self.assertEqual(profile['skill44']['principalBinding'],self.binding)
   self.bind(profile['skill44']['principalBinding'])
   damaged=copy.deepcopy(profile['skill44']['principalBinding']);damaged['observedAt']+=1
   with self.assertRaises(InstallationBlocked):self.bind(damaged)
 def test_nonpilot_or_unreviewed_principal_cannot_enter_managed_path(self):
  with patch.dict(os.environ,{'AD_TO_TEXT_PILOT_ONLY':'0'}),self.assertRaises(InstallationBlocked):self.bind()
  b=copy.deepcopy(self.binding);b['grant']['pilotOnly']=False
  with patch.dict(os.environ,{'AD_TO_TEXT_PILOT_GRANT_SHA256':pb.digest(b['grant'])}),self.assertRaises(InstallationBlocked):self.bind(b)
  client=types.SimpleNamespace(location='location1',scope=self.scope,profile={'permissionRevision':self.perm},routes={'installationId':'installation1'},check_location=lambda:None,_section=lambda name:{'target':{'providerCompanyId':'provider1'},'skill44':{'reference':{'workflowId':'ref'}}}[name])
  with patch.object(urllib.request,'build_opener') as network:
   with self.assertRaises(InstallationBlocked):skill44.read_reference(client,'ref')
   network.assert_not_called()
 def test_uncertain_write_keeps_reconciliation_reads_available(self):
  opener,_=self.opener([{'user_id':'user1','id_token':'synthetic-token'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   transport=self.bind()
   with patch.object(transport,'_do_request',side_effect=[
     {'_error':True,'http_code':None,'message':'raw provider error'}, [], [], {'id':'saved'}
   ]) as send:
    with self.assertRaises(InstallationBlocked) as failure:
     transport.request('POST','/workflow',{'name':'draft'})
    self.assertNotIn('raw provider error',str(failure.exception))
    for _ in range(2):
     self.assertEqual(transport.request('GET','/triggers'),[])
    with self.assertRaises(InstallationBlocked):
     transport.request('PUT','/workflow/saved',{'version':2})
    self.assertEqual(send.call_count,3)
    transport._ats_reset_mutation_guard()
    self.assertEqual(transport.request('PUT','/workflow/saved',{'version':2}),{'id':'saved'})

 def test_real_sdk_writer_does_not_retry_provider_auth_failure(self):
  from cli_anything.gohighlevel.internal import adapter
  from cli_anything.gohighlevel.utils import safety_gate
  client=types.SimpleNamespace(location='location1',scope=self.scope,profile={'permissionRevision':self.perm},routes={'installationId':'installation1'},_section=lambda name:{'target':{'providerCompanyId':'provider1'},'skill44':{'reference':{'workflowId':'ref'},'principalBinding':self.binding}}[name])
  opener,calls=self.opener([{'user_id':'user1','id_token':'first'},{'user_id':'wrong','id_token':'second'}]); sent=[]
  with patch.object(urllib.request,'build_opener',return_value=opener),patch.object(adapter.degrade,'is_write_disabled',return_value=False),patch.object(adapter,'step_backoff'),patch.object(safety_gate,'check_write'):
   w=skill44.Workflow(client)
   def fake(method,path,body,token):sent.append((method,token));return None
   with patch.object(w.op.transport,'_do_request',side_effect=fake):
    with self.assertRaises(InstallationBlocked):w.op.create_workflow('synthetic','folder')
  self.assertEqual(sent,[('POST','first')]);self.assertEqual(len(calls),1)
if __name__=='__main__':unittest.main(verbosity=2)
