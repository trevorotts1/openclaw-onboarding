"""Native split finish: stop a running split and keep one named version.

Convert & Flow has no stop control of its own: "Declare this as Winner" on the
picture of the page that stays ends the test and TAKES THE OTHER PAGE OFF the
step (seen December 24, 2026). It asks once; only that question is answered yes.

Every control this operation replays comes from ONE approved live capture: the
winner control of each version, and the numbers table shared with
`split_stats`. No control name is written from memory. With no capture the
operation answers `NEEDS_CAPTURE` with the exact by-hand steps; a synthetic,
unbound or unreviewed capture is refused as evidence. The capture is checked by
the same functions the older gate `ghl_split_variant` uses.

The overview shape read before and after the stop comes from the authorised
10-11 November 2026 captures already replayed by `split_variant.py`.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

if __package__:
    from .split_variant import ID, _address, _text, _ui_state
    from .skill6_playwright import Stop, assert_tenant, click, settle, visible, wait_until
else:
    from split_variant import ID, _address, _text, _ui_state
    from skill6_playwright import Stop, assert_tenant, click, settle, visible, wait_until
import ghl_split_variant as gate

COMMON = {'location_id', 'location_name', 'start_url'}
IDENTITY = {'funnel_id', 'step_id', 'funnel_name', 'page_name', 'step_url', 'control_page_id', 'variant_page_id'}
FINISH = {'keep', 'loser_stored_sha256'}
PAGE_IDS = ('control_page_id', 'variant_page_id')
CAPABILITY_ID = 'ghl.native_split_test.finish_and_stats'
PENDING_STATE = gate.PENDING_LIVE_SELECTOR_CAPTURE
CaptureRequired = gate.CaptureRequired
DELETES_THE_OTHER = 'delete the remaining page'  # of: This will promote this page as control and delete the remaining page


def _texts(*keys):
    return lambda value: isinstance(value, dict) and set(value) == set(keys) and all(_text(value[k]) for k in keys)


def _native_id(value):
    return isinstance(value, str) and bool(ID.fullmatch(value))


_control = _texts('role', 'name')
MUST_RECORD = ('winner_control', 'stats_table', 'stats_columns', 'stats_rows')
CAPTURE_SCHEMA = {
    'location_id': {'rule': 'native id of the authorised staging location', 'check': _native_id},
    'funnel_id': {'rule': 'native funnel id', 'check': _native_id},
    'step_id': {'rule': 'native control step id', 'check': _native_id},
    'control_page_id': {'rule': 'native page id of version A', 'check': _native_id},
    'variant_page_id': {'rule': 'native page id of version B', 'check': _native_id},
    'winner_control': {'rule': 'object {A: {role, name}, B: {role, name}}: the control on each page\'s own card that keeps that version '
                               'and ends the split; name = the words seen on it',
                       'check': lambda v: isinstance(v, dict) and set(v) == {'A', 'B'} and all(map(_control, v.values()))},
    'stats_table': {'rule': 'css selector of the numbers table on the step', 'check': _text},
    'stats_columns': {'rule': 'object {version, visits, sign_ups}: exact words over the columns of the numbers table, or beside its '
                              'rows when the two versions stand over the columns (then version = any words)',
                      'check': _texts('version', 'visits', 'sign_ups')},
    'stats_rows': {'rule': 'object {A, B}: exact labels of the two versions in the numbers table, on its rows or over its columns',
                   'check': _texts('A', 'B')},
    **{name: gate.CAPTURE_SCHEMA[name] for name in ('capture_evidence', *gate.BINDING_CAPTURE_FIELDS)},
}


def capture_checklist():
    """What one authorised capture session must record: the winner controls and the numbers table."""
    return {
        'capability': CAPABILITY_ID, 'state_until_filled': PENDING_STATE, 'must_record': list(MUST_RECORD),
        'note': 'Fill every field from what the screen showed. No control name may be guessed.',
        'fields': [{'name': name, 'rule': entry['rule'], 'required': True} for name, entry in CAPTURE_SCHEMA.items()],
    }


def load_capture(path):
    return gate.load_capture(str(path), CAPTURE_SCHEMA)


def capability_state(capture=None, *, capture_path='', reviewed=False):
    return gate.capability_state(capture, reviewed, capture_path, CAPTURE_SCHEMA, CAPABILITY_ID)


def write_capture_bundle(evidence_dir, selector_results, artifact_bytes, **binding):
    return gate.write_capture_bundle(evidence_dir, selector_results, artifact_bytes, schema=CAPTURE_SCHEMA,
                                     artifact_name='split-finish-capture-artifact.bin',
                                     capture_name='split-finish-capture.json',
                                     receipt_name='split-finish-review-receipt.json', **binding)


def approved_capture(step, data):
    """The bound, independently approved capture of exactly this split, or a stop."""
    path = Path(step.get('_input_dir', '.')) / data['capture_file']
    try:
        capture = load_capture(path)
    except CaptureRequired as exc:
        raise Stop(str(exc)) from None
    for key in ('location_id', 'funnel_id', 'step_id', *PAGE_IDS):
        if capture[key] != data[key]:
            raise Stop('Capture belongs to another split: ' + key)
    return capture


def kept_page_id(data):
    return data['control_page_id' if data['keep'] == 'A' else 'variant_page_id']


def by_hand_steps(data):
    return [
        f"Open Convert & Flow, open Funnels, open the funnel '{data['funnel_name']}', open the step '{data['page_name']}' (step {data['step_id']}).",
        f"Hold the pointer on the picture of version {data['keep']}'s page (page id {kept_page_id(data)}; version A is on the CONTROL card, B on the VARIATION card) "
        "and press 'Declare this as Winner'.",
        f"Convert & Flow asks once more and calls it deleting. If you press OK, version {'B' if data['keep'] == 'A' else 'A'}'s page leaves this step at once "
        "and the test is over. Press Cancel to keep both. "
        "After OK that page stands under 'Archived pages' on the step with a Restore button; nobody has tried that button, so do not count on it.",
        "Reload the step overview, open the kept page's Edit view and check its page id is the kept page id.",
        "Send the result and today's date to the agent; no capture is approved yet, so nothing was changed by the agent.",
    ]


def validate_split(step, action, extra=frozenset()):
    """The identity check finish and statistics share."""
    if (not isinstance(step, dict) or set(step) - {'id', 'action', 'payload', '_input_dir'}
            or step.get('action', action) != action):
        raise Stop('Unsupported native split metadata')
    data = step.get('payload')
    required = COMMON | IDENTITY | extra
    if not isinstance(data, dict) or not required <= set(data) <= required | {'capture_file'}:
        raise Stop('This split operation requires its exact split identity and page ids')
    for key in COMMON | {'funnel_name', 'page_name'} | (set(data) & {'capture_file'}):
        if not _text(data[key]):
            raise Stop('Split identity requires ' + key)
    for key in ('location_id', 'funnel_id', 'step_id', *PAGE_IDS):
        if not _native_id(data[key]):
            raise Stop('Split identity requires a literal native ' + key)
    if data['control_page_id'] == data['variant_page_id']:
        raise Stop('A split has two distinct native page ids')
    overview = ('/v2/location/' + data['location_id'] + '/funnels-websites/funnels/'
                + data['funnel_id'] + '/steps/' + data['step_id'] + '/overview')
    for key in ('start_url', 'step_url'):
        url = urlsplit(data[key]) if isinstance(data[key], str) else urlsplit('')
        if (url.scheme != 'https' or not url.hostname or url.username is not None or url.password is not None
                or url.query or url.fragment or url.port not in (None, 443)
                or key == 'start_url' and url.path != overview):
            raise Stop('Split identity requires the exact credential-free ' + key)
    return deepcopy(step)


def validate(step):
    data = validate_split(step, 'native_split_finish', FINISH)['payload']
    if data['keep'] not in ('A', 'B'):
        raise Stop('Split finish needs the kept version: A or B')
    if not isinstance(data['loser_stored_sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', data['loser_stored_sha256']):
        raise Stop('Split finish needs the digest of the stored copy of the version it would destroy; without one it refuses')
    return deepcopy(step)


def split_payload(data, action, validator):
    """The inputs of one split operation, without the job's own options."""
    payload = {key: value for key, value in data.items() if key not in ('plain_names', 'publish', 'auth_activation')}
    validator({'action': action, 'payload': payload})
    return payload


def payload_from_inputs(data):
    return split_payload(data, 'native_split_finish', validate)


def configuration_hash(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _card(page, label):
    return page.locator('#steps-tab[role="tabpanel"]').locator('#funnel-page-card').filter(
        has=page.get_by_text(label, exact=True))


def _declare_winner(page, data, capture):
    """Press the winner control of the kept page's own card and answer the one question it asks."""
    card = _card(page, 'CONTROL' if data['keep'] == 'A' else 'VARIATION')
    spec = capture['winner_control'][data['keep']]
    # Found by its words, not its accessible name: Convert & Flow names it "Open Editor", like the button above it.
    winner = card.locator(spec['role'], has_text=re.compile(r'^\s*' + re.escape(spec['name']) + r'\s*$'))
    picture = card.get_by_role('img', name='Page preview', exact=True)
    settle(lambda: visible(picture))
    if picture.count() != 1:
        raise Stop('The kept version\'s page picture is missing; nothing was stopped')
    picture.hover(force=True, timeout=45000)  # the buttons lie over the picture, and only under the pointer
    settle(lambda: visible(winner))
    if winner.count() != 1 or not winner.is_visible():
        raise Stop('The captured winner control is not on the kept version\'s card; nothing was stopped')
    answers = []

    def answer(dialog):
        answers.append(not answers and dialog.type == 'confirm' and DELETES_THE_OTHER in dialog.message)
        if answers[-1]:
            dialog.accept()
        else:
            dialog.dismiss()
    page.on('dialog', answer)
    try:
        click(winner)
        settle(lambda: bool(answers) and page.locator(capture['stats_table']).count() == 0)
    finally:
        page.remove_listener('dialog', answer)
    if answers != [True]:
        raise Stop('Convert & Flow did not ask its known question about deleting the other page; read the step before another try')
    if page.locator(capture['stats_table']).count():
        raise Stop('Native split did not stop after the captured winner control was used')


def _kept_page_id(page, data):
    """Read the kept page's id through the captured same-tab Edit route; whichever version is kept, it is the control now."""
    card = _card(page, 'CONTROL')
    edit = card.get_by_role('button', name='Edit', exact=True)
    wait_until(lambda: card.count() == 1 and visible(edit), 'Kept split page card did not load')
    origin = urlsplit(data['start_url'])
    route = re.compile(r'/(?:v2/)?location/' + re.escape(data['location_id']) + r'/page-builder/([A-Za-z0-9_-]+)')

    def opened():
        current = urlsplit(_address(page))
        same_app = (current.scheme, current.netloc) == (origin.scheme, origin.netloc)
        return route.fullmatch(current.path) if same_app and not current.query and not current.fragment else None
    click(edit)
    wait_until(opened, 'Kept split page Edit did not expose a same-origin page ID')
    identity = opened().group(1)
    page.go_back(wait_until='domcontentloaded', timeout=45000)
    wait_until(lambda: _address(page) == data['start_url'], 'Kept split page Edit did not return to its exact overview')
    return identity


def configure(page, step):
    """Stop the split and keep the named version, replaying only captured controls."""
    data = validate(step)['payload']
    if 'capture_file' not in data:
        return {'status': 'NEEDS_CAPTURE', 'by_hand': by_hand_steps(data), 'independent_readback': 'REQUIRED'}
    capture = approved_capture(step, data)
    page.goto(data['start_url'], wait_until='domcontentloaded', timeout=45000)
    assert_tenant(page, data)
    if _ui_state(page, data)['active'] is not True:
        raise Stop('Native split is not running; nothing was stopped')
    _declare_winner(page, data, capture)
    page.reload(wait_until='domcontentloaded', timeout=45000)
    assert_tenant(page, data)
    kept = _kept_page_id(page, data)
    if kept != kept_page_id(data):
        raise Stop('Kept page id differs from the requested kept version')
    return {'status': 'SPLIT_FINISHED_AND_REOPENED', 'editor_url': data['start_url'], 'kept': data['keep'],
            'kept_page_id': kept, 'configuration_sha256': configuration_hash(data),
            'independent_readback': 'VERIFIED', 'functional_verified': False}
