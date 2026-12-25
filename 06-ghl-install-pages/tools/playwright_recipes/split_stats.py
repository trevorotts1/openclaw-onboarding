"""Native split statistics: read only, each version's visits and sign-ups.

Reads Convert & Flow's own numbers table through the controls of the ONE approved
live capture shared with `split_finish`: the table selector, the column headers
and the two row labels. With no capture the operation answers `NEEDS_CAPTURE`
with the exact by-hand steps. A count that cannot be read is `None` (not
counted), never zero. Nothing is clicked, filled or saved.
"""
from __future__ import annotations

import datetime
import re

if __package__:
    from .split_finish import approved_capture, configuration_hash, split_payload, validate_split
    from .split_variant import _ui_state
    from .skill6_playwright import Stop, assert_tenant, settle, visible
else:
    from split_finish import approved_capture, configuration_hash, split_payload, validate_split
    from split_variant import _ui_state
    from skill6_playwright import Stop, assert_tenant, settle, visible

COUNT = re.compile(r'[0-9]+|[0-9]{1,3}(,[0-9]{3})+')


def null_numbers():
    return [{'version': version, 'visits': None, 'sign_ups': None} for version in ('A', 'B')]


def by_hand_steps(data):
    return [
        f"Open Convert & Flow, open Funnels, open the funnel '{data['funnel_name']}', open the step '{data['page_name']}' (step {data['step_id']}).",
        "Open the funnel's Stats tab and read the visits and sign-ups shown for version A (page "
        + data['control_page_id'] + ") and version B (page " + data['variant_page_id'] + ").",
        "Send both lines to the agent with today's date; they are stored as given by the owner, labelled with that date.",
    ]


def validate(step):
    return validate_split(step, 'native_split_stats')


def payload_from_inputs(data):
    return split_payload(data, 'native_split_stats', validate)


def _count(text):
    return int(text.replace(',', '')) if COUNT.fullmatch(text) else None


def _turned(table, capture):
    """Convert & Flow's own table (seen December 24, 2026): no header cells, CONTROL and VARIATION over the
    columns, each number's name on its row. None when the versions do not stand over the columns."""
    rows = table.get_by_role('row')
    grid = []
    for index in range(rows.count()):
        cells = rows.nth(index).get_by_role('cell')
        grid.append([cells.nth(i).inner_text().strip() for i in range(cells.count())])
    versions = capture['stats_rows'].values()
    if not grid or not all(grid[0].count(name) == 1 for name in versions):
        return None
    numbers = null_numbers()
    for key in ('visits', 'sign_ups'):
        named = [row for row in grid[1:] if capture['stats_columns'][key] in row]
        if len(named) != 1 or len(named[0]) != len(grid[0]):
            raise Stop('Captured numbers table rows are missing or repeated')
        for row in numbers:
            row[key] = _count(named[0][grid[0].index(capture['stats_rows'][row['version']])])
    return numbers


def read_table(page, capture):
    table = page.locator(capture['stats_table'])
    settle(lambda: visible(table))
    if table.count() != 1 or not table.is_visible():
        raise Stop('Captured split numbers table is missing or ambiguous')
    turned = _turned(table, capture)
    if turned:
        return turned
    headers = table.get_by_role('columnheader')
    labels = [headers.nth(i).inner_text().strip() for i in range(headers.count())]
    if any(labels.count(name) != 1 for name in capture['stats_columns'].values()):
        raise Stop('Captured numbers table columns are missing or repeated')
    column = {key: labels.index(name) for key, name in capture['stats_columns'].items()}
    numbers, seen = null_numbers(), []
    rows = table.get_by_role('row')
    for index in range(rows.count()):
        cells = rows.nth(index).get_by_role('cell')
        texts = [cells.nth(i).inner_text().strip() for i in range(cells.count())]
        if not texts:
            continue  # the header row holds column headers, no cells
        if len(texts) != len(labels):
            raise Stop('Captured numbers table row does not match its columns')
        for row in numbers:
            if texts[column['version']] == capture['stats_rows'][row['version']]:
                if row['version'] in seen:
                    raise Stop('Captured numbers table has a repeated version row')
                seen.append(row['version'])
                row.update(visits=_count(texts[column['visits']]), sign_ups=_count(texts[column['sign_ups']]))
    return numbers


def configure(page, step):
    """Read Convert & Flow's own numbers table; no click, no fill, no save."""
    data = validate(step)['payload']
    if 'capture_file' not in data:
        return {'status': 'NEEDS_CAPTURE', 'by_hand': by_hand_steps(data), 'numbers': null_numbers(),
                'source': 'not_counted', 'read_at': None, 'independent_readback': 'REQUIRED'}
    capture = approved_capture(step, data)
    page.goto(data['start_url'], wait_until='domcontentloaded', timeout=45000)
    assert_tenant(page, data)
    if _ui_state(page, data)['active'] is not True:
        raise Stop('Native split is not running; there are no split numbers to read')
    numbers = read_table(page, capture)
    return {'status': 'SPLIT_STATS_READ', 'editor_url': data['start_url'], 'numbers': numbers,
            'read_at': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'source': 'convert_and_flow', 'configuration_sha256': configuration_hash(data),
            'independent_readback': 'VERIFIED', 'functional_verified': False}
