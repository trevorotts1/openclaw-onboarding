"""Synthetic, offline nonpilot principal binding checks."""
import copy, importlib.util, os, pathlib, tempfile, time, unittest, urllib.request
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
  self.env={'AD_TO_TEXT_PILOT_ONLY':'0','AD_TO_TEXT_CRM_PERMISSION_REVISION':self.permission,'AD_TO_TEXT_MANAGED_SESSION_SHA256':digest(self.review)}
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
 def test_only_current_approved_scoped_registry_capture_is_read(self):
  with tempfile.TemporaryDirectory() as name:
   directory=pathlib.Path(name); entry={'section':'skill44','value':{'principalBinding':self.review},'evidenceRef':self.review['evidenceRef'],'approvalRef':'synthetic-approval','observedAt':self.review['observedAt'],'approved':True}
   registry.assemble(directory,{'schema':registry.PATCH,'scope':self.scope,'permissionRevision':self.permission,'observations':[entry]})
   self.assertEqual(registry.approved_session_binding(directory,self.scope,self.permission),self.review)
   from provision import nonpilot_session_anchor
   profile={'pilotOnly':False,'companyId':'company1','workspaceId':'workspace1','locationId':'location1','tenantId':'tenant1','installationId':'installation1','permissionRevision':self.permission,'ownerSubject':'owner@example.test'}
   config={'nonpilotSessionScope':self.scope,'nonpilotSessionSha256':digest(self.review)};inputs={'writer':{'AD_TO_TEXT_CRM_CAPTURE_REGISTRY':str(directory)}}
   self.assertEqual(nonpilot_session_anchor(config,profile,inputs,None),digest(self.review))
   for changes in ({'pilotOnly':True},{'ownerSubject':'wrong@example.test'},{'tenantId':'wrong'}):
    with self.subTest(changes=changes),self.assertRaises((InstallationBlocked,ValueError)):nonpilot_session_anchor(config,{**profile,**changes},inputs,None)
   self.assertIsNone(nonpilot_session_anchor({},profile,inputs,None))
   with self.assertRaises(InstallationBlocked):registry.approved_session_binding(directory,{**self.scope,'companyId':'foreign'},self.permission)
   with self.assertRaises(InstallationBlocked):registry.approved_session_binding(directory,self.scope,self.permission,now=self.review['observedAt']+86401)
if __name__=='__main__':unittest.main()
