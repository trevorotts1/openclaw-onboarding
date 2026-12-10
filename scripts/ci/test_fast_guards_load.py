#!/usr/bin/env python3
"""load(): fast-guards.d/*.json entries join fast-guards.json; duplicate names, unknown suites and unreferenced scripts hard-fail.

  python3 scripts/ci/test_fast_guards_load.py
"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fast_guards as fg

def entry(name):
    return {'name': name, 'was': f'{name}.yml', 'script': f'scripts/ci/fast-guards.d/{name}.sh',
            'python311': True, 'suite': 'core', 'events': {}}

def make_ci(base, guards, extra_files):
    os.makedirs(os.path.join(base, 'fast-guards.d'), exist_ok=True)
    json.dump(guards, open(os.path.join(base, 'fast-guards.json'), 'w'))
    for fname, data in extra_files.items():
        json.dump(data, open(os.path.join(base, 'fast-guards.d', fname), 'w'))

class LoadTest(unittest.TestCase):
    def load_in(self, base, guards, extra):
        make_ci(base, guards, extra)
        old = fg.HERE
        fg.HERE = base
        try:
            return fg.load()
        finally:
            fg.HERE = old

    def test_both_sources_load(self):
        with tempfile.TemporaryDirectory() as d:
            got = self.load_in(d, [entry('in-list')], {'extra.json': entry('extra')})
            self.assertEqual([g['name'] for g in got], ['in-list', 'extra'])

    def test_duplicate_name_fails(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as cm:
                self.load_in(d, [entry('dup')], {'dup.json': entry('dup')})
            self.assertIn('dup', str(cm.exception))

    def test_duplicate_across_extra_files_fails(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit):
                self.load_in(d, [entry('a')], {'one.json': entry('x'), 'two.json': entry('x')})

    def test_real_tree_loads_without_duplicates(self):
        names = [g['name'] for g in fg.load()]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(len(names) >= 100)

    def test_unknown_suite_fails(self):
        with tempfile.TemporaryDirectory() as d:
            bad = dict(entry('x'), suite='no-such-suite')
            with self.assertRaises(SystemExit) as cm:
                self.load_in(d, [bad], {})
            self.assertIn('no-such-suite', str(cm.exception))

    def test_missing_suite_is_unsorted_with_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            e = entry('nosuite'); del e['suite']
            got = self.load_in(d, [e], {})
            self.assertEqual(got[0]['suite'], 'unsorted')

    def test_script_no_entry_references_fails(self):
        with tempfile.TemporaryDirectory() as d:
            make_ci(d, [entry('a')], {})
            open(os.path.join(d, 'fast-guards.d', 'orphan.sh'), 'w').write('exit 0\n')
            old = fg.HERE
            fg.HERE = d
            try:
                with self.assertRaises(SystemExit) as cm:
                    fg.load()
            finally:
                fg.HERE = old
            self.assertIn('orphan.sh', str(cm.exception))

    def test_every_suite_belongs_to_exactly_one_job(self):
        flat = [s for suites in fg.JOBS.values() for s in suites]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(len(fg.JOBS), 5)

    def test_list_changes_select_only_new_or_changed_entries(self):
        g1 = dict(entry('one'), events={'pull_request': {'branches': None, 'paths': ['a/**']}})
        g2 = dict(entry('two'), events={'pull_request': {'branches': None, 'paths': ['b/**']}})
        files = ['scripts/ci/fast-guards.json']
        # a change to the list alone runs nothing it did not touch
        self.assertFalse(fg.selected(g1, 'pull_request', 'main', files, changed=set()))
        self.assertTrue(fg.selected(g2, 'pull_request', 'main', files, changed={'two'}))
        # the runner or its workflow runs everything
        self.assertTrue(fg.selected(g1, 'pull_request', 'main', ['scripts/ci/fast_guards.py']))
        self.assertTrue(fg.selected(g1, 'pull_request', 'main', ['.github/workflows/fast-guards.yml']))
        # a guard's own script runs it
        self.assertTrue(fg.selected(g1, 'pull_request', 'main', [g1['script']]))

if __name__ == '__main__':
    unittest.main()
