"""Capture-gated native split finish: keep one named version, which ends the split and takes the other page off the step."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import recipe_cli
import skill6_playwright as runner
import split_finish as native
from test_slow_screen import Clock, clocked

REVIEWER = "offline-reviewer"
REV = "a" * 40


def inputs(**changes):
    data = {
        'location_id': 'LOC', 'location_name': 'Fixture Account',
        'start_url': 'https://app.convertandflow.com/v2/location/LOC/funnels-websites/funnels/FUNNEL/steps/STEP/overview',
        'funnel_id': 'FUNNEL', 'step_id': 'STEP', 'funnel_name': 'Approved funnel',
        'page_name': 'Approved page', 'step_url': 'https://example.com/approved',
        'control_page_id': 'CONTROL', 'variant_page_id': 'VARIANT',
        'keep': 'B', 'loser_stored_sha256': 'b' * 64,
    }
    data.update(changes)
    return data


def selectors(**changes):
    data = {
        'location_id': 'LOC', 'funnel_id': 'FUNNEL', 'step_id': 'STEP',
        'control_page_id': 'CONTROL', 'variant_page_id': 'VARIANT',
        'winner_control': {'A': {'role': 'button', 'name': 'Captured Keep First'},
                           'B': {'role': 'button', 'name': 'Captured Keep Second'}},
        'stats_table': '.captured-split-stats',
        'stats_columns': {'version': 'Captured Version', 'visits': 'Captured Visits', 'sign_ups': 'Captured Sign-ups'},
        'stats_rows': {'A': 'Captured Row A', 'B': 'Captured Row B'},
        'capture_evidence': 'fixture://captured sha256:' + '0' * 64,
    }
    data.update(changes)
    return data


def bundle(folder, selectors_data=None, **more):
    return native.write_capture_bundle(str(folder), selectors_data or selectors(), b'<html>captured split controls</html>\n',
                                       company_id='co-offline-0001', captured_at='2026-12-22T12:00:00Z',
                                       session_id='sess-offline-1', candidate_revision=REV,
                                       reviewer=REVIEWER, reviewed_at='2026-12-22T12:05:00Z', **more)


def job(data=None, folder=None):
    return runner.validate_job(recipe_cli.compile_recipe('funnels.split_finish', data or inputs()),
                               Path(folder or '.'))


QUESTION = 'This will promote this page as control and delete the remaining page'


class Part:
    """One part of the overview. The winner's button is on the screen only under the pointer, as in Convert & Flow."""
    def __init__(self, page, kind, card=None):
        self.page, self.kind, self.card = page, kind, card

    def count(self):
        page = self.page
        if self.kind == 'winner':
            return int(page.running and page.pointer_on == self.card)
        if self.kind == 'table':
            return int(page.running)
        return int(self.kind in ('panel', 'card', 'edit', 'picture'))

    def is_visible(self):
        return self.count() == 1

    def wait_for(self, **kwargs):
        if not self.is_visible():
            raise TimeoutError('fixture timeout')

    def hover(self, **kwargs):
        self.page.pointer_on = self.card

    def click(self, **kwargs):
        self.page.clicks.append((self.card, self.kind))
        if self.kind == 'winner':
            for kind, message in self.page.asks:
                dialog = Mock(type=kind, message=message)
                self.page.listener(dialog)
                self.page.dialogs.append(dialog)
                if dialog.accept.called:
                    self.page.running = False
        else:
            self.page.coming = 'https://app.convertandflow.com/v2/location/LOC/page-builder/' + self.page.kept_page_id

    def filter(self, has):
        return Part(self.page, 'card', has)

    def locator(self, selector, has_text=None):
        if has_text is None:
            return Part(self.page, 'card')
        shown = selectors()['winner_control']['A' if self.card == 'CONTROL' else 'B']
        return Part(self.page, 'winner' if selector == shown['role'] and has_text.search(shown['name']) else 'nothing', self.card)

    def get_by_role(self, role, name, exact):
        return Part(self.page, {('button', 'Edit'): 'edit', ('img', 'Page preview'): 'picture'}.get((role, name), 'nothing'), self.card)


class Page:
    """The real overview's shape, read December 24, 2026: no stop control; one question; the kept page is the control afterwards."""

    def __init__(self, kept_page_id='VARIANT', asks=(('confirm', QUESTION),)):
        self.url, self.kept_page_id, self.asks = inputs()['start_url'], kept_page_id, asks
        self.running, self.pointer_on, self.listener = True, None, None
        self.clicks, self.dialogs = [], []
        self.gotos, self.reloads, self.go_backs = 0, 0, 0
        self.coming = None  # as in the browser, url moves on only while it is listened to

    def goto(self, url, **kwargs):
        self.gotos += 1
        self.url = url

    def wait_for_timeout(self, _):
        if self.coming:
            self.url, self.coming = self.coming, None

    def reload(self, **kwargs):
        self.reloads += 1

    def go_back(self, **kwargs):
        self.go_backs += 1
        self.coming = inputs()['start_url']

    def on(self, event, listener):
        self.listener = listener

    def remove_listener(self, event, listener):
        assert listener == self.listener
        self.listener = None

    def get_by_text(self, text, exact):
        return text

    def locator(self, selector):
        return Part(self, 'table' if selector == selectors()['stats_table'] else 'panel')


class FinishTests(unittest.TestCase):
    def test_new_operations_are_in_the_catalog_and_compile_through_recipe_cli(self):
        catalog = json.loads((Path(__file__).resolve().parent / 'catalog.json').read_text())
        for operation, action in (('funnels.split_finish', 'native_split_finish'),
                                  ('funnels.split_stats', 'native_split_stats')):
            with self.subTest(operation=operation):
                self.assertIn(operation, catalog['recipes'])
                entry = catalog['recipes'][operation]
                self.assertEqual((action, True), (entry['action'], entry['implemented']))
                self.assertEqual('PROFILE', entry['proof'])
                data = inputs() if operation == 'funnels.split_finish' else {
                    k: v for k, v in inputs().items() if k not in native.FINISH}
                compiled = runner.validate_job(recipe_cli.compile_recipe(operation, data), Path('.'))
                self.assertEqual(action, compiled['steps'][0]['action'])

    def test_compile_preserves_the_exact_plan(self):
        compiled = job()
        self.assertEqual('native_split_finish', compiled['steps'][0]['action'])
        self.assertEqual(inputs(), compiled['steps'][0]['payload'])

    def test_invalid_inputs_are_refused(self):
        for changes in ({'keep': 'C'}, {'keep': None}, {'loser_stored_sha256': 'x' * 64}, {'loser_stored_sha256': None},
                        {'control_page_id': 'VARIANT'}, {'start_url': inputs()['start_url'].replace('/STEP/', '/OTHER/')},
                        {'step_url': 'http://example.com/approved'}):
            with self.subTest(changes=changes), self.assertRaises(runner.Stop):
                native.payload_from_inputs(inputs(**changes))
        data = inputs()
        data['unknown'] = 1
        with self.assertRaises(runner.Stop):
            native.payload_from_inputs(data)
        compiled = job()
        compiled['steps'][0]['payload']['location_name'] = 'Other tenant'
        with self.assertRaises(runner.Stop):
            runner.validate_job(compiled, Path('.'))

    def test_with_no_capture_it_answers_needs_capture_with_exact_by_hand_steps(self):
        step = job()['steps'][0]
        result = native.configure(Mock(), step)
        self.assertEqual('NEEDS_CAPTURE', result['status'])
        self.assertEqual(5, len(result['by_hand']))
        text = ' '.join(result['by_hand'])
        for part in ('Convert & Flow', 'Funnels', 'Approved funnel', 'Approved page', 'version B',
                     'VARIANT', 'Edit', "today's date", 'Declare this as Winner', "version A's page leaves this step at once"):
            self.assertIn(part, text)

    def test_an_approved_capture_stops_keeps_and_reads_back_the_kept_page(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            data = inputs(capture_file=built['capture_path'])
            step = job(data, folder)['steps'][0]
            page = Page('VARIANT')
            with patch.object(native, 'assert_tenant') as guard, \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}) as state:
                result = native.configure(page, step)
            self.assertEqual(2, guard.call_count, 'the account is checked before the stop and after the reload')
            state.assert_called_once()
            self.assertEqual({'status': 'SPLIT_FINISHED_AND_REOPENED', 'editor_url': inputs()['start_url'],
                              'kept': 'B', 'kept_page_id': 'VARIANT',
                              'configuration_sha256': native.configuration_hash(step['payload']),
                              'independent_readback': 'VERIFIED', 'functional_verified': False}, result)
            self.assertEqual(1, page.gotos)
            self.assertEqual(1, page.reloads)
            self.assertEqual(1, page.go_backs)
            self.assertEqual([('VARIATION', 'winner'), ('CONTROL', 'edit')], page.clicks)
            page.dialogs[0].accept.assert_called_once()

    def test_keeping_version_a_reads_back_the_control_page(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(keep='A', capture_file=built['capture_path']), folder)['steps'][0]
            page = Page('CONTROL')
            with patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}):
                result = native.configure(page, step)
            self.assertEqual(('A', 'CONTROL'), (result['kept'], result['kept_page_id']))
            self.assertEqual([('CONTROL', 'winner'), ('CONTROL', 'edit')], page.clicks)

    def test_only_the_known_question_about_deleting_the_other_page_is_answered_yes(self):
        for asks in ((), (('confirm', 'Delete this funnel?'),), (('alert', QUESTION),), (('confirm', QUESTION), ('confirm', QUESTION))):
            with self.subTest(asks=asks), tempfile.TemporaryDirectory() as folder, clocked(Clock()), \
                 patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}), \
                 self.assertRaisesRegex(runner.Stop, 'did not ask its known question'):
                page = Page(asks=asks)
                native.configure(page, job(inputs(capture_file=bundle(folder)['capture_path']), folder)['steps'][0])
            self.assertEqual([len(asks) == 2] + [False] * (len(asks) - 1), [d.accept.called for d in page.dialogs] or [False])
            self.assertEqual(0, page.reloads)

    def test_a_split_that_is_not_running_is_refused_before_any_click(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            page = Page('VARIANT')
            with patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': False, 'variant_present': True}), \
                 self.assertRaisesRegex(runner.Stop, 'not running'):
                native.configure(page, step)
            self.assertEqual(([], 0, 0), (page.clicks, page.reloads, page.go_backs))

    def test_a_different_kept_page_is_refused_after_stop(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            page = Page('OTHER')
            with patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}), \
                 self.assertRaisesRegex(runner.Stop, 'Kept page id'):
                native.configure(page, step)

    def test_a_synthetic_unbound_unreviewed_or_foreign_capture_is_refused_as_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            good = bundle(folder)
            unreviewed = native.write_capture_bundle(str(Path(folder) / 'un'), selectors(),
                                                     b'<html>captured split controls</html>\n',
                                                     company_id='co-offline-0001', captured_at='2026-12-22T12:00:00Z',
                                                     session_id='sess-offline-2', candidate_revision=REV)
            fake = copy.deepcopy(json.loads(Path(good['capture_path']).read_text()))
            fake['stats_table'] = 'SYNTHETIC-NOT-CAPTURED'
            Path(folder, 'synthetic.json').write_text(json.dumps(fake))
            foreign = bundle(Path(folder) / 'foreign', selectors(location_id='OTHER'))
            for capture_path in (unreviewed['capture_path'], str(Path(folder) / 'synthetic.json'),
                                 foreign['capture_path'], str(Path(folder) / 'missing.json')):
                with self.subTest(capture=capture_path):
                    step = job(inputs(capture_file=capture_path), folder)['steps'][0]
                    page = Mock()
                    with self.assertRaises(runner.Stop):
                        native.configure(page, step)
                    page.goto.assert_not_called()
            # a capture whose artifact bytes changed after review is refused too
            Path(good['artifact_path']).write_bytes(b'changed bytes')
            step = job(inputs(capture_file=good['capture_path']), folder)['steps'][0]
            with self.assertRaises(runner.Stop):
                native.configure(Mock(), step)

    def test_capture_checklist_names_winner_and_numbers_columns(self):
        checklist = native.capture_checklist()
        self.assertEqual(['winner_control', 'stats_table', 'stats_columns', 'stats_rows'],
                         checklist['must_record'])
        names = [f['name'] for f in checklist['fields']]
        self.assertEqual(list(native.CAPTURE_SCHEMA), names)
        for field in checklist['fields']:
            self.assertTrue(field['required'])
            self.assertTrue(field['rule'].strip())

    def test_checklist_script_prints_schema_state_and_refuses_unbound_capture(self):
        script = Path(__file__).resolve().parent.parent / 'ghl_split_finish_capture_checklist.sh'
        import subprocess
        proc = subprocess.run([str(script), 'checklist'], capture_output=True, text=True)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual(list(native.CAPTURE_SCHEMA),
                         [f['name'] for f in json.loads(proc.stdout)['fields']])
        proc = subprocess.run([str(script), 'state'], capture_output=True, text=True)
        self.assertEqual(3, proc.returncode, proc.stderr)
        self.assertIn('enabled=False', proc.stdout)
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            proc = subprocess.run([str(script), 'state', built['capture_path']], capture_output=True, text=True)
            self.assertEqual(0, proc.returncode, proc.stderr)
            self.assertIn('state=ENABLED_FOR_REVIEW', proc.stdout)
            second = native.write_capture_bundle(str(Path(folder) / 'no-receiver'), selectors(),
                                                 b'<html>captured split controls</html>\n',
                                                 company_id='co-offline-0001', captured_at='2026-12-22T12:00:00Z',
                                                 session_id='sess-offline-4', candidate_revision=REV)
            proc = subprocess.run([str(script), 'validate', second['capture_path']], capture_output=True, text=True)
            self.assertEqual(1, proc.returncode, proc.stdout)
            self.assertIn('INVALID', proc.stderr)

    def test_needs_capture_is_never_counted_as_done_and_stops_before_later_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            compiled = job(folder=folder)
            with patch.object(runner, 'assert_tenant'), self.assertRaises(runner.Stop):
                runner._run_on_page(Mock(), compiled, folder)
            state = json.loads((Path(folder) / 'state.json').read_text())
        self.assertEqual(('NEEDS_BROWSER_RECOVERY', 'native_split_finish1'),
                         (state['status'], state['failed_step']))
        self.assertEqual([], state['results'])


if __name__ == '__main__':
    unittest.main()
