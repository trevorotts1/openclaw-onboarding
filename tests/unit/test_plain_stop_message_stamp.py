#!/usr/bin/env python3
"""WS21-e / G8: the fifth-grade rule is STAMPED into every box's AGENTS.md.

Fails on main: `shared-utils/agents-doctrine-blocks.sh` has five stampers and
none for PLAIN_STOP_MESSAGE_V1, so an AGENTS.md without the section still lacks
it after the aggregate `stamp_agents_doctrine_blocks`. Passes after: the section
appears exactly once, byte-identical to the repository AGENTS.md section
(one body, every carrier), additive and idempotent.

Offline only. HOME is a fresh temp dir for every bash subprocess.
"""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAMPER = ROOT / 'shared-utils/agents-doctrine-blocks.sh'
AGENTS = ROOT / 'AGENTS.md'
MARKER = '<!-- PLAIN_STOP_MESSAGE_V1 -->'
HEADING = '## PLAIN_STOP_MESSAGE_V1'
END_RULE = 'obeys the same four parts and limits.'


def _bash(script, *args, home):
    env = dict(os.environ)
    env['HOME'] = home
    env['GIT_TERMINAL_PROMPT'] = '0'
    return subprocess.run(['bash', '-c', script, 'bash', *args],
                          text=True, capture_output=True, env=env, check=False)


def _emit(home):
    return _bash('. "$1"; emit_plain_stop_message_block', str(STAMPER), home=home)


def section_region(text):
    """The section body: heading through its last rule line, wherever it sits."""
    start = text.index(HEADING)
    end = text.index(END_RULE, start) + len(END_RULE)
    return text[start:end]


def headings(text):
    return re.findall(r'^## PLAIN_STOP_MESSAGE_V1\b.*$', text, flags=re.M)


class PlainStopStampTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.home = self._home.name

    def tearDown(self):
        self._home.cleanup()

    def test_stamper_exists_and_marker_is_exported(self):
        p = _bash('. "$1"; printf "%s" "$PLAIN_STOP_MESSAGE_MARKER"',
                  str(STAMPER), home=self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, MARKER)

    def test_emitted_body_matches_the_repository_agents_md_section(self):
        """One body, every carrier: the emitter must not drift from AGENTS.md."""
        p = _emit(self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(HEADING + ' — the fifth-grade rule for every skill', p.stdout)
        self.assertIn('**What happened**', p.stdout)
        self.assertIn('**Why it matters**', p.stdout)
        self.assertIn('**Best next step:**', p.stdout)
        self.assertIn('**One or two other choices**', p.stdout)
        self.assertIn('shared-utils/plain_stop.py', p.stdout)
        self.assertEqual(section_region(AGENTS.read_text()), section_region(p.stdout),
                         'emitted block drifted from the AGENTS.md section')

    def test_aggregate_stamps_it_once_and_a_second_run_changes_nothing(self):
        """The G8 test: absent before, once after, byte-identical on re-run."""
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            owner = '# Owner authored\nThis line has no fifth-grade rule.\n'
            target.write_text(owner)
            script = '. "$1"; f="$2"; stamp_agents_doctrine_blocks "$f"; ' \
                     'stamp_agents_doctrine_blocks "$f"'
            p = _bash(script, str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            first = target.read_text()
            self.assertTrue(first.startswith(owner), 'owner bytes must be untouched')
            self.assertEqual(first.count(MARKER), 1, 'marker must appear once')
            self.assertEqual(len(headings(first)), 1, 'exactly one section heading')
            before = first
            p = _bash('. "$1"; stamp_agents_doctrine_blocks "$2"',
                      str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(target.read_text(), before,
                             'second run must change nothing')

    def test_heading_without_marker_is_not_restamped_h4(self):
        """H4: repo-shaped section (heading, no HTML marker) must be a no-op."""
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            src = '# CEO core\n\n' + AGENTS.read_text()
            # repo AGENTS.md carries the section heading with no marker line
            self.assertEqual(src.count(MARKER), 0)
            target.write_text(src)
            before = target.read_text()
            for _ in range(3):
                p = _bash('. "$1"; stamp_plain_stop_message "$2"',
                          str(STAMPER), str(target), home=self.home)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(target.read_text(), before,
                             'heading-present file must be byte-stable x3')
            self.assertEqual(len(headings(target.read_text())), 1)

    def test_triple_verbatim_blocks_collapse_to_one_h4(self):
        """H4 dedupe: three identical stamp blocks collapse to one, x3 stable."""
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            p = _emit(self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            target.write_text('# CEO core\n' + p.stdout * 3)
            self.assertEqual(len(headings(target.read_text())), 3)
            for _ in range(3):
                p = _bash('. "$1"; stamp_plain_stop_message "$2"',
                          str(STAMPER), str(target), home=self.home)
                self.assertEqual(p.returncode, 0, p.stderr)
            text = target.read_text()
            self.assertEqual(len(headings(text)), 1)
            self.assertEqual(text.count(MARKER), 1)
            before = text
            p = _bash('. "$1"; stamp_plain_stop_message "$2"',
                      str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(target.read_text(), before)

    def test_standalone_stamper_and_other_blocks_still_stamp(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            target.write_text('# Owner\n')
            p = _bash('. "$1"; stamp_plain_stop_message "$2"',
                      str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            text = target.read_text()
            self.assertEqual(text.count(MARKER), 1)
            self.assertEqual(text.count('<!-- FULL_CONTEXT_HANDOFF_V1 -->'), 0)
            p = _bash('. "$1"; stamp_agents_doctrine_blocks "$2"',
                      str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            text = target.read_text()
            for marker in ('<!-- FULL_CONTEXT_HANDOFF_V1 -->',
                           '<!-- REPORTING_CONTRACT_V1 -->',
                           '<!-- FULL_READ_GUARD_V1 -->',
                           '<!-- CC_OWNER_QUESTIONS_V1 -->',
                           '<!-- EVERY_AGENT_WORK_BLOCK_V1 -->',
                           MARKER):
                with self.subTest(marker=marker):
                    self.assertEqual(text.count(marker), 1)
            self.assertEqual(len(headings(text)), 1)


if __name__ == '__main__':
    unittest.main()
