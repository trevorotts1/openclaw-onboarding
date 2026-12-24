"""Synthetic tests for folder operator's independently approved principal."""
import copy, importlib.util, json, os, pathlib, tempfile, unittest, urllib.request
from unittest.mock import patch
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('session_fixture',ROOT/'tests/test_session_binding.py');fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
from crm import registry
from crm.journal import InstallationBlocked
from crm.workflow_folder import reviewed_operator

class FolderBinding(unittest.TestCase):
 def setUp(self):
  self.f=fixture.NonpilotSession('test_only_current_approved_scoped_registry_capture_is_read');self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=pathlib.Path(self.tmp.name).resolve();self.registry=self.root/'registry';self.registry.mkdir(mode=0o700)
  self.scope=self.f.scope;self.profile={'pilotOnly':False,'companyId':'company1','workspaceId':'workspace1','locationId':'location1','tenantId':'tenant1','installationId':'installation1','permissionRevision':self.f.permission,'ownerSubject':'owner@example.test'}
  self.account={k:self.profile[k] for k in ('companyId','workspaceId','locationId','tenantId','installationId','permissionRevision')}
  self.config={'installationId':'installation1','registration':{k:self.profile[k] for k in ('tenantId','companyId','installationId','ownerSubject')},'nonpilotSessionScope':self.scope,'nonpilotSessionSha256':registry.digest(self.f.review)}
  p=self.root/'provision-fields.json';p.write_text(json.dumps(self.config));p.chmod(0o600)
  entry={'section':'skill44','value':{'principalBinding':self.f.review},'evidenceRef':self.f.review['evidenceRef'],'approvalRef':self.f.approval,'observedAt':self.f.review['observedAt'],'approved':True}
  registry.assemble(self.registry,{'schema':registry.PATCH,'scope':self.scope,'permissionRevision':self.f.permission,'observations':[entry]})
  ccenv=self.root/'command-center.env';ccenv.write_text(self.f.ccenv.read_text());ccenv.chmod(0o600)
  self.env={'AD_TO_TEXT_CRM_CAPTURE_REGISTRY':str(self.registry),'AD_TO_TEXT_CRM_PERMISSION_REVISION':self.f.permission,'GOHIGHLEVEL_LOCATION_ID':'location1'}
  p=patch.dict(os.environ,self.env);p.start();self.addCleanup(p.stop)
 def op(self):return type(self.f.helper.transport)()
 def test_reviewed_inventory_and_write_use_attested_transport_without_retry(self):
  opener,calls=self.f.helper.opener([{'user_id':'user1','id_token':'synthetic'}]);transport=self.op()
  with patch.object(urllib.request,'build_opener',return_value=opener):
   with reviewed_operator(self.root,self.profile,self.account,'provider1',transport):
    with patch.object(transport,'_do_request',return_value=None) as call:
     with self.assertRaises(InstallationBlocked):transport.request('POST','/synthetic',{})
     self.assertEqual(call.call_count,1)
  self.assertEqual(len(calls),1)
 def test_unreviewed_wrong_owner_company_and_principal_fail_closed(self):
  for profile,company in (({**self.profile,'ownerSubject':'foreign@example.test'},'provider1'),(self.profile,'foreign')):
   with self.subTest(company=company),self.assertRaises((InstallationBlocked,ValueError)):
    with reviewed_operator(self.root,profile,self.account,company,self.op()):pass
  config_path=self.root/'provision-fields.json'
  for forged in ({k:v for k,v in self.config.items() if k!='nonpilotSessionSha256'}, {**self.config,'nonpilotSessionSha256':'0'*64}):
   config_path.write_text(json.dumps(forged))
   with self.assertRaises(InstallationBlocked):
    with reviewed_operator(self.root,self.profile,self.account,'provider1',self.op()):pass
  config_path.write_text(json.dumps(self.config))
  opener,_=self.f.helper.opener([{'user_id':'wrong','id_token':'synthetic'}]);transport=self.op()
  with patch.object(urllib.request,'build_opener',return_value=opener):
   with reviewed_operator(self.root,self.profile,self.account,'provider1',transport):
    with self.assertRaises(InstallationBlocked):transport.get_token()
  with patch.dict(os.environ,{'AD_TO_TEXT_CRM_CAPTURE_REGISTRY':str(self.root/'missing'),'AD_TO_TEXT_MANAGED_SESSION_SHA256':'0'*64}):
   with self.assertRaises((InstallationBlocked,ValueError)):
    with reviewed_operator(self.root,self.profile,self.account,'provider1',self.op()):pass
if __name__=='__main__':unittest.main()
