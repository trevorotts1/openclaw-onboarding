import importlib.util
import json
import os
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('invitation',ROOT/'shared-utils/interview_invitation.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

# Installed both here and through sitecustomize in every fixture Python child.
# This is deliberately independent of CLI discovery/PATH: tests cannot execute a
# real CLI or curl, even if a resolver regression points at an absolute host file.
FIXTURE_GUARD = r'''import os, pathlib, shutil, sys

def fixture_audit(event, args):
    selected = os.environ.get('INVITATION_FIXTURE_ROOT')
    if not selected: return
    root = pathlib.Path(selected).resolve()
    if event.startswith('socket.') and event not in ('socket.__new__',):
        raise RuntimeError('fixture network access denied')
    if event not in ('subprocess.Popen', 'os.exec', 'os.posix_spawn'): return
    executable = str(args[0])
    env = args[3] if event == 'subprocess.Popen' else args[-1]
    env = os.environ if env is None else env
    resolved = pathlib.Path(shutil.which(executable, path=env.get('PATH', '')) or executable).resolve()
    interpreters = {pathlib.Path(sys.executable).resolve(), pathlib.Path('/bin/bash').resolve(), pathlib.Path('/usr/bin/bash').resolve()}
    # Other Python versions selected by the shell are allowed only as interpreter
    # entrypoints; their sitecustomize inherits this same guard.
    python = shutil.which('python3', path=env.get('PATH', ''))
    if python: interpreters.add(pathlib.Path(python).resolve())
    # The shell under test is an interpreter entrypoint too: bare `bash` resolves
    # via PATH (Homebrew /opt/homebrew/bin/bash on operator Macs, /usr/bin/bash
    # on Linux), never to a fixture file, so allow exactly what PATH selects.
    shell = shutil.which('bash', path=env.get('PATH', ''))
    if shell: interpreters.add(pathlib.Path(shell).resolve())
    if resolved not in interpreters and root not in resolved.parents:
        raise RuntimeError('fixture rejected non-fixture executable')
    for key in ('HOME', 'OPENCLAW_ROOT', 'OC_ROOT', 'OC_CONFIG'):
        value = env.get(key)
        if value and pathlib.Path(value).resolve() != root and root not in pathlib.Path(value).resolve().parents:
            raise RuntimeError('fixture rejected foreign runtime environment')
    if env.get('INVITATION_FIXTURE_ROOT') != selected or pathlib.Path(env.get('PYTHONPATH', '')).resolve() != root / 'guard':
        raise RuntimeError('fixture guard missing in child environment')

sys.addaudithook(fixture_audit)
'''
exec(FIXTURE_GUARD)

# Item 10 fixtures: a fake curl that answers ONLY the endpoint under test, so a
# dry-run that silently reaches the invitation route fails the assertion.
CURL_READY = '''#!PYBIN
import sys,json
config=sys.stdin.read()
url=sys.argv[-1]
assert "Authorization: Bearer fixture-secret" in config
assert url.endswith("/api/auth/interview-ready"), "dry-run must not reach "+url
print(json.dumps(RECEIPT))
print("200")
'''

CURL_MINT = '''#!PYBIN
import sys,json,time
config=sys.stdin.read()
url=sys.argv[-1]
assert "Authorization: Bearer fixture-secret" in config
if url.endswith("/api/auth/interview-invitation"):
 print(json.dumps({"protocol":"interview-invitation.v1","tenantId":"tenant-a","companyId":"client-a","installationId":"install-a","host":"client.example.com","expiresAt":int(time.time())+900,"validUntil":"interview-complete","redeemable":"until-interview-complete","oneUse":True,"url":"https://client.example.com/interview?enroll=fixture.signature"}))
else:
 print(json.dumps(RECEIPT))
print("200")
'''

# The sender proves every link through the public interview page before any
# send (DEC8 row H8). This child program stands in for the public site so a
# fixture box's real sender can finish its four proof steps offline. It speaks
# both curl shapes the sender uses: the helper's (body on stdout, then the code
# from -w) and the proof's (-o body / -D headers files, code on stdout).
# A mint from the proof (called with -o) is never logged: MINT_LOG counts the
# delivered invitation only, which is what the send tests assert against.
PROOF_SITE = """#!PYBIN
import json, os, sys, time

argv = sys.argv[1:]
url = argv[-1]
RECEIPT = FIXTURE_RECEIPT
DENY_SCRIPT = %(deny_script)s
DENY_PAGE = %(deny_page)s
PROOF_CALL = os.environ.get('INTERVIEW_LINK_PROOF_FOR_SEND') == '1'

def arg(name):
    return argv[argv.index(name) + 1] if name in argv else None

def minted():
    receipt = {"protocol": "interview-invitation.v1", "tenantId": "tenant-a",
               "companyId": "client-a", "installationId": "install-a",
               "host": "client.example.com",
               "expiresAt": int(time.time()) + int(os.environ.get("FIXTURE_TTL", "86400")),
               "oneUse": True,
               "url": "https://client.example.com/interview?enroll=fixture.signature"}
    if os.environ.get("FIXTURE_VALID_UNTIL"):
        receipt["validUntil"] = os.environ["FIXTURE_VALID_UNTIL"]
    if os.environ.get("FIXTURE_REDEEMABLE"):
        receipt["redeemable"] = os.environ["FIXTURE_REDEEMABLE"]
    if os.environ.get("FIXTURE_COMPLETION_GRACE"):
        receipt["completionGraceSeconds"] = json.loads(os.environ["FIXTURE_COMPLETION_GRACE"])
    if not PROOF_CALL and os.environ.get("MINT_LOG"):
        with open(os.environ["MINT_LOG"], "a") as out:
            out.write("issued" + chr(10))
    return receipt

def answer():
    if url.endswith("/api/auth/interview-invitation"):
        return 200, json.dumps(minted()), {}
    if url.endswith("/api/auth/interview-session"):
        return 200, "{}", {"Set-Cookie": "mc_tenant_session=fixture; Path=/; HttpOnly"}
    if url.endswith("/api/interview/state"):
        return 200, json.dumps({"ok": True, "companyId": "client-a"}), {}
    if url.endswith("/api/auth/interview-ready"):
        return 200, json.dumps(RECEIPT), {}
    if url.rsplit("/", 1)[-1].split("?")[0].endswith(".js"):
        if DENY_SCRIPT:
            return 404, "<html>Not found</html>", {}
        return 200, 'console.log("fixture");', {}
    if url.endswith("/interview"):
        if DENY_PAGE:
            return 302, "", {"Location": "https://fixture.cloudflareaccess.com/cdn-cgi/access/login"}
        return 200, ('<!doctype html><html><head><title>Your AI Workforce Interview</title>'
                     '<script src="/_next/static/chunks/main.js"></script></head>'
                     '<body><div id="__next"></div></body></html>'), {}
    return 200, "{}", {}

code, body, headers = answer()
out = arg("-o")
if out:
    with open(out, "w") as handle:
        handle.write(body)
    heads = arg("-D")
    if heads:
        with open(heads, "w") as handle:
            for name, value in headers.items():
                handle.write(name + ": " + value + chr(13) + chr(10))
    sys.stdout.write(str(code))
else:
    for name, value in headers.items():
        sys.stdout.write(name + ": " + value + chr(10))
    sys.stdout.write(body + chr(10) + str(code) + chr(10))
"""

def proof_site(deny_script=False, deny_page=False):
    """The public-site stand-in (see PROOF_SITE).

    deny_script=True serves the page but 404s its script (proof must name step 2);
    deny_page=True answers /interview with the Cloudflare Access redirect that
    row H1 measured (proof must name step 1). Both are the mutations that show
    the proof really runs against the public site.
    """
    return PROOF_SITE % {"deny_script": "True" if deny_script else "False",
                         "deny_page": "True" if deny_page else "False"}

class InvitationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.state={'companyId':'client-a','tenantId':'tenant-a','installationId':'install-a','commandCenterUrl':'https://client.example.com','interviewComplete':False}
        import sqlite3
        self.db=self.root/'canonical.db'
        connection=sqlite3.connect(self.db)
        connection.execute("CREATE TABLE interview_prior_completion_declarations (tenant_id TEXT,company_id TEXT,installation_id TEXT,source TEXT)")
        connection.close()
        self.env={'MC_API_TOKEN':'fixture-secret','MC_TENANT_ID':'tenant-a','MC_COMPANY_ID':'client-a','MC_INSTALLATION_ID':'install-a','DATABASE_PATH':str(self.db),'DASHBOARD_DB_PATH':str(self.db)}
        self.receipt=dict(companyId='client-a',tenantId='tenant-a',installationId='install-a',host='client.example.com',protocol=m.PROTOCOL,stage='interview',ready=True,missing=[],interviewComplete=False,capabilities={'state':True,'localInterviewPrerequisites':True,'enrollment':True,'providerLiveness':'unverified'})
        self.bin=self.root/'bin';self.bin.mkdir();self.ledger=self.root/'discovery'/'sends.log'
        self.context={'origin':'https://client.example.com','companyId':'client-a','tenantId':'tenant-a','installationId':'install-a','mode':'start','lane':'legacy'}
        self.capture=self.root/'capture.json'
        self.cli=self.bin/'openclaw'
        self.cli.write_text('#!'+sys.executable+'''\nimport sys,json,os,time
args=sys.argv[1:]
if args==['--version']:print(os.environ.get('FIXTURE_CLI_VERSION','2026.9.2'));sys.exit(0)
assert '--file' not in args
assert args[:2]==['message','send']
assert '--json' in args
assert args[args.index('--channel')+1]=='telegram'
message=args[args.index('--message')+1];target=args[args.index('--target')+1]
json.dump({'message':message,'target':target},open(os.environ['CAPTURE'],'w'))
behavior=os.environ.get('CLI_BEHAVIOR','success')
if behavior=='timeout':time.sleep(2)
if behavior=='reject':print('unknown option --not-supported fixture-secret',file=sys.stderr);sys.exit(2)
if behavior=='ambiguous':print('Bearer fixture-secret failed',file=sys.stderr);sys.exit(1)
if behavior=='malformed':print('{}');sys.exit(0)
if behavior=='ledgerfail':os.mkdir(os.environ['LEDGER'])
print(json.dumps({'channel':'telegram','payload':{'ok':True,'messageId':'fixture-message-1','chatId':target}}))
''');self.cli.chmod(0o755)
        guard=self.root/'guard';guard.mkdir();(guard/'sitecustomize.py').write_text(FIXTURE_GUARD)
        fixture_env={key:value for key,value in os.environ.items() if not key.startswith(('OPENCLAW_','OC_','MC_','CF_ACCESS_')) and key not in ('FORCE','INTERVIEW_INVITATION_AUTOMATIC')}
        fixture_env.update(HOME=str(self.root),OPENCLAW_ROOT=str(self.root/'.openclaw'),PATH=str(self.bin)+os.pathsep+os.environ['PATH'],CAPTURE=str(self.capture),LEDGER=str(self.ledger),INVITATION_FIXTURE_ROOT=str(self.root),PYTHONPATH=str(guard))
        fixture_env.update(self.env)
        self.process_env=patch.dict(os.environ,fixture_env,clear=True);self.process_env.start();self.addCleanup(self.process_env.stop)
    def test_fixture_rejects_absolute_host_executable_before_launch(self):
        with self.assertRaisesRegex(RuntimeError,'non-fixture executable'):
            subprocess.run(['/usr/bin/true'],check=True)
        self.assertFalse(self.capture.exists())

    def test_fixture_child_cannot_execute_host_cli_or_open_network(self):
        code="import subprocess,socket;\nfor operation in (lambda:subprocess.run(['/usr/bin/true']),lambda:socket.create_connection(('127.0.0.1',9))):\n try:operation()\n except RuntimeError:print('blocked')\n else:raise AssertionError('fixture guard bypassed')"
        result=subprocess.run([sys.executable,'-c',code],capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.splitlines(),['blocked','blocked'])

    def config_version(self,version='2026.9.2'):
        runtime=self.root/'selected-runtime';runtime.mkdir(exist_ok=True)
        (runtime/'openclaw.json').write_text(json.dumps({'meta':{'lastTouchedVersion':version}}))
        return runtime

    def test_selected_current_cli_wins_over_old_path_shadow(self):
        runtime=self.config_version()
        current=runtime/'npm-global/bin/openclaw';current.parent.mkdir(parents=True)
        current.write_text(self.cli.read_text());current.chmod(0o755)
        self.cli.write_text(self.cli.read_text().replace("'2026.9.2'","'2026.7.1-2'"))
        with patch.dict(os.environ,OPENCLAW_ROOT=str(runtime)):
            executable,child=m.resolve_openclaw_cli(dict(os.environ))
            self.assertEqual(executable,str(current.resolve()))
            self.assertEqual(child['OPENCLAW_ROOT'],str(runtime))
            self.assertEqual(self.send()[0],0)

    def test_stale_explicit_cli_pin_fails_closed_before_mint(self):
        runtime=self.config_version()
        with patch.dict(os.environ,OPENCLAW_ROOT=str(runtime),OPENCLAW_BIN=str(self.cli),FIXTURE_CLI_VERSION='2026.7.1-2'):
            prepared=[]
            with self.assertRaisesRegex(m.Pending,'older'):
                self.send(prepare_message=lambda text:prepared.append(text) or text)
            self.assertEqual(prepared,[]);self.assertFalse(self.capture.exists())

    def test_native_current_cli_after_stale_path_is_verified(self):
        runtime=self.config_version();native=self.root/'native/openclaw';native.parent.mkdir()
        native.write_text(self.cli.read_text());native.chmod(0o755)
        self.cli.write_text(self.cli.read_text().replace("'2026.9.2'","'2026.7.1-2'"))
        with patch.dict(os.environ,OPENCLAW_ROOT=str(runtime)),patch.object(m,'native_openclaw_candidates',return_value=[native]):
            self.assertEqual(m.resolve_openclaw_cli(dict(os.environ))[0],str(native.resolve()))

    def test_foreign_or_invalid_client_root_pins_reject_before_version_probe(self):
        with patch.object(m.subprocess,'run') as run:
            for extra in ({'OPENCLAW_ROOT':'relative'},{'OPENCLAW_ROOT':str(self.root/'a'),'OC_ROOT':str(self.root/'b')}):
                with self.subTest(extra=extra),self.assertRaises(m.Pending):m.resolve_openclaw_cli(dict(os.environ,**extra))
            run.assert_not_called()

    def test_cloudflare_credentials_are_only_in_curl_stdin_for_both_requests(self):
        import time
        credentials=dict(self.env,CF_ACCESS_CLIENT_ID='fixture-access-id',CF_ACCESS_CLIENT_SECRET='fixture-access-secret')
        ticket=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',expiresAt=int(time.time())+86400,oneUse=True,url='https://client.example.com/interview?enroll=fixture.signature')
        with patch.object(m.subprocess,'run',side_effect=[subprocess.CompletedProcess([],0,json.dumps(self.receipt)+'\n200',''),subprocess.CompletedProcess([],0,json.dumps(ticket)+'\n200','')]) as run:
            resolved=m.resolve_public_origin(self.state,credentials)
            m.issue_invitation(resolved,credentials,'123456789')
        self.assertEqual(run.call_count,2)
        for call in run.call_args_list:
            argv=call.args[0];config=call.kwargs['input']
            self.assertNotIn('fixture-access',str(argv));self.assertNotIn('fixture-secret',str(argv))
            self.assertIn('CF-Access-Client-Id: fixture-access-id',config)
            self.assertIn('CF-Access-Client-Secret: fixture-access-secret',config)
            self.assertIn('Authorization: Bearer fixture-secret',config)
            self.assertNotIn('--location',argv)

    def test_partial_or_injected_access_credentials_never_refuse_the_send(self):
        # LINK-7: the Cloudflare service password is OPTIONAL. A lone half is a
        # configuration mistake with no meaning, so it is ignored rather than
        # turning into a refusal; a complete valid pair is still carried.
        for extra in ({'CF_ACCESS_CLIENT_ID':'id'},{'CF_ACCESS_CLIENT_SECRET':'secret'},{'CF_ACCESS_CLIENT_ID':'id','CF_ACCESS_CLIENT_SECRET':''},{'CF_ACCESS_CLIENT_ID':'id','CF_ACCESS_CLIENT_SECRET':'bad\nheader'}):
            with self.subTest(extra=extra),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(self.receipt)+'\n200','')) as run:
                self.assertEqual(m.resolve_public_origin(self.state,dict(self.env,**extra))['origin'],'https://client.example.com')
            self.assertEqual(run.call_count,1)
            self.assertNotIn('CF-Access-Client-Id',run.call_args.kwargs['input'])

    def test_access_redirect_is_auth_required_without_following_or_minting(self):
        for status in ('302','303','307'):
            with self.subTest(status=status),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'<html>Access login</html>\n'+status,'')) as run:
                with self.assertRaisesRegex(m.Pending,'public authentication required'):m.resolve_public_origin(self.state,self.env)
                self.assertEqual(run.call_count,1)
                with self.assertRaisesRegex(m.Pending,'public authentication required'):m.issue_invitation(self.resolve(),self.env,'123456789')

    def resolve(self,receipt=None,state=None,env=None):
        return m.resolve_public_origin(state or self.state,env or self.env,lambda endpoint,token: self.receipt if receipt is None else receipt)
    def send(self,**kwargs):return m.send_gateway('Hi Zoë — 👋\n\nYour interview: https://client.example.com/interview\n','123456789',self.ledger,self.context,**kwargs)
    def test_verified_state_without_ambient_dashboard_resolves(self):
        result=self.resolve();self.assertEqual(result['origin'],'https://client.example.com');self.assertEqual(result['receipt']['capabilities']['providerLiveness'],'unverified')
    def test_invalid_receipts(self):
        for bad in [{},{'error':'no'},[],dict(self.receipt,companyId='foreign'),dict(self.receipt,installationId='other'),dict(self.receipt,tenantId='other'),dict(self.receipt,host='foreign.example.com'),dict(self.receipt,protocol='interview.v1'),dict(self.receipt,ready=False),dict(self.receipt,interviewComplete=None),dict(self.receipt,interviewComplete=True),dict(self.receipt,capabilities={})]:
            with self.subTest(receipt=bad),self.assertRaises(m.Pending):self.resolve(receipt=bad)
    def test_loopback_private_gateway_and_malformed_urls(self):
        for value in ['http://localhost:4000','https://127.0.0.1','https://[::1]','https://10.0.0.1','https://client.example.com:18789','https://user:secret@client.example.com','https://client.example.com/path','https://client.example.com?token=secret']:
            with self.subTest(url=value),self.assertRaises(m.Pending):self.resolve(state=dict(self.state,commandCenterUrl=value))
    def test_missing_and_conflicting_origins_are_pending(self):
        for state,env in [(dict(self.state,commandCenterUrl=None),self.env),(self.state,dict(self.env,OPENCLAW_DASHBOARD_URL='https://other.example.com')),(self.state,dict(self.env,INTERVIEW_GATE_URL='https://other.example.com')),(self.state,dict(self.env,MC_COMPANY_ID='foreign'))]:
            with self.subTest(state=state,env=env),self.assertRaises(m.Pending):self.resolve(state=state,env=env)
    def test_cc_public_url_only_origin_resolves(self):
        # Item 12: CC_PUBLIC_URL-only (the name the app's configuredPublicOrigin
        # prioritizes) resolves — the sender and the app never disagree about
        # which host is self.
        state=dict(self.state,commandCenterUrl=None)
        env=dict(self.env,CC_PUBLIC_URL='https://client.example.com/')
        result=self.resolve(state=state,env=env)
        self.assertEqual(result['origin'],'https://client.example.com')
        self.assertEqual(result['host'],'client.example.com')
    def test_conflicting_cc_public_url_refuses(self):
        # A genuine origin conflict never silently picks a winner.
        env=dict(self.env,CC_PUBLIC_URL='https://other.example.com')
        with self.assertRaises(m.Pending) as caught:
            self.resolve(env=env)
        self.assertIn('origin configuration conflict',str(caught.exception))
    def test_pinned_service_env_may_carry_cc_public_url(self):
        # The pinned service environment accepts the same origin name the app
        # prioritizes, and the resolver actually reads it.
        source=(ROOT/'shared-utils'/'interview_invitation.py').read_text()
        self.assertIn("allowed={'MC_TENANT_ID','MC_COMPANY_ID','MC_INSTALLATION_ID','CC_PUBLIC_URL'",source)
        self.assertIn("env.get('CC_PUBLIC_URL')",source)

    def test_canonical_origin_must_match_state_identity(self):
        record=dict(self.context,verified=True);record['installationId']='foreign'
        with self.assertRaises(m.Pending):self.resolve(state=dict(self.state,commandCenterPublicOrigin=record))
    def test_strict_cli_preserves_message_and_acknowledgement(self):
        code,receipt=self.send();self.assertEqual(code,0);self.assertEqual(receipt['status'],'accepted');self.assertEqual(receipt['messageId'],'fixture-message-1')
        captured=json.loads(self.capture.read_text());self.assertEqual(captured['message'],'Hi Zoë — 👋\n\nYour interview: https://client.example.com/interview\n');self.assertEqual(captured['target'],'123456789')
        self.assertEqual(self.send()[0],7)
    def test_cli_rejection_is_redacted(self):
        with patch.dict(os.environ,CLI_BEHAVIOR='reject'):code,receipt=self.send()
        self.assertEqual(code,6);self.assertNotIn('fixture-secret',json.dumps(receipt));self.assertFalse(self.ledger.exists())
    def test_ambiguous_failure_blocks_force_retry(self):
        with patch.dict(os.environ,CLI_BEHAVIOR='ambiguous'):code,receipt=self.send()
        self.assertEqual(code,9);self.assertNotIn('fixture-secret',json.dumps(receipt))
        with self.assertRaises(m.Pending):self.send(force=True)
    def test_timeout_after_possible_acceptance_remains_uncertain(self):
        real_run=m.subprocess.run
        def lose_response_after_acceptance(argv,**kwargs):
            # First prove the isolated provider accepted; then simulate its reply
            # being lost at the timeout boundary. No startup-timing race.
            accepted=real_run(argv,**dict(kwargs,timeout=5))
            self.assertEqual(accepted.returncode,0,accepted.stderr)
            raise subprocess.TimeoutExpired(argv,kwargs['timeout'])
        with patch.object(m.subprocess,'run',side_effect=lose_response_after_acceptance):
            code,receipt=self.send(timeout=.05)
        self.assertEqual(code,9);self.assertTrue(self.capture.exists());self.assertFalse(self.ledger.exists())
        with self.assertRaises(m.Pending):self.send(force=True)
    def test_exit_zero_without_message_id_is_not_acceptance(self):
        with patch.dict(os.environ,CLI_BEHAVIOR='malformed'):self.assertEqual(self.send()[0],9)
    def test_foreign_recipient_ack_not_accepted(self):
        self.assertIsNone(m.acknowledgement({'messageId':'1','chatId':'foreign'},'123456789'))
    def test_missing_cli_does_not_send_or_write_success(self):
        with patch.object(m.shutil,'which',return_value=None),patch.object(m,'native_openclaw_candidates',return_value=[]):self.assertEqual(self.send()[0],5)
        self.assertFalse(self.capture.exists());self.assertFalse(self.ledger.exists())
    def test_explicit_cli_pin_beats_path_and_preserves_gateway_environment(self):
        pinned=self.root/'pinned cli';pinned.write_text(self.cli.read_text());pinned.chmod(0o755)
        env=dict(os.environ,OPENCLAW_BIN=str(pinned),OPENCLAW_ROOT=str(self.root/'own-root'),OPENCLAW_GATEWAY_TOKEN='own-fixture-token')
        executable,child=m.resolve_openclaw_cli(env)
        self.assertEqual(executable,str(pinned.resolve()))
        self.assertEqual(child['OPENCLAW_ROOT'],env['OPENCLAW_ROOT'])
        self.assertEqual(child['OPENCLAW_GATEWAY_TOKEN'],env['OPENCLAW_GATEWAY_TOKEN'])
        real_run=m.subprocess.run
        with patch.dict(os.environ,env,clear=True),patch.object(m.subprocess,'run',wraps=real_run) as invoked:
            self.assertEqual(self.send()[0],0)
            self.assertEqual(invoked.call_args.args[0][0],str(pinned.resolve()))
            self.assertEqual(invoked.call_args.kwargs['env']['OPENCLAW_ROOT'],env['OPENCLAW_ROOT'])

    def test_bad_explicit_pin_refuses_before_minting_or_fallback(self):
        not_executable=self.root/'not-executable';not_executable.write_text('fixture')
        for value in ('', 'relative/openclaw', str(self.root/'missing'), str(not_executable)):
            with self.subTest(pin=value),patch.dict(os.environ,OPENCLAW_BIN=value),patch.object(m,'native_openclaw_candidates') as fallback:
                prepared=[]
                with self.assertRaisesRegex(m.Pending,'OPENCLAW_BIN'):
                    self.send(prepare_message=lambda text:prepared.append(text) or text)
                fallback.assert_not_called();self.assertEqual(prepared,[])
                self.assertFalse(self.capture.exists())
                self.assertFalse(self.ledger.with_suffix(self.ledger.suffix+'.receipt.json').exists())

    def test_minimal_path_discovers_own_npm_bin_and_invokes_absolute_target(self):
        npm=self.root/'.npm-global/bin';npm.mkdir(parents=True)
        wrapper=npm/'openclaw';wrapper.symlink_to(self.cli)
        env=dict(os.environ,HOME=str(self.root),PATH='/usr/bin:/bin')
        env.pop('OPENCLAW_BIN',None)
        with patch.dict(os.environ,env,clear=True):
            executable,child=m.resolve_openclaw_cli(dict(os.environ))
            self.assertEqual(executable,str(self.cli.resolve()))
            self.assertEqual(child['PATH'].split(os.pathsep)[0],str(npm))
            self.assertEqual(self.send()[0],0)
        self.assertTrue(self.capture.exists())

    def test_native_fallback_uses_only_selected_candidates_with_minimal_path(self):
        env=dict(os.environ,HOME=str(self.root),PATH='/usr/bin:/bin')
        env.pop('OPENCLAW_BIN',None)
        with patch.dict(os.environ,env,clear=True),patch.object(m,'native_openclaw_candidates',return_value=[self.cli]):
            self.assertEqual(self.send()[0],0)
        paths=m.native_openclaw_candidates({'HOME':str(self.root)})
        self.assertEqual(paths[-2:],[Path('/opt/homebrew/bin/openclaw'),Path('/usr/local/bin/openclaw')])
        self.assertTrue(all(str(p).startswith(str(self.root)) for p in paths[:-2]))

    def test_post_ack_ledger_failure_retains_acceptance(self):
        with patch.dict(os.environ,CLI_BEHAVIOR='ledgerfail'):code,receipt=self.send()
        self.assertEqual(code,10);self.assertEqual(receipt['status'],'accepted');self.assertEqual(self.send()[0],7)
    def test_receipt_write_failure_prevents_send(self):
        with patch.object(m,'atomic_json',side_effect=OSError('fixture disk full')):
            with self.assertRaises(OSError):self.send()
        self.assertFalse(self.capture.exists())
    def test_actual_shell_uses_authenticated_origin_and_owner_resolver(self):
        service=self.root/'service.env';service.write_text('MC_API_TOKEN=fixture-secret\nMC_COMPANY_ID=client-a\nMC_TENANT_ID=tenant-a\nMC_INSTALLATION_ID=install-a\n')
        self.root.joinpath('.workforce-build-state.json').write_text(json.dumps(dict(self.state,launchBootstrap={'serviceEnvPath':str(service)})))
        fake=self.bin/'curl';fake.write_text(proof_site().replace('PYBIN',sys.executable).replace('FIXTURE_RECEIPT',repr(self.receipt)));fake.chmod(0o755)
        env=dict(os.environ,HOME=str(self.root),OPENCLAW_WORKSPACE_ROOT=str(self.root),OPENCLAW_OWNER_CHAT_ID='123456789',MC_API_TOKEN='fixture-secret')
        env.pop('MC_API_TOKEN',None)  # fresh installer writes a service token, not ambient shell export
        run=subprocess.run(['/bin/bash',str(ROOT/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'),'--dry-run'],env=env,text=True,capture_output=True)
        self.assertNotIn('{{INVITATION_RECOVERY}}',run.stdout)
        self.assertEqual(run.returncode,0,run.stderr);self.assertIn('https://client.example.com/interview',run.stdout);self.assertNotIn('fixture-secret',run.stdout+run.stderr);self.assertFalse(self.capture.exists())
        sent=subprocess.run(['/bin/bash',str(ROOT/'23-ai-workforce-blueprint/scripts/send-interview-link.sh')],env=env,text=True,capture_output=True)
        self.assertEqual(sent.returncode,0,sent.stderr);self.assertEqual(json.loads(sent.stdout)['status'],'accepted');self.assertEqual(json.loads(self.capture.read_text())['target'],'123456789');self.assertIn('?enroll=fixture.signature',json.loads(self.capture.read_text())['message']);self.assertNotIn('fixture.signature',sent.stdout+sent.stderr)
    def test_issuance_refusal_keeps_the_application_error_code(self):
        # Item 10: a 409 keeps its own machine-readable name so the operator
        # repairs the registration instead of retrying blindly; an unrecognised
        # body stays generic and NEVER leaks raw response text.
        resolved=self.resolve()
        refused=subprocess.CompletedProcess([],0,json.dumps({'error':'access_identity_unregistered'})+'\n409','')
        with patch.object(m.subprocess,'run',return_value=refused):
            with self.assertRaisesRegex(m.Pending,'HTTP 409: access_identity_unregistered'):
                m.issue_invitation(resolved,self.env,'123456789')
        noisy=subprocess.CompletedProcess([],0,'<html>502 gateway junk secret-looking</html>\n502','')
        with patch.object(m.subprocess,'run',return_value=noisy):
            with self.assertRaises(m.Pending) as caught:
                m.issue_invitation(resolved,self.env,'123456789')
        self.assertNotIn('junk',str(caught.exception))
        unknown=subprocess.CompletedProcess([],0,json.dumps({'error':'some_future_code','detail':'secret payload'})+'\n409','')
        with patch.object(m.subprocess,'run',return_value=unknown):
            with self.assertRaisesRegex(m.Pending,'authenticated invitation issuance failed') as caught2:
                m.issue_invitation(resolved,self.env,'123456789')
        self.assertNotIn('secret payload',str(caught2.exception))
        self.assertNotIn('some_future_code',str(caught2.exception))

    def _shell_fixture(self,curl_script):
        fake=self.bin/'curl';fake.write_text(curl_script);fake.chmod(0o755)
        service=self.root/'service.env'
        service.write_text('MC_API_TOKEN=fixture-secret\nMC_COMPANY_ID=client-a\nMC_TENANT_ID=tenant-a\nMC_INSTALLATION_ID=install-a\n')
        self.root.joinpath('.workforce-build-state.json').write_text(json.dumps(dict(self.state,launchBootstrap={'serviceEnvPath':str(service)})))
        env=dict(os.environ,HOME=str(self.root),OPENCLAW_WORKSPACE_ROOT=str(self.root),OPENCLAW_OWNER_CHAT_ID='123456789')
        env.pop('MC_API_TOKEN',None)
        return env

    def test_dry_run_proves_readiness_only_and_never_calls_issuance(self):
        # Item 10: dry-run must say what it proved and must not touch the
        # invitation route — it used to print an invitation preview that read
        # as success while minting was impossible.
        script=CURL_READY.replace('PYBIN',sys.executable).replace('RECEIPT',repr(self.receipt))
        env=self._shell_fixture(script)
        run=subprocess.run(['/bin/bash',str(ROOT/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'),'--dry-run'],env=env,text=True,capture_output=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('invitation=unproven',run.stdout)
        self.assertIn('delivery=not-attempted',run.stdout)
        self.assertIn('no invitation was minted',run.stdout)
        self.assertNotIn('fixture-secret',run.stdout+run.stderr)
        self.assertFalse(self.capture.exists())
        self.assertFalse(self.ledger.exists())

    def test_mint_only_issues_and_discards_the_ticket_without_sending(self):
        # Items 10 + 04: mint-only proves issuance end-to-end, then discards the
        # ticket: sanitized summary only, no CLI send, no ledger entry.
        script=CURL_MINT.replace('PYBIN',sys.executable).replace('RECEIPT',repr(self.receipt))
        env=self._shell_fixture(script)
        run=subprocess.run(['/bin/bash',str(ROOT/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'),'--mint-only'],env=env,text=True,capture_output=True)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('delivery=not-attempted',run.stdout)
        payload=json.loads([line for line in run.stdout.splitlines() if line.startswith('{')][-1])
        self.assertEqual(payload['status'],'minted')
        self.assertEqual(payload['delivery'],'not-attempted')
        self.assertEqual(payload['ticket'],'discarded')
        self.assertEqual(payload['host'],'client.example.com')
        self.assertNotIn('fixture.signature',run.stdout+run.stderr)
        self.assertFalse(self.capture.exists())
        self.assertFalse(self.ledger.exists())

    def test_concurrent_invocations_send_once(self):
        script="import sys;sys.path.insert(0,sys.argv[1]);import interview_invitation as m,json;print(m.send_gateway('same message','123456789',sys.argv[2],json.loads(sys.argv[3]))[0])"
        args=[sys.executable,'-c',script,str(ROOT/'shared-utils'),str(self.ledger),json.dumps(self.context)]
        first=subprocess.Popen(args,stdout=subprocess.PIPE,text=True);second=subprocess.Popen(args,stdout=subprocess.PIPE,text=True)
        results={first.communicate(timeout=10)[0].strip(),second.communicate(timeout=10)[0].strip()}
        self.assertEqual(results,{'0','7'});self.assertEqual(len(self.ledger.read_text().splitlines()),1)
    def test_accepted_receipt_write_failure_keeps_sending_fence(self):
        write=m.atomic_json
        def fail_after_send(path,value):
            if value.get('status')=='accepted':raise OSError('fixture receipt write failed')
            return write(path,value)
        with patch.object(m,'atomic_json',side_effect=fail_after_send):
            with self.assertRaises(OSError):self.send()
        self.assertTrue(self.capture.exists());self.assertFalse(self.ledger.exists())
        with self.assertRaises(m.Pending):self.send(force=True)
    def test_prepared_origin_cannot_change_before_send(self):
        state=self.root/'state.json';state.write_text(json.dumps(self.state))
        message=self.root/'message';message.write_text('client message')
        snapshot=self.root/'resolution.json';snapshot.write_text(json.dumps(dict(self.context,origin='https://other.example.com')))
        argv=['interview_invitation.py','send','--state',str(state),'--message-file',str(message),'--target','123456789','--ledger',str(self.ledger),'--resolution-file',str(snapshot)]
        with patch.object(sys,'argv',argv),patch.object(m,'resolve_public_origin',return_value=dict(self.context)):
            self.assertEqual(m.main(),8)
        self.assertFalse(self.capture.exists())
    def test_suppressed_message_is_not_acknowledged(self):
        self.assertIsNone(m.acknowledgement({'status':'suppressed','messageId':'1','chatId':'123456789'},'123456789'))
    def test_form_ready_answer_survives_the_issuers_503(self):
        # LINK-E live defect: the issuer answers HTTP 503 whenever ANY runtime
        # prerequisite is missing, even when formReady is true and its own
        # invitation route would mint a ticket. The sender refused the STATUS
        # before reading the body, so a real box could not deliver a link its
        # form could deliver, while both sides' tests stayed green.
        form_only=dict(self.receipt,ready=False,formReady=True,
                       missing=['interviewer_runtime_configuration'],
                       capabilities={'state':True,'localInterviewPrerequisites':False,'enrollment':True})
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(form_only)+'\n503','')):
            self.assertEqual(m.resolve_public_origin(self.state,self.env)['origin'],'https://client.example.com')
        # A 503 that does NOT state formReady is still a refusal: nothing about
        # the form can be claimed from a body that never mentions it.
        runtime_only=dict(self.receipt,ready=False,missing=['interviewer_runtime_configuration'])
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(runtime_only)+'\n503','')):
            with self.assertRaisesRegex(m.Pending,'readiness HTTP failure'):m.resolve_public_origin(self.state,self.env)
        # formReady false on a 503 is refused by name, not by status.
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(form_only,formReady=False))+'\n503','')):
            with self.assertRaisesRegex(m.Pending,'form not ready'):m.resolve_public_origin(self.state,self.env)
        # Every other non-200 keeps the old refusal.
        for status in ('500','502','404'):
            with self.subTest(status=status),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(form_only,formReady=True))+'\n'+status,'')) as run:
                with self.assertRaisesRegex(m.Pending,'readiness HTTP failure'):m.resolve_public_origin(self.state,self.env)
    def test_standard_first_requires_actual_foundation_receipt(self):
        with self.assertRaises(m.Pending):self.resolve(state=dict(self.state,buildType='standard-first'))
        self.assertEqual(self.resolve(state=dict(self.state,buildType='standard-first'),receipt=dict(self.receipt,foundation={'ready':True,'missing':[]}))['origin'],'https://client.example.com')
    def test_invitation_issuance_rejects_foreign_identity_and_url(self):
        resolved=self.resolve();import time
        good=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',expiresAt=int(time.time())+900,oneUse=True,url='https://client.example.com/interview?enroll=fixture.signature')
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(good)+'\n200','')):
            self.assertEqual(m.issue_invitation(resolved,self.env,'123456789'),good['url'])
        legacy=dict(good,url='https://client.example.com/interview#enroll=fixture.signature')
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(legacy)+'\n200','')):
            self.assertEqual(m.issue_invitation(resolved,self.env,'123456789'),legacy['url'])
        for bad in [dict(good,companyId='foreign'),dict(good,url='https://foreign.example.com/interview?enroll=fixture.signature'),dict(good,expiresAt=1),dict(good,oneUse=False),dict(good,url='https://client.example.com/interview'),dict(good,url='https://client.example.com/interview?enroll=fixture.signature&next=/evil'),dict(good,url='https://client.example.com/interview?enroll=fixture.signature#enroll=fixture.signature'),dict(good,url='https://client.example.com/interview?enroll='),dict(good,url=''),dict(good,url='https://client.example.com/interview?enroll=not a token')]:
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(bad)+'\n200','')),self.assertRaises(m.Pending):m.issue_invitation(resolved,self.env,'123456789')
        for missing in [{key:value for key,value in good.items() if key!='url'},dict(good,url=None),dict(good,url=123)]:
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(missing)+'\n200','')),self.assertRaises(m.Pending):m.issue_invitation(resolved,self.env,'123456789')
    def test_bootstrap_service_token_handoff_without_ambient_secret(self):
        service=self.root/'service.env';service.write_text('MC_API_TOKEN="fixture-secret"\nMC_COMPANY_ID="client-a"\nMC_TENANT_ID="tenant-a"\nMC_INSTALLATION_ID="install-a"\nMC_TENANT_PUBLIC_URL="https://client.example.com"\n')
        state=dict(self.state,launchBootstrap={'serviceEnvPath':str(service)})
        # Actual provision() pins the server database in this service file.
        service.write_text(service.read_text()+'DATABASE_PATH='+json.dumps(str(self.db))+'\n')
        env=m.load_service_environment(state,{})
        self.assertEqual(env['MC_API_TOKEN'],'fixture-secret');self.assertEqual(self.resolve(state=state,env={'UNRELATED':'value'})['companyId'],'client-a')
        with self.assertRaises(m.Pending):m.load_service_environment(state,{'MC_API_TOKEN':'another-client-token'})
        service.write_text(service.read_text().replace('client-a','foreign'))
        with self.assertRaises(m.Pending):m.load_service_environment(state,{})
    def test_service_environment_is_data_and_missing_pin_never_scans(self):
        service=self.root/'service.env';service.write_text('MC_API_TOKEN=$(touch /tmp/never-execute-invitation-env)\nMC_COMPANY_ID=client-a\nMC_TENANT_ID=tenant-a\nMC_INSTALLATION_ID=install-a\n')
        state=dict(self.state,launchBootstrap={'serviceEnvPath':str(service)})
        self.assertEqual(m.load_service_environment(state,{})['MC_API_TOKEN'],'$(touch /tmp/never-execute-invitation-env)')
        service.unlink()
        with self.assertRaises(m.Pending):m.load_service_environment(state,{})
        self.assertEqual(m.load_service_environment(self.state,{}),{})
    def test_known_expired_accepted_invitation_can_renew_without_force(self):
        import time
        now=int(time.time());self.context['invitationExpiresAt']=now+900
        self.assertEqual(self.send()[0],0);self.assertEqual(self.send()[0],7)
        with patch.object(m.time,'time',return_value=now+901):self.assertEqual(self.send()[0],0)
        self.assertEqual(len(self.ledger.read_text().splitlines()),2)
    def test_automatic_invitation_never_renews_expired_accepted_receipt(self):
        self.context['invitationExpiresAt']=1;self.assertEqual(self.send()[0],0)
        with patch.dict(os.environ,{'INTERVIEW_INVITATION_AUTOMATIC':'1'}):self.assertEqual(self.send(force=True)[0],7)
        self.assertEqual(len(self.ledger.read_text().splitlines()),1)
    def test_foreign_receipt_cannot_reuse_cooldown_or_expiry(self):
        self.assertEqual(self.send()[0],0)
        receipt=self.ledger.with_suffix(self.ledger.suffix+'.receipt.json')
        original=json.loads(receipt.read_text());original['invitationExpiresAt']=1
        for key in ('origin','companyId','tenantId','installationId','recipientHash'):
            with self.subTest(key=key):
                receipt.write_text(json.dumps(dict(original,**{key:'foreign'})))
                with self.assertRaisesRegex(m.Pending,'identity mismatch'):self.send(force=True)
        self.assertEqual(len(self.ledger.read_text().splitlines()),1)
    def test_curl_http_errors_and_redirects_refused(self):
        for stdout in [json.dumps(self.receipt)+'\n302',json.dumps(self.receipt)+'\n403','{}\n200','not-json\n200']:
            with self.subTest(output=stdout),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,stdout,'')),self.assertRaises(m.Pending):m.resolve_public_origin(self.state,self.env)

    def test_refusal_reasons_are_distinct_and_leak_nothing(self):
        # Decision 2 (item 12): each refusal class keeps its OWN sanitized reason,
        # the four are pairwise distinct (one vocabulary, never a collapsed
        # catch-all), and none of them can carry a body, URL or ticket.
        def reason_of(stdout, rc=0):
            with patch.object(m.subprocess,'run',
                              return_value=subprocess.CompletedProcess([],rc,stdout,'')):
                try:
                    m.resolve_public_origin(self.state,self.env)
                except m.Pending as exc:
                    return str(exc)
            return None
        redirect = reason_of(json.dumps(self.receipt)+'\n302')
        malformed = reason_of('not-json\n200')
        transport = reason_of('', rc=1)
        for name, value in (('redirect',redirect),('malformed',malformed),('transport',transport)):
            self.assertIsNotNone(value, name+' must refuse with a reason')
            self.assertNotIn('enroll=', value, name)
            self.assertNotIn('fixture.signature', value, name)
        self.assertIn('redirect', redirect)
        self.assertEqual(malformed, 'malformed readiness receipt')
        self.assertEqual(transport, 'authenticated readiness transport failed')
        self.assertEqual(len({redirect, malformed, transport}), 3, 'refusal reasons must stay distinct')
        self.assertNotIn('not-json', malformed, 'a malformed body must never be echoed')
        # Registration gap: the allowlisted application code only — unrecognised
        # or injected codes yield no reason at all, never the raw body.
        self.assertEqual(m.invitation_error_code(json.dumps({'error':'access_identity_unregistered'})),
                         'access_identity_unregistered')
        self.assertIsNone(m.invitation_error_code('not-json\n200'))
        self.assertIsNone(m.invitation_error_code(json.dumps({'error':'x-trace secret-token-abc'})))

    def test_issuer_accepts_old_and_new_ttl_but_rejects_unbounded_expiry(self):
        resolved=self.resolve()
        good=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',oneUse=True,url='https://client.example.com/interview?enroll=fixture.signature')
        for seconds in (900,86400,86410):
            with self.subTest(seconds=seconds),patch.object(m.time,'time',return_value=100000),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(good,expiresAt=100000+seconds))+'\n200','')):
                metadata={}
                self.assertEqual(m.issue_invitation(resolved,self.env,'123456789',metadata),good['url'])
                self.assertEqual(metadata['invitationExpiresAt'],100000+seconds)
        for expiry in (100000,100000+86411,100000+172800,True,'186400'):
            with self.subTest(expiry=expiry),patch.object(m.time,'time',return_value=100000),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(good,expiresAt=expiry))+'\n200','')):
                with self.assertRaisesRegex(m.Pending,'expiry invalid'):m.issue_invitation(resolved,self.env,'123456789')

    def prepare_shell_resume_fixture(self,ttl=86400,valid_until=None,redeemable=None,completion_grace=None):
        runtime=self.root/"client's runtime"
        # Inside the selected root: K3 pin containment refuses a configured
        # workspace outside a root whose home is not $HOME.
        workspace=runtime/"client's workspace & records"
        workspace.mkdir(parents=True)
        service=runtime/'service.env'
        service.write_text('MC_API_TOKEN=fixture-secret\nMC_COMPANY_ID=client-a\nMC_TENANT_ID=tenant-a\nMC_INSTALLATION_ID=install-a\n')
        (runtime/'openclaw.json').write_text(json.dumps({'agents':{'defaults':{'workspace':str(workspace)}}}))
        state=workspace/'.workforce-build-state.json'
        state.write_text(json.dumps(dict(self.state,companySlug='client-a',launchBootstrap={'serviceEnvPath':str(service)},savedAnswers={'question-1':'Existing client answer'},interviewSessionId='same-client-session')))
        # A plausible unrelated HOME workspace must never be selected.
        foreign=self.root/'.openclaw/workspace'
        foreign.mkdir(parents=True)
        foreign_state=foreign/'.workforce-build-state.json'
        foreign_state.write_text(json.dumps(dict(self.state,companyId='foreign-company')))
        mint_log=self.root/'issued.log'
        fake=self.bin/'curl'
        fake.write_text(proof_site().replace('PYBIN',sys.executable).replace('FIXTURE_RECEIPT',repr(self.receipt)))
        fake.chmod(0o755)
        env={key:value for key,value in os.environ.items() if not key.startswith(('OPENCLAW_','OC_','MC_')) and key not in ('FORCE','INTERVIEW_INVITATION_AUTOMATIC')}
        env.update(HOME=str(self.root),OPENCLAW_ROOT=str(runtime),OPENCLAW_OWNER_CHAT_ID='123456789',MINT_LOG=str(mint_log),FIXTURE_TTL=str(ttl))
        if valid_until is not None: env['FIXTURE_VALID_UNTIL']=valid_until
        if redeemable is not None: env['FIXTURE_REDEEMABLE']=redeemable
        if completion_grace is not None: env['FIXTURE_COMPLETION_GRACE']=json.dumps(completion_grace)
        return state,foreign_state,mint_log,env

    def invoke_sender(self,env,*args):
        return subprocess.run(['/bin/bash',str(ROOT/'23-ai-workforce-blueprint/scripts/send-interview-link.sh'),*args],env=env,capture_output=True,text=True,timeout=20)

    def test_resume_renew_keeps_saved_identity_answers_and_stable_authenticated_entry(self):
        state,foreign,mints,env=self.prepare_shell_resume_fixture()
        before=state.read_bytes();foreign_before=foreign.read_bytes()
        first=self.invoke_sender(env)
        self.assertEqual(first.returncode,0,first.stderr)
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        accepted=json.loads(receipt_path.read_text())
        self.assertGreater(accepted['invitationExpiresAt']-accepted['epoch'],86390)
        guarded=self.invoke_sender(env,'--resume')
        self.assertEqual(guarded.returncode,7,guarded.stderr)
        self.assertIn('--renew',guarded.stdout)
        renewed=self.invoke_sender(env,'--renew')
        self.assertEqual(renewed.returncode,0,renewed.stderr)
        message=json.loads(self.capture.read_text())['message']
        self.assertIn('Welcome back',message)
        self.assertEqual(message.count('?enroll='),1)
        # LINK-5: the bookmark line promised a page with no ticket. It is
        # replaced by the keep-this-message sentence and must not come back.
        self.assertIn('Keep this message. This same link opens your interview again on any phone or computer.',message)
        self.assertNotIn('Bookmark your private interview page',message)
        self.assertIn('resume my interview',message)
        self.assertIn('expires on ',message);self.assertIn(' UTC.',message)
        self.assertNotIn('re-open this same link',message)
        self.assertNotIn('no fresh link needed',message)
        self.assertIn('expired or was already used',message)
        self.assertNotIn('{{INVITATION_VALIDITY}}',message)
        self.assertNotIn('{{INVITATION_RECOVERY}}',message)
        self.assertEqual(state.read_bytes(),before);self.assertEqual(foreign.read_bytes(),foreign_before)
        self.assertEqual(len(mints.read_text().splitlines()),2)
        self.assertNotIn('fixture.signature',renewed.stdout+renewed.stderr)

    def test_old_15_minute_issuer_has_truthful_expiry_and_can_renew_expired_link(self):
        state,_,mints,env=self.prepare_shell_resume_fixture(ttl=900)
        first=self.invoke_sender(env)
        self.assertEqual(first.returncode,0,first.stderr)
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        accepted=json.loads(receipt_path.read_text())
        from datetime import datetime,timezone
        deadline=datetime.fromtimestamp(accepted['invitationExpiresAt'],timezone.utc).strftime('%b %d, %Y at %H:%M UTC')
        self.assertIn(deadline,json.loads(self.capture.read_text())['message'])
        self.assertNotIn('24 hours',json.loads(self.capture.read_text())['message'])
        accepted['invitationExpiresAt']=1;receipt_path.write_text(json.dumps(accepted))
        resumed=self.invoke_sender(env,'--resume')
        self.assertEqual(resumed.returncode,0,resumed.stderr)
        self.assertEqual(len(mints.read_text().splitlines()),2)

    def test_explicit_renew_cannot_bypass_foreign_receipt(self):
        state,_,mints,env=self.prepare_shell_resume_fixture()
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        receipt_path.parent.mkdir(parents=True)
        import hashlib
        base=dict(self.context,recipientHash=hashlib.sha256(b'123456789').hexdigest(),epoch=1,invitationExpiresAt=1)
        # A foreign identity is still a hard stop; only an old unsettled send of
        # this same client is recoverable (BU-62).
        previous=dict(base,status='accepted',companyId='foreign')
        receipt_path.write_text(json.dumps(previous))
        rejected=self.invoke_sender(env,'--renew')
        self.assertEqual(rejected.returncode,8,rejected.stderr)
        self.assertIn('delivery receipt identity mismatch',rejected.stderr)
        self.assertFalse(mints.exists());self.assertFalse(self.capture.exists())
        self.assertEqual(json.loads(receipt_path.read_text()),previous)

    def test_explicit_renew_recovers_an_old_uncertain_receipt(self):
        state,_,mints,env=self.prepare_shell_resume_fixture()
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        receipt_path.parent.mkdir(parents=True)
        import hashlib
        base=dict(self.context,recipientHash=hashlib.sha256(b'123456789').hexdigest(),epoch=1,invitationExpiresAt=1)
        for previous in (dict(base,status='uncertain'),dict(base,status='sending')):
            with self.subTest(status=previous['status']):
                receipt_path.write_text(json.dumps(previous))
                recovered=self.invoke_sender(env,'--renew')
                self.assertEqual(recovered.returncode,0,recovered.stderr)
                self.assertTrue(self.capture.exists())
                superseded=receipt_path.with_name(receipt_path.name+'.superseded-1.json')
                self.assertEqual(json.loads(superseded.read_text()),previous)
                self.assertEqual(json.loads(receipt_path.read_text())['status'],'accepted')
                self.capture.unlink();receipt_path.unlink();superseded.unlink()

    def test_conflicting_selected_workspace_pins_refuse_before_issue_or_delivery(self):
        state,foreign,mints,env=self.prepare_shell_resume_fixture()
        env.update(OPENCLAW_WORKSPACE_ROOT=str(state.parent),OPENCLAW_WORKSPACE_PATH=str(foreign.parent))
        result=self.invoke_sender(env,'--renew')
        self.assertEqual(result.returncode,8,result.stderr)
        self.assertIn('OPENCLAW_WORKSPACE_PATH and OPENCLAW_WORKSPACE_ROOT conflict',result.stderr)
        self.assertFalse(mints.exists());self.assertFalse(self.capture.exists())

    def test_completed_interview_refuses_renew_without_changing_answers(self):
        state,_,mints,env=self.prepare_shell_resume_fixture()
        data=json.loads(state.read_text());data['interviewComplete']=True;state.write_text(json.dumps(data))
        before=state.read_bytes()
        result=self.invoke_sender(env,'--renew')
        self.assertEqual(result.returncode,3,result.stderr)
        self.assertFalse(mints.exists());self.assertFalse(self.capture.exists())
        self.assertEqual(state.read_bytes(),before)

    def test_completion_bound_receipt_is_never_time_barred(self):
        """A link valid until the interview is complete has no deadline to police.

        Every stamp an issuer could put on such a receipt -- one long past, one
        far beyond any TTL bound, a wrong type, or none at all -- has to be
        accepted, because none of them is what decides whether the link works.
        """
        resolved=self.resolve()
        base=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',oneUse=True,validUntil='interview-complete',url='https://client.example.com/interview?enroll=fixture.signature')
        stamps=[{'expiresAt':100000-86400*45},{'expiresAt':100000+86400*3650},{'expiresAt':100000+900},{'expiresAt':'nonsense'},{'expiresAt':True},{}]
        for stamp in stamps:
            with self.subTest(stamp=stamp),patch.object(m.time,'time',return_value=100000),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(base,**stamp))+'\n200','')):
                metadata={}
                self.assertEqual(m.issue_invitation(resolved,self.env,'123456789',metadata),base['url'])
                self.assertIsNone(metadata['invitationExpiresAt'])

    def test_only_the_exact_completion_marker_lifts_the_legacy_ttl_bound(self):
        """A near-miss marker must not be a way around the bound it replaces."""
        resolved=self.resolve()
        base=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',oneUse=True,expiresAt=100000+86400*30,url='https://client.example.com/interview?enroll=fixture.signature')
        for marker in ('interview_complete','Interview-Complete','never',True,None,'',{'until':'interview-complete'}):
            receipt=dict(base) if marker is None else dict(base,validUntil=marker)
            with self.subTest(marker=marker),patch.object(m.time,'time',return_value=100000),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(receipt)+'\n200','')):
                with self.assertRaisesRegex(m.Pending,'expiry invalid'):m.issue_invitation(resolved,self.env,'123456789')

    def test_completion_bound_receipt_still_requires_identity_and_one_use(self):
        """Dropping the deadline check must not drop any other binding."""
        resolved=self.resolve()
        good=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',oneUse=True,validUntil='interview-complete',url='https://client.example.com/interview?enroll=fixture.signature')
        for bad in [dict(good,companyId='foreign'),dict(good,tenantId='foreign'),dict(good,installationId='foreign'),dict(good,host='foreign.example.com'),dict(good,oneUse=False),dict(good,protocol='interview-invitation.v2'),dict(good,url='https://foreign.example.com/interview?enroll=fixture.signature'),dict(good,url='https://client.example.com/interview'),dict(good,url='https://client.example.com/interview?enroll=not a token')]:
            with self.subTest(bad=bad),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(bad)+'\n200','')),self.assertRaises(m.Pending):
                m.issue_invitation(resolved,self.env,'123456789')

    def test_validity_sentence_states_completion_or_the_legacy_deadline(self):
        self.assertEqual(m.invitation_validity_sentence(None),'This private sign-in link stays valid until your interview is complete.')
        legacy=m.invitation_validity_sentence(1789000000)
        self.assertIn('expires on ',legacy);self.assertIn(' UTC.',legacy)

    def test_completion_bound_link_tells_the_client_it_lasts_until_completion(self):
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete')
        sent=self.invoke_sender(env)
        self.assertEqual(sent.returncode,0,sent.stderr)
        message=json.loads(self.capture.read_text())['message']
        self.assertIn('stays valid until your interview is complete.',message)
        self.assertNotIn('expires on ',message)
        self.assertNotIn('{{INVITATION_VALIDITY}}',message)
        self.assertNotIn('{{INVITATION_RECOVERY}}',message)
        self.assertEqual(message.count('?enroll='),1)
        self.assertNotIn('fixture.signature',sent.stdout+sent.stderr)
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        self.assertIsNone(json.loads(receipt_path.read_text())['invitationExpiresAt'])
        self.assertEqual(len(mints.read_text().splitlines()),1)

    def test_completion_bound_link_is_not_renewed_by_the_passage_of_time(self):
        """No deadline means no expiry-triggered reissue: only --renew mints again."""
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete')
        self.assertEqual(self.invoke_sender(env).returncode,0)
        guarded=self.invoke_sender(env,'--resume')
        self.assertEqual(guarded.returncode,7,guarded.stderr)
        self.assertEqual(len(mints.read_text().splitlines()),1)
        self.assertEqual(self.invoke_sender(env,'--renew').returncode,0)
        self.assertEqual(len(mints.read_text().splitlines()),2)

    def test_completion_bound_link_is_refused_once_the_interview_is_complete(self):
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete')
        data=json.loads(state.read_text());data['interviewComplete']=True;state.write_text(json.dumps(data))
        before=state.read_bytes()
        result=self.invoke_sender(env,'--renew')
        self.assertEqual(result.returncode,3,result.stderr)
        self.assertFalse(mints.exists());self.assertFalse(self.capture.exists())
        self.assertEqual(state.read_bytes(),before)

    def test_redemption_contract_must_be_declared_by_the_issuer(self):
        """A receipt that states neither contract is refused, not guessed at."""
        resolved=self.resolve()
        base=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',validUntil='interview-complete',url='https://client.example.com/interview?enroll=fixture.signature')
        for declared in [{'oneUse':True},{'redeemable':'until-interview-complete'},{'oneUse':True,'redeemable':'until-interview-complete'},{'oneUse':False,'redeemable':'until-interview-complete'}]:
            with self.subTest(declared=declared),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(base,**declared))+chr(10)+'200','')):
                self.assertEqual(m.issue_invitation(resolved,self.env,'123456789'),base['url'])
        for undeclared in [{},{'oneUse':False},{'oneUse':'yes'},{'redeemable':'forever'},{'redeemable':True},{'oneUse':1}]:
            with self.subTest(undeclared=undeclared),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(base,**undeclared))+chr(10)+'200','')):
                with self.assertRaisesRegex(m.Pending,'protocol mismatch'):m.issue_invitation(resolved,self.env,'123456789')

    def test_reopenable_is_recorded_only_when_the_issuer_declares_it(self):
        resolved=self.resolve()
        base=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',validUntil='interview-complete',oneUse=True,url='https://client.example.com/interview?enroll=fixture.signature')
        for extra,expected in [({'redeemable':'until-interview-complete'},True),({},False),({'redeemable':'forever'},False)]:
            with self.subTest(extra=extra),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(base,**extra))+chr(10)+'200','')):
                metadata={}
                m.issue_invitation(resolved,self.env,'123456789',metadata)
                self.assertIs(metadata['invitationReopenable'],expected)

    def test_validity_sentence_only_promises_reopening_when_the_issuer_allows_it(self):
        self.assertEqual(m.invitation_validity_sentence(None,False),'This private sign-in link stays valid until your interview is complete.')
        reopenable=m.invitation_validity_sentence(None,True)
        self.assertIn('stays valid until your interview is complete',reopenable)
        self.assertIn('open it again',reopenable)
        legacy=m.invitation_validity_sentence(1789000000,True)
        self.assertIn('expires on ',legacy)
        self.assertNotIn('open it again',legacy)

    def test_declared_completion_grace_reaches_delivery_and_receipt_without_changing_state(self):
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete',redeemable='until-interview-complete',completion_grace=86400)
        before=state.read_bytes()
        sent=self.invoke_sender(env)
        self.assertEqual(sent.returncode,0,sent.stderr)
        message=json.loads(self.capture.read_text())['message']
        self.assertIn('stays valid until 24 hours after your interview is complete',message)
        self.assertIn('open it again on any device during that time',message)
        self.assertNotIn('expires on ',message)
        self.assertNotIn('{{INVITATION_',message)
        self.assertEqual(state.read_bytes(),before)
        receipt=json.loads((state.parent/'company-discovery/.interview-link-sends.log.receipt.json').read_text())
        self.assertEqual(receipt['invitationCompletionGraceSeconds'],86400)
        self.assertIsNone(receipt['invitationExpiresAt'])
        self.assertIs(receipt['invitationReopenable'],True)
        self.assertNotIn('fixture.signature',sent.stdout+sent.stderr)

    def test_completion_grace_requires_exact_seconds_and_matching_reusable_contract(self):
        resolved=self.resolve()
        good=dict(protocol='interview-invitation.v1',tenantId='tenant-a',companyId='client-a',installationId='install-a',host='client.example.com',validUntil='interview-complete',redeemable='until-interview-complete',oneUse=True,completionGraceSeconds=86400,url='https://client.example.com/interview?enroll=fixture.signature')
        for value in (True,86400.0,'86400',0,86401,-1,None):
            with self.subTest(value=value),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(good,completionGraceSeconds=value))+'\n200','')):
                with self.assertRaisesRegex(m.Pending,'completion grace invalid'):
                    m.issue_invitation(resolved,self.env,'123456789')
        for extra in ({'redeemable':'single-use'},{'validUntil':'other','expiresAt':int(m.time.time())+900}):
            with self.subTest(extra=extra),patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,json.dumps(dict(good,**extra))+'\n200','')):
                with self.assertRaisesRegex(m.Pending,'completion grace invalid'):
                    m.issue_invitation(resolved,self.env,'123456789')
        self.assertNotIn('24 hours after',m.invitation_validity_sentence(None,True))
        self.assertNotIn('24 hours after',m.invitation_validity_sentence(int(m.time.time())+900,False))

    def test_reopenable_issuer_tells_the_client_the_link_can_be_opened_again(self):
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete',redeemable='until-interview-complete')
        sent=self.invoke_sender(env)
        self.assertEqual(sent.returncode,0,sent.stderr)
        message=json.loads(self.capture.read_text())['message']
        self.assertIn('stays valid until your interview is complete',message)
        self.assertIn('open it again whenever you like, on any device.',message)
        self.assertIn('re-open this same link on any device',message)
        self.assertNotIn('expired or was already used',message)
        self.assertNotIn('expires on ',message)
        self.assertNotIn('{{INVITATION_VALIDITY}}',message)
        self.assertNotIn('{{INVITATION_RECOVERY}}',message)
        self.assertEqual(message.count('?enroll='),1)
        self.assertNotIn('fixture.signature',sent.stdout+sent.stderr)
        receipt_path=state.parent/'company-discovery/.interview-link-sends.log.receipt.json'
        accepted=json.loads(receipt_path.read_text())
        self.assertIsNone(accepted['invitationExpiresAt'])
        self.assertIs(accepted['invitationReopenable'],True)

    def test_single_use_issuer_is_never_promised_as_reopenable(self):
        """An old Command Center burns the link; the client must not be told otherwise."""
        state,_,mints,env=self.prepare_shell_resume_fixture(valid_until='interview-complete')
        sent=self.invoke_sender(env)
        self.assertEqual(sent.returncode,0,sent.stderr)
        message=json.loads(self.capture.read_text())['message']
        self.assertIn('stays valid until your interview is complete.',message)
        self.assertNotIn('open it again',message)
        self.assertNotIn('re-open this same link',message)
        self.assertNotIn('no fresh link needed',message)
        self.assertNotIn('{{INVITATION_RECOVERY}}',message)
        self.assertIn('expired or was already used',message)

    # ── DEC8 row H8: every link is proven from the public internet first ──────
    def test_sender_proves_every_link_even_when_no_verified_origin_record_exists(self):
        """The order names every send, not just the installer's verified receipt.

        A box whose origin comes from commandCenterUrl/CC_PUBLIC_URL used to
        skip the public proof entirely and send a link no outsider had opened.
        Here the public page answers with the Cloudflare Access redirect row H1
        measured: the link must be refused at step 1, nothing minted, nothing
        sent. On main this fixture sends anyway (no verified record -> no proof).
        """
        state,_,mints,env=self.prepare_shell_resume_fixture()
        data=json.loads(state.read_text());data.pop('commandCenterPublicOrigin',None);state.write_text(json.dumps(data))
        fake=self.bin/'curl'
        fake.write_text(proof_site(deny_page=True).replace('PYBIN',sys.executable).replace('FIXTURE_RECEIPT',repr(self.receipt)))
        fake.chmod(0o755)
        sent=self.invoke_sender(env)
        self.assertEqual(sent.returncode,8,sent.stdout+sent.stderr)
        self.assertIn('step 1',sent.stdout+sent.stderr)
        self.assertIn('nothing was sent',sent.stdout+sent.stderr)
        self.assertFalse(self.capture.exists())
        self.assertFalse(mints.exists())

    def test_sender_sends_nothing_when_the_public_proof_fails(self):
        """A page that serves but whose script will not load is not a working link."""
        state,_,mints,env=self.prepare_shell_resume_fixture()
        fake=self.bin/'curl'
        fake.write_text(proof_site(deny_script=True).replace('PYBIN',sys.executable).replace('FIXTURE_RECEIPT',repr(self.receipt)))
        fake.chmod(0o755)
        result=self.invoke_sender(env)
        self.assertEqual(result.returncode,8,result.stdout+result.stderr)
        self.assertIn('step 2',result.stdout+result.stderr)
        self.assertFalse(self.capture.exists())
        self.assertFalse((state.parent/'company-discovery/.interview-link-sends.log.receipt.json').exists())
        self.assertFalse(mints.exists())

    def test_proof_no_start_is_a_failure_exit_never_a_silent_pass(self):
        """A "FAILED step 0" used to exit 0: a proof that never ran read as PASS."""
        proof=ROOT/'23-ai-workforce-blueprint/scripts/prove-interview-link.sh'
        empty=self.root/'no-origin-state.json'
        empty.write_text(json.dumps({'companyId':'client-a','tenantId':'tenant-a','installationId':'install-a','interviewComplete':False}))
        no_origin={key:value for key,value in os.environ.items() if not key.startswith(('INTERVIEW_PROOF','OPENCLAW_','OC_','MC_','CC_PUBLIC')) and key != 'INTERVIEW_GATE_URL'}
        no_origin['HOME']=str(self.root)
        result=subprocess.run(['bash',str(proof),'--state',str(empty)],env=no_origin,capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,8,result.stdout+result.stderr)
        self.assertIn('FAILED step 0',result.stdout)

    def test_origin_must_be_a_hostname_never_an_ip_address(self):
        """A public IP literal is not a weaker origin, it is a different tenant.

        The old check only asked whether the address was global, so 8.8.8.8 and
        any other routable literal passed. No certificate exists for an address
        under the hostname the tenant registry selects configuration by, so an
        accepted literal would carry a client's private sign-in link to an
        origin no tenant is registered under.
        """
        for literal in ('https://8.8.8.8','https://1.1.1.1','https://203.0.113.7','https://[2001:4860:4860::8888]','https://127.0.0.1','https://10.0.0.5','https://[::1]','https://192.168.1.10'):
            with self.subTest(origin=literal),self.assertRaisesRegex(m.Pending,'hostname|loopback|private'):
                m.public_origin(literal)
        # A real hostname is still accepted, so the guard bites only literals.
        self.assertEqual(m.public_origin('https://client.example.com')[0],'https://client.example.com')

    def test_ip_literal_origin_is_refused_before_any_network_call(self):
        for key,literal in [('commandCenterUrl','https://8.8.8.8'),('commandCenterUrl','https://203.0.113.7')]:
            with self.subTest(literal=literal),patch.object(m.subprocess,'run') as run:
                with self.assertRaisesRegex(m.Pending,'hostname'):
                    m.resolve_public_origin(dict(self.state,**{key:literal}),self.env)
                run.assert_not_called()

if __name__=='__main__':unittest.main()
