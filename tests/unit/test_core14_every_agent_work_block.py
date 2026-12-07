#!/usr/bin/env python3
"""CORE-14: one shared work block for every agent (plan 6, 7, 8.2, 8.1, 11).

Fails before the change: AGENTS.md carries no block and the shared stamper has
no emitter. Passes after. The block must be

  * present exactly ONCE in AGENTS.md and byte-identical to the canonical
    emitter (a drifted copy fails, the same way the CEO policy carriers are
    locked in JEV D28 — one body, every carrier),
  * stamped additively and idempotently by the shared helper, including through
    the aggregate `stamp_agents_doctrine_blocks` so every agent gets it,
  * under 1,800 characters,
  * carrying the five task steps, the three subagent lines, the four-line
    report, "only the CEO talks to the owner", and "no department for it:
    General".

Offline only. HOME is a fresh temp dir for every bash subprocess. No network.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAMPER = ROOT / 'shared-utils/agents-doctrine-blocks.sh'
AGENTS = ROOT / 'AGENTS.md'
MARKER = '<!-- EVERY_AGENT_WORK_BLOCK_V1 -->'
END_MARKER = '<!-- END EVERY_AGENT_WORK_BLOCK_V1 -->'
LIMIT = 1800

# One phrase per required element. Separate assertions so a partial revert
# names the missing element instead of just "block differs".
REQUIRED = (
    'Read the task card',                                  # task step 1
    "Open that specialty's folder",                        # task step 2
    'one subagent per piece',                              # task step 3
    'Check the result against the same SOP',               # task step 4
    'four-line report',                                    # task step 5
    'Up to five at once',                                  # subagent line 2
    'do not poll',                                         # subagent line 2
    'A subagent cannot message anyone',                    # subagent line 3
    'only the CEO talks to the owner',                     # subagent line 3 / req 9
    'TASK_COMPLETE:',                                      # report line 1
    'WHERE:',                                              # report line 2
    'NEEDS OWNER:',                                        # report line 3
    'NEXT:',                                               # report line 4
    'No department for it: General',                       # requirement 11
)


def _bash(script, *args, home):
    """Run a bash snippet with a fresh HOME (never the operator's)."""
    env = dict(os.environ)
    env['HOME'] = home
    env['GIT_TERMINAL_PROMPT'] = '0'
    return subprocess.run(['bash', '-c', script, 'bash', *args],
                          text=True, capture_output=True, env=env, check=False)


def _emit(home):
    p = _bash('. "$1"; emit_every_agent_work_block', str(STAMPER), home=home)
    return p


def block_region(text):
    """Bytes between the markers, both markers included."""
    start = text.index(MARKER)
    end = text.index(END_MARKER) + len(END_MARKER)
    return text[start:end]


class C14BlockTests(unittest.TestCase):
    def setUp(self):
        self._home = tempfile.TemporaryDirectory()
        self.home = self._home.name

    def tearDown(self):
        self._home.cleanup()

    def test_block_present_exactly_once_in_agents_md(self):
        text = AGENTS.read_text()
        self.assertEqual(text.count(MARKER), 1, 'marker must appear once')
        self.assertEqual(text.count(END_MARKER), 1, 'end marker must appear once')

    def test_agents_md_block_is_byte_identical_to_canonical_emitter(self):
        p = _emit(self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(MARKER, p.stdout)
        self.assertEqual(block_region(AGENTS.read_text()), block_region(p.stdout),
                         'AGENTS.md block drifted from the canonical emitter')

    def test_block_is_under_1800_characters(self):
        p = _emit(self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        block = block_region(p.stdout)
        self.assertLess(len(block), LIMIT, f'block is {len(block)} chars, limit {LIMIT}')

    def test_block_carries_every_required_element(self):
        p = _emit(self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        block = block_region(p.stdout)
        for phrase in REQUIRED:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, block)

    def test_marker_is_exported_for_callers(self):
        p = _bash('. "$1"; printf "%s" "$EVERY_AGENT_WORK_BLOCK_MARKER"',
                  str(STAMPER), home=self.home)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, MARKER)

    def test_stamper_is_additive_idempotent_and_owner_safe(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            owner = '# Owner authored\nKeep my bytes.\n'
            target.write_text(owner)
            script = '. "$1"; f="$2"; stamp_every_agent_work_block "$f"; ' \
                     'stamp_every_agent_work_block "$f"'
            p = _bash(script, str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            text = target.read_text()
            self.assertTrue(text.startswith(owner), 'owner bytes must be untouched')
            self.assertEqual(text.count(MARKER), 1, 'second stamp must be a no-op')
            self.assertEqual(block_region(text), block_region(_emit(self.home).stdout))

    def test_aggregate_stamps_the_block_for_every_agent(self):
        """The aggregate is the "all blocks" door: it must carry this one too."""
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'AGENTS.md'
            owner = '# Owner authored\n'
            target.write_text(owner)
            p = _bash('. "$1"; stamp_agents_doctrine_blocks "$2"',
                      str(STAMPER), str(target), home=self.home)
            self.assertEqual(p.returncode, 0, p.stderr)
            text = target.read_text()
            self.assertTrue(text.startswith(owner))
            self.assertEqual(text.count(MARKER), 1)
            self.assertEqual(text.count('<!-- FULL_CONTEXT_HANDOFF_V1 -->'), 1)
            self.assertEqual(text.count('<!-- REPORTING_CONTRACT_V1 -->'), 1)

    def test_nothing_shrank_next_to_the_new_block(self):
        """E9's and the CEO-policy doctrine in AGENTS.md stay present."""
        text = AGENTS.read_text()
        for kept in ('<!-- CEO_EXECUTION_POLICY_V4_3 -->',
                     '<!-- END CEO_EXECUTION_POLICY_V4_3 -->',
                     'PLAIN_STOP_MESSAGE_V1',
                     '<!-- CC_OWNER_QUESTIONS_V1 -->'):
            with self.subTest(kept=kept):
                self.assertIn(kept, text)

    def test_fleet_standards_stamps_the_block_on_a_live_box(self):
        """The repo-root AGENTS.md is never copied to a box; this stanza is the
        only vehicle that puts the block on an existing box."""
        src = (ROOT / 'scripts/apply-fleet-standards.sh').read_text()
        self.assertIn('stamp_every_agent_work_block "$AGENTS_FILE"', src)
        subprocess.run(['bash', '-n', str(ROOT / 'scripts/apply-fleet-standards.sh')],
                       check=True)


if __name__ == '__main__':
    unittest.main()
