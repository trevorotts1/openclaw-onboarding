"""Synthetic, offline nonpilot principal binding checks."""
import copy, importlib.util, json, os, pathlib, sqlite3, tempfile, time, unittest, urllib.request
from datetime import datetime, timezone, timedelta
from contextlib import closing
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('pilot_fixtures',ROOT/'tests/test_principal_binding.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
from crm import principal_binding as pb,registry
from crm.journal import InstallationBlocked,digest

class NonpilotSession(unittest.TestCase):
 def setUp(self):
  self.helper=mod.PrincipalTests('test_real_sdk_accepts_only_paired_identity_and_token');self.helper.setUp();self.addCleanup(self.helper.doCleanups)
  h=self.helper; now=int(time.time());self.scope=h.scope;self.permission='existing-permission-revision'
  obs={'principalDigest':digest(['user1','owner@example.test']),'providerCompanyId':'provider1','locationId':'location1','companyId':'company1','workspaceId':'workspace1','tenantId':'tenant1','installationId':'installation1','pilotOnly':False}
  self.review={'schema':'ats.skill44.session-binding.v1','scope':self.scope,'permissionRevision':self.permission,'ownerSubject':'owner@example.test','observed':obs,'observedAt':now,'expiresAt':now+1200,'evidenceRef':'synthetic-independent-observation',
   'independent':{'source':'managed account current user','observedAt':now,'matchedSessionUser':True,'locationInRoles':True,'user':{'id':'user1','email':'owner@example.test','companyId':'provider1','locationIds':['location1']},'location':{'id':'location1','companyId':'provider1'}}}
  from crm.session_decision import fields
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=pathlib.Path(tmp.name).resolve();self.board=self.root/'board.db';self.approval='syntheticapproval1234'
  f=fields(self.review);stamp=lambda delta:(datetime.now(timezone.utc)+timedelta(seconds=delta)).isoformat()
  with closing(sqlite3.connect(self.board)) as db, db:
   db.executescript("CREATE TABLE approval_requests(request_id,tenant_id,kind,location_id,action,object_key,plan_sha256,title,summary,status,decided_by,decided_at,expires_at,approval_id); CREATE TABLE launch_approvals(approval_id,tenant_id,client_identity_ref,kind,plan_hash,scope,expires_at,revoked,source_message_ref);")
   db.execute('INSERT INTO approval_requests VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('syntheticrequest1234','tenant1',f['kind'],f['location_id'],f['action'],f['object_key'],f['plan_sha256'],f['title'],f['summary'],'approved','owner@example.test',stamp(-5),stamp(300),self.approval))
   db.execute('INSERT INTO launch_approvals VALUES (?,?,?,?,?,?,?,?,?)',(self.approval,'tenant1','owner@example.test',f['kind'],'sha256:'+f['plan_sha256'],json.dumps({'location_id':f['location_id'],'action':f['action'],'object_key':f['object_key']}),stamp(1200),0,'approval-request:syntheticrequest1234'))
  self.board.chmod(0o600)
  self.ccenv=self.root/'cc.env'; self.ccenv.write_text('\n'.join(['MC_TENANT_ID=tenant1','MC_COMPANY_ID=company1','MC_INSTALLATION_ID=installation1','MC_TENANT_REGISTRY_JSON={}','DATABASE_PATH='+str(self.board),'CC_PUBLIC_URL=https://cc.example.test','OPENCLAW_OWNER_CHAT_ID=1234567','AD_TO_TEXT_PILOT_ONLY=0'])+'\n');self.ccenv.chmod(0o600)
  self.env={'AD_TO_TEXT_SESSION_BOARD_DB':str(self.board),'AD_TO_TEXT_SESSION_APPROVAL_ID':self.approval,'AD_TO_TEXT_PILOT_ONLY' :'0','AD_TO_TEXT_CRM_PERMISSION_REVISION':self.permission,'AD_TO_TEXT_MANAGED_SESSION_SHA256':digest(self.review)}
  p=patch.dict(os.environ,self.env);p.start();self.addCleanup(p.stop)
 def bind(self,review=None):
  return pb.bind_transport(type(self.helper.transport)(),self.review if review is None else review,scope=self.scope,permission=self.permission,company='provider1',tenant='tenant1',installation='installation1')
 def test_real_sdk_paired_nonpilot_token_and_no_retry(self):
  opener,calls=self.helper.opener([{'user_id':'user1','id_token':'synthetic-token'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   t=self.bind();self.assertEqual(t.get_token(),'synthetic-token')
   with patch.object(t,'_do_request',return_value=None) as request:
    with self.assertRaises(InstallationBlocked):t.request('POST','/synthetic',{})
    self.assertEqual(request.call_count,1)
  self.assertEqual(len(calls),1)
 def test_missing_wrong_changed_or_pilot_downgrade_refused(self):
  for mutate in (lambda x:x['independent'].update(matchedSessionUser=False),lambda x:x['independent']['user'].update(id='wrong'),lambda x:x['independent']['location'].update(id='wrong'),lambda x:x['observed'].update(pilotOnly=True),lambda x:x.update(expiresAt=int(time.time())-1),lambda x:x['independent']['user'].update(token='forbidden')):
   b=copy.deepcopy(self.review);mutate(b)
   with self.subTest(keys=list(b)),patch.dict(os.environ,{'AD_TO_TEXT_MANAGED_SESSION_SHA256':digest(b)}),self.assertRaises((InstallationBlocked,ValueError)):self.bind(b)
  for env in ({'AD_TO_TEXT_PILOT_ONLY':'1'},{'AD_TO_TEXT_MANAGED_SESSION_SHA256':'0'*64},{'AD_TO_TEXT_CRM_PERMISSION_REVISION':'setup-abc'}):
   with patch.dict(os.environ,env),self.assertRaises(InstallationBlocked):self.bind()
  opener,_=self.helper.opener([{'user_id':'wrong','id_token':'synthetic'}])
  with patch.object(urllib.request,'build_opener',return_value=opener):
   with self.assertRaises(InstallationBlocked):self.bind().get_token()
 def test_nonpilot_session_still_lasts_thirty_minutes(self):
  now=int(time.time())
  def check(age,life):
   b=copy.deepcopy(self.review);b['observedAt']=b['independent']['observedAt']=now-age;b['expiresAt']=now-age+life
   pb.validate_session(b,scope=self.scope,permission=self.permission,company='provider1',tenant='tenant1',installation='installation1',now=now)
  check(29*60,30*60)
  # 31 minutes old is refused even with a two-hour lifetime; a longer lifetime is refused even when fresh.
  for age,life in ((31*60,2*60*60),(0,30*60+1)):
   with self.subTest(age=age,life=life),self.assertRaises(InstallationBlocked):check(age,life)
 def test_board_decision_must_remain_valid(self):
  from crm.session_decision import verify
  verify(self.board,self.approval,self.review,'tenant1','owner@example.test')
  for table,column,value in [('launch_approvals','revoked',1),('launch_approvals','client_identity_ref','other'),('launch_approvals','plan_hash','sha256:'+'0'*64),('approval_requests','status','pending'),('approval_requests','decided_by','other'),('approval_requests','title','misleading'),('launch_approvals','tenant_id','foreign'),('launch_approvals','scope','{}'),('launch_approvals','source_message_ref','fake'),('launch_approvals','expires_at','2000-01-01T00:00:00+00:00')]:
   with closing(sqlite3.connect(self.board)) as db, db:
    old=db.execute('SELECT '+column+' FROM '+table).fetchone()[0];db.execute('UPDATE '+table+' SET '+column+'=?',(value,))
   with self.subTest(table=table,column=column),self.assertRaises(InstallationBlocked):self.bind().get_token()
   with closing(sqlite3.connect(self.board)) as db, db:db.execute('UPDATE '+table+' SET '+column+'=?',(old,))
  with self.assertRaises(InstallationBlocked):verify(self.board,'forgedapproval123',self.review,'tenant1','owner@example.test')
 def test_only_current_approved_scoped_registry_capture_is_read(self):
  with tempfile.TemporaryDirectory() as name:
   directory=pathlib.Path(name); entry={'section':'skill44','value':{'principalBinding':self.review},'evidenceRef':self.review['evidenceRef'],'approvalRef':self.approval,'observedAt':self.review['observedAt'],'approved':True}
   registry.assemble(directory,{'schema':registry.PATCH,'scope':self.scope,'permissionRevision':self.permission,'observations':[entry]})
   self.assertEqual(registry.approved_session_binding(directory,self.scope,self.permission),self.review)
   from provision import nonpilot_session_anchor
   profile={'pilotOnly':False,'companyId':'company1','workspaceId':'workspace1','locationId':'location1','tenantId':'tenant1','installationId':'installation1','permissionRevision':self.permission,'ownerSubject':'owner@example.test'}
   config={'nonpilotSessionScope':self.scope,'nonpilotSessionSha256':digest(self.review),'commandCenterEnvFile':str(self.ccenv)};inputs={'writer':{'AD_TO_TEXT_CRM_CAPTURE_REGISTRY':str(directory)}}
   self.assertEqual(nonpilot_session_anchor(config,profile,inputs,None),{
    'AD_TO_TEXT_MANAGED_SESSION_SHA256':digest(self.review),'AD_TO_TEXT_SESSION_APPROVAL_ID':self.approval,
    'AD_TO_TEXT_SESSION_BOARD_DB':str(self.board)})
   for changes in ({'pilotOnly':True},{'ownerSubject':'wrong@example.test'},{'tenantId':'wrong'}):
    with self.subTest(changes=changes),self.assertRaises((InstallationBlocked,ValueError)):nonpilot_session_anchor(config,{**profile,**changes},inputs,None)
   self.assertIsNone(nonpilot_session_anchor({},profile,inputs,None))
   with self.assertRaises(InstallationBlocked):registry.approved_session_binding(directory,{**self.scope,'companyId':'foreign'},self.permission)
   with self.assertRaises(InstallationBlocked):registry.approved_session_binding(directory,self.scope,self.permission,now=self.review['observedAt']+86401)
if __name__=='__main__':unittest.main()
