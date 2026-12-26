"""The slow-screen stand-in on a fake clock: late workspace menu, late Blank Section, named SEO waits."""
import contextlib
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import host
import skill6_playwright as runner
from playwright_recipes import pages_checkout

BASE = 'https://app.convertandflow.com/v2/location/FIXTURE/'


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


@contextlib.contextmanager
def clocked(clock):
    with patch.object(time, 'monotonic', clock.monotonic), patch.object(time, 'sleep', clock.sleep):
        yield clock


def _wait(loc, clock, timeout_ms, label):
    start = clock.t
    while not loc.available():
        if clock.t - start >= timeout_ms / 1000.0:
            raise TimeoutError(f'Timeout {timeout_ms}ms SECRET-PAGE-TEXT {label}')
        clock.sleep(0.25)


# ── assert_tenant: the workspace menu drawn late ─────────────────────────────
class Locator:
    """A Playwright-like locator whose availability is a function of the fake clock."""

    def __init__(self, clock, available, label, frame=None, key=None, attribute=None):
        self.clock, self._available, self.label = clock, available, label
        self.frame, self.key, self.attribute = frame, key or label, attribute

    def available(self):
        return bool(self._available())

    def count(self):
        return 1 if self.available() else 0

    def is_visible(self):
        return self.available()

    def get_attribute(self, name):
        return self.attribute() if self.available() and self.attribute else None

    def wait_for(self, **kwargs):
        _wait(self, self.clock, kwargs.get('timeout', 30000), self.label)

    def click(self, **kwargs):
        _wait(self, self.clock, kwargs.get('timeout', 30000), self.label)
        if self.frame is not None:
            self.frame.clicks.append(self.key)

    def fill(self, value):
        _wait(self, self.clock, 30000, self.label)
        if self.frame is not None:
            self.frame.fills[self.key] = value


class Workspace:
    def __init__(self, page):
        self.page = page

    def get_by_role(self, role, **kwargs):
        page = self.page
        if role == 'group':
            return Locator(page.clock, lambda: page.group_shown(kwargs.get('name')), 'workspace group')
        if role == 'button':
            return Locator(page.clock, lambda: page.switcher_shown(), 'workspace switcher',
                           attribute=lambda: page.switcher_label)
        return Locator(page.clock, lambda: False, 'unknown workspace role')


class Dashboard:
    """kind: 'group' arrives at group_at (when group_name is set); switcher arrives at switcher_at."""

    def __init__(self, clock, *, group_at=None, group_name='Fixture', switcher_at=None, switcher_label=None):
        self.clock, self.url = clock, BASE + 'dashboard'
        self.group_at, self.group_name = group_at, group_name
        self.switcher_at, self.switcher_label = switcher_at, switcher_label
        self.clicks = []

    def group_shown(self, name):
        return self.group_at is not None and self.clock.t >= self.group_at and name == self.group_name

    def switcher_shown(self):
        return self.switcher_at is not None and self.clock.t >= self.switcher_at

    def get_by_role(self, role, **kwargs):
        if role == 'region':
            return Workspace(self)
        return Locator(self.clock, lambda: False, role)


class TenantWaitTests(unittest.TestCase):
    def spec(self, page):
        return {'location_id': 'FIXTURE', 'location_name': 'Fixture', 'start_url': page.url}

    def test_late_menu_waits_for_the_right_group_and_an_early_wrong_switcher_does_not_end_it(self):
        for label in ('Switch account from ', 'Switch account from Other', None):
            with self.subTest(switcher_label=label):
                clock = Clock()
                page = Dashboard(clock, group_at=3.0, switcher_at=1.0, switcher_label=label)
                with clocked(clock):
                    runner.assert_tenant(page, self.spec(page))
                self.assertEqual(3.0, clock.t)
                self.assertEqual([], page.clicks)

    def test_switcher_with_the_right_name_passes_when_no_group_is_drawn(self):
        clock = Clock()
        page = Dashboard(clock, switcher_at=3.0, switcher_label='Switch account from Fixture')
        with clocked(clock):
            runner.assert_tenant(page, self.spec(page))
        self.assertEqual(3.0, clock.t)

    def test_menu_showing_another_account_still_stops_within_45_seconds(self):
        for page in (Dashboard(Clock(), group_at=0.0, group_name='Other'),
                     Dashboard(Clock(), switcher_at=0.0, switcher_label='Switch account from Other'),
                     Dashboard(Clock())):
            with self.subTest(page=page.switcher_label):
                clock = page.clock
                with clocked(clock), self.assertRaisesRegex(runner.Stop, 'Workspace menu never showed'):
                    runner.assert_tenant(page, self.spec(page))
                self.assertEqual(45.0, clock.t)
                self.assertEqual([], page.clicks)

    def test_manager_route_still_asks_the_switcher_only(self):
        clock = Clock()
        page = Dashboard(clock, group_at=0.0, switcher_at=0.0, switcher_label='Switch account from Fixture')
        page.url = BASE + 'memberships/courses/course-creator-studio'
        with clocked(clock):
            runner.assert_tenant(page, self.spec(page))
        self.assertEqual(0.0, clock.t)


# ── install_html: the editor drawn late ──────────────────────────────────────
class EvalLocator:
    def __init__(self, frame, selector):
        self.frame, self.selector = frame, selector

    def count(self):
        return 1

    def is_visible(self):
        return True

    def evaluate_all(self, script):
        self.frame.reads.append((self.selector, self.frame.clock.t))
        if not (self.frame.blank_ready() or self.frame.section_count() > 0):
            self.frame.read_before_ready += 1
        if self.selector == '.c-custom-code':
            return list(self.frame.code_blocks) + (['new1'] if self.frame.blank_ready() else [])
        return []

    def get_attribute(self, name):
        return 'https://www.example.com/preview/p1'


class CountLocator:
    def __init__(self, count_fn):
        self.count_fn = count_fn

    def count(self):
        return self.count_fn()

    def is_visible(self):
        return self.count_fn() == 1


class PreviewPage:
    def __init__(self, marker):
        self.url, self.marker, self.closed = 'https://www.example.com/preview/p1', marker, False

    def goto(self, url, **kwargs):
        return SimpleNamespace(status=200)

    def get_by_text(self, text, exact=False):
        return SimpleNamespace(first=SimpleNamespace(wait_for=lambda **kw: None))

    def close(self):
        self.closed = True


class Context:
    def __init__(self, marker):
        self.marker, self.pages = marker, []

    def new_page(self):
        page = PreviewPage(self.marker)
        self.pages.append(page)
        return page


class InstallPage:
    def __init__(self, marker='Welcome'):
        self.url = BASE + 'page-builder/page-1'
        self.context = Context(marker)


class CodeEditor:
    """CodeMirror 5 as it is: a fill replaces only what is selected, and lands beside the rest."""
    def __init__(self, frame):
        self.frame, self.selected = frame, False

    def wait_for(self, **kwargs):
        return None

    def press(self, key):
        self.selected = key == 'ControlOrMeta+a'

    def fill(self, value):
        self.frame.code = value if self.selected else value + self.frame.code
        self.selected = False

    def evaluate(self, script):
        return self.frame.code + self.frame.code_left


class Modal:
    def __init__(self, clock, frame):
        self.clock, self.frame = clock, frame

    def get_by_role(self, role, name=None, **kwargs):
        if role == 'textbox':
            return CodeEditor(self.frame)
        return Locator(self.clock, lambda: True, f'modal {role} {name}', frame=self.frame, key=f'modal {role} {name}')

    def wait_for(self, **kwargs):
        return None


class InstallFrame:
    def __init__(self, clock, *, blank_at=None, sections_at=None, section_count_after=0, code_blocks=()):
        self.clock, self.blank_at, self.sections_at = clock, blank_at, sections_at
        self.section_count_after, self.code_blocks = section_count_after, list(code_blocks)
        self.clicks, self.fills, self.reads = [], {}, []
        self.read_before_ready = 0
        self.code, self.code_left = '', ''

    def blank_ready(self):
        return self.blank_at is not None and self.clock.t >= self.blank_at

    def section_count(self):
        return self.section_count_after if self.sections_at is not None and self.clock.t >= self.sections_at else 0

    def get_by_role(self, role, name=None, exact=True, **kwargs):
        if role == 'button' and name == 'Blank Section':
            return Locator(self.clock, self.blank_ready, 'Blank Section', frame=self, key='Blank Section')
        if role == 'dialog' and name == 'UI Modal':
            return Modal(self.clock, self)
        if role == 'button' and isinstance(name, str) and name.startswith('ZHC Code'):
            return Locator(self.clock, lambda: name in self.code_blocks, name, frame=self, key=name)
        return Locator(self.clock, lambda: False, str(name))

    def locator(self, selector):
        if selector == '.c-section':
            return CountLocator(self.section_count)
        if selector == '.c-custom-code':
            return EvalLocator(self, '.c-custom-code')
        if selector == '.c-order-form':
            return EvalLocator(self, '.c-order-form')
        if selector.startswith('a[href'):
            return EvalLocator(self, selector)
        if selector.startswith('#pg-'):
            return Locator(self.clock, lambda: True, 'save', frame=self, key='save')
        return CountLocator(lambda: 0)


def html_step():
    html = '<p>Welcome to the page</p>'
    return {'id': 'main_code', 'action': 'html', 'file': 'x.html', 'marker': 'Welcome', 'html': html,
            'html_sha256': runner.sha(html)}


class InstallWaitTests(unittest.TestCase):
    def seen_harness(self, clock, frame):
        seen = {'click': [], 'fill': [], 'full_width': [], 'full_bleed': [], 'add_tile': [], 'save': []}
        stack = contextlib.ExitStack()
        stack.enter_context(clocked(clock))
        stack.enter_context(patch.object(runner, 'builder', return_value=frame))
        stack.enter_context(patch.object(runner, 'click', side_effect=lambda loc: seen['click'].append(clock.t)))
        stack.enter_context(patch.object(runner, 'fill', side_effect=lambda loc, value: (
            seen['fill'].append((clock.t, value)), loc.fill(value) if isinstance(loc, CodeEditor) else None)))
        stack.enter_context(patch.object(runner, 'full_width', side_effect=lambda *a, **k: seen['full_width'].append(clock.t)))
        stack.enter_context(patch.object(runner, 'full_bleed', side_effect=lambda frame, code: seen['full_bleed'].append(len(seen['save']))))
        stack.enter_context(patch.object(runner, 'add_tile', side_effect=lambda *a, **k: seen['add_tile'].append(clock.t)))
        stack.enter_context(patch.object(runner, 'save_page', side_effect=lambda *a, **k: seen['save'].append(clock.t)))
        return stack, seen

    def test_editor_waits_for_the_button_before_reading_or_clicking_anything(self):
        clock = Clock()
        frame = InstallFrame(clock, blank_at=3.0)
        stack, seen = self.seen_harness(clock, frame)
        with stack:
            result = runner.install_html(InstallPage(), html_step())
        self.assertEqual(0, frame.read_before_ready, 'lists were read before the editor was ready')
        self.assertTrue(frame.reads and all(when >= 3.0 for _, when in frame.reads), frame.reads)
        self.assertTrue(seen['click'] and min(seen['click']) >= 3.0, seen['click'])
        self.assertTrue(seen['fill'] and min(when for when, _ in seen['fill']) >= 3.0)
        self.assertEqual(3.0, min(seen['click']))
        self.assertEqual([3.0], seen['save'])
        self.assertEqual('RENDERED', result['status'])
        self.assertEqual('Welcome', result['rendered_marker'])
        self.assertEqual('ZHC Code main_code', seen['fill'][0][1], 'the code block name is ZHC Code plus its id')
        self.assertEqual([3.0, 3.0], seen['add_tile'])
        self.assertEqual([0], seen['full_bleed'], 'the frame round the page goes before the save')

    def test_late_first_section_also_ends_the_wait_and_then_the_same_checks_run(self):
        clock = Clock()
        frame = InstallFrame(clock, sections_at=3.0, section_count_after=1)
        with clocked(clock), patch.object(runner, 'builder', return_value=frame), \
             self.assertRaisesRegex(runner.Stop, 'exact code block'):
            runner.install_html(InstallPage(), html_step())
        self.assertEqual(3.0, clock.t)
        self.assertEqual([], frame.clicks)
        self.assertEqual(0, frame.read_before_ready)

    def test_a_block_that_exists_is_found_by_its_own_name_and_only_that_one_is_changed(self):
        """As in the real editor: a block's name shows only in its own settings, after the block is selected."""
        name = 'ZHC Code main_code'
        for names, changed in ((['ZHC Code other', name], 'code-1'), ([name, name], None), (['ZHC Code other'], None)):
            with self.subTest(names=names):
                clock = Clock()
                frame = InstallFrame(clock, sections_at=0.0, section_count_after=1)
                blocks = [{'element_id': f'code-{n}', 'section_id': 'section-1'} for n in range(len(names))]
                selected = []

                def select(frame, element_id, *, section_id=None):
                    selected.append(element_id)
                    return {'locator': None, 'element_id': element_id, 'section_id': section_id, 'element_name': names[int(element_id[-1])]}
                stack, seen = self.seen_harness(clock, frame)
                with stack, patch.object(EvalLocator, 'evaluate_all', lambda self, script: blocks if 'element_id' in script else []), \
                     patch.object(pages_checkout, '_select_code_target', select):
                    if changed is None:
                        with self.assertRaisesRegex(runner.Stop, 'exact code block'):
                            runner.install_html(InstallPage(), html_step())
                        self.assertEqual(([], []), (seen['fill'], seen['save']))
                        continue
                    result = runner.install_html(InstallPage(), html_step())
                self.assertEqual(changed, selected[-1], 'the block that is changed is the one selected last')
                self.assertEqual((changed, 'section-1'), (result['element_id'], result['section_id']))
                self.assertEqual([html_step()['html']], [value for _, value in seen['fill']])
                self.assertEqual([0], seen['full_bleed'], 'the frame round the page goes before the save')

    def test_a_changed_block_holds_the_new_code_once_and_an_editor_with_more_is_never_saved(self):
        for left in ('', '<p>old</p>'):
            with self.subTest(left=left):
                clock = Clock()
                frame = InstallFrame(clock, blank_at=0.0)
                frame.code, frame.code_left = '<p>old</p>', left
                stack, seen = self.seen_harness(clock, frame)
                with stack:
                    if left:
                        with self.assertRaisesRegex(runner.Stop, 'nothing was saved'):
                            runner.install_html(InstallPage(), html_step())
                        self.assertEqual([], seen['save'])
                    else:
                        runner.install_html(InstallPage(), html_step())
                        self.assertEqual((html_step()['html'], 1), (frame.code, len(seen['save'])))

    def test_old_page_with_several_sections_and_no_named_target_still_stops(self):
        clock = Clock()
        frame = InstallFrame(clock, sections_at=3.0, section_count_after=3)
        with clocked(clock), patch.object(runner, 'builder', return_value=frame), \
             self.assertRaisesRegex(runner.Stop, 'multi-section'):
            runner.install_html(InstallPage(), html_step())
        self.assertEqual(3.0, clock.t)
        self.assertEqual(0, frame.read_before_ready)
        self.assertEqual([], frame.clicks)

    def test_a_thing_that_never_comes_ends_in_the_same_safe_stop_after_45_seconds(self):
        clock = Clock()
        frame = InstallFrame(clock)
        with clocked(clock), patch.object(runner, 'builder', return_value=frame), \
             self.assertRaisesRegex(runner.Stop, 'did not show Blank Section'):
            runner.install_html(InstallPage(), html_step())
        self.assertEqual(45.0, clock.t)
        self.assertEqual([], frame.reads, 'nothing was read from the page')
        self.assertEqual([], frame.clicks)


class WidthFrame:
    """One section and its settings; the switch and the width word move `late` seconds after the click."""

    def __init__(self, clock, late):
        self.clock, self.late, self.clicked_at = clock, late, None

    def locator(self, selector):
        moved = lambda: self.clicked_at is not None and self.clock.t >= self.clicked_at + self.late
        node = Mock()
        node.count.return_value = 1
        node.nth.return_value = node.filter.return_value = node.get_by_text.return_value = node
        node.bounding_box.return_value = {'width': 1000}
        node.inner_text.side_effect = lambda: 'Full'
        node.get_attribute.side_effect = lambda name: 'c-section fullSection'
        if selector == '.toggle-group':
            switch, handle = Mock(), Mock()
            switch.get_attribute.side_effect = lambda name: 'toggle-btn toggle-btn-end' if moved() else 'toggle-btn'
            handle.count.return_value = 1
            handle.click.side_effect = lambda **kw: setattr(self, 'clicked_at', self.clock.t)
            node.locator.side_effect = {'.toggle-btn': switch, '.toggle': handle}.get
        return node


class FullWidthTests(unittest.TestCase):
    def test_a_switch_that_moves_a_second_after_the_click_is_waited_for(self):
        clock = Clock()
        with clocked(clock):
            runner.full_width(WidthFrame(clock, 1.0))
        self.assertEqual(1.0, clock.t)

    def test_a_switch_that_never_moves_still_stops(self):
        clock = Clock()
        with clocked(clock), self.assertRaisesRegex(runner.Stop, 'Entire-width rows did not enable'):
            runner.full_width(WidthFrame(clock, 999.0))


class CssFrame:
    """One section with one code block, and the page's Custom CSS panel."""

    def __init__(self, css='', *, others=0, ids=('section-1', 'row-1', 'col-1')):
        self.code, self.code_left, self.clicks = css, '', []
        self.block = Mock()
        self.block.evaluate.return_value = {'ids': list(ids), 'others': others}

    def part(self, name):
        node = Mock()
        node.count.return_value = 1
        node.click.side_effect = lambda **kw: self.clicks.append(name)
        return node

    def locator(self, selector):
        return self.part(selector)

    def get_by_role(self, role, name=None, **kwargs):
        if role != 'dialog':
            return CodeEditor(self) if role == 'textbox' else self.part(name)
        modal = Mock()
        modal.filter.return_value = modal
        modal.get_by_role.side_effect = self.get_by_role
        return modal


class FullBleedTests(unittest.TestCase):
    RULE = '#section-1,#row-1,#col-1{padding:0!important}'

    def run_it(self, frame):
        with clocked(Clock()), patch.object(CodeEditor, 'count', lambda self: 1, create=True):
            runner.full_bleed(frame, frame.block)
        return frame

    def test_the_builders_own_padding_goes_and_the_owners_css_stays(self):
        self.assertEqual(self.RULE, self.run_it(CssFrame()).code)
        frame = self.run_it(CssFrame('.mine{color:red}\n'))
        self.assertEqual(('.mine{color:red}\n' + self.RULE, 'Save'), (frame.code, frame.clicks[-1]))
        frame.code = frame.code.replace('{padding:0', ' {\n    padding: 0').replace('}', '\n}')  # as the panel gives it back
        again = self.run_it(CssFrame(frame.code))
        self.assertEqual((frame.code, 'Cancel'), (again.code, again.clicks[-1]))

    def test_a_section_that_holds_more_than_code_keeps_its_spacing(self):
        frame = self.run_it(CssFrame(others=1))
        self.assertEqual(('', []), (frame.code, frame.clicks))

    def test_a_part_without_an_identity_stops_before_anything_is_written(self):
        frame = CssFrame(ids=('section-1', None, 'col-1'))
        with self.assertRaisesRegex(runner.Stop, 'nothing was saved'):
            self.run_it(frame)
        self.assertEqual([], frame.clicks)


class SavedWords:
    """The "Last saved" words: the old time stands till a save ends, then a later one (the real page shows minutes)."""

    OLD, NEW = "Last saved Dec 24, 11:27 PM", "Last saved Dec 24, 11:32 PM"

    def __init__(self, frame):
        self.frame = frame

    @property
    def first(self):
        return self

    def count(self):
        return int(self.frame.saved_before or self.frame.since() >= self.frame.ends)

    def inner_text(self):
        later = self.frame.since() >= self.frame.ends and not self.frame.words_unchanged
        return self.NEW if later else self.OLD


class SaveFrame:
    """The save button: its loading picture shows from `begins` to `ends` seconds after the click."""

    def __init__(self, clock, *, begins, ends, saved_before, words_unchanged=False):
        self.clock, self.begins, self.ends, self.saved_before, self.clicked_at = clock, begins, ends, saved_before, None
        self.words_unchanged = words_unchanged

    def since(self):
        return -1 if self.clicked_at is None else self.clock.t - self.clicked_at

    def locator(self, selector):
        save = Mock()
        save.count.return_value = 1
        save.click.side_effect = lambda **kw: setattr(self, 'clicked_at', self.clock.t)
        save.locator.return_value = CountLocator(lambda: int(self.begins <= self.since() < self.ends))
        return save

    def get_by_text(self, text):
        return SavedWords(self)


class SaveTests(unittest.TestCase):
    def test_a_second_save_is_not_taken_as_done_from_the_first_saves_words(self):
        for begins, saved_before in ((0.5, True), (0.0, False)):
            with self.subTest(saved_before=saved_before):
                clock = Clock()
                with clocked(clock):
                    runner.save_page(SaveFrame(clock, begins=begins, ends=4.0, saved_before=saved_before))
                self.assertEqual(4.0, clock.t)

    def test_a_save_that_never_ends_still_stops(self):
        clock = Clock()
        with clocked(clock), self.assertRaisesRegex(runner.Stop, 'never produced a completed-save'):
            runner.save_page(SaveFrame(clock, begins=0.5, ends=999.0, saved_before=True))

    def test_a_late_save_or_a_dead_click_is_not_taken_as_done_from_the_old_last_saved(self):
        for begins, ends in ((6.0, 10.0), (float('inf'), float('inf'))):
            with self.subTest(begins=begins):
                clock = Clock()
                with clocked(clock), self.assertRaisesRegex(runner.Stop, 'never produced a completed-save'):
                    runner.save_page(SaveFrame(clock, begins=begins, ends=ends, saved_before=True))
                self.assertEqual(5.0, clock.t)

    def test_a_quick_save_between_two_looks_is_accepted_only_when_the_last_saved_words_changed(self):
        clock = Clock()
        with clocked(clock):
            runner.save_page(SaveFrame(clock, begins=0.1, ends=0.2, saved_before=True))
        self.assertEqual(0.25, clock.t)
        clock = Clock()
        with clocked(clock), self.assertRaisesRegex(runner.Stop, 'never produced a completed-save'):
            runner.save_page(SaveFrame(clock, begins=0.1, ends=0.2, saved_before=True, words_unchanged=True))
        self.assertEqual(5.0, clock.t)


# ── seo: named waits ─────────────────────────────────────────────────────────
SEO_STEP = {'id': 'seo', 'action': 'seo', 'title': 'Evening class',
            'description': 'Outline your book in one evening.',
            'keywords': ['book class', 'evening class', 'outline'],
            'author': 'Example Company', 'canonical': 'https://www.example.com/solo',
            'canonical_host': 'www.example.com',
            'page_copy': 'book class evening class outline', 'author_source': 'fixture:founder',
            'keyword_source': 'fixture:keywords'}


def expected_metadata(step=SEO_STEP):
    return {'title': step['title'], 'description': step['description'],
            'keywords': ', '.join(step['keywords']), 'author': step['author'],
            'canonical': step['canonical'], 'language': 'en'}


class SeoLocator:
    def __init__(self, clock, key, available, page):
        self.clock, self.key, self._available, self.page = clock, key, available, page

    @property
    def first(self):
        return self

    @property
    def last(self):
        return self

    def available(self):
        return bool(self._available())

    def count(self):
        return 1 if self.available() else 0

    def is_visible(self):
        return self.available()

    def wait_for(self, **kwargs):
        _wait(self, self.clock, kwargs.get('timeout', 30000), str(self.key))

    def click(self, **kwargs):
        _wait(self, self.clock, kwargs.get('timeout', 30000), str(self.key))
        self.page.clicked.append(self.key)
        self.page.clicked_at[self.key] = self.clock.t
        if self.key == ('text', 'Language'):
            self.page.lang_open = True

    def fill(self, value):
        _wait(self, self.clock, 30000, str(self.key))
        self.page.filled[self.key] = value

    def inner_text(self):
        return ''

    def get_attribute(self, name):
        _wait(self, self.clock, 30000, str(self.key))
        return self.page.href

    def nth(self, index):
        return SeoLocator(self.clock, (self.key[0], index), lambda: self.page.seo_available((self.key[0], index)),
                          self.page)


class LangCollection:
    """The language control: before a choice one menu option shows; after choosing, the label and the menu item both do."""

    def __init__(self, clock, page, box=False):
        self.clock, self.page, self.box = clock, page, box

    @property
    def last(self):
        return self.nth(1)

    @property
    def first(self):
        return self.nth(0)

    def count(self):
        return 2 if self.page.lang_chosen and self.page.lang_open and not self.box else 1

    def is_visible(self):
        return self.page.lang_open and self.page.after_click('Language', 'lang_late') or self.page.lang_chosen

    def wait_for(self, **kwargs):
        if not (self.page.lang_open or self.page.lang_chosen):
            _wait(self, self.clock, kwargs.get('timeout', 30000), 'en - English')

    def nth(self, index):
        if index == 0:
            return SeoLocator(self.clock, ('choose-language',), lambda: self.page.lang_open or self.page.lang_chosen,
                              self.page)
        return SeoLocator(self.clock, ('confirm-language',), lambda: self.page.lang_chosen
                          and 'confirm-language' not in self.page.config.get('never', set()), self.page)

    def filter(self, *, has):
        assert has.__class__ is LangCollection and not has.box
        return LangCollection(self.clock, self.page, box=True)

    def click(self, **kwargs):
        # As on the real screen: an input lies over the word, so only the box around it takes the click.
        if not self.box or not self.page.lang_open or 'choose-language' in self.page.config.get('never', set()):
            _wait(SeoLocator(self.clock, ('choose-language',), lambda: False, self.page), self.clock, 30000, 'en - English')
        self.page.clicked.append('en - English')
        self.page.lang_chosen = True


class SeoAdd:
    def __init__(self, page):
        self.page = page

    def count(self):
        return 2 if self.page.after_click('Links & tags', 'adds_late') else 0

    def nth(self, index):
        return SeoLocator(self.page.clock, ('Add', index),
                          lambda: self.page.seo_available(('Add', index)), self.page)


class SeoModal:
    def __init__(self, page):
        self.page = page

    def get_by_role(self, role, **kwargs):
        key = ('modal-' + role, kwargs.get('name', ''))
        return SeoLocator(self.page.clock, key, lambda: self.page.seo_available(key), self.page)


class SeoFrame:
    def __init__(self, clock, page, config):
        self.clock, self.page, self.config = clock, page, config

    def get_by_text(self, text, exact=True):
        if text == 'en - English':
            return LangCollection(self.clock, self.page)
        key = ('text', text)
        return SeoLocator(self.clock, key, lambda: self.page.seo_available(key), self.page)

    def get_by_role(self, role, name=None, exact=True, **kwargs):
        if role == 'textbox':
            key = ('textbox', name)
            return SeoLocator(self.clock, key, lambda: self.page.seo_available(key), self.page)
        if role == 'button' and name == 'Add':
            return SeoAdd(self.page)
        if role == 'dialog' and name == 'UI Modal':
            return SeoModal(self.page)
        key = (role, name)
        return SeoLocator(self.clock, key, lambda: self.page.seo_available(key), self.page)

    def locator(self, selector):
        if selector.startswith('a[href'):
            return SeoLocator(self.clock, ('href',), lambda: self.page.seo_available(('href',)), self.page)
        if 'base-selection-label' in selector:
            return LangCollection(self.clock, self.page)
        if 'btn--save' in selector:
            return SeoLocator(self.clock, ('save-button',), lambda: True, self.page)
        return SeoLocator(self.clock, ('css', selector), lambda: False, self.page)


class SeoCheckPage:
    def __init__(self, clock, config):
        self.clock, self.config, self.closed = clock, config, False

    def goto(self, href, **kwargs):
        if self.config.get('load_never'):
            self.clock.t += kwargs.get('timeout', 45000) / 1000.0
            raise TimeoutError('load timeout SECRET-PAGE-TEXT')
        return SimpleNamespace(status=self.config.get('load_status', 200))

    def evaluate(self, script):
        return {**expected_metadata(self.config.get('step', SEO_STEP)), **self.config.get('metadata', {})}

    def close(self):
        self.closed = True


class SeoContext:
    def __init__(self, clock, config):
        self.clock, self.config, self.checks = clock, config, []

    def new_page(self):
        page = SeoCheckPage(self.clock, self.config)
        self.checks.append(page)
        return page


class SeoPage:
    def __init__(self, clock, config):
        self.url = BASE + 'page-builder/page-1'
        self.clock, self.config = clock, config
        self.clicked, self.filled, self.clicked_at = [], {}, {}
        self.href = 'https://www.example.com/preview/solo'
        self.context = SeoContext(clock, config)
        self.top_visible, self.lang_open, self.lang_chosen = config.get('top_visible', True), False, False

    def after_click(self, panel, late):
        """True once what the panel holds is drawn, config[late] seconds after the click that opened it."""
        return self.clock.t >= self.clicked_at.get(('text', panel), 0.0) + self.config.get(late, 0.0)

    def seo_available(self, key):
        if key in self.config.get('never', set()):
            return False
        if key == ('text', 'SEO & AI search optimization'):
            return self.top_visible
        if key[0] == 'text' and key[1] not in ('Content', 'Keywords', 'Author', 'Links & tags', 'Language', 'en - English'):
            return False  # the canonical text is not on the page: Add opens the dialog
        return True


def fake_save(frame):
    frame.config.setdefault('saves', []).append(frame.clock.t)
    if frame.config.get('save_never'):
        frame.clock.t += 45.0
        raise TimeoutError('save timeout SECRET-PAGE-TEXT')


class SeoTests(unittest.TestCase):
    def run_seo(self, clock, config, step=None):
        page = SeoPage(clock, config)
        frame = SeoFrame(clock, page, config)
        with clocked(clock), patch.object(runner, 'builder', return_value=frame), \
             patch.object(runner, 'save_page', side_effect=fake_save):
            try:
                result = runner.seo(page, step or SEO_STEP)
            except runner.Stop as exc:
                return page, frame, str(exc)
            return page, frame, result

    def test_every_wait_in_seo_has_a_name_and_runs_out_in_the_safe_stop_with_no_page_text(self):
        cases = {
            'save-before-seo': {'top_visible': False, 'save_never': True},
            'open-title-panel': {'never': {('text', 'Content'), ('textbox', 'Title')}},
            'fill-title': {'never': {('textbox', 'Title')}},
            'open-description-panel': {'never': {('text', 'Content'), ('textbox', 'Description')}},
            'fill-description': {'never': {('textbox', 'Description')}},
            'open-keywords-panel': {'never': {('text', 'Keywords'), ('textbox', 'Keywords')}},
            'fill-keywords': {'never': {('textbox', 'Keywords')}},
            'open-author-panel': {'never': {('text', 'Author'), ('textbox', 'Author')}},
            'fill-author': {'never': {('textbox', 'Author')}},
            'open-links-and-tags': {'never': {('text', 'Links & tags')}},
            'open-canonical-add': {'never': {('Add', 1)}},
            'fill-canonical': {'never': {('modal-textbox', 'https://example.com')}},
            'add-canonical': {'never': {('modal-button', 'Add')}},
            'open-language': {'never': {('text', 'Language')}},
            'choose-language': {'never': {'choose-language'}},
            'confirm-language': {'never': {'confirm-language'}},
            'save-seo': {'save_never': True},
            'preview-link': {'never': {('href',)}},
            'preview-load': {'load_never': True},
            'preview-metadata': {'metadata': {'title': 'Wrong title'}},
        }
        for name, config in cases.items():
            with self.subTest(wait=name):
                clock = Clock()
                page, frame, result = self.run_seo(clock, config)
                self.assertIsInstance(result, str, f'{name} should have stopped: {result}')
                self.assertEqual('Wait ' + name + ' did not finish', result)
                self.assertNotIn('SECRET-PAGE-TEXT', result)
                self.assertNotIn('Wrong title', result)
                self.assertTrue(page.context.checks[0].closed if page.context.checks else True)

    def test_the_last_comparison_of_all_six_preview_fields_stays(self):
        for field, wrong in (('title', 'Wrong'), ('description', 'Wrong'), ('keywords', 'Wrong'),
                             ('author', 'Wrong'), ('canonical', 'https://wrong.example/x'), ('language', 'fr')):
            with self.subTest(field=field):
                clock = Clock()
                page, frame, result = self.run_seo(clock, {'metadata': {field: wrong}})
                self.assertEqual('Wait preview-metadata did not finish', result)
                self.assertEqual(45.0, clock.t)

    def test_a_matching_preview_finishes_and_fills_all_fields(self):
        clock = Clock()
        page, frame, result = self.run_seo(clock, {})
        self.assertEqual({'status': 'SEO_RENDERED', 'canonical': SEO_STEP['canonical']}, result)
        self.assertEqual(SEO_STEP['title'], page.filled[('textbox', 'Title')])
        self.assertEqual(SEO_STEP['description'], page.filled[('textbox', 'Description')])
        self.assertEqual(', '.join(SEO_STEP['keywords']), page.filled[('textbox', 'Keywords')])
        self.assertEqual(SEO_STEP['author'], page.filled[('textbox', 'Author')])
        self.assertEqual(SEO_STEP['canonical'], page.filled[('modal-textbox', 'https://example.com')])
        self.assertTrue(page.context.checks[0].closed)
        self.assertEqual(1, len(page.context.checks))

    def test_what_a_click_opens_may_be_drawn_a_second_later(self):
        for late in ('adds_late', 'lang_late'):
            with self.subTest(late):
                clock = Clock()
                self.assertEqual('SEO_RENDERED', dict(self.run_seo(clock, {late: 1.0})[2])['status'])
                self.assertEqual(1.0, clock.t)

    def test_a_changed_canonical_part_or_language_list_still_stops(self):
        for late, words in (('adds_late', 'Canonical section changed'), ('lang_late', 'Language selector changed')):
            with self.subTest(late):
                self.assertIn(words, self.run_seo(Clock(), {late: 999.0})[2])

    def test_the_words_of_a_stop_are_kept_and_another_errors_text_never(self):
        for error, words in ((runner.Stop('Entire-width rows did not enable'), 'Entire-width rows did not enable'),
                             (RuntimeError('SECRET-PAGE-TEXT'), None)):
            with self.subTest(type(error).__name__), tempfile.TemporaryDirectory() as folder:
                page = SeoPage(Clock(), {})
                inputs = {'location_id': 'FIXTURE'}
                job = {'location_id': 'FIXTURE', 'location_name': 'Fixture Account', 'start_url': BASE + 'dashboard',
                       'steps': [SEO_STEP]}
                with patch.object(runner, 'assert_tenant'), patch.object(runner, 'seo', side_effect=error), \
                     patch.object(host, 'decide', return_value={'lane': 'playwright'}), \
                     patch.object(host, 'recovery', return_value={}), \
                     patch.object(host, 'compile_recipe', return_value=job), \
                     patch.object(host, 'validate_job', side_effect=lambda job, base: job):
                    told = host.run_recipe('pages.install_code', inputs, {}, folder, input_dir=folder, page=page)
                state = json.loads((Path(folder) / 'state.json').read_text())
                self.assertEqual(('NEEDS_BROWSER_RECOVERY', words), (told['status'], state.get('reason')))
                self.assertNotIn('SECRET-PAGE-TEXT', json.dumps([told, state]))
                self.assertIn(words or 'needs browser recovery', told['reason'])

    def test_a_step_that_stopped_is_never_counted_as_done_and_its_result_names_the_wait(self):
        clock = Clock()
        config = {'metadata': {'title': 'Wrong SECRET-PAGE-TEXT'}}
        page = SeoPage(clock, config)
        frame = SeoFrame(clock, page, config)
        job = {'location_id': 'FIXTURE', 'location_name': 'Fixture Account', 'start_url': BASE + 'dashboard',
               'steps': [SEO_STEP]}
        with tempfile.TemporaryDirectory() as folder:
            with clocked(clock), \
                 patch.object(runner, 'assert_tenant'), \
                 patch.object(runner, 'builder', return_value=frame), \
                 patch.object(runner, 'save_page', side_effect=fake_save), \
                 self.assertRaises(runner.Stop) as caught:
                runner._run_on_page(page, job, folder)
            state = json.loads((Path(folder) / 'state.json').read_text())
        self.assertIn('needs browser recovery', str(caught.exception))
        self.assertIn('wait preview-metadata did not finish', str(caught.exception))
        self.assertNotIn('SECRET-PAGE-TEXT', str(caught.exception))
        self.assertEqual('NEEDS_BROWSER_RECOVERY', state['status'])
        self.assertEqual(('seo', 'preview-metadata', 'Stop'),
                         (state['failed_step'], state['failed_wait'], state['error_type']))
        self.assertEqual('INTENT_RECORDED', state['current_step_status'])
        self.assertEqual([], state['results'])
        self.assertNotIn('SECRET-PAGE-TEXT', json.dumps(state))



class OpenPreviewTests(unittest.TestCase):
    """A host that opens only named addresses is asked once about a Preview link that does not load."""
    LINK = 'https://www.agency-links.example.com/preview/p1'

    def open(self, answer, ask=True):
        class Host(Clock):
            def sleep(self, seconds):
                super().sleep(seconds)
                if answer and asked.exists():
                    links.append(asked.read_text())
                    Path(str(asked) + '.answer').write_text(answer)
                    check.opened = answer == 'open'

        class Check:
            opened = False

            def goto(self, href, **kwargs):
                if not self.opened:
                    raise ConnectionError('SECRET-PAGE-TEXT')
                return SimpleNamespace(status=200)

        check, links, clock = Check(), [], Host()
        with tempfile.TemporaryDirectory() as folder, clocked(clock):
            asked = Path(folder) / 'link'
            with patch.dict(runner.os.environ, {'UFA_PREVIEW_ASK': str(asked)} if ask else {}):
                try:
                    return runner.open_preview(check, self.LINK), links, clock.t
                except Exception as exc:
                    return exc, links, clock.t
                finally:
                    self.assertFalse(asked.exists())

    def test_a_page_whose_funnel_has_a_domain_is_checked_at_the_shared_address_not_the_public_one(self):
        page = SimpleNamespace(url=BASE + 'page-builder/page-1')
        shared = 'https://link.convertandflow.com/preview/page-1?notrack=true'
        for links, public, expected in ((1, 0, 'https://www.example.com/preview/p1'), (0, 1, shared), (2, 0, None), (0, 0, None), (0, 2, None)):
            frame = SimpleNamespace(locator=lambda selector: SimpleNamespace(
                count=lambda: links if 'preview' in selector else public, get_attribute=lambda _: 'https://www.example.com/preview/p1'))
            with self.subTest(links=links, public=public), clocked(Clock()):
                if expected:
                    self.assertEqual(expected, runner.preview_link(frame, page))
                else:
                    self.assertRaises(runner.Stop, runner.preview_link, frame, page)

    def test_a_bot_check_on_the_accounts_own_address_sends_the_check_to_the_shared_one(self):
        asked = []
        def goto(status):
            def load(href, **_):
                asked.append(href)
                return SimpleNamespace(status=200 if 'link.convertandflow.com' in href else status)
            return SimpleNamespace(goto=load)
        self.assertEqual(200, runner.open_preview(goto(403), self.LINK + '?notrack=true').status)
        self.assertEqual([self.LINK + '?notrack=true', 'https://link.convertandflow.com/preview/p1?notrack=true'], asked)
        self.assertEqual(404, runner.open_preview(goto(404), self.LINK).status)
        self.assertEqual(3, len(asked), 'any other refusal stays')

    def test_an_opened_address_loads(self):
        response, links, _ = self.open('open')
        self.assertEqual((200, [self.LINK]), (response.status, links))

    def test_an_address_that_stays_closed_or_unanswered_stops_with_one_plain_sentence(self):
        for answer, most in (('closed', 1), (None, 121)):
            stopped, _, waited = self.open(answer)
            self.assertIsInstance(stopped, runner.PreviewNotOpened)
            self.assertIn('saved in Convert & Flow, not published, but was not checked', str(stopped))
            self.assertIn('www.agency-links.example.com', str(stopped))
            self.assertNotIn('SECRET-PAGE-TEXT', str(stopped))
            self.assertLess(waited, most)

    def test_with_no_host_to_ask_the_failure_is_the_browsers_own(self):
        self.assertIsInstance(self.open('open', ask=False)[0], ConnectionError)


if __name__ == '__main__':
    unittest.main()
