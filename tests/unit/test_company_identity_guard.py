#!/usr/bin/env python3
"""Item 59: real company identity everywhere; placeholders refused; splits reported."""
import importlib.util, json, os, sqlite3, subprocess, sys, tempfile, unittest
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

    def test_null_slug_never_invents_a_slug_from_the_display_name(self):
        # Dr. Tola (h7rp) and Lyric (4pkz): build-state companySlug null, board already owned by another slug.
        for name, board in (('Dr. Tola Wellness Practice', 'dr-tola-wellness'), ('7 Figure Childcare CEO', 'lyric')):
            with self.subTest(board=board):
                r = self.guard({'companySlug': None, 'companyName': name}, 'COMPANY_SLUG=%s\n' % board)
                self.assertEqual(r.returncode, 8); self.assertIn('would invent', r.stderr); self.assertIn(board, r.stderr)
        # the display name slugifies to the board's own slug: nothing invented, passes
        self.assertEqual(self.guard({'companyName': 'Media Boss Pro'}, 'COMPANY_SLUG=media-boss-pro\n').returncode, 0)

    def seeder(self, config, env):
        company = self.root / 'zhc'; company.mkdir(exist_ok=True)
        (company / 'company-config.json').write_text(json.dumps(config))
        (company / 'departments.json').write_text(json.dumps([{'id': 'marketing', 'name': 'Marketing'}]))
        db = self.app / 'mission-control.db'; sqlite3.connect(db).close()
        full = {k: v for k, v in os.environ.items() if k not in ('MC_COMPANY_ID', 'COMPANY_SLUG', 'COMPANY_NAME')}
        full.update(HOME=str(self.root), DATABASE_PATH=str(db), ZERO_HUMAN_COMPANY_DIR=str(company), **env)
        r = subprocess.run([sys.executable, str(ROOT / '32-command-center-setup/scripts/seed-workspaces.py')],
                           env=full, capture_output=True, text=True)
        with sqlite3.connect(db) as con:
            tables = {t for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return r, tables

    def test_seeder_refuses_placeholder_company_and_seeds_a_real_one(self):
        # Janet Pinkney: MC_COMPANY_ID=default with a real slug; Barrett-style template slug in company-config.
        for config, env in (({'name': 'Walking On Broken Glass LLC', 'slug': 'walking-on-broken-glass-llc'}, {'MC_COMPANY_ID': 'default'}),
                            ({'name': 'Your Company', 'slug': 'your-company'}, {})):
            with self.subTest(env=env, slug=config['slug']):
                r, tables = self.seeder(config, env)
                self.assertEqual(r.returncode, 8, r.stdout + r.stderr); self.assertIn('REFUSED', r.stderr)
                self.assertEqual(tables, set())  # nothing created or seeded
        r, tables = self.seeder({'name': 'Walking On Broken Glass LLC', 'slug': 'walking-on-broken-glass-llc'}, {})
        self.assertNotIn('REFUSED', r.stderr)
        self.assertIn('companies', tables)

    def board_check(self, owner, env_id):
        rfi = ROOT / '32-command-center-setup/scripts/run-full-install.sh'
        db = self.root / ('board-%s-%s.db' % (owner, env_id))
        with sqlite3.connect(db) as con:
            con.execute('CREATE TABLE workspaces(id TEXT, slug TEXT, company_id TEXT)')
            con.execute("INSERT INTO workspaces VALUES ('general-task','general-task',?)", (owner,))
        script = ('fn=$(awk \'/^cc_check_company_id_against_board\\(\\) \\{/{p=1} p{print} p&&/^}/{exit}\' "$RFI"); eval "$fn"; '
                  'log(){ :; }; state_set(){ :; }; cc_repair_company_id(){ echo "REPAIR $2"; }; '
                  'STATE_FILE=/nonexistent; cc_check_company_id_against_board')
        return subprocess.run(['bash', '-c', script], capture_output=True, text=True, env={**os.environ, 'RFI': str(rfi),
                              'SKILL_DIR': str(ROOT / '32-command-center-setup'), 'DATABASE_PATH': str(db), 'MC_COMPANY_ID': env_id})

    def test_board_owned_by_placeholder_is_never_copied_into_env(self):
        r = self.board_check('default', 'walking-on-broken-glass-llc')
        self.assertNotIn('REPAIR', r.stdout); self.assertIn('REFUSED', r.stderr)
        r = self.board_check('default', 'default')  # Janet: consistent placeholder is not a "match"
        self.assertIn('REFUSED', r.stderr)
        # the real repair (env still on a placeholder, board owned by the real company) still runs
        self.assertIn('REPAIR media-boss-pro', self.board_check('media-boss-pro', 'your-company').stdout)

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
