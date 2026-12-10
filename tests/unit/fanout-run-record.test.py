#!/usr/bin/env python3
"""The R29 fan-out record discriminates (Trevor's order: fan out up to 10
workflows with 10 agents, visible, deepseek-chain).

Each case runs scripts/ci/fanout_run_record.py as a real process against
throwaway records under TMPDIR. On the tree before this change the script does
not exist, so every case fails there. Here they must all pass, including the
negative cases: a record with a silent agent, an unreturned agent, no visible
flag, or more than ten agents per workflow is never a PASS.

Hermetic: no network, no gh, no openclaw, no model call.
Run: python3 tests/unit/fanout-run-record.test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / 'scripts' / 'ci' / 'fanout_run_record.py'


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *args],
                          capture_output=True, text=True)


class FanoutRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.prompts = self.root / 'prompts'
        self.prompts.mkdir()
        self.record = self.root / 'run.json'
        self.units = ['ROW-A1', 'ROW-A2']

    def give_prompts(self, units=None):
        for unit in (units or self.units):
            (self.prompts / (unit + '.txt')).write_text('ORDER %s\n' % unit, encoding='utf-8')

    def open_run(self, units=None, visible=True, models='deepseek-chain[1m]'):
        units = units or self.units
        argv = ['open', '--record', str(self.record), '--workflow', 'ROWS 01',
                '--repo', 'trevorotts1/openclaw-onboarding', '--branch', 'dec8/ROW-A1',
                '--models', models, '--units', ','.join(units), '--prompts', str(self.prompts)]
        if visible:
            argv.append('--visible')
        return run(*argv)

    def close_run(self, results):
        path = self.root / 'results.json'
        path.write_text(json.dumps(results), encoding='utf-8')
        return run('close', '--record', str(self.record), '--results', str(path))

    def test_script_exists(self):
        self.assertTrue(SCRIPT.is_file(), 'scripts/ci/fanout_run_record.py is missing')

    def test_complete_run_passes(self):
        self.give_prompts()
        self.assertEqual(self.open_run().returncode, 0)
        self.assertEqual(self.close_run({u: {'pr': '0'} for u in self.units}).returncode, 0)
        result = run('check', '--record', str(self.record), '--expect-units', '2')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('RESULT PASS', result.stdout)

    def test_missing_record_is_fail_never_pass(self):
        result = run('check', '--record', str(self.record))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('MISSING', result.stdout)

    def test_open_refuses_an_empty_prompt(self):
        self.give_prompts()
        (self.prompts / 'ROW-A2.txt').write_text('   \n', encoding='utf-8')
        self.assertEqual(self.open_run().returncode, 2)

    def test_open_refuses_a_duplicate_unit(self):
        self.give_prompts()
        self.assertEqual(self.open_run(units=['ROW-A1', 'ROW-A1']).returncode, 2)

    def test_open_hides_no_prompt(self):
        self.give_prompts()
        self.assertEqual(self.open_run().returncode, 0)
        record = json.loads(self.record.read_text(encoding='utf-8'))
        self.assertEqual(sorted(record['prompts']), sorted(self.units))
        self.assertIn('ORDER ROW-A2', record['prompts']['ROW-A2'])

    def test_unreturned_agent_is_not_a_pass(self):
        self.give_prompts()
        self.open_run()
        self.assertEqual(self.close_run({self.units[0]: {'pr': '0'}}).returncode, 1)
        result = run('check', '--record', str(self.record))
        self.assertEqual(result.returncode, 1)
        self.assertIn('no return for: ROW-A2', result.stdout)

    def test_not_visible_is_not_a_pass(self):
        self.give_prompts()
        self.open_run(visible=False)
        self.close_run({u: {'pr': '0'} for u in self.units})
        result = run('check', '--record', str(self.record))
        self.assertEqual(result.returncode, 1)
        self.assertIn('visible=false', result.stdout)

    def test_over_ten_agents_is_not_a_pass(self):
        units = ['ROW-X%d' % i for i in range(11)]
        self.give_prompts(units)
        self.open_run(units=units)
        self.close_run({u: {'pr': '0'} for u in units})
        result = run('check', '--record', str(self.record), '--expect-units', '11')
        self.assertEqual(result.returncode, 1)
        self.assertIn('exceeds the max agents', result.stdout)

    def test_ten_agents_is_the_ceiling_and_passes(self):
        units = ['ROW-X%d' % i for i in range(10)]
        self.give_prompts(units)
        self.open_run(units=units)
        self.close_run({u: {'pr': '0'} for u in units})
        result = run('check', '--record', str(self.record), '--expect-units', '10')
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_close_refuses_an_unopened_run(self):
        path = self.root / 'results.json'
        path.write_text('{}', encoding='utf-8')
        self.assertEqual(run('close', '--record', str(self.record),
                             '--results', str(path)).returncode, 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
