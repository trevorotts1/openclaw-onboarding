#!/usr/bin/env python3
"""test_wfc_zero_loss_generated_block.py - a restamped block needs no git (F07).

The Skill 86 restamp added one row to the generated block at the end of the
last SOP section of one role file. sop_zero_loss.py must prove that this lost
nothing in an unpacked archive too, where there is no git history to read
(tests/unit/wfc-guard-mutations.test.sh runs it exactly there), and must still
refuse every real loss.

Every verdict is the real gate's, on a copy of this checkout without .git. A
case that edits the role file also lists the new bytes in the copy's SOP-CHANGES.d,
so the BYTES check is satisfied and only the section check can refuse the edit.

Run: python3 -B 23-ai-workforce-blueprint/scripts/test_wfc_zero_loss_generated_block.py
Python 3 standard library only. No network, no git history.
"""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
BASELINE = "23-ai-workforce-blueprint/department-groups/_baseline"
SCOPES = ("23-ai-workforce-blueprint", "universal-sops", "42-personal-assistant-library",
          "22-book-to-persona-coaching-leadership-system/personas")
LIBRARY_FILE = ("23-ai-workforce-blueprint/templates/role-library/paid-advertisement/"
                "facebook-instagram-ad-run-producer.md")
ROLE = "23-ai-workforce-blueprint/department-groups/marketing-growth/" + LIBRARY_FILE
SOP = "### SOP 9.5 "
OLD_ROW = "| **48** "
BLOCK_END = "<!-- END SKILLS_YOU_OPERATE_V1 -->"


def frozen_record():
    with gzip.open(os.path.join(ROOT, BASELINE, "SOP-INVENTORY-BEFORE.jsonl.gz"), "rt",
                   encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec["repository"] == "onboarding" and rec["path"] == LIBRARY_FILE:
                return rec
    raise AssertionError("no BEFORE record for " + LIBRARY_FILE)


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class GeneratedBlockWithoutGit(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = os.path.realpath(tempfile.mkdtemp(prefix="wfc-zero-loss-block-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.copy = os.path.join(cls.tmp, "tree")
        for scope in SCOPES:
            parent = os.path.join(cls.copy, os.path.dirname(scope))
            os.makedirs(parent, exist_ok=True)
            subprocess.run(["cp", "-a", os.path.join(ROOT, scope), parent], check=True)
        cls.role = os.path.join(cls.copy, ROLE)
        with open(cls.role, encoding="utf-8", newline="") as fh:
            cls.now = fh.read()
        cls.rec = frozen_record()

        # The BEFORE text: today's file with only the old row left in the block.
        head, block = cls.now.split("<!-- SKILLS_YOU_OPERATE_V1 -->")
        cls.before = head + "<!-- SKILLS_YOU_OPERATE_V1 -->" + "".join(
            line for line in block.splitlines(True)
            if not line.startswith("| **") or line.startswith(OLD_ROW))
        cls.old_row = next(line for line in block.splitlines(True) if line.startswith(OLD_ROW))

    def gate(self, text=None, extra=()):
        """(exit code, LOSS lines, whole output) of the real gate on the copy."""
        fragment = os.path.join(self.copy, BASELINE, "SOP-CHANGES.d", "zz-test.csv")
        try:
            if text is not None:
                with open(self.role, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                with open(fragment, "w", encoding="utf-8") as fh:
                    fh.write("key,path,old_sha256,new_sha256,ledger_row,reason\n"
                             "onboarding:%s,%s,%s,%s,TEST,listed bytes\n"
                             % (ROLE, ROLE, self.rec["sha256"], sha(text)))
            proc = subprocess.run(
                [sys.executable, "-I", "-B",
                 os.path.join(self.copy, "23-ai-workforce-blueprint/scripts/sop_zero_loss.py"),
                 "--repo-root", self.copy] + list(extra),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                # A checkout around the temp folder must not lend its history.
                env=dict(os.environ, GIT_CEILING_DIRECTORIES=self.tmp))
        finally:
            if text is not None:
                with open(self.role, "w", encoding="utf-8", newline="") as fh:
                    fh.write(self.now)
                if os.path.exists(fragment):
                    os.unlink(fragment)
        losses = [line for line in proc.stdout.splitlines() if line.startswith("LOSS ")]
        return proc.returncode, losses, proc.stdout

    def assert_kept(self, text=None):
        rc, losses, out = self.gate(text)
        self.assertEqual((rc, losses), (0, []), out)
        self.assertIn(" losses=0", out)
        self.assertIn("generated-block-only section(s) matched", out)

    def assert_section_lost(self, text):
        self.assertNotEqual(text, self.now, "the edit was not applied")
        rc, losses, out = self.gate(text)
        self.assertEqual((rc, len(losses)), (1, 1), out)
        self.assertTrue(losses[0].startswith("LOSS SECTION onboarding:" + ROLE), out)
        self.assertIn(SOP, losses[0])

    def with_rows(self, above, below):
        row = "| **%d** example-skill | \"do it\" | `x` | - |\n"
        return self.before.replace(self.old_row, "".join(
            [row % n for n in above] + [self.old_row] + [row % n for n in below]))

    def test_copy_has_no_git(self):
        self.assertFalse(os.path.exists(os.path.join(self.copy, ".git")))

    def test_before_text_is_the_frozen_file(self):
        self.assertEqual(sha(self.before), self.rec["sha256"])

    def test_todays_tree_passes(self):
        self.assert_kept()

    def test_one_added_row_passes(self):
        self.assert_kept(self.with_rows([], [90]))

    def test_two_added_rows_around_the_old_one_pass(self):
        self.assert_kept(self.with_rows([10], [90]))

    def test_three_added_rows_are_refused(self):
        self.assert_section_lost(self.with_rows([10], [90, 91]))

    def test_changed_prose_character_is_refused(self):
        self.assert_section_lost(self.now.replace("a self-graded card is a broken gate",
                                                  "a self-graded card is a broken gale"))

    def test_removed_prose_line_is_refused(self):
        self.assert_section_lost("".join(
            line for line in self.now.splitlines(True)
            if not line.startswith("5. **Hand off to the only ad path there is:**")))

    def test_removed_old_row_is_refused(self):
        self.assert_section_lost(self.now.replace(self.old_row, ""))

    def test_changed_old_row_is_refused(self):
        self.assert_section_lost(self.now.replace(
            self.old_row, self.old_row.replace("Facebook ads", "Facebook ad")))

    def test_row_added_outside_the_block_is_refused(self):
        self.assert_section_lost(self.now.replace(BLOCK_END + "\n", BLOCK_END + "\n| a row |\n"))

    def test_missing_proof_is_refused(self):
        # No helper file is used: the frozen baseline is the whole proof.
        rc, losses, out = self.gate(extra=["--baseline", os.path.join(self.tmp, "absent")])
        self.assertEqual(rc, 1, out)
        self.assertTrue(losses and losses[0].startswith("LOSS BASELINE"), out)


if __name__ == "__main__":
    unittest.main()
