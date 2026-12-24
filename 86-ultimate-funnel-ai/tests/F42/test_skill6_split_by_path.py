"""F42: run Skill 6's split tests by path from the Skill 86 folder (standard library only, no browser).

The new Skill 6 tests sit beside the two existing split test files. This runs them and the slow-screen
stand-in from the recipe folder so the Skill 86 guard runs them either way.
"""
import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
RECIPES = REPO / '06-ghl-install-pages' / 'tools' / 'playwright_recipes'
MODULES = ('test_split_variant_allocation', 'test_split_variant_native', 'test_split_finish', 'test_split_stats',
           'test_slow_screen')


class Skill6SplitTestsByPath(unittest.TestCase):
    def test_skill6_split_and_slow_screen_tests_pass_when_run_by_path(self):
        env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
        proc = subprocess.run([sys.executable, '-m', 'unittest', *MODULES], cwd=str(RECIPES), env=env,
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(0, proc.returncode, proc.stdout[-2000:] + proc.stderr[-2000:])
        self.assertIn('Ran ', proc.stderr)


if __name__ == '__main__':
    unittest.main()
