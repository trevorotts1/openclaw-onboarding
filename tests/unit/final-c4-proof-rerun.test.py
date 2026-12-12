#!/usr/bin/env python3
"""Final C4: F1 oversize classification follows core_files (P1) semantics.

Whole-file verdict unchanged (over still fails); CEO SOUL measured outside
its rule block; IDENTITY rows carry own-text size (outside the generated
role-card) so a 296K file reads as own text, not proof shrink-loss.
Run: python3 -I tests/unit/final-c4-proof-rerun.test.py
"""
from __future__ import annotations
import importlib.util
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "scripts" / "consolidation-proof.py"
_spec = importlib.util.spec_from_file_location("cp_c4f", str(TOOL))
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)

RULE = "<!-- CEO_ORCHESTRATOR_RULE_V1 -->" + "r" * 5000 + "<!-- END CEO_ORCHESTRATOR_RULE_V1 -->"


class TestMeasuredSize(unittest.TestCase):
    def test_ceo_soul_excludes_rule_block(self):
        text = "x" * 100 + RULE + "y" * 100
        self.assertEqual(cp.measured_size("main", "SOUL.md", text), 200)

    def test_head_soul_counts_whole_file(self):
        text = "x" * 100 + RULE
        self.assertEqual(cp.measured_size("dept-x", "SOUL.md", text), len(text))

    def test_identity_counts_whole_file(self):
        self.assertEqual(cp.measured_size("main", "IDENTITY.md", RULE), len(RULE))


class TestOwnTextSize(unittest.TestCase):
    def test_excludes_role_card_span(self):
        text = ("own " + cp.ROLE_CARD_BEGIN + "c" * 385 + cp.ROLE_CARD_END + " tail")
        self.assertEqual(cp.own_text_size(text), len("own  tail"))

    def test_no_span_is_whole_stripped_text(self):
        self.assertEqual(cp.own_text_size("  abc\n"), 3)


class TestOwnFileLengths(unittest.TestCase):
    def _cfg(self, ws):
        return {"agents": {"entries": {"main": {"workspace": str(ws)}}}}

    def test_ceo_soul_over_only_outside_rule(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "SOUL.md").write_text("x" * 2900 + RULE, encoding="utf-8")
            (ws / "IDENTITY.md").write_text("short", encoding="utf-8")
            rows = cp.own_file_lengths(self._cfg(ws), {})
        soul = [r for r in rows if r[1] == "SOUL.md"][0]
            # whole file 2900+5028 > 3000, measured 2900 <= 3000: no F1 over
        self.assertEqual(soul, ("main", "SOUL.md", 2900, 3000, None))
        self.assertLessEqual(soul[2], soul[3])

    def test_bloated_identity_still_over_with_own_text_classified(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            body = "PRESERVED shared copy " * 20000
            (ws / "IDENTITY.md").write_text(
                body + cp.ROLE_CARD_BEGIN + "card" + cp.ROLE_CARD_END,
                encoding="utf-8")
            rows = cp.own_file_lengths(self._cfg(ws), {})
        ident = [r for r in rows if r[1] == "IDENTITY.md"][0]
        self.assertGreater(ident[2], ident[3])
        self.assertEqual(ident[4], len(body.strip()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
