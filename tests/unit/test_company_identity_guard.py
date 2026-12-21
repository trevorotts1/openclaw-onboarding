#!/usr/bin/env python3
"""Item 59: real company identity everywhere; placeholders refused; splits reported."""
import importlib.util, json, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / 'shared-utils/company_identity_guard.py'
spec = importlib.util.spec_from_file_location('launch', ROOT / '32-command-center-setup/scripts/interview-launch.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)


class Identity(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.app = self.root / 'app'; self.app.mkdir()
        self.state = self.root / 'workspace/.workforce-build-state.json'

    def guard(self, state, env='', slug=''):
        self.state.parent.mkdir(exist_ok=True); self.state.write_text(json.dumps(state))
        (self.app / '.env.local').write_text(env)
        return subprocess.run([sys.executable, str(GUARD), '--state', str(self.state), '--env-file',
                               str(self.app / '.env.local'), '--slug', slug], capture_output=True, text=True)

    def test_every_observed_placeholder_is_refused(self):
        for bad in ('default', 'my-company', 'your-company', 'stephanie'):
            with self.subTest(bad=bad):
                r = self.guard({'companySlug': bad, 'companyName': 'Stephanie Brown'})
                self.assertEqual(r.returncode, 8); self.assertIn(bad, r.stderr)
                with self.assertRaises(ValueError):
                    m.initialize(self.state, bad, 'Stephanie Brown', '', {})
        with self.assertRaises(ValueError):
            m.initialize(self.state, 'janet-pinkney', 'Janet Pinkney', '', {'MC_COMPANY_ID': 'default'})

    def test_split_board_is_reported_not_silently_replaced(self):
        # a3go: state slug differs from the company that owns the board in .env.local
        r = self.guard({'companySlug': 'dr-stephanie-brown'}, 'COMPANY_SLUG=other-company\n')
        self.assertEqual(r.returncode, 8); self.assertIn('company split', r.stderr)

    def test_real_name_written_everywhere_and_rerun_is_unchanged(self):
        m.initialize(self.state, 'janet-pinkney', 'Janet Pinkney', '', {})
        (self.app / '.env.local').write_text('MC_API_TOKEN=fixture-token\n')
        m.provision(self.state, self.app, self.root, {})
        with sqlite3.connect(self.app / 'mission-control.db') as db:
            db.execute('CREATE TABLE companies(id TEXT PRIMARY KEY,name TEXT,slug TEXT UNIQUE)')
        m.bind_database(self.state, self.app)
        s = json.loads(self.state.read_text()); env = m.env_read(self.app / '.env.local')
        cfg = json.loads((Path(env['ZERO_HUMAN_COMPANY_DIR']) / 'company-config.json').read_text())
        with sqlite3.connect(self.app / 'mission-control.db') as db:
            row = db.execute('SELECT id,name,slug FROM companies').fetchall()
        self.assertEqual((s['companySlug'], s['companyName']), ('janet-pinkney', 'Janet Pinkney'))
        self.assertEqual((cfg['companySlug'], cfg['companyName']), ('janet-pinkney', 'Janet Pinkney'))
        self.assertEqual((env['COMPANY_SLUG'], env['MC_COMPANY_ID']), ('janet-pinkney', s['companyId']))
        self.assertEqual(row, [(s['companyId'], 'Janet Pinkney', 'janet-pinkney')])
        self.assertEqual(self.guard(s, (self.app / '.env.local').read_text()).returncode, 0)
        before = m.env_read(self.app / '.env.local')
        m.provision(self.state, self.app, self.root, {})
        self.assertEqual(m.env_read(self.app / '.env.local'), before)

    def test_provision_refuses_a_board_owned_by_another_company(self):
        m.initialize(self.state, 'janet-pinkney', 'Janet Pinkney', '', {})
        (self.app / '.env.local').write_text('MC_API_TOKEN=t\nCOMPANY_SLUG=my-company\n')
        before = (self.app / '.env.local').read_bytes()
        with self.assertRaises(ValueError):
            m.provision(self.state, self.app, self.root, {})
        self.assertEqual((self.app / '.env.local').read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
