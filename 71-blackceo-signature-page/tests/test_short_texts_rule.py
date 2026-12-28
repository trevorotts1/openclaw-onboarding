#!/usr/bin/env python3
"""XN002: Skill 71's own copy review reads the short texts rule on a box without Skill 86's desk.

One rule file under references (references/short-texts-rule.md) serves both paths: the copy
stage's reads in references/stage-contract.json give it to Skill 71's own writer and reviewer,
and the Skill 86 writing desk reads the same one file. The copy reviewer reads the short texts
from copy/copy-manifest.json, and the review brief carries them.
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
RULE = ROOT / "references" / "short-texts-rule.md"
DESK = REPO / "86-ultimate-funnel-ai" / "ufa" / "adapters" / "skill71" / "desk.py"
SCRIPTS = ROOT / "scripts"


def flat(text):
    return " ".join(str(text).split())


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ShortTextsRule(unittest.TestCase):
    def test_the_rule_is_one_file_under_references(self):
        self.assertTrue(RULE.is_file(), f"missing {RULE}")
        rule = flat(RULE.read_text(encoding="utf-8"))
        for words in ("Every short text", "'Missed it; recording yours.'", "No word is left out to save room",
                      "finished_words", "makes it 5 at most and the verdict fail", "only short",
                      "copy/copy-manifest.json"):
            self.assertIn(words, rule)

    def test_the_copy_stage_reads_the_rule_and_the_copy_manifest(self):
        contract = json.loads((ROOT / "references" / "stage-contract.json").read_text(encoding="utf-8"))
        reads = contract["stages"]["copy"].get("reads", [])
        named = {one.split()[0] for one in reads if isinstance(one, str) and one.strip()}
        self.assertIn("references/short-texts-rule.md", named)
        self.assertIn("copy/copy-manifest.json", named)

    @unittest.skipUnless(DESK.is_file(), "Skill 86 is not in this tree")
    def test_the_writing_desk_reads_the_same_one_file(self):
        sys.path.insert(0, str(REPO / "86-ultimate-funnel-ai"))
        try:
            from ufa.adapters.skill71 import desk
        finally:
            sys.path.remove(str(REPO / "86-ultimate-funnel-ai"))
        rule = flat(RULE.read_text(encoding="utf-8"))
        for sales in (True, False):
            told = flat(desk.Desk.finished(sales))
            self.assertIn(rule, told, "the desk tells the writer and the reviewer the one rule file word for word")
        self.assertIn("'No form; opens the checkout page.'", desk.Desk.finished(True))
        self.assertNotIn("checkout", desk.Desk.finished(False))
        self.assertNotIn("Missed it; recording yours.", DESK.read_text(encoding="utf-8"),
                         "the short texts rule has one copy, in the references file")

    def test_the_copy_reviewer_reads_the_short_texts_from_the_copy_manifest(self):
        sys.path.insert(0, str(SCRIPTS))
        try:
            swarm_runner = load("swarm_runner_short_texts", SCRIPTS / "swarm_runner.py")
        finally:
            sys.path.remove(str(SCRIPTS))
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            (run / "copy").mkdir()
            (run / "copy" / "copy-manifest.json").write_text(json.dumps({
                "ctas": [{"section": "1", "label": "Claim my week"}],
                "copy": {"1": {"eyebrow": "A live class", "headline": "Own your week.",
                               "support": ["A long text. " * 6]}},
                "parts": {"footer": {"name": "Walk Bakery"}}}), encoding="utf-8")
            (run / "copy" / "internal-manuscript.md").write_text(
                "## Section 1: Hero\n\n**[CTA BUTTON: Claim my week]**\n[CTA MICROCOPY: The workbook is yours.]\n",
                encoding="utf-8")
            runner = swarm_runner.Runner(run, swarm_runner.DEFAULT_CONTRACT, {}, {}, "generic-shell",
                                         "custom-worker", stages=["copy"])
            brief = runner.render_brief(runner.nodes["copy:review:stage"])[0].read_text(encoding="utf-8")
        for line in ("- section 1, button: Claim my week", "- section 1, line under the button: The workbook is yours.",
                     "- section 1, eyebrow: A live class",
                     "- section 1, headline: Own your week.", "- end of the page, footer, name: Walk Bakery"):
            self.assertIn(line, brief)
        self.assertNotIn("A long text.", brief, "a long text is not a short text")
        self.assertIn("references/short-texts-rule.md", brief)

    def test_the_manifest_reassurance_line_is_also_a_short_text(self):
        sys.path.insert(0, str(SCRIPTS))
        try:
            swarm_runner = load("swarm_runner_short_texts_reassurance", SCRIPTS / "swarm_runner.py")
        finally:
            sys.path.remove(str(SCRIPTS))
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            (run / "copy").mkdir()
            (run / "copy" / "copy-manifest.json").write_text(json.dumps({
                "ctas": [{"section": "2", "label": "Save my place", "reassurance": "The workbook is yours."}],
                "copy": {}}), encoding="utf-8")
            lines = swarm_runner.short_texts_from_manifest(run)
        self.assertIn("- section 2, button: Save my place", lines)
        self.assertIn("- section 2, line under the button: The workbook is yours.", lines)


if __name__ == "__main__":
    unittest.main(verbosity=2)
