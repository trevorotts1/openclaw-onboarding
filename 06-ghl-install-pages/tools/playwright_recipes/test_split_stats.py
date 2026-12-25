"""Capture-gated native split statistics: read only, missing read is not counted."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import recipe_cli
import skill6_playwright as runner
import split_finish
import split_stats as native
from test_slow_screen import Clock, clocked
from test_split_finish import bundle, inputs as finish_inputs, selectors


def inputs(**changes):
    data = {k: v for k, v in finish_inputs().items() if k not in ('keep', 'loser_stored_sha256')}
    data.update(changes)
    return data


def job(data=None, folder=None):
    return runner.validate_job(recipe_cli.compile_recipe('funnels.split_stats', data or inputs()),
                               Path(folder or '.'))


class Text:
    def __init__(self, text):
        self.text = text

    def inner_text(self):
        return self.text


class Cells:
    def __init__(self, texts):
        self.texts = texts

    def count(self):
        return len(self.texts)

    def nth(self, index):
        return Text(self.texts[index])


class Row:
    def __init__(self, texts):
        self.texts = texts

    def get_by_role(self, role):
        return Cells(self.texts)


class Rows:
    def __init__(self, rows):
        self.rows = rows

    def count(self):
        return len(self.rows)

    def nth(self, index):
        return Row(self.rows[index])


class Table:
    def __init__(self, headers, rows=(), visible=True, count=1):
        self.headers, self.rows, self.visible, self._count = headers, rows, visible, count

    def count(self):
        return self._count

    def is_visible(self):
        return self.visible

    def get_by_role(self, role):
        if role == 'columnheader':
            return Cells(self.headers)
        if role == 'row':
            return Rows(self.rows)
        raise AssertionError(role)


class Page:
    def __init__(self, table):
        self.url = inputs()['start_url']
        self.table, self.gotos, self.clicks = table, 0, []

    def goto(self, url, **kwargs):
        self.gotos += 1

    def locator(self, selector):
        if selector == selectors()['stats_table']:
            return self.table
        return Table([], [])

    def click(self, *args, **kwargs):
        self.clicks.append(args)
        raise AssertionError('split stats is read only: nothing may be clicked')


def table(headers=None, rows=None, **more):
    headers = headers or [selectors()['stats_columns'][k] for k in ('version', 'visits', 'sign_ups')]
    if rows is None:
        rows = [[],  # the header row: column headers, no cells
                [selectors()['stats_rows']['A'], '700', '70'],
                [selectors()['stats_rows']['B'], '1,234', '112']]
    return Table(headers, rows, **more)


class StatsTests(unittest.TestCase):
    def test_operation_is_in_the_catalog_and_compiles_through_recipe_cli(self):
        catalog = json.loads((Path(__file__).resolve().parent / 'catalog.json').read_text())
        entry = catalog['recipes']['funnels.split_stats']
        self.assertEqual(('native_split_stats', True, 'PROFILE'),
                         (entry['action'], entry['implemented'], entry['proof']))
        compiled = job()
        self.assertEqual('native_split_stats', compiled['steps'][0]['action'])
        self.assertEqual(inputs(), compiled['steps'][0]['payload'])

    def test_invalid_inputs_are_refused(self):
        for changes in ({'control_page_id': 'VARIANT'}, {'step_id': ''},
                        {'start_url': inputs()['start_url'] + '?x=1'},
                        {'capture_file': ''}):
            with self.subTest(changes=changes), self.assertRaises(runner.Stop):
                native.payload_from_inputs(inputs(**changes))
        data = inputs()
        data['keep'] = 'A'
        with self.assertRaises(runner.Stop):
            native.payload_from_inputs(data)

    def test_with_no_capture_it_answers_needs_capture_with_exact_by_hand_steps(self):
        step = job()['steps'][0]
        page = Mock()
        result = native.configure(page, step)
        self.assertEqual('NEEDS_CAPTURE', result['status'])
        self.assertEqual('not_counted', result['source'])
        self.assertEqual(native.null_numbers(), result['numbers'])
        self.assertIsNone(result['read_at'], 'nothing was read')
        text = ' '.join(result['by_hand'])
        for part in ('Convert & Flow', 'Funnels', 'Approved funnel', 'Approved page', 'Stats tab', 'version A',
                     'CONTROL', 'version B', 'VARIANT', "today's date"):
            self.assertIn(part, text)
        page.goto.assert_not_called()

    def test_approved_capture_reads_each_versions_visits_and_sign_ups_with_the_read_time(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            page = Page(table())
            with patch.object(native, 'assert_tenant') as guard, \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}) as state:
                result = native.configure(page, step)
            guard.assert_called_once()
            state.assert_called_once()
            self.assertEqual('SPLIT_STATS_READ', result['status'])
            self.assertEqual('convert_and_flow', result['source'])
            self.assertEqual([{'version': 'A', 'visits': 700, 'sign_ups': 70},
                              {'version': 'B', 'visits': 1234, 'sign_ups': 112}], result['numbers'])
            self.assertRegex(result['read_at'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
            self.assertEqual(('VERIFIED', False), (result['independent_readback'], result['functional_verified']))
            self.assertEqual(native.configuration_hash(step['payload']), result['configuration_sha256'])
            self.assertEqual(1, page.gotos)
            self.assertEqual([], page.clicks)

    def test_a_missing_cell_or_row_is_not_counted_never_zero(self):
        rows = [[selectors()['stats_rows']['A'], '', '1,2']]
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            with patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}):
                result = native.configure(Page(table(rows=rows)), step)
            self.assertEqual([{'version': 'A', 'visits': None, 'sign_ups': None},
                              {'version': 'B', 'visits': None, 'sign_ups': None}], result['numbers'])
            self.assertTrue(all(row[k] is None for row in result['numbers'] for k in ('visits', 'sign_ups')))

    def test_convert_and_flows_own_table_with_the_versions_over_the_columns_is_read(self):
        # Convert & Flow's table as read on December 24, 2026; it shows '-' until it has counted anything.
        capture = selectors(stats_rows={'A': 'CONTROL', 'B': 'VARIATION'},
                            stats_columns={'version': 'none', 'visits': 'PAGE VIEWS', 'sign_ups': 'OPT-INS'})
        def shown(*views):
            return [['CONTROL', '', 'VARIATION'], *views, [''], ['3', 'OPT-INS', '-'], [''], ['1%', 'OPT-IN RATE', '-']]
        numbers = native.read_table(Page(Table([], shown(['1,234', 'PAGE VIEWS', '700']))), capture)
        self.assertEqual([('A', 1234, 3), ('B', 700, None)], [(n['version'], n['visits'], n['sign_ups']) for n in numbers])
        for views in ((), (['1', 'PAGE VIEWS', '2'], ['1', 'PAGE VIEWS', '2']), (['PAGE VIEWS', '2'],)):
            with self.subTest(views=views), self.assertRaises(runner.Stop):
                native.read_table(Page(Table([], shown(*views))), capture)

    def test_a_numbers_table_drawn_late_is_waited_for(self):
        clock, late = Clock(), table()
        late.is_visible = lambda: clock.t >= 1
        with clocked(clock):
            numbers = native.read_table(Page(late), selectors())
        self.assertEqual([('A', 700, 70), ('B', 1234, 112)], [(n['version'], n['visits'], n['sign_ups']) for n in numbers])

    def test_unreadable_table_shapes_stop_without_inventing_numbers(self):
        cases = [
            table(rows=[[selectors()['stats_rows']['A'], '1', '2'], [selectors()['stats_rows']['A'], '3', '4']]),
            table(headers=['Wrong', 'Columns', 'Here']),
            table(visible=False),
            table(count=2),
            table(rows=[[selectors()['stats_rows']['A'], '1']]),
        ]
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            for index, bad in enumerate(cases):
                with self.subTest(case=index), clocked(Clock()), patch.object(native, 'assert_tenant'), \
                     patch.object(native, '_ui_state', return_value={'active': True, 'variant_present': True}), \
                     self.assertRaises(runner.Stop):
                    native.configure(Page(bad), step)

    def test_a_split_that_is_not_running_is_refused_without_reading_the_table(self):
        with tempfile.TemporaryDirectory() as folder:
            built = bundle(folder)
            step = job(inputs(capture_file=built['capture_path']), folder)['steps'][0]
            bad = table(count=0)
            with patch.object(native, 'assert_tenant'), \
                 patch.object(native, '_ui_state', return_value={'active': False, 'variant_present': True}), \
                 self.assertRaisesRegex(runner.Stop, 'not running'):
                native.configure(Page(bad), step)

    def test_a_synthetic_unbound_unreviewed_or_foreign_capture_is_refused_as_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            good = bundle(folder)
            unreviewed = split_finish.write_capture_bundle(str(Path(folder) / 'un'), selectors(),
                                                     b'<html>captured split controls</html>\n',
                                                     company_id='co-offline-0001', captured_at='2026-12-22T12:00:00Z',
                                                     session_id='sess-offline-3', candidate_revision='c' * 40)
            foreign = bundle(Path(folder) / 'foreign', selectors(step_id='OTHER'))
            for capture_path in (unreviewed['capture_path'], foreign['capture_path'],
                                 str(Path(folder) / 'missing.json')):
                with self.subTest(capture=capture_path):
                    step = job(inputs(capture_file=capture_path), folder)['steps'][0]
                    page = Mock()
                    with self.assertRaises(runner.Stop):
                        native.configure(page, step)
                    page.goto.assert_not_called()

    def test_needs_capture_is_never_counted_as_done_and_stops_before_later_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            compiled = job(folder=folder)
            with patch.object(runner, 'assert_tenant'), self.assertRaises(runner.Stop):
                runner._run_on_page(Mock(), compiled, folder)
            state = json.loads((Path(folder) / 'state.json').read_text())
        self.assertEqual(('NEEDS_BROWSER_RECOVERY', 'native_split_stats1'),
                         (state['status'], state['failed_step']))
        self.assertEqual([], state['results'])


if __name__ == '__main__':
    unittest.main()
