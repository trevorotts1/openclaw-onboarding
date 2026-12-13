#!/usr/bin/env python3
"""Offline launch contract: fresh state, real SQLite identity, no deployment/network."""
import concurrent.futures, importlib.util, json, os, sqlite3, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('launch',ROOT/'32-command-center-setup/scripts/interview-launch.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Launch(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.state=self.root/'workspace/.workforce-build-state.json';self.app=self.root/'app';self.app.mkdir()
    def tearDown(self):
        if os.environ.get('KEEP_LAUNCH_FIXTURE') == '1' and self._testMethodName == 'test_real_prebuild_uuid_company':
            self.tmp._finalizer.detach()
            print('ISOLATED_LAUNCH_FIXTURE='+str(self.root.resolve()))
        else:self.tmp.cleanup()
    def initialize(self,env=None):m.initialize(self.state,'client-a','Client A','owner@example.test',env or {})
    def test_fresh_atomic_resume(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(lambda _:self.initialize(),range(4)))
        before=json.loads(self.state.read_text());self.initialize();after=json.loads(self.state.read_text())
        for k in ['companyId','installationId','tenantId','buildId']:self.assertEqual(before[k],after[k])
        self.assertEqual(after['buildType'],'standard-first');self.assertEqual(after['operatorConsent']['source'],'operator-prebuild')
        self.assertIs(after['interviewComplete'],False);self.assertNotIn('buildCompletedAt',after);self.assertNotIn('interviewProgress',after)
    def test_foreign_and_corrupt_unchanged(self):
        self.initialize();before=self.state.read_bytes()
        with self.assertRaises(ValueError):self.initialize({'MC_COMPANY_ID':'foreign'})
        self.assertEqual(before,self.state.read_bytes());self.state.write_text('{')
        with self.assertRaises(ValueError):self.initialize()
        self.assertEqual(self.state.read_text(),'{')
    def test_legacy_not_converted(self):
        self.state.parent.mkdir();self.state.write_text(json.dumps({'companySlug':'client-a','companyId':'legacy-id','buildType':'legacy','interviewComplete':False,'interviewProgress':{'saved':'answer'}}))
        self.initialize();s=json.loads(self.state.read_text());self.assertEqual(s['buildType'],'legacy');self.assertNotIn('operatorConsent',s);self.assertEqual(s['interviewProgress'],{'saved':'answer'})
    def test_existing_state_gets_command_center_url(self):
        # A box initialized before the URL was seeded on every path: the tunnel
        # host must never be empty (create-tunnel.sh aborts pre-POST on it).
        self.state.parent.mkdir();self.state.write_text(json.dumps({'companySlug':'client-a','companyId':'legacy-id','buildType':'legacy','interviewComplete':False}))
        self.initialize();self.assertEqual(json.loads(self.state.read_text())['commandCenterUrl'],'https://client-a.zerohumanworkforce.com')
        s=json.loads(self.state.read_text());s['commandCenterUrl']='https://custom.example.test';self.state.write_text(json.dumps(s))
        self.initialize();self.assertEqual(json.loads(self.state.read_text())['commandCenterUrl'],'https://custom.example.test')
    def test_real_db_and_environment_binding(self):
        self.initialize();(self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        m.provision(self.state,self.app,self.root,{})
        with sqlite3.connect(self.app/'mission-control.db') as db:db.execute('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE)')
        m.bind_database(self.state,self.app);m.bind_database(self.state,self.app)
        s=json.loads(self.state.read_text());values=m.env_read(self.app/'.env.local')
        with sqlite3.connect(self.app/'mission-control.db') as db:self.assertEqual(db.execute('SELECT id,slug FROM companies').fetchall(),[(s['companyId'],'client-a')])
        self.assertEqual(values['MC_COMPANY_ID'],s['companyId']);self.assertNotEqual(s['companyId'],'client-a')
        self.assertEqual(values['OPENCLAW_WORKSPACE_ROOT'],str(self.state.parent.resolve()))
        self.assertNotIn('commandCenterPublicOrigin',s)
    def test_provision_never_writes_an_access_email_list(self):
        from urllib.parse import urlsplit
        for email in ('Owner@Example.test','pending+owner@example.test'):
            with self.subTest(email=email):
                self.initialize();state=json.loads(self.state.read_text());state['contactEmail']=email;self.state.write_text(json.dumps(state))
                (self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n')
                m.provision(self.state,self.app,self.root,{})
                entry=json.loads(m.env_read(self.app/'.env.local')['MC_TENANT_REGISTRY_JSON'])[urlsplit(state['commandCenterUrl']).hostname]
                self.assertNotIn('subjects',entry);self.assertNotIn('issuer',entry);self.assertNotIn('audience',entry)
                self.tearDown();self.setUp()
    def test_reprovision_preserves_completed_state_and_access_selectors(self):
        self.initialize();state=json.loads(self.state.read_text())
        state.update(interviewComplete=True,interviewCompletedAt='2026-06-20T12:00:44Z')
        self.state.write_text(json.dumps(state))
        from urllib.parse import urlsplit
        host=urlsplit(state['commandCenterUrl']).hostname
        registration=dict(kind='self',**{k:state[k] for k in ('tenantId','companyId','installationId')},subjects=['owner@example.test','opaque-user-id'],allowedEmails=['owner@example.test'],issuer='https://access.example.test',audience='test-audience')
        envfile=self.app/'.env.local'
        envfile.write_text(m.encode_assignment('MC_API_TOKEN','fixture-token')+'\n'+m.encode_assignment('MC_TENANT_REGISTRY_JSON',json.dumps({host:registration}))+'\n')
        for _ in range(2):
            m.provision(self.state,self.app,self.root,{})
            values=m.env_read(envfile);saved=json.loads(self.state.read_text())
            self.assertEqual(json.loads(values['MC_TENANT_REGISTRY_JSON'])[host],registration)
            self.assertEqual(values['MC_API_TOKEN'],'fixture-token')
            self.assertIs(saved['interviewComplete'],True)
            self.assertEqual(saved['interviewCompletedAt'],'2026-06-20T12:00:44Z')
    def test_nonempty_unidentified_company_root_not_adopted(self):
        self.initialize();(self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        foreign=self.root/'unidentified';foreign.mkdir();(foreign/'owner-content.md').write_text('preserve')
        with self.assertRaises(ValueError):m.provision(self.state,self.app,self.root,{'ZERO_HUMAN_COMPANY_DIR':str(foreign)})
        self.assertFalse((foreign/'company-config.json').exists());self.assertEqual((foreign/'owner-content.md').read_text(),'preserve')
    def test_existing_config_requires_all_identity_aliases_to_match(self):
        self.initialize();state=json.loads(self.state.read_text());own=state['companyId']
        company=self.root/'selected-company';company.mkdir();config=company/'company-config.json'
        envfile=self.app/'.env.local';envfile.write_text('MC_API_TOKEN=fixture-token\n# preserve operator text\n')
        original_env=envfile.read_bytes();original_state=self.state.read_bytes()
        cases=[{}, {'company_id':'foreign'}, {'id':'foreign'}, {'companyId':own,'company_id':'foreign'},
               {'company_id':own,'id':'foreign'}, {'companyId':own,'companySlug':'other'},
               {'companyId':own,'companySlug':'client-a','company_slug':'other'}, {'companyId':own,'slug':'other'},
               {'companyId':own,'id':None}, {'companyId':own,'slug':''}]
        for payload in cases:
            with self.subTest(payload=payload):
                config.write_text(json.dumps(payload));before=config.read_bytes()
                with self.assertRaises(ValueError):m.provision(self.state,self.app,self.root,{'ZERO_HUMAN_COMPANY_DIR':str(company)})
                self.assertEqual(config.read_bytes(),before);self.assertEqual(envfile.read_bytes(),original_env);self.assertEqual(self.state.read_bytes(),original_state)
        config.write_text(json.dumps({'id':own,'company_id':own,'company_slug':'client-a','ownerNote':'preserve'}));before=config.read_bytes()
        m.provision(self.state,self.app,self.root,{'ZERO_HUMAN_COMPANY_DIR':str(company)})
        self.assertEqual(config.read_bytes(),before)
        self.assertIn('MC_PERSONA_COMPANY_CONTEXTS_JSON',m.env_read(envfile))
        foreign_config=self.root/'foreign-context.json';foreign_config.write_text(json.dumps({'company_id':'foreign'}))
        values=m.env_read(envfile);contexts=json.loads(values['MC_PERSONA_COMPANY_CONTEXTS_JSON']);contexts[own]['companyConfig']=str(foreign_config)
        values['MC_PERSONA_COMPANY_CONTEXTS_JSON']=json.dumps(contexts)
        envfile.write_text('\n'.join(key+'='+json.dumps(value) for key,value in values.items())+'\n')
        before_env=envfile.read_bytes();before_state=self.state.read_bytes();before_foreign=foreign_config.read_bytes()
        with self.assertRaises(ValueError):m.provision(self.state,self.app,self.root,{'ZERO_HUMAN_COMPANY_DIR':str(company)})
        self.assertEqual(envfile.read_bytes(),before_env);self.assertEqual(self.state.read_bytes(),before_state);self.assertEqual(foreign_config.read_bytes(),before_foreign)
    def test_shared_company_slug_rejected(self):
        self.initialize();(self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n');m.provision(self.state,self.app,self.root,{})
        with sqlite3.connect(self.app/'mission-control.db') as db:
            db.execute('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE)');db.execute("INSERT INTO companies VALUES('foreign','Other','client-a')")
        with self.assertRaises(ValueError):m.bind_database(self.state,self.app)
    def test_two_installations_distinct(self):
        self.initialize();other=self.root/'other/state.json';m.initialize(other,'client-b','Client B','b@example.test',{})
        a=json.loads(self.state.read_text());b=json.loads(other.read_text())
        for key in ('companyId','tenantId','installationId','buildId'):self.assertNotEqual(a[key],b[key])
    @unittest.skipUnless(os.environ.get('RUN_LAUNCH_PREBUILD_FIXTURE') == '1','full canonical prebuild opt-in')
    def test_real_prebuild_uuid_company(self):
        self.initialize();(self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n');m.provision(self.state,self.app,self.root,{})
        with sqlite3.connect(self.app/'mission-control.db') as db:
            db.executescript('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE,industry TEXT,config TEXT); CREATE TABLE workspaces(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE,description TEXT,icon TEXT,company_id TEXT,archived_at TEXT);')
        m.bind_database(self.state,self.app)
        from unittest.mock import patch
        fixture_env=dict(os.environ,HOME=str(self.root/'home'),OPENCLAW_ROOT=str(self.root),PATH='/opt/homebrew/bin:'+os.environ['PATH'])
        (Path(fixture_env['HOME'])/'.openclaw').mkdir(parents=True)
        with patch.dict(os.environ,fixture_env,clear=True):m.prebuild(self.state,self.app,self.root)
        state=json.loads(self.state.read_text());receipt=state['standardPrebuild']['foundationVerification']
        self.assertEqual(set(receipt['workspaceSlugs']),set(state['standardPrebuild']['prebuiltDepartments']))
        with sqlite3.connect(self.app/'mission-control.db') as db:
            lanes={row[0] for row in db.execute('SELECT slug FROM workspaces WHERE company_id=?',(state['companyId'],))}
        self.assertTrue({'app-development','engineering'}.issubset(lanes))
        self.assertTrue(any(a['path']=='departments.json' for a in receipt['artifacts']))
        self.assertIs(state['interviewComplete'],False);self.assertNotIn('buildCompletedAt',state)
    def test_deployed_script_layout_resolves_selected_installation(self):
        import shutil
        from unittest.mock import patch
        installed=self.root/'oc';scripts=installed/'skills/32-command-center-setup/scripts';scripts.mkdir(parents=True)
        shutil.copy2(ROOT/'32-command-center-setup/scripts/interview-launch.py',scripts/'interview-launch.py')
        for name in ('23-ai-workforce-blueprint','shared-utils','22-book-to-persona-coaching-leadership-system'):
            (installed/'skills'/name).symlink_to(ROOT/name,target_is_directory=True)
        (installed/'scripts').mkdir();shutil.copy2(ROOT/'scripts/prebuild-standard-workforce.py',installed/'scripts/prebuild-standard-workforce.py')
        spec=importlib.util.spec_from_file_location('installed_launch',scripts/'interview-launch.py');deployed=importlib.util.module_from_spec(spec);spec.loader.exec_module(deployed)
        self.initialize();(self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n');deployed.provision(self.state,self.app,installed,{})
        class CommandCaptured(Exception):pass
        def capture(command,env,check):
            self.assertEqual(Path(command[1]),installed/'scripts/prebuild-standard-workforce.py')
            self.assertEqual(env['ONBOARDING_SKILLS_ROOT'],str((installed/'skills').resolve()))
            self.assertEqual(env['SKILL23_SCRIPTS_DIR'],str((installed/'skills').resolve()/'23-ai-workforce-blueprint/scripts'))
            raise CommandCaptured()
        with patch.object(deployed.subprocess,'run',side_effect=capture):
            with self.assertRaises(CommandCaptured):deployed.prebuild(self.state,self.app,installed)
        if os.environ.get('RUN_LAUNCH_PREBUILD_FIXTURE') == '1':
            shutil.copy2(ROOT/'32-command-center-setup/scripts/seed-workspaces.py',scripts/'seed-workspaces.py')
            with sqlite3.connect(self.app/'mission-control.db') as db:
                db.executescript('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE,industry TEXT,config TEXT); CREATE TABLE workspaces(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE,description TEXT,icon TEXT,company_id TEXT,archived_at TEXT);')
            deployed.bind_database(self.state,self.app)
            fixture_env=dict(os.environ,HOME=str(self.root/'home'),OPENCLAW_ROOT=str(installed),PATH='/opt/homebrew/bin:'+os.environ['PATH'])
            (Path(fixture_env['HOME'])/'.openclaw').mkdir(parents=True)
            with patch.dict(os.environ,fixture_env,clear=True):deployed.prebuild(self.state,self.app,installed)
            self.assertEqual(json.loads(self.state.read_text())['standardPrebuild']['foundationVerification']['status'],'verified')
    def test_invite_without_send_flag_never_delivers(self):
        """B18 (2026-12-13): the invite stage without an explicit send request
        must not invoke the sender at all (repair re-runs send nothing), and
        must record sendRequested=false so the log matches the send ledger.
        With send=True the sender runs and the state records the delivery."""
        from unittest.mock import patch
        self.initialize();state=json.loads(self.state.read_text());ids={k:state[k] for k in ('companyId','tenantId','installationId')}
        state['commandCenterPublicOrigin']=dict(ids,origin=state['commandCenterUrl'],verified=True,protocol='interview-launch.v1')
        state['commandCenterTenantVerification']=dict(ids,ready=True)
        self.state.write_text(json.dumps(state))
        scripts=self.root/'skills/23-ai-workforce-blueprint/scripts';scripts.mkdir(parents=True)
        sender=scripts/'send-interview-link.sh'
        sender.write_text("#!/bin/bash\necho called >> \"$OPENCLAW_WORKSPACE_ROOT/invocations\"\npython3 - <<'STUB2'\nimport json,os,time\nfrom pathlib import Path\nws=Path(os.environ['OPENCLAW_WORKSPACE_ROOT']);state=json.loads((ws/'.workforce-build-state.json').read_text())\nreceipt={k:state[k] for k in ('companyId','tenantId','installationId')}\nreceipt.update(invitationExpiresAt=int(time.time())+900,status='accepted',messageId='fixture-message',recipientHash='fixture-recipient-hash',origin=state['commandCenterUrl'])\np=ws/'company-discovery/.interview-link-sends.log.receipt.json';p.parent.mkdir(exist_ok=True);p.write_text(json.dumps(receipt))\nSTUB2\n")
        fake_location=str(self.root/'skills/32-command-center-setup/scripts/interview-launch.py')
        with patch.object(m,'__file__',fake_location):
            # Default (no send): silent. No sender invocation, no receipt, truthful state.
            m.invite(self.state,self.root)
            self.assertFalse((self.state.parent/'invocations').exists())
            self.assertFalse((self.state.parent/'company-discovery/.interview-link-sends.log.receipt.json').exists())
            inv=json.loads(self.state.read_text())['interviewLaunch']['invitation']
            self.assertFalse(inv['sendRequested']);self.assertEqual(inv['status'],'none')
            # Explicit send: delivers once, records delivery truthfully.
            m.invite(self.state,self.root,send=True)
            self.assertEqual((self.state.parent/'invocations').read_text().splitlines(),['called'])
            inv=json.loads(self.state.read_text())['interviewLaunch']['invitation']
            self.assertTrue(inv['sendRequested']);self.assertEqual(inv['delivered'],'sent-this-run')
            self.assertEqual(inv['messageId'],'fixture-message')
    def test_bind_database_writes_company_name_into_config_placeholder(self):
        """B19 (2026-12-13): bind-database writes the owner company name into
        BOTH stores — the companies row and config/company-config.json when it
        still carries the shipped "Your Company" placeholder. A non-placeholder
        name is never overwritten."""
        self.initialize();state=json.loads(self.state.read_text())
        (self.app/'config').mkdir(parents=True)
        (self.app/'config/company-config.json').write_text(json.dumps({'companyName':'Your Company','industry':'x'}))
        (self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        m.provision(self.state,self.app,self.root,{})
        with sqlite3.connect(self.app/'mission-control.db') as db:db.execute('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE)')
        m.bind_database(self.state,self.app)
        with sqlite3.connect(self.app/'mission-control.db') as db:self.assertEqual(db.execute('SELECT name FROM companies').fetchall(),[(state['companyName'],)])
        self.assertEqual(json.loads((self.app/'config/company-config.json').read_text())['companyName'],state['companyName'])
        # Operator-set name preserved byte-for-byte.
        (self.app/'config/company-config.json').write_text(json.dumps({'companyName':'Operator Set Name'}))
        m.bind_database(self.state,self.app)
        self.assertEqual(json.loads((self.app/'config/company-config.json').read_text())['companyName'],'Operator Set Name')
    def test_automatic_invitation_runs_sender_only_after_readiness_once(self):
        from unittest.mock import patch
        self.initialize();state=json.loads(self.state.read_text());ids={k:state[k] for k in ('companyId','tenantId','installationId')}
        state['commandCenterPublicOrigin']=dict(ids,origin=state['commandCenterUrl'],verified=True,protocol='interview-launch.v1')
        state['commandCenterTenantVerification']=dict(ids,ready=True)
        self.state.write_text(json.dumps(state))
        scripts=self.root/'skills/23-ai-workforce-blueprint/scripts';scripts.mkdir(parents=True)
        sender=scripts/'send-interview-link.sh'
        sender.write_text("""#!/bin/bash
python3 - <<'STUB'
import json,os,time,sys
from pathlib import Path
ws=Path(os.environ['OPENCLAW_WORKSPACE_ROOT']);state=json.loads((ws/'.workforce-build-state.json').read_text())
p=ws/'company-discovery/.interview-link-sends.log.receipt.json'
if p.exists() and os.environ.get('INTERVIEW_INVITATION_AUTOMATIC')=='1':sys.exit(7)
with (ws/'invocations').open('a') as log:log.write('called\\n')
receipt={k:state[k] for k in ('companyId','tenantId','installationId')}
receipt.update(invitationExpiresAt=int(time.time())+900,status='accepted',messageId='fixture-message',recipientHash='fixture-recipient-hash',origin=state['commandCenterUrl'])
p=ws/'company-discovery/.interview-link-sends.log.receipt.json';p.parent.mkdir(exist_ok=True);p.write_text(json.dumps(receipt))
STUB
""")
        fake_location=str(self.root/'skills/32-command-center-setup/scripts/interview-launch.py')
        with patch.object(m,'__file__',fake_location):
            unready=dict(state);unready['commandCenterTenantVerification']=dict(ids,ready=False);self.state.write_text(json.dumps(unready))
            with self.assertRaises(ValueError):m.invite(self.state,self.root)
            self.assertFalse((self.state.parent/'invocations').exists())
            foreign=dict(state);foreign['commandCenterPublicOrigin']=dict(state['commandCenterPublicOrigin'],companyId='foreign');self.state.write_text(json.dumps(foreign))
            with self.assertRaises(ValueError):m.invite(self.state,self.root)
            self.assertFalse((self.state.parent/'invocations').exists())
            self.state.write_text(json.dumps(dict(state,interviewComplete=True)));m.invite(self.state,self.root)
            self.assertFalse((self.state.parent/'invocations').exists())
            self.state.write_text(json.dumps(state));m.invite(self.state,self.root,send=True);m.invite(self.state,self.root,send=True)
        self.assertEqual((self.state.parent/'invocations').read_text().splitlines(),['called'])
        self.assertEqual(json.loads(self.state.read_text())['interviewLaunch']['invitation']['messageId'],'fixture-message')
        receipt_path=self.state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        expired=json.loads(receipt_path.read_text());expired['invitationExpiresAt']=1;receipt_path.write_text(json.dumps(expired))
        with patch.object(m,'__file__',fake_location):
            with self.assertRaisesRegex(ValueError,'renewal-required'):m.invite(self.state,self.root,send=True)
        self.assertEqual((self.state.parent/'invocations').read_text().splitlines(),['called'])
        self.assertEqual(json.loads(self.state.read_text())['interviewLaunch']['invitation']['status'],'renewal-required')
        # A Command Center whose links stay valid until the interview is
        # complete records no deadline at all. The launcher must read that as a
        # live invitation, not as one that has run out; a missing field still
        # means renewal, so absence and null stay distinguishable.
        completion_bound=json.loads(receipt_path.read_text());completion_bound['invitationExpiresAt']=None;receipt_path.write_text(json.dumps(completion_bound))
        with patch.object(m,'__file__',fake_location):m.invite(self.state,self.root,send=True)
        launch=json.loads(self.state.read_text())['interviewLaunch']['invitation']
        self.assertEqual(launch['status'],'accepted');self.assertIsNone(launch['invitationExpiresAt'])
        self.assertEqual((self.state.parent/'invocations').read_text().splitlines(),['called'])
        unstamped=json.loads(receipt_path.read_text());unstamped.pop('invitationExpiresAt');receipt_path.write_text(json.dumps(unstamped))
        with patch.object(m,'__file__',fake_location):
            with self.assertRaisesRegex(ValueError,'renewal-required'):m.invite(self.state,self.root,send=True)
        receipt_path.unlink();sender.write_text('#!/bin/bash\nexit 9\n')
        with patch.object(m,'__file__',fake_location):
            with self.assertRaisesRegex(ValueError,'sender exit 9'):m.invite(self.state,self.root,send=True)
        self.assertEqual(json.loads(self.state.read_text())['interviewLaunch']['status'],'invitation-pending')
    def test_invitation_origin_must_be_a_hostname_never_an_ip_address(self):
        """The launcher's own copy of the origin rule, held to the same bar.

        Only is_global was tested before, so a routable literal such as 8.8.8.8
        was accepted as an invitation origin even though no certificate exists
        for it under the registered tenant hostname.
        """
        for literal in ('https://8.8.8.8','https://1.1.1.1','https://203.0.113.7','https://[2001:4860:4860::8888]','https://127.0.0.1','https://10.0.0.5','https://[::1]'):
            with self.subTest(origin=literal),self.assertRaises(ValueError):
                m.public_origin(literal)
        self.assertEqual(m.public_origin('https://client.example.com'),'https://client.example.com')

    def test_tunnel_ambiguous_transport_posts_once(self):
        import subprocess
        bindir=self.root/'bin';bindir.mkdir();calls=self.root/'calls'
        (bindir/'cloudflared').write_text('#!/bin/sh\nexit 0\n');(bindir/'cloudflared').chmod(0o755)
        (bindir/'curl').write_text('#!/bin/sh\nprintf "call\\n" >> "$FIXTURE_CALLS"\nexit 28\n');(bindir/'curl').chmod(0o755)
        env=dict(os.environ,PATH=str(bindir)+':'+os.environ['PATH'],OPENCLAW_ROOT=str(self.root/'oc'),CC_TUNNEL_IDEMPOTENCY_KEY='fixture-installation-command-center',CC_TUNNEL_EXPECTED_HOST='client-a.zerohumanworkforce.com',FIXTURE_CALLS=str(calls))
        result=subprocess.run(['bash',str(ROOT/'32-command-center-setup/scripts/create-tunnel.sh'),'client-a','Client A','a@example.test'],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,1);self.assertEqual(calls.read_text().splitlines(),['call'])
        self.assertFalse((self.root/'oc/.env').exists())
    # ---- W41-E: create-tunnel exit split (pre-send retryable, body terminal) ----
    def tunnel_fixture(self,curl_body,cloudflared=True):
        # Hermetic PATH: only these tools, so no real brew/cloudflared/pm2 is ever reached.
        import shutil,sys
        bindir=self.root/'bin';bindir.mkdir(exist_ok=True)
        (bindir/'python3').symlink_to(sys.executable)
        for tool in ('uname','dirname','mkdir','chmod','mv','rm','cat','grep','mktemp'):
            found=shutil.which(tool)
            if found:(bindir/tool).symlink_to(found)
        if cloudflared:
            (bindir/'cloudflared').write_text('#!/bin/sh\nexit 0\n');(bindir/'cloudflared').chmod(0o755)
        (bindir/'curl').write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$FIXTURE_CALLS"\n'+curl_body);(bindir/'curl').chmod(0o755)
        home=self.root/'home';home.mkdir(exist_ok=True)
        return dict(PATH=str(bindir),HOME=str(home),OPENCLAW_ROOT=str(self.root/'oc'),CC_TUNNEL_IDEMPOTENCY_KEY='fixture-installation-command-center',
                    CC_TUNNEL_EXPECTED_HOST='client-a.zerohumanworkforce.com',FIXTURE_CALLS=str(self.root/'calls'))
    def run_tunnel(self,env):
        import subprocess,shutil
        bash=shutil.which('bash')
        return subprocess.run([bash,str(ROOT/'32-command-center-setup/scripts/create-tunnel.sh'),'client-a','Client A','a@example.test'],env=env,capture_output=True,text=True)
    def posts(self):
        calls=self.root/'calls'
        return [c for c in calls.read_text().splitlines() if '-X POST' in c] if calls.exists() else []
    def test_tunnel_connect_refused_is_retryable_not_terminal(self):
        env=self.tunnel_fixture('printf "\\n000 0"\nexit 7\n')
        result=self.run_tunnel(env)
        self.assertEqual(result.returncode,75,result.stderr);self.assertEqual(len(self.posts()),1)
        self.assertFalse((self.root/'oc/.env').exists())
    def test_tunnel_connect_timeout_with_nothing_uploaded_is_retryable(self):
        result=self.run_tunnel(self.tunnel_fixture('printf "\\n000 0"\nexit 28\n'))
        self.assertEqual(result.returncode,75,result.stderr)
    def test_tunnel_timeout_after_upload_stays_ambiguous(self):
        result=self.run_tunnel(self.tunnel_fixture('printf "\\n000 120"\nexit 28\n'))
        self.assertEqual(result.returncode,1,result.stderr);self.assertEqual(len(self.posts()),1)
    def test_tunnel_proxy_origin_down_page_is_retryable(self):
        result=self.run_tunnel(self.tunnel_fixture('printf "<html>bad gateway</html>\\n502 120"\n'))
        self.assertEqual(result.returncode,75,result.stderr)
    def test_tunnel_non_success_body_is_terminal(self):
        result=self.run_tunnel(self.tunnel_fixture('printf \'{"status":"error"}\\n200 120\'\n'))
        self.assertEqual(result.returncode,3,result.stderr);self.assertEqual(len(self.posts()),1)
    def test_tunnel_missing_python_never_posts(self):
        env=self.tunnel_fixture('exit 0\n');(self.root/'bin/python3').unlink()
        result=self.run_tunnel(env)
        self.assertEqual(result.returncode,75,result.stderr);self.assertEqual(self.posts(),[])
    def test_tunnel_installs_cloudflared_user_local_when_system_dir_not_writable(self):
        locked=self.root/'locked-bin';locked.mkdir();locked.chmod(0o555)   # empty: tmp cleanup still removes it
        body=('for a in "$@"; do if [ "$next" = 1 ]; then printf "#!/bin/sh\\nexit 0\\n" > "$a"; exit 0; fi; [ "$a" = "-o" ] && next=1; done\n'
              'printf \'{"status":"error"}\\n200 120\'\n')
        env=dict(self.tunnel_fixture(body,cloudflared=False),CLOUDFLARED_INSTALL_DIR=str(locked))
        result=self.run_tunnel(env)
        self.assertTrue((self.root/'home/.local/bin/cloudflared').exists(),result.stderr)
        self.assertFalse((locked/'cloudflared').exists())
        self.assertEqual(result.returncode,3,result.stderr);self.assertEqual(len(self.posts()),1)
    def test_tunnel_uninstallable_cloudflared_is_retryable_and_never_posts(self):
        env=self.tunnel_fixture('exit 22\n',cloudflared=False)
        result=self.run_tunnel(env)
        self.assertEqual(result.returncode,75,result.stderr);self.assertEqual(self.posts(),[])
    # ---- W41-E: run-full-install phase 6h maps the split exits ----
    def phase6h(self,state,tunnel_rc=0,ready_rc=1,email_arg='arg@example.test'):
        import subprocess,shlex
        source=(ROOT/'32-command-center-setup/scripts/run-full-install.sh').read_text()
        block=source[source.index('cc_interview_email_pending() {'):source.index('# Persist the final saved process list')]
        skill=self.root/'skill';(skill/'scripts').mkdir(parents=True,exist_ok=True)
        tunnel=skill/'scripts/create-tunnel.sh'
        tunnel.write_text('#!/bin/bash\nprintf "%s\\n" "$3" >> "$FIXTURE_TUNNEL_CALLS"\nexit $FIXTURE_TUNNEL_RC\n');tunnel.chmod(0o755)
        (skill/'scripts/verify-tenant-readiness.py').write_text('import os,sys\nopen(os.environ["FIXTURE_PROBES"],"a").write("probe\\n")\nsys.exit(int(os.environ["FIXTURE_READY_RC"]))\n')
        self.state.parent.mkdir(parents=True,exist_ok=True);self.state.write_text(json.dumps(state))
        setup='\n'.join(['UPDATE_ONLY=false','STATE_FILE='+shlex.quote(str(self.state)),'SKILL_DIR='+shlex.quote(str(skill)),
            'OC_ROOT='+shlex.quote(str(self.root)),'DASHBOARD_DIR='+shlex.quote(str(self.app)),'LOG_FILE='+shlex.quote(str(self.root/'6h.log')),
            'CLIENT_SLUG=client-a','COMPANY_NAME="Client A"','CONTACT_EMAIL='+shlex.quote(email_arg),
            'log() { :; }',
            'state_get() { jq -r "$1 // empty" "$STATE_FILE" 2>/dev/null; }',
            'state_set() { local t; t=$(jq "$1" "$STATE_FILE") && printf "%s\\n" "$t" > "$STATE_FILE"; }'])
        env=dict(os.environ,FIXTURE_TUNNEL_RC=str(tunnel_rc),FIXTURE_READY_RC=str(ready_rc),
                 FIXTURE_TUNNEL_CALLS=str(self.root/'tunnel-calls'),FIXTURE_PROBES=str(self.root/'probes'))
        result=subprocess.run(['bash','-c','set -u\n'+setup+'\n'+block],env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(self.state.read_text())
    def tunnel_calls(self):
        f=self.root/'tunnel-calls';return f.read_text().splitlines() if f.exists() else []
    def probes(self):
        f=self.root/'probes';return len(f.read_text().splitlines()) if f.exists() else 0
    BASE={'contactEmail':'owner@example.test','installationId':'inst-1','commandCenterUrl':'https://client-a.zerohumanworkforce.com'}
    def test_phase6h_pre_send_failure_is_retried_on_next_pass(self):
        s=self.phase6h(dict(self.BASE),tunnel_rc=75)
        self.assertEqual(s['commandCenterPhase6hStatus'],'retry-pending')
        s=self.phase6h(s,tunnel_rc=0)
        self.assertEqual(s['commandCenterPhase6hStatus'],'created');self.assertEqual(len(self.tunnel_calls()),2)
    def test_phase6h_non_success_body_is_terminal(self):
        s=self.phase6h(dict(self.BASE),tunnel_rc=3)
        self.assertEqual(s['commandCenterPhase6hStatus'],'failed-webhook')
        self.phase6h(s,tunnel_rc=0);self.assertEqual(len(self.tunnel_calls()),1)
    def test_phase6h_ambiguous_request_reconciles_only_after_timeout(self):
        s=self.phase6h(dict(self.BASE),tunnel_rc=1)
        self.assertEqual(s['commandCenterPhase6hStatus'],'requested');self.assertIsInstance(s['commandCenterPhase6hRequestedAt'],int)
        s=self.phase6h(s,tunnel_rc=0)   # fresh stamp: duplicate-CC guard holds, no probe, no POST
        self.assertEqual((len(self.tunnel_calls()),self.probes(),s['commandCenterPhase6hStatus']),(1,0,'requested'))
        s['commandCenterPhase6hRequestedAt']-=7200
        s=self.phase6h(s,tunnel_rc=0,ready_rc=0)   # stale + verified: no re-POST
        self.assertEqual((len(self.tunnel_calls()),self.probes()),(1,1))
        s.pop('commandCenterPhase6hRequestedAt')   # legacy stamp without a time counts as stale
        s=self.phase6h(s,tunnel_rc=0,ready_rc=1)   # stale + not verified: re-sent once
        self.assertEqual((len(self.tunnel_calls()),self.probes(),s['commandCenterPhase6hStatus']),(2,2,'created'))
    def test_phase6h_placeholder_email_unchanged_and_state_email_is_sent(self):
        s=self.phase6h(dict(self.BASE,contactEmail='pending+client-a@zerohumanworkforce.com'))
        self.assertEqual(s['commandCenterPhase6hStatus'],'email-pending');self.assertEqual(self.tunnel_calls(),[])
        self.phase6h(dict(self.BASE),email_arg='not-validated@example.test')
        self.assertEqual(self.tunnel_calls(),['owner@example.test'])
    def test_initialize_ignores_an_invalid_supplied_email(self):
        for bad in ('not-an-email','two@@example.test','a b@example.test'):
            with self.subTest(email=bad):
                self.state.unlink(missing_ok=True)
                m.initialize(self.state,'client-a','Client A',bad,{})
                self.assertEqual(json.loads(self.state.read_text())['contactEmail'],'')
        self.state.unlink()
        m.initialize(self.state,'client-a','Client A','pending+client-a@zerohumanworkforce.com',{})
        self.assertEqual(json.loads(self.state.read_text())['contactEmail'],'pending+client-a@zerohumanworkforce.com')
        m.initialize(self.state,'client-a','Client A','owner@example.test',{})
        self.assertEqual(json.loads(self.state.read_text())['contactEmail'],'owner@example.test')
    def test_missing_state_real_preflight_negative_control(self):
        import subprocess,shlex
        source=(ROOT/'32-command-center-setup/scripts/run-full-install.sh').read_text()
        block=source[source.index('# ---- preflight ----'):source.index('for cmd in jq curl git npm python3;')]
        setup='\n'.join(['UPDATE_ONLY=false','export OPENCLAW_OWNER_NAME=FixtureOwner','OC_ROOT='+shlex.quote(str(self.root)),'STATE_FILE='+shlex.quote(str(self.state)),
            'SKILL_DIR='+shlex.quote(str(ROOT/'32-command-center-setup')),
            'DASHBOARD_DIR='+shlex.quote(str(self.app)),
            'LOG_FILE='+shlex.quote(str(self.root/'preflight.log')),
            'CLIENT_SLUG=client-a','COMPANY_NAME="Client A"','CONTACT_EMAIL=a@example.test',
            'fail_install() { exit 91; }','log() { :; }','cc_security_preflight() { :; }'])
        old='if [[ ! -f "$STATE_FILE" ]]; then exit 1; fi'
        self.assertEqual(subprocess.run(['bash','-c',setup+'\n'+old]).returncode,1)
        self.assertFalse(self.state.exists())
        self.assertEqual(subprocess.run(['bash','-c',setup+'\n'+block]).returncode,0)
        self.assertIs(json.loads(self.state.read_text())['interviewComplete'],False)
        self.assertEqual(json.loads(self.state.read_text())['ownerName'],'FixtureOwner')
        before=self.state.read_bytes()
        result=subprocess.run(['bash','-c',setup+'\nCLIENT_SLUG=foreign\n'+block])
        self.assertEqual(result.returncode,8);self.assertEqual(self.state.read_bytes(),before)
    AUD='a'*64
    def access_fixture(self,email='owner@example.test',extra=None):
        m.initialize(self.state,'client-a','Client A',email,{})
        (self.app/'.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        m.provision(self.state,self.app,self.root,{'MC_TENANT_PUBLIC_URL':'https://client.example.com'})
        if extra:
            values=m.env_read(self.app/'.env.local');reg=json.loads(values['MC_TENANT_REGISTRY_JSON'])
            extra(reg);m.replace_env(self.app,self.app/'.env.local',{'MC_TENANT_REGISTRY_JSON':json.dumps(reg)})
    def login(self,status=302,netloc='team.cloudflareaccess.com',host='client.example.com',kid=None):
        return lambda origin:(status,'https://'+netloc+'/cdn-cgi/access/login/'+host+'?kid='+(kid or self.AUD)+'&redirect_url=%2Finterview')
    def registry(self):return json.loads(m.env_read(self.app/'.env.local')['MC_TENANT_REGISTRY_JSON'])
    def test_register_access_fills_identity_from_live_login_and_is_idempotent(self):
        self.access_fixture(extra=lambda r:r.update({'localhost':dict(r['client.example.com'],note='kept')}))
        self.assertIs(m.register_access(self.state,self.app,fetch=self.login()),True)
        reg=self.registry()
        for h in ('client.example.com','localhost'):
            self.assertEqual((reg[h]['issuer'],reg[h]['audience']),('https://team.cloudflareaccess.com',self.AUD))
            self.assertNotIn('subjects',reg[h])
        self.assertEqual(reg['localhost']['note'],'kept');self.assertEqual(reg['client.example.com']['kind'],'self')
        self.assertEqual(oct((self.app/'.env.local').stat().st_mode&0o777),'0o600')
        before=(self.app/'.env.local').read_bytes()
        self.assertIs(m.register_access(self.state,self.app,fetch=lambda o:self.fail('no network when complete')),False)
        self.assertEqual(before,(self.app/'.env.local').read_bytes())
    def test_register_access_keeps_existing_subjects_and_refuses_conflicts(self):
        self.access_fixture(extra=lambda r:r['client.example.com'].update(subjects=['second@example.test'],allowedEmails=['second@example.test']))
        m.register_access(self.state,self.app,fetch=self.login())
        reg=self.registry()['client.example.com'];self.assertEqual(reg['subjects'],['second@example.test']);self.assertEqual(reg['allowedEmails'],['second@example.test'])
        self.tearDown();self.setUp()
        self.access_fixture(extra=lambda r:r['client.example.com'].update(audience='b'*64))
        before=(self.app/'.env.local').read_bytes()
        with self.assertRaisesRegex(ValueError,'conflicts'):m.register_access(self.state,self.app,fetch=self.login())
        self.assertEqual(before,(self.app/'.env.local').read_bytes())
    def test_register_access_refuses_a_foreign_access_login_and_notes_a_missing_one(self):
        self.access_fixture();before=(self.app/'.env.local').read_bytes()
        # A reachable host with no Access login is not a failure any more: it is
        # recorded for the operator and the registry is left untouched.
        for fetch in (lambda o:(200,None),lambda o:(403,None)):
            self.assertIs(m.register_access(self.state,self.app,fetch=fetch),False)
            self.assertEqual(json.loads(self.state.read_text())['dashboardLogin'],'pending-operator')
        for fetch in (self.login(netloc='evil.example.com'),self.login(host='other.example.com'),
                      self.login(kid='xyz'),lambda o:(302,'http://team.cloudflareaccess.com/cdn-cgi/access/login/client.example.com?kid='+self.AUD)):
            with self.assertRaisesRegex(ValueError,'Cloudflare Access'):m.register_access(self.state,self.app,fetch=fetch)
        self.assertEqual(before,(self.app/'.env.local').read_bytes())
    def test_register_access_accepts_a_placeholder_owner_email(self):
        self.access_fixture(email='pending+client-a@zerohumanworkforce.com')
        self.assertIs(m.register_access(self.state,self.app,fetch=self.login()),True)
        reg=self.registry()['client.example.com']
        self.assertEqual((reg['issuer'],reg['audience']),('https://team.cloudflareaccess.com',self.AUD));self.assertNotIn('subjects',reg)
    def test_register_access_live_request_sends_explicit_user_agent(self):
        import urllib.request
        seen={}
        class Opener:
            def open(self,request,timeout):seen['ua']=request.get_header('User-agent');seen['url']=request.full_url;raise urllib.error.HTTPError(request.full_url,302,'Found',{'Location':'x'},None)
        import urllib.error
        original=urllib.request.build_opener;urllib.request.build_opener=lambda *a:Opener()
        try:self.assertEqual(m.access_login('https://client.example.com'),(302,'x'))
        finally:urllib.request.build_opener=original
        self.assertEqual(seen,{'ua':'openclaw-onboarding/interview-launch','url':'https://client.example.com/'})
    def test_real_installer_orders_init_before_guard_and_readiness_before_exit(self):
        s=(ROOT/'32-command-center-setup/scripts/run-full-install.sh').read_text()
        self.assertLess(s.index('interview-launch.py" initialize'),s.index('# BLOCK A - LOCKED'))
        gate=s[s.index('  INTERVIEW_COMPLETE=$(state_get'):]
        self.assertLess(gate.index('verify-tenant-readiness.py'),gate.index('cc_launch_stage invite'))
        self.assertLess(gate.index('cc_launch_stage prebuild'),gate.index('cc_launch_stage register-access'))
        self.assertLess(gate.index('cc_launch_stage register-access'),gate.index('verify-tenant-readiness.py'))
        self.assertLess(gate.index('cc_launch_stage invite'),gate.index('exit 0'))
        self.assertIn('cc_launch_stage bind-database',s)
if __name__=='__main__':unittest.main()
