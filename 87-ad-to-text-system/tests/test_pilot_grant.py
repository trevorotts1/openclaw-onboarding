import copy
from pathlib import Path
import sys
import time
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from crm.routes import ROUTES
from pilot_permissions import FLAGS,REQUIRED,reconcile
from pilot_scope import digest
from pilot_grant import compile_grant


class PilotGrantTests(unittest.TestCase):
    def setUp(self):
        self.now=int(time.time()); n=self.now
        self.owner=dict(pilotOnly=True,pilotContactIds=['contact1'],lines=['+12025550100'],companyName='Company',locationName='Company',locationId='location1',companyId='company1',workspaceId='workspace1',ownerSubject='owner@example.test')
        self.plan=dict(enabled=False,tenantId='tenant1',installationId='installation1')
        self.account=dict(pilotOnly=True,locationName='Company',locationId='location1',providerCompanyId='provider1')
        self.contact=dict(locationId='location1',contactId='contact1')
        location=dict(id='location1',name='Company',companyId='provider1')
        user=dict(id='user1',email='owner@example.test',companyId='provider1',roles=dict(role='admin',locationIds=['location1']),permissions=dict(FLAGS),scopes=sorted(REQUIRED),scopesAssignedToOnly=[])
        independent=dict(source='managed account current user',matchedSessionUser=True,locationInRoles=True,providerCompanyId='provider1',locationId='location1',installationId='installation1',scopes=sorted(REQUIRED),permissions=dict(FLAGS),observedAt=n)
        pilot=dict(id='contact1',locationId='location1')
        self.permissions=dict(schema='ats.pilot-permissions-input.v1',evidenceRef='private-observation',observedAt=n-1,expiresAt=n+3600,location=location,principal='user1',user=user,independent=independent,pilot=pilot)
        revision=reconcile(self.owner,self.plan,self.account,location,'user1',user,independent,self.contact,pilot)['permissionRevision']
        scope=dict(companyId='company1',workspaceId='workspace1',locationId='location1',campaignId='12345678-1234-1234-1234-123456789012',revision=2)
        routes=dict(scope=scope,installationId='installation1',permissionRevision=revision,connectionRef='private-connection',operations={})
        for family,ops in ROUTES.items():
            routes[family]='managed'
            for op in ops:routes['operations'][family+'.'+op]=dict(method='managed',permitted=True,evidenceRef='observation',schemaRef='native-schema',observedAt=n-1,expiresAt=n+3000)
        routes['workflowDriver']='skill44-draft'
        self.routes=dict(schema='ats.pilot-routes-evidence.v1',reviewed=True,observedAt=n-1,expiresAt=n+3000,evidenceRef='private-review',routes=routes)
        self.decision=dict(schema='ats.pilot-owner-decision.v1',approved=True,pilotOnly=True,ownerSubject=self.owner['ownerSubject'],tenantId='tenant1',installationId='installation1',companyId='company1',workspaceId='workspace1',locationId='location1',contactId='contact1',receivingNumber='+12025550100',consentConfirmed=True,restartEveryMatchingText=True,permissionRevision=revision,routeEvidenceSha256=digest(self.routes),campaignId=scope['campaignId'],campaignRevision=2,decisionRef='owner-decision',consentRef='consent-evidence',observedAt=n-1,expiresAt=n+2400)
        self.setup=dict(schema='ats.pilot-setup.v1',pilotOnly=True,enabled=False,scope={**{k:self.owner[k] for k in ('companyId','workspaceId','locationId','ownerSubject','pilotContactIds','lines')},'tenantId':'tenant1','installationId':'installation1','domain':'page.example.test','publicBase':'https://visits.example.test/api/ad-to-text'})
    def compile(self):
        return compile_grant(self.owner,self.plan,self.account,self.contact,self.setup,self.permissions,self.routes,self.decision,self.now)
    def test_reviewed_narrow_input_stays_disabled(self):
        grant,services=self.compile()
        self.assertFalse(grant['enabled']);self.assertFalse(grant['releaseAuthorized']);self.assertFalse(grant['messagingAuthorized']);self.assertFalse(grant['crmWritesVerified']);self.assertTrue(services['pilotEveryMessage']);self.assertTrue(services['permissionRevision'].startswith('managed-'));self.assertEqual(grant['expiresAt'],self.now+2400)
    def test_45_minute_old_observation_compiles_and_caps_the_grant_at_two_hours(self):
        # Every other expiry outlasts the cap, so the observation alone sets expiresAt.
        later=self.now+20000
        self.permissions['expiresAt']=self.decision['expiresAt']=self.routes['expiresAt']=later
        for row in self.routes['routes']['operations'].values():row['expiresAt']=later
        self.decision['routeEvidenceSha256']=digest(self.routes)
        independent=self.permissions['independent']
        independent['observedAt']=self.now-45*60
        self.assertEqual(self.compile()[0]['expiresAt'],independent['observedAt']+2*60*60)
        for stamp in (self.now-2*60*60-1,self.now+1):
            independent['observedAt']=stamp
            with self.subTest(age=self.now-stamp),self.assertRaises(ValueError):self.compile()
    def test_wrong_scope_contact_line_owner_and_missing_consent_fail(self):
        for field,value in [('companyId','other'),('contactId','other'),('receivingNumber','+12025550199'),('ownerSubject','other'),('consentConfirmed',False),('restartEveryMatchingText',False),('approved',False)]:
            with self.subTest(field=field):
                old=self.decision[field];self.decision[field]=value
                with self.assertRaises(Exception):self.compile()
                self.decision[field]=old
    def test_expired_future_or_unreviewed_evidence_fails(self):
        for obj,key,val in [(self.decision,'expiresAt',self.now),(self.permissions,'observedAt',self.now+1),(self.routes,'reviewed',False)]:
            old=obj[key];obj[key]=val
            with self.assertRaises(Exception):self.compile()
            obj[key]=old
    def test_missing_denied_stale_or_mismatched_operation_fails(self):
        key='workflowApi.definition'
        for field,value in [('permitted',False),('schemaRef',''),('expiresAt',self.now),('method','v3')]:
            row=self.routes['routes']['operations'][key];old=row[field];row[field]=value;self.decision['routeEvidenceSha256']=digest(self.routes)
            with self.assertRaises(Exception):self.compile()
            row[field]=old
        self.decision['routeEvidenceSha256']=digest(self.routes)
        del self.routes['routes']['operations'][key];self.decision['routeEvidenceSha256']=digest(self.routes)
        with self.assertRaises(Exception):self.compile()
    def test_unbound_route_and_setup_revision_refused(self):
        self.routes['routes']['scope']['companyId']='foreign';self.decision['routeEvidenceSha256']=digest(self.routes)
        with self.assertRaises(Exception):self.compile()
        self.routes['routes']['scope']['companyId']='company1';self.routes['routes']['permissionRevision']='setup-fake';self.decision['routeEvidenceSha256']=digest(self.routes)
        with self.assertRaises(Exception):self.compile()
    def test_incomplete_provider_scopes_and_restricted_contact_refused(self):
        self.permissions['user']['scopes'].remove('workflows.write')
        with self.assertRaises(Exception):self.compile()

    def test_consumer_recomputes_scope_and_rejects_changed_or_expired_grant(self):
        import json,sqlite3,tempfile
        from unittest.mock import patch
        from pilot_grant import validate_candidate
        with tempfile.TemporaryDirectory() as name:
            parent=Path(name);folder=parent/'owner';board=folder/'isolated-owner';candidate=parent/'candidate'
            for d in (folder,board,candidate):d.mkdir(mode=0o700)
            def put(path,value):
                path.write_text(json.dumps(value));path.chmod(0o600)
            db=board/'db.sqlite';con=sqlite3.connect(db)
            con.execute('CREATE TABLE ats_campaign(id TEXT,company TEXT,workspace TEXT,location TEXT,revision INTEGER,status TEXT)')
            scope=self.routes['routes']['scope'];con.execute('INSERT INTO ats_campaign VALUES (?,?,?,?,?,?)',(scope['campaignId'],'company1','workspace1','location1',2,'Draft'));con.commit();con.close();db.chmod(0o600)
            marker=board/'prepared.json';put(marker,{})
            put(folder/'pilot-scope.json',self.setup);put(parent/'account.json',self.account);put(parent/'contact-ref.json',self.contact);put(board/'registered-line.json',{'matched':True})
            grant,services=self.compile()
            for name,value in [('permissions.json',self.permissions),('routes.json',self.routes),('decision.json',self.decision),('grant.json',grant),('pilot-services.json',services)]:put(candidate/name,value)
            inputs=(self.plan,self.owner,None,None,None,None)
            with patch('pilot_grant.prepared_inputs',return_value=(inputs,marker,db)),patch('pilot_grant.line_receipt',return_value={'matched':True}):
                self.assertEqual(validate_candidate(folder,candidate,services),grant)
                put(candidate/'pilot-services.json',{**services,'pilotEveryMessage':False})
                with self.assertRaises(Exception):validate_candidate(folder,candidate,services)
                put(candidate/'pilot-services.json',services)
                with patch('pilot_grant.time.time',return_value=self.now+7201),patch('pilot_permissions.time.time',return_value=self.now+7201):
                    with self.assertRaises(Exception):validate_candidate(folder,candidate,services)
                con=sqlite3.connect(db);con.execute("UPDATE ats_campaign SET revision=3");con.commit();con.close()
                with self.assertRaises(Exception):validate_candidate(folder,candidate,services)
