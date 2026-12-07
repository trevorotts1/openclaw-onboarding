#!/usr/bin/env python3
"""LINK-G: the installer stops blocking on Cloudflare.

Proof for the four LINK-G changes: the Access probe targets / (the interview
page will be a bypass path), no Command Center email list is written, a
placeholder address no longer blocks, a missing Cloudflare login records
dashboardLogin: pending-operator and succeeds, a finished state is never given
an explicit interviewComplete:false, and the tenant-registry gap requires
issuer and audience only.
"""
import importlib.util, json, sys, tempfile, unittest, urllib.error, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('link_g_launch', ROOT / '32-command-center-setup/scripts/interview-launch.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

AUD = 'a' * 64


class LinkG(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / 'workspace/.workforce-build-state.json'
        self.app = self.root / 'app'; self.app.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def login(self):
        def fetch(origin):
            return 302, 'https://team.cloudflareaccess.com/cdn-cgi/access/login/client.example.com?kid=' + AUD + '&redirect_url=%2F'
        return fetch

    def provisioned(self, email='owner@example.test'):
        m.initialize(self.state, 'client-a', 'Client A', email, {})
        (self.app / '.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        m.provision(self.state, self.app, self.root, {'MC_TENANT_PUBLIC_URL': 'https://client.example.com'})
        return json.loads(m.env_read(self.app / '.env.local')['MC_TENANT_REGISTRY_JSON'])

    def registry_entry(self):
        return json.loads(m.env_read(self.app / '.env.local')['MC_TENANT_REGISTRY_JSON'])['client.example.com']

    def test_probe_targets_the_root_not_the_interview_page(self):
        seen = {}

        class Opener:
            def open(self, request, timeout):
                seen['url'] = request.full_url
                raise urllib.error.HTTPError(request.full_url, 302, 'Found', {'Location': 'x'}, None)

        original = urllib.request.build_opener
        urllib.request.build_opener = lambda *a: Opener()
        try:
            self.assertEqual(m.access_login('https://client.example.com'), (302, 'x'))
        finally:
            urllib.request.build_opener = original
        self.assertEqual(seen['url'], 'https://client.example.com/')

    def test_a_placeholder_email_passes_and_no_email_list_is_written(self):
        for email in ('pending+client-a@zerohumanworkforce.com', 'owner@example.test'):
            with self.subTest(email=email):
                self.tearDown(); self.setUp()
                registry = self.provisioned(email)
                self.assertNotIn('subjects', registry['client.example.com'])
                self.assertTrue(m.register_access(self.state, self.app, fetch=self.login()))
                entry = self.registry_entry()
                self.assertEqual((entry['issuer'], entry['audience']), ('https://team.cloudflareaccess.com', AUD))
                self.assertNotIn('subjects', entry)

    def test_a_missing_cloudflare_login_records_pending_operator_and_succeeds(self):
        self.provisioned()
        before = (self.app / '.env.local').read_bytes()
        self.assertIs(m.register_access(self.state, self.app, fetch=lambda origin: (200, None)), False)
        self.assertEqual((self.app / '.env.local').read_bytes(), before)
        self.assertEqual(json.loads(self.state.read_text())['dashboardLogin'], 'pending-operator')
        original_login, original_argv = m.access_login, sys.argv
        m.access_login = lambda origin: (200, None)
        sys.argv = ['interview-launch.py', 'register-access', '--state', str(self.state), '--app', str(self.app)]
        try:
            self.assertEqual(m.main(), 0)
        finally:
            m.access_login, sys.argv = original_login, original_argv

    def test_a_finished_state_is_never_given_an_explicit_false(self):
        self.state.parent.mkdir(parents=True)
        cases = {
            'buildCompletedAt': {},
            'receipt': {'receipt': True},
        }
        for name, extra in cases.items():
            with self.subTest(case=name):
                self.tearDown(); self.setUp()
                self.state.parent.mkdir(parents=True)
                state = {'companySlug': 'client-a', 'companyId': 'legacy-id', 'buildType': 'legacy', 'buildCompletedAt': '2026-06-20T12:00:44Z'}
                self.state.write_text(json.dumps(state))
                if extra:
                    receipt = self.state.parent / 'company-discovery/interview-completion-receipt.json'
                    receipt.parent.mkdir()
                    receipt.write_text(json.dumps({'completedAt': '2026-06-20T12:00:44Z'}))
                m.initialize(self.state, 'client-a', 'Client A', 'owner@example.test', {})
                self.assertNotIn('interviewComplete', json.loads(self.state.read_text()))

    def test_tenant_registry_requires_only_issuer_and_audience(self):
        sys.path.insert(0, str(ROOT / 'shared-utils'))
        import ensure_cc_tenant_env as E
        ident = dict(kind='self', tenantId='t', companyId='c1', installationId='i')
        for entry, expected in ((dict(ident, issuer='https://x.cloudflareaccess.com', audience='a'), 0),
                                (dict(ident, issuer='https://x.cloudflareaccess.com'), 3)):
            with self.subTest(missing_audience=expected):
                self.tearDown(); self.setUp()
                (self.app / '.env.local').write_text("MC_TENANT_REGISTRY_JSON='%s'\n" % json.dumps({'client.example.test': entry}))
                self.assertEqual(E.check_tenant_registry(self.app)[0], expected)


if __name__ == '__main__':
    unittest.main()
