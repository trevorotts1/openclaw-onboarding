#!/usr/bin/env python3
"""LINK-F: the sender follows suit and proves the link from outside.

Four assertions, one per required half of the unit:

1. `formReady: true` is accepted by the sender's readiness gate when present,
   and today's rule still governs a receipt that does not carry the field.
2. The Cloudflare service password is OPTIONAL: a lone Client ID, a lone
   secret, or neither never refuses on its own. A complete, valid pair is
   still carried through stdin exactly as before.
3. An uncertain send older than 30 minutes is retried ONCE automatically
   instead of locking forever; inside the window nothing is retried, and a
   second automatic retry after that one attempt is still refused.
4. The three "Bookmark your private interview page" lines are gone from the
   sender and replaced by the single keep-this-message sentence; the new
   prove-interview-link.sh exists, prints PASS on a healthy stub, names the
   exact failing step when one is broken, and the sender refuses to send
   anything when the proof fails.

Hermetic: stub HTTP server on loopback, stub OpenClaw CLI, HOME=$TMPDIR.
"""
from __future__ import annotations
import http.server
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SENDER = ROOT / '23-ai-workforce-blueprint/scripts/send-interview-link.sh'
PROOF = ROOT / '23-ai-workforce-blueprint/scripts/prove-interview-link.sh'
HELPER = ROOT / 'shared-utils/interview_invitation.py'

_spec = importlib.util.spec_from_file_location('invitation', HELPER)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

KEEP_SENTENCE = ('Keep this message. This same link opens your interview again '
                 'on any phone or computer.')
BOOKMARK = 'Bookmark your private interview page'


def receipt(**extra):
    base = dict(companyId='client-a', tenantId='tenant-a', installationId='install-a',
                host='client.example.com', protocol=m.PROTOCOL, stage='interview',
                ready=True, missing=[], interviewComplete=False,
                capabilities={'state': True, 'localInterviewPrerequisites': True, 'enrollment': True})
    base.update(extra)
    return base


class ReadinessTests(unittest.TestCase):
    """LINK-6: formReady is what the form needs, not the whole runtime."""

    def setUp(self):
        import sqlite3
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'canonical.db'
        connection = sqlite3.connect(self.db)
        connection.execute('CREATE TABLE interview_prior_completion_declarations '
                           '(tenant_id TEXT, company_id TEXT, installation_id TEXT, source TEXT)')
        connection.close()

    def resolve(self, value):
        return m.resolve_public_origin({'companyId': 'client-a', 'tenantId': 'tenant-a',
                                        'installationId': 'install-a',
                                        'commandCenterUrl': 'https://client.example.com',
                                        'interviewComplete': False},
                                       {'MC_API_TOKEN': 'fixture-secret',
                                        'MC_TENANT_ID': 'tenant-a',
                                        'MC_COMPANY_ID': 'client-a',
                                        'MC_INSTALLATION_ID': 'install-a',
                                        'DATABASE_PATH': str(self.db),
                                        'DASHBOARD_DB_PATH': str(self.db)},
                                       lambda url, token: value)

    def test_form_ready_true_is_accepted_even_when_ready_is_false(self):
        # The Command Center (LINK-E) now answers formReady:true with ready:false
        # while unrelated things (persona catalog, model setting) are missing.
        # The sender must issue on that answer.
        value = receipt(ready=False, missing=['canonical_persona_catalog'],
                        formReady=True)
        resolved = self.resolve(value)
        self.assertEqual(resolved['origin'], 'https://client.example.com')

    def test_form_ready_false_is_still_refused(self):
        with self.assertRaises(m.Pending):
            self.resolve(receipt(ready=False, missing=['x'], formReady=False))

    def test_absent_form_ready_keeps_todays_rule(self):
        # No formReady at all: ready/missing decides exactly as before.
        self.assertEqual(self.resolve(receipt())['origin'], 'https://client.example.com')
        with self.assertRaises(m.Pending):
            self.resolve(receipt(ready=False, missing=['canonical_persona_catalog']))


class CloudflareOptionalTests(unittest.TestCase):
    """LINK-7: the box does not need a Cloudflare service password to check itself."""

    def test_lone_or_absent_cloudflare_credentials_never_refuse(self):
        base = {'MC_API_TOKEN': 'fixture-secret'}
        for extra in ({}, {'CF_ACCESS_CLIENT_ID': 'only-id'},
                      {'CF_ACCESS_CLIENT_SECRET': 'only-secret'}):
            with self.subTest(extra=sorted(extra.items())):
                config = m.curl_auth_config({**base, **extra})
                self.assertIn('Authorization: Bearer fixture-secret', config)
                self.assertNotIn('CF-Access-Client-Id', config)

    def test_complete_pair_is_still_carried(self):
        config = m.curl_auth_config({'MC_API_TOKEN': 'fixture-secret',
                                     'CF_ACCESS_CLIENT_ID': 'fixture-id',
                                     'CF_ACCESS_CLIENT_SECRET': 'fixture-secret-2'})
        self.assertIn('CF-Access-Client-Id: fixture-id', config)
        self.assertIn('CF-Access-Client-Secret: fixture-secret-2', config)


class UncertainRetryTests(unittest.TestCase):
    """LINK-8: one unsure send no longer locks the sender forever."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        bindir = self.root / 'bin'
        bindir.mkdir()
        self.capture = self.root / 'capture.json'
        self.cli = bindir / 'openclaw'
        self.cli.write_text('#!' + sys.executable + '''
import json, os, sys, time
args = sys.argv[1:]
if args == ['--version']:
    print('2026.9.2'); sys.exit(0)
if os.environ.get('STUB_MODE') == 'timeout':
    time.sleep(5); sys.exit(0)
target = args[args.index('--target') + 1]
json.dump({'message': args[args.index('--message') + 1], 'target': target},
          open(os.environ['CAPTURE'], 'w'))
print(json.dumps({'channel': 'telegram',
                  'payload': {'ok': True, 'messageId': 'fixture-message-1', 'chatId': target}}))
''')
        self.cli.chmod(0o755)
        self.ledger = self.root / 'discovery' / 'sends.log'
        self.context = {'origin': 'https://client.example.com', 'companyId': 'client-a',
                        'tenantId': 'tenant-a', 'installationId': 'install-a',
                        'mode': 'start', 'lane': 'legacy'}
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('INTERVIEW_INVITATION_', 'OPENCLAW_', 'OC_'))
               and k != 'FORCE'}
        env.update(HOME=str(self.root), PATH=str(bindir) + os.pathsep + os.environ.get('PATH', ''),
                   OPENCLAW_BIN=str(self.cli), OPENCLAW_ROOT=str(self.root / '.openclaw'),
                   CAPTURE=str(self.capture), STUB_MODE='ack')
        self.env = patch.dict(os.environ, env, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def send(self, **kw):
        return m.send_gateway('Hi - your interview: https://client.example.com/interview',
                              '123456789', self.ledger, self.context,
                              force=os.environ.get('FORCE') == '1', **kw)

    def receipt_path(self):
        return self.ledger.with_suffix(self.ledger.suffix + '.receipt.json')

    def test_automatic_retry_happens_once_after_the_window(self):
        with patch.dict(os.environ, {'STUB_MODE': 'timeout'}):
            code, out = self.send(timeout=0.3)
        self.assertEqual(code, 9)
        self.assertEqual(out['status'], 'uncertain')
        stale = dict(json.loads(self.receipt_path().read_text()),
                     epoch=int(time.time()) - 1860)
        self.receipt_path().write_text(json.dumps(stale))

        # Automatic mode, past the window: this one succeeds and is recorded.
        with patch.dict(os.environ, {'INTERVIEW_INVITATION_AUTOMATIC': '1'}):
            code, out = self.send()
        self.assertEqual(code, 0, out)
        self.assertEqual(out['status'], 'accepted')

        # A second automatic attempt on the same receipt is refused, not sent again
        # (the one automatic retry was spent and is recorded).
        self.capture.unlink()
        accepted = json.loads(self.receipt_path().read_text())
        again = dict(accepted, status='uncertain', epoch=int(time.time()) - 1860)
        self.receipt_path().write_text(json.dumps(again))
        with patch.dict(os.environ, {'INTERVIEW_INVITATION_AUTOMATIC': '1'}):
            with self.assertRaises(m.Pending):
                self.send()
        self.assertFalse(self.capture.exists())

    def test_automatic_retry_does_not_fire_inside_the_window(self):
        with patch.dict(os.environ, {'STUB_MODE': 'timeout'}):
            self.send(timeout=0.3)
        before = self.receipt_path().read_text()
        with patch.dict(os.environ, {'INTERVIEW_INVITATION_AUTOMATIC': '1'}):
            with self.assertRaises(m.Pending):
                self.send()
        self.assertEqual(self.receipt_path().read_text(), before)
        self.assertFalse(self.capture.exists())


class BookmarkSentenceTests(unittest.TestCase):
    """LINK-5: the message stops telling the client to bookmark a page that expires."""

    def test_bookmark_lines_are_gone_and_keep_sentence_takes_their_place(self):
        text = SENDER.read_text()
        self.assertNotIn(BOOKMARK, text)
        self.assertEqual(text.count(KEEP_SENTENCE), 3)
        # Three invitation lanes, three replaced lines.
        self.assertEqual(len(re.findall(r'^' + re.escape(KEEP_SENTENCE) + r'$',
                                        text, re.M)), 3)


class ProofScriptTests(unittest.TestCase):
    """LINK-9: a local pass is not a public pass; the proof says which step broke."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.server = None
        self.port = 0

    def tearDown(self):
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()

    def serve(self, handler_cls):
        httpd = socketserver.TCPServer(('127.0.0.1', 0), handler_cls)
        httpd.daemon_threads = True
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.server = httpd
        self.port = httpd.server_address[1]
        return 'http://127.0.0.1:%d' % self.port

    def write_state(self):
        path = self.root / 'state.json'
        path.write_text(json.dumps({'companyId': 'client-a', 'tenantId': 'tenant-a',
                                    'installationId': 'install-a', 'interviewComplete': False}))
        self.state_path = path
        return path

    def run_proof(self, origin):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('CF_ACCESS', 'MC_'))}
        env.update(HOME=str(self.root), INTERVIEW_PROOF_ORIGIN=origin,
                   MC_API_TOKEN='fixture-secret', MC_TENANT_ID='tenant-a',
                   MC_COMPANY_ID='client-a', MC_INSTALLATION_ID='install-a')
        return subprocess.run(['bash', str(PROOF), '--state', str(self.write_state())],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_proof_exists_and_is_executable(self):
        self.assertTrue(PROOF.is_file())
        self.assertTrue(os.access(PROOF, os.X_OK))

    def test_healthy_stand_in_prints_pass(self):
        html = ('<!doctype html><html><head><title>Your AI Workforce Interview</title>'
                '<script src="/_next/static/chunks/main.js"></script></head>'
                '<body><div id="__next"></div></body></html>')

        class Ok(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body, ctype='application/json', status=200, cookie=''):
                self.send_response(status)
                self.send_header('Content-Type', ctype)
                if cookie:
                    self.send_header('Set-Cookie', cookie)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith('/_next/static/'):
                    self._send(b'console.log("fixture");', 'application/javascript')
                elif self.path.startswith('/api/interview/state'):
                    self._send(b'{"ok":true,"companyId":"client-a"}')
                else:
                    self._send(html.encode(), 'text/html; charset=utf-8')

            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                self.rfile.read(length)
                if self.path.startswith('/api/auth/interview-invitation'):
                    self._send(json.dumps({
                        'protocol': 'interview-invitation.v1',
                        'tenantId': 'tenant-a', 'companyId': 'client-a',
                        'installationId': 'install-a', 'host': '127.0.0.1',
                        'validUntil': 'interview-complete',
                        'redeemable': 'until-interview-complete',
                        'url': 'http://%s/interview?enroll=fixture.ticket'
                               % self.headers.get('Host'),
                    }).encode())
                else:
                    self._send(b'{"ok":true}',
                               cookie='mc_tenant_session=fixture; Path=/; HttpOnly')

        origin = self.serve(Ok)
        result = self.run_proof(origin)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('PASS', result.stdout)
        # The proof records itself in the build state (read the run's own file,
        # never a freshly rewritten one).
        recorded = json.loads(self.state_path.read_text())['interviewLaunch']['publicProof']
        self.assertEqual(recorded['status'], 'pass')

    def test_cloudflare_redirect_names_step_one(self):
        class Redirect(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(302)
                self.send_header('Location', 'https://fixture.cloudflareaccess.com/cdn-cgi/access/login')
                self.end_headers()

        origin = self.serve(Redirect)
        result = self.run_proof(origin)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('step 1', result.stdout)

    def test_missing_script_step_is_named(self):
        class NoScript(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body = (b'<html><body><div id="__next"></div>'
                        b'<p>plain page with no script refs</p></body></html>')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        origin = self.serve(NoScript)
        result = self.run_proof(origin)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('step 2', result.stdout)

    def test_sender_sends_nothing_when_the_proof_fails(self):
        # A box whose public address does not answer: readiness passes (fake
        # curl answers the authenticated endpoint), the proof's own GET fails,
        # and the sender must refuse, name step 1, and never invoke the gateway.
        import sqlite3
        self.serve(lambda *a: None)  # port allocation kept for symmetry
        self.tearDown()
        self.server = None
        workspace = self.root / 'workspace'
        (workspace / 'company-discovery').mkdir(parents=True)
        db = self.root / 'canonical.db'
        connection = sqlite3.connect(db)
        connection.execute('CREATE TABLE interview_prior_completion_declarations '
                           '(tenant_id TEXT, company_id TEXT, installation_id TEXT, source TEXT)')
        connection.close()
        receipt_json = json.dumps({
            'companyId': 'client-a', 'tenantId': 'tenant-a',
            'installationId': 'install-a', 'host': 'client.invalid',
            'protocol': m.PROTOCOL, 'stage': 'interview', 'ready': True,
            'missing': [], 'interviewComplete': False,
            'capabilities': {'state': True, 'localInterviewPrerequisites': True,
                             'enrollment': True}})
        (workspace / '.workforce-build-state.json').write_text(json.dumps({
            'companyId': 'client-a', 'tenantId': 'tenant-a',
            'installationId': 'install-a', 'interviewComplete': False,
            'commandCenterUrl': 'https://client.invalid',
            'commandCenterPublicOrigin': {'companyId': 'client-a',
                                          'tenantId': 'tenant-a',
                                          'installationId': 'install-a',
                                          'origin': 'https://client.invalid',
                                          'verified': True,
                                          'protocol': m.PROTOCOL}}))
        bindir = self.root / 'bin'
        bindir.mkdir()
        capture = self.root / 'capture.json'
        fake_curl = bindir / 'curl'
        fake_curl.write_text('#!' + sys.executable + '''
import sys
url = sys.argv[-1]
if url.endswith('/api/auth/interview-ready'):
    print(%r); print('200'); sys.exit(0)
sys.exit(6)
''' % receipt_json)
        fake_curl.chmod(0o755)
        cli = bindir / 'openclaw'
        cli.write_text('#!' + sys.executable + '''
import json, os, sys
args = sys.argv[1:]
if args == ['--version']:
    print('2026.9.2'); sys.exit(0)
json.dump({'called': True}, open(os.environ['CAPTURE'], 'w'))
target = args[args.index('--target') + 1]
print(json.dumps({'channel': 'telegram',
                  'payload': {'ok': True, 'messageId': 'fixture-message-1', 'chatId': target}}))
''')
        cli.chmod(0o755)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('OPENCLAW_', 'OC_', 'MC_', 'CF_ACCESS')) and k != 'FORCE'}
        env.update(HOME=str(self.root), OPENCLAW_ROOT=str(self.root / '.openclaw'),
                   OPENCLAW_WORKSPACE_ROOT=str(workspace),
                   OPENCLAW_OWNER_CHAT_ID='123456789',
                   PATH=str(bindir) + os.pathsep + os.environ.get('PATH', ''),
                   CAPTURE=str(capture),
                   MC_API_TOKEN='fixture-secret', MC_TENANT_ID='tenant-a',
                   MC_COMPANY_ID='client-a', MC_INSTALLATION_ID='install-a',
                   DATABASE_PATH=str(db), DASHBOARD_DB_PATH=str(db))
        run = subprocess.run(['bash', str(SENDER)], env=env, capture_output=True,
                             text=True, timeout=60)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('step 1', run.stdout + run.stderr)
        self.assertFalse(capture.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
