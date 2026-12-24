"""Synthetic local-only owner-request tests; no live approval or provider."""
import copy, importlib.util, json, os, pathlib, sqlite3, tempfile, unittest, urllib.request
from contextlib import closing
from unittest.mock import patch
SKILL = pathlib.Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(SKILL))
from crm import session_request as module
from crm.journal import InstallationBlocked
from crm.session_decision import fields

class RequestTests(unittest.TestCase):
 def setUp(self):
  spec = importlib.util.spec_from_file_location('synthetic_session', SKILL/'tests/test_session_binding.py')
  fixture = importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
  self.f=fixture.NonpilotSession('test_only_current_approved_scoped_registry_capture_is_read');self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.folder=pathlib.Path(self.temp.name).resolve()
  self.profile={'tenantId':'tenant1','installationId':'installation1','locationId':'location1','companyId':'company1','workspaceId':'workspace1','permissionRevision':self.f.permission,'ownerSubject':'owner@example.test','ownerChatId':'1234567','companyName':'Synthetic Company','locationName':'Synthetic Company','commandOrigin':'https://cc.example.test','domain':'page.example.test','publicBase':'https://visits.example.test/api/ad-to-text','lines':['+12025550100'],'calendars':[],'pilotOnly':False}
  self.write('profile-fields.json',self.profile);self.write('observation.json',self.f.review)
  dbpath=self.folder/'board.db'
  with closing(sqlite3.connect(dbpath)) as db, db:
   db.executescript('CREATE TABLE companies(id TEXT); CREATE TABLE workspaces(id TEXT,company_id TEXT,archived_at TEXT); CREATE TABLE company_ghl_bindings(company_id TEXT,ghl_location_id TEXT);')
   db.execute('INSERT INTO companies VALUES (?)',('company1',));db.execute('INSERT INTO workspaces VALUES (?,?,NULL)',('workspace1','company1'));db.execute('INSERT INTO company_ghl_bindings VALUES (?,?)',('company1','location1'))
  dbpath.chmod(0o600)
  registration={'cc.example.test':{'kind':'self','tenantId':'tenant1','companyId':'company1','installationId':'installation1','subjects':['owner@example.test']}}
  env={'MC_TENANT_ID':'tenant1','MC_COMPANY_ID':'company1','MC_INSTALLATION_ID':'installation1','MC_TENANT_REGISTRY_JSON':json.dumps(registration,separators=(',',':')),'DATABASE_PATH':str(dbpath),'CC_PUBLIC_URL':'https://cc.example.test','OPENCLAW_OWNER_CHAT_ID':'1234567','AD_TO_TEXT_PILOT_ONLY':'0'}
  path=self.folder/'command-center.env';path.write_text('\n'.join(k+'='+v for k,v in env.items())+'\n');path.chmod(0o600)
 def write(self,name,obj):
  path=self.folder/name;path.write_text(json.dumps(obj));path.chmod(0o600);return path
 def prepare(self):return module.prepare(self.folder,self.folder/'observation.json')
 def test_outputs_exact_owner_approval_fields_without_network(self):
  with patch.object(urllib.request,'urlopen') as network:
   result=self.prepare()
  self.assertEqual(result,fields(self.f.review));self.assertEqual(set(result),{'kind','location_id','action','object_key','plan_sha256','title','summary'});network.assert_not_called()
  self.assertEqual(result['kind'],'automation_write');self.assertEqual(result['action'],'managed-session-bind')
 def test_wrong_account_stale_or_secret_bearing_observation_refused(self):
  for change in (lambda x:x['scope'].update(companyId='foreign'),lambda x:x.update(expiresAt=1),lambda x:x['independent']['user'].update(token='fictional'),lambda x:x['independent']['user'].update(email='other@example.test')):
   item=copy.deepcopy(self.f.review);change(item);self.write('observation.json',item)
   with self.subTest(change=change),self.assertRaises((ValueError,InstallationBlocked)):self.prepare()
 def test_pilot_or_unregistered_profile_refused(self):
  for change in ({'pilotOnly':True,'pilotContactIds':['contact1']},{'ownerSubject':'other@example.test'}):
   self.write('profile-fields.json',{**self.profile,**change})
   with self.subTest(change=change),self.assertRaises((ValueError,InstallationBlocked)):self.prepare()
if __name__=='__main__':unittest.main(verbosity=2)
