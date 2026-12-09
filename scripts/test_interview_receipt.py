#!/usr/bin/env python3
"""DONE-A: the interview completion receipt and the one reader that trusts it.

The receipt is the record that survives the thing that broke: a finished
interview re-judged by today's rules, or its build-state file rewritten, moved
or lost. These tests drive the receipt module, the reader's first rule, the
state writer that creates the receipt, and the two build-workforce refusals that
must accept one.

Run with HOME pointed at a fresh directory; every test also chdirs into its own
sandbox, so no real box is ever read or written:
    HOME=$(mktemp -d) python3 -I scripts/test_interview_receipt.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECEIPT_MODULE = ROOT / 'scripts' / 'interview_receipt.py'
READER = ROOT / 'scripts' / 'interview_status.py'
WRITER = ROOT / '23-ai-workforce-blueprint' / 'scripts' / 'update-interview-state.sh'
BUILD = ROOT / '23-ai-workforce-blueprint' / 'scripts' / 'build-workforce.py'
WS_RECEIPT = ('company-discovery', 'interview-completion-receipt.json')
ROOT_RECEIPT = '.interview-completion-receipt.json'


class _Refused(Exception):
    """Stands in for _refuse_interview_pending, which exits the process."""

CANONICAL_ANSWERS = [
    ("What is your company name?",
     "The company name is Ridgeway Supply, a wholesale parts business."),
    ("What industry are you in?",
     "We work in wholesale distribution and industrial supply."),
    ("What feeling do you want your brand to evoke?",
     "Confident and capable, like the person you become after doing the work with us."),
    ("What feeling do you want your customers to leave with after working with you?",
     "Empowered and clear, with a concrete plan they actually believe they can follow."),
    ("What words would your best customer use to describe you?",
     "Bold, direct and warm, honest without being harsh, steady without being slow."),
    ("How would you describe your brand voice?",
     "Plain-spoken and encouraging, like a trusted friend who tells the truth."),
    ("Who is your ideal customer — and why do they come to YOU specifically?",
     "Shop owners over 40 rebuilding their businesses; they come to us because we "
     "have done it ourselves."),
    ("Why do people come to YOU versus anyone else who does what you do?",
     "We build the systems big agencies ignore, and we stay with the owner until "
     "they work."),
    ("What would you like to name your company's home base?",
     "The Ridgeway Home Base works well for us."),
]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def transcript_text():
    lines = ['# Workforce Interview Answers', '']
    for question, answer in CANONICAL_ANSWERS:
        lines += ['---', f'**Q:** {question}', f'**A:** {answer}',
                  '**Logged:** July 30, 2026 at 12:00 AM', '']
    for index in range(1, 12):
        lines += ['---',
                  f'**Q** Follow-up question {index}: tell me more about how you run '
                  'the business today.',
                  f'**A:** A real owner answer for follow-up {index}, describing the '
                  'business in enough detail to be genuine and specific.',
                  '**Logged:** July 30, 2026 at 12:00 AM', '']
    return '\n'.join(lines)


class Sandbox(unittest.TestCase):
    """Each test gets its own HOME, OpenClaw root and workspace, never the box's."""

    KEYS = ('HOME', 'OPENCLAW_ROOT', 'OC_CONFIG', 'OC_ROOT',
            'WORKFORCE_BUILD_STATE_FILE', 'OPENCLAW_WORKSPACE_PATH',
            'OPENCLAW_WORKSPACE_ROOT', 'DASHBOARD_DB_PATH', 'DATABASE_PATH')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.previous = {key: os.environ.get(key) for key in self.KEYS}
        self.previous_cwd = os.getcwd()
        os.environ['HOME'] = str(self.home)
        self.oc_root = self.home / '.openclaw'
        self.workspace = self.oc_root / 'workspace'
        (self.workspace / 'company-discovery').mkdir(parents=True)
        os.environ['OPENCLAW_ROOT'] = str(self.oc_root)
        for key in self.KEYS[2:]:
            os.environ.pop(key, None)
        os.chdir(self.home)

    def tearDown(self):
        os.chdir(self.previous_cwd)
        for key, value in self.previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def receipt(self):
        self.assertTrue(RECEIPT_MODULE.is_file(),
                        f'the receipt module does not exist: {RECEIPT_MODULE}')
        return load(RECEIPT_MODULE, 'interview_receipt_under_test')

    def workspace_receipt(self) -> Path:
        return self.workspace.joinpath(*WS_RECEIPT)

    def root_receipt(self) -> Path:
        return self.oc_root / ROOT_RECEIPT


class ReceiptModule(Sandbox):
    def test_write_creates_both_copies_with_every_field(self):
        made = self.receipt().write('web', evidence={'questionCount': 29},
                                    quality_verdict='pass', company_name='Ridgeway Supply')
        self.assertEqual(sorted(made), sorted(['version', 'when', 'how', 'evidence',
                                               'qualityVerdict', 'companyName']))
        self.assertTrue(self.workspace_receipt().is_file(), 'workspace copy missing')
        self.assertTrue(self.root_receipt().is_file(), 'openclaw-root copy missing')
        for path in (self.workspace_receipt(), self.root_receipt()):
            document = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(document['how'], 'web')
            self.assertEqual(document['qualityVerdict'], 'pass')
            self.assertEqual(document['companyName'], 'Ridgeway Supply')
            self.assertEqual(document['evidence'], {'questionCount': 29})

    def test_a_second_write_never_changes_the_first(self):
        module = self.receipt()
        first = module.write('web', evidence={'questionCount': 29},
                             quality_verdict='pass', company_name='Ridgeway Supply')
        again = module.write('operator', evidence={'questionCount': 3},
                             quality_verdict='fail', company_name='Other Name')
        self.assertEqual(again['how'], first['how'])
        self.assertEqual(again['qualityVerdict'], first['qualityVerdict'])
        self.assertEqual(again['companyName'], 'Ridgeway Supply')
        self.assertEqual(again['when'], first['when'])

    def test_every_how_word_is_accepted_and_no_other(self):
        module = self.receipt()
        self.assertEqual(tuple(module.HOWS), ('web', 'telegram', 'backfill', 'operator'))
        for index, word in enumerate(module.HOWS):
            with self.subTest(how=word):
                root = self.home / f'root-{index}'
                root.mkdir()
                workspace = self.home / f'ws-{index}'
                (workspace / 'company-discovery').mkdir(parents=True)
                os.environ['OPENCLAW_ROOT'] = str(root)
                os.environ['OPENCLAW_WORKSPACE_PATH'] = str(workspace)
                self.assertEqual(module.write(word)['how'], word)
        with self.assertRaises(ValueError):
            module.write('carrier-pigeon')

    def test_asked_by_maps_onto_the_four_words(self):
        module = self.receipt()
        self.assertEqual(module.how_from('interview-web'), 'web')
        self.assertEqual(module.how_from('Telegram'), 'telegram')
        self.assertEqual(module.how_from('agent-name'), 'operator')
        self.assertEqual(module.how_from(''), 'operator')

    def test_exists_and_read_follow_the_file(self):
        module = self.receipt()
        self.assertFalse(module.exists())
        self.assertIsNone(module.read())
        module.write('backfill', quality_verdict='needs-review', company_name='Ridgeway Supply')
        self.assertTrue(module.exists())
        self.assertEqual(module.read()['companyName'], 'Ridgeway Supply')

    def test_a_bad_or_foreign_file_is_not_a_receipt(self):
        module = self.receipt()
        target = self.workspace_receipt()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('{not json', encoding='utf-8')
        self.assertFalse(module.exists())
        target.write_text('[]', encoding='utf-8')
        self.assertFalse(module.exists())

    def test_one_existing_copy_is_healed_by_copy_not_by_a_second_receipt(self):
        """A box has ONE receipt: the missing copy gets those exact bytes.

        On main the second path is composed fresh from this call's arguments, so
        the box ends with two receipts that disagree. Here it must be identical.
        """
        module = self.receipt()
        first = module.write('web', evidence={'questionCount': 29},
                             quality_verdict='pass', company_name='Ridgeway Supply',
                             when='2026-12-06T16:01:00Z')
        self.assertTrue(self.root_receipt().is_file())
        self.root_receipt().unlink()          # one receipt present, the other missing
        self.assertFalse(self.root_receipt().exists())

        module.write('operator', evidence={'questionCount': 3},
                     quality_verdict='fail', company_name='Other Name')
        self.assertTrue(self.root_receipt().is_file(), 'the missing copy was not restored')
        self.assertEqual(self.root_receipt().read_bytes(), self.workspace_receipt().read_bytes(),
                         'the two receipts are not byte-identical')
        self.assertEqual(json.loads(self.root_receipt().read_text(encoding='utf-8'))['how'], 'web')
        self.assertEqual(module.read()['when'], first['when'])

    def test_single_file_that_is_not_a_receipt_is_not_copied_and_a_real_one_is_written(self):
        """A damaged file must not be duplicated, and must not stop a real receipt.

        Main's behaviour on this shape: the bad file is left alone and a real
        receipt is composed on the missing path. Copying an invalid file verbatim
        would leave two junk copies where a real receipt used to be written.
        """
        module = self.receipt()
        target = self.workspace_receipt()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('[]', encoding='utf-8')

        made = module.write('web', evidence={'questionCount': 29},
                            company_name='Ridgeway Supply')
        self.assertEqual(target.read_text(encoding='utf-8'), '[]',
                         'the damaged file was touched')
        self.assertTrue(self.root_receipt().is_file(), 'no real receipt was written')
        self.assertEqual(made['companyName'], 'Ridgeway Supply')
        self.assertEqual(json.loads(self.root_receipt().read_text(encoding='utf-8'))['version'], 1)


class OneReader(Sandbox):
    def test_receipt_with_explicit_false_reads_complete(self):
        self.receipt().write('operator', company_name='Ridgeway Supply')
        status = load(READER, 'interview_status_under_test')
        self.assertEqual(status.state_of({'interviewComplete': False}), 'COMPLETE')

    def test_receipt_with_a_missing_state_file_reads_complete(self):
        self.receipt().write('web', company_name='Ridgeway Supply')
        status = load(READER, 'interview_status_under_test')
        missing = self.workspace / 'absent-state.json'
        self.assertFalse(missing.exists())
        self.assertEqual(status.state_of({}, state_path=missing), 'COMPLETE')

    def test_no_receipt_behaves_exactly_as_today(self):
        self.assertFalse(self.receipt().exists())
        status = load(READER, 'interview_status_under_test')
        none = None          # "the caller checked, there is none"
        self.assertEqual(status.state_of({'interviewComplete': False}, receipt=none),
                         'NOT_STARTED')
        self.assertEqual(status.state_of({'interviewComplete': False}, receipt=none,
                                         gate={'answers': 2, 'missingRequired': ['x']}),
                         'IN_PROGRESS')
        self.assertEqual(status.state_of({'interviewComplete': False}, receipt=none,
                                         gate={'answers': 5, 'missingRequired': []}), 'READY')
        self.assertEqual(status.state_of({'interviewComplete': True}), 'COMPLETE')
        self.assertEqual(status.state_of(None, unreadable=True), 'UNDETERMINED')

    def test_the_receipt_never_masks_a_finished_build_or_a_build_in_progress(self):
        self.receipt().write('web')
        status = load(READER, 'interview_status_under_test')
        self.assertEqual(status.state_of({'completionVerification': {'status': 'verified'}}),
                         'BUILT')
        self.assertEqual(status.state_of({'interviewComplete': True,
                                          'confirmationsComplete': True}), 'BUILDING')

    def _cli(self, state, *extra):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        return subprocess.run([sys.executable, '-B', str(READER), '--state', str(state), *extra],
                              capture_output=True, text=True, timeout=60, env=env,
                              cwd=str(self.home))

    def test_the_command_line_reads_a_receipt_beside_a_false_flag(self):
        self.receipt().write('web', company_name='Ridgeway Supply')
        state = self.workspace / '.workforce-build-state.json'
        state.write_text(json.dumps({'interviewComplete': False}), encoding='utf-8')
        run = self._cli(state, '--json')
        self.assertEqual((run.returncode, json.loads(run.stdout)['status']),
                         (0, 'COMPLETE'), run.stderr)

    def test_the_command_line_reads_a_receipt_when_the_state_file_is_missing(self):
        self.receipt().write('web', company_name='Ridgeway Supply')
        run = self._cli(self.workspace / 'missing-state.json')
        self.assertEqual((run.returncode, run.stdout.strip()), (0, 'COMPLETE'), run.stderr)


class StateWriterCreatesTheReceipt(Sandbox):
    def setUp(self):
        super().setUp()
        shim = self.home / 'shim-bin'
        shim.mkdir()
        cli = shim / 'openclaw'
        cli.write_text('#!/usr/bin/env bash\necho "openclaw $*" >> "${SHIM_LOG:-/dev/null}"\n'
                       'exit 0\n', encoding='utf-8')
        cli.chmod(0o755)
        self.shim_log = self.home / 'shim.log'
        self.state = self.workspace / '.workforce-build-state.json'
        self.state.write_text(json.dumps({
            'version': 1,
            'interviewComplete': False,
            'ownerChat': 9999999999,
            'ownerName': 'Fixture Owner',
            'companyName': 'Ridgeway Supply',
            'industry': 'wholesale-distribution',
            'agentName': 'FixtureCEO',
            'brand_evokes': 'confident',
            'customer_feeling': 'empowered',
            'brand_descriptors': 'bold, direct, warm',
            'ideal_customer': 'shop owners over 40',
            'unique_differentiator': 'We build what big agencies ignore',
            'departments': [{'slug': 'operations', 'status': 'pending'}],
            'interviewProgress': {
                'lastQuestionNumber': 11,
                'lastQuestionPhase': 'operations',
                'lastQuestionAskedBy': 'interview-web',
                'lastQuestionAt': '2026-07-30T04:05:26Z',
            },
        }), encoding='utf-8')
        self.answers = self.workspace / 'company-discovery' / 'workforce-interview-answers.md'
        self.answers.write_text(transcript_text(), encoding='utf-8')

    def _complete(self, *extra):
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
                   SHIM_LOG=str(self.shim_log),
                   PATH=f"{self.home / 'shim-bin'}{os.pathsep}{os.environ.get('PATH', '')}")
        return subprocess.run(['bash', str(WRITER), '--state', str(self.state), *extra],
                              capture_output=True, text=True, timeout=300, env=env,
                              cwd=str(self.home))

    def test_completion_writes_a_receipt_naming_the_evidence_and_the_verdict(self):
        run = self._complete('--complete', '--phase', 'operations',
                             '--question-number', '11', '--asked-by', 'interview-web')
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertTrue(json.loads(self.state.read_text(encoding='utf-8'))['interviewComplete'],
                        'the fixture did not complete, so the receipt cannot be judged: '
                        + run.stdout[-2000:] + run.stderr[-2000:])
        self.assertTrue(self.workspace_receipt().is_file(),
                        f'completion was recorded but no receipt was written at '
                        f'{self.workspace_receipt()}')
        receipt = json.loads(self.workspace_receipt().read_text(encoding='utf-8'))
        self.assertEqual(receipt['how'], 'web')
        self.assertEqual(receipt['companyName'], 'Ridgeway Supply')
        self.assertEqual(receipt['qualityVerdict'], 'pass')
        self.assertEqual(receipt['evidence'].get('questionCount'), 20)
        self.assertTrue(self.root_receipt().is_file(),
                        f'the second receipt copy is missing at {self.root_receipt()}')

    def test_a_refused_completion_writes_no_receipt(self):
        self.answers.write_text('# Workforce Interview Answers\n\nnothing here\n', encoding='utf-8')
        run = self._complete('--complete')
        self.assertNotEqual(run.returncode, 0, 'an empty interview was accepted')
        self.assertFalse(self.workspace_receipt().exists(),
                         'a refused completion wrote a receipt')


class BuildGatesAcceptAReceipt(Sandbox):
    """Both build-workforce refusals accept a receipt, proved by calling them."""

    def setUp(self):
        super().setUp()
        self.state = self.workspace / '.workforce-build-state.json'
        self.state.write_text(json.dumps({'interviewComplete': False}), encoding='utf-8')
        spec = importlib.util.spec_from_file_location('build_workforce_under_test', BUILD)
        self.build = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.build)

    def _write_receipt(self, how='operator'):
        self.receipt().write(how, evidence={'note': 'fixture completion'},
                             quality_verdict='pass', company_name='Ridgeway Supply',
                             state_path=self.state)

    def test_verify_interview_complete_accepts_a_receipt(self):
        without = self.build.verify_interview_complete()
        self.assertFalse(without['complete'],
                         'a bare false flag with no receipt must stay incomplete')
        self._write_receipt()
        with_receipt = self.build.verify_interview_complete()
        self.assertEqual((with_receipt['complete'], with_receipt['method']),
                         (True, 'receipt'))

    def test_enforce_consent_or_refuse_accepts_a_receipt(self):
        def refuse(reason, option):
            raise _Refused(reason)

        original = self.build._refuse_interview_pending
        self.build._refuse_interview_pending = refuse
        try:
            with self.assertRaises(_Refused, msg='a box with no receipt, no transcript '
                                                 'and no consent must still be refused'):
                self.build._enforce_consent_or_refuse({})
            self._write_receipt()
            self.build._enforce_consent_or_refuse({})
        finally:
            self.build._refuse_interview_pending = original


if __name__ == '__main__':
    unittest.main(verbosity=2)
