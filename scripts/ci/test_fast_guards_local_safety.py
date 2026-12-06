#!/usr/bin/env python3
"""A local run of fast_guards.py must never reset or clean the workspace; CI behaviour is unchanged.

  python3 scripts/ci/test_fast_guards_local_safety.py
"""
import os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fast_guards as fg

ENV_KEYS = ('CI', 'GITHUB_WORKSPACE', 'GITHUB_EVENT_NAME', 'GITHUB_EVENT_PATH')


def git(cwd, *a):
    subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t', *a], cwd=cwd, check=True, capture_output=True)


def make_repo(keep=False):
    d = tempfile.mkdtemp(prefix='fgtest-')
    open(os.path.join(d, 'tracked.txt'), 'w').write('original\n')
    open(os.path.join(d, 'guard.sh'), 'w').write('exit 0\n')
    git(d, 'init', '-q'); git(d, 'add', '.'); git(d, 'commit', '-qm', 'init')
    open(os.path.join(d, 'tracked.txt'), 'w').write('EDITED\n')
    open(os.path.join(d, 'untracked.txt'), 'w').write('mine\n')
    open(os.path.join(d, 'ignored.log'), 'w').write('x\n')
    open(os.path.join(d, '.gitignore'), 'w').write('ignored.log\n')
    if keep:
        open(os.path.join(d, '.hygiene-keep'), 'w').write('')
    return d


def run_main(d, **env):
    saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}
    old_load, old_cwd, old_argv = fg.load, os.getcwd(), sys.argv
    fg.load = lambda: [{'name': 'fake', 'script': 'guard.sh', 'python311': True, 'was': 'x', 'events': {}}]
    os.chdir(d); sys.argv = ['fast_guards.py']
    os.environ.update(env)
    try:
        return fg.main()
    finally:
        fg.load = old_load; os.chdir(old_cwd); sys.argv = old_argv
        for k in ENV_KEYS:
            os.environ.pop(k, None)
            if saved[k] is not None: os.environ[k] = saved[k]


def read(d, f):
    p = os.path.join(d, f)
    return open(p).read() if os.path.exists(p) else None


class LocalSafety(unittest.TestCase):
    def test_local_run_keeps_uncommitted_and_untracked(self):
        d = make_repo()
        self.assertEqual(run_main(d), 0)
        self.assertEqual(read(d, 'tracked.txt'), 'EDITED\n')
        self.assertEqual(read(d, 'untracked.txt'), 'mine\n')
        self.assertEqual(read(d, 'ignored.log'), 'x\n')

    def test_ci_without_workspace_is_still_local(self):
        d = make_repo()
        run_main(d, CI='true')
        self.assertEqual(read(d, 'untracked.txt'), 'mine\n')

    def test_ci_resets_as_before(self):
        d = make_repo()
        self.assertEqual(run_main(d, CI='true', GITHUB_WORKSPACE=d), 0)
        self.assertEqual(read(d, 'tracked.txt'), 'original\n')
        self.assertIsNone(read(d, 'untracked.txt'))
        self.assertIsNone(read(d, 'ignored.log'))  # -x still applies in CI

    def test_hygiene_keep_blocks_reset_even_in_ci(self):
        d = make_repo(keep=True)
        run_main(d, CI='true', GITHUB_WORKSPACE=d)
        self.assertEqual(read(d, 'tracked.txt'), 'EDITED\n')
        self.assertEqual(read(d, 'untracked.txt'), 'mine\n')

    def test_help_exits_before_running_guards(self):
        d = make_repo()
        marker = os.path.join(d, 'ran')
        open(os.path.join(d, 'guard.sh'), 'w').write(f'touch {marker}\n')
        here = os.path.dirname(os.path.abspath(__file__))
        for flag in ('-h', '--help'):
            r = subprocess.run([sys.executable, os.path.join(here, 'fast_guards.py'), flag], cwd=d, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            self.assertIn('--shard', r.stdout)
            self.assertFalse(os.path.exists(marker))
            self.assertEqual(read(d, 'untracked.txt'), 'mine\n')


if __name__ == '__main__':
    unittest.main()
