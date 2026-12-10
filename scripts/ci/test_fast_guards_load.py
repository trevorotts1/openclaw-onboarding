#!/usr/bin/env python3
"""load(): fast-guards.d/*.json entries join fast-guards.json; duplicate names hard-fail.

  python3 scripts/ci/test_fast_guards_load.py
"""
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fast_guards as fg

def entry(name):
    return {'name': name, 'was': f'{name}.yml', 'script': f'scripts/ci/fast-guards.d/{name}.sh',
            'python311': True, 'events': {}}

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
        self.assertTrue(len(names) >= 179)

if __name__ == '__main__':
    unittest.main()
