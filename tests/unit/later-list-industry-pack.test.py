#!/usr/bin/env python3
"""Order J4: the industry answer selecting an industry pack is on the "later" list, and is still not built.

Order J4 (status row J4, source P2#121, decision 784): "First run: the industry answer
never selects an industry pack; goes on the 'later' list". The audit found it was not
built AND not on the later list. This test pins both halves of the order:

  A. The repository carries a later list, and that list names this item with Trevor's
     words and the measured, still-open gap (main had no such file at all).
  B. The item genuinely is not built: the industry answer is never converted into an
     industryPack on main. If somebody builds it without removing the later-list entry,
     this test fails and the list is corrected in the same change. If somebody deletes
     the entry without building it, A fails.

It reads only files in this repository. It does not run the build, touch a box, or write
anything (no temp dirs; HOME is never used).
"""
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
LATER = REPO / "LATER.md"
ANSWERS = REPO / "23-ai-workforce-blueprint" / "scripts" / "answers_to_config.py"
RECORDER = REPO / "23-ai-workforce-blueprint" / "scripts" / "record-industry-pack.sh"
UPDATER = REPO / "23-ai-workforce-blueprint" / "scripts" / "update-interview-state.sh"


class LaterListIndustryPack(unittest.TestCase):
    def setUp(self):
        self.assertTrue(LATER.is_file(), f"{LATER} must exist (order J4 puts the item on it)")
        self.text = LATER.read_text(encoding="utf-8")

    # ---- A. the item is on the later list ----
    def test_a1_list_has_its_own_entry_for_the_item(self):
        self.assertRegex(self.text, r"(?m)^###\s+LATER-J4\b",
                         "LATER.md must carry a LATER-J4 entry for the industry pack order")

    def test_a2_entry_carries_the_order_ids_and_the_order_words(self):
        entry = self._entry("LATER-J4")
        for needle in ("J4", "P2#121", "industry pack", "later"):
            self.assertIn(needle, entry,
                          f"the LATER-J4 entry must name {needle!r} — it is the order, not a wish")

    def test_a3_entry_states_it_is_not_built_and_why(self):
        entry = self._entry("LATER-J4")
        self.assertRegex(entry, r"not built|deliberately not built",
                         "the entry must say the item is not built")
        self.assertRegex(entry, r"Trevor",
                         "the entry must say whose word it waits on")

    def test_a4_carried_over_dec6_items_are_not_lost(self):
        # The operator's control/LATER.md already holds these; the repo copy must not be thinner.
        for needle in ("text message", "587 server errors", "af-coverage.json",
                       "24-hour health number"):
            self.assertIn(needle, self.text,
                          f"the carried-over December 6 item {needle!r} must survive in LATER.md")

    # ---- B. the item is still not built ----
    def test_b1_answers_to_config_still_says_it_writes_no_pack(self):
        src = ANSWERS.read_text(encoding="utf-8", errors="replace")
        self.assertRegex(
            src, r"industry answer is never converted into a pack",
            "answers_to_config.py must still state that the industry answer is not turned "
            "into a pack; if it was built, remove LATER-J4 in the same change")

    def test_b2_nothing_passes_the_documented_pass_through(self):
        # record-industry-pack.sh --blob-file/--slug is the only recorder, reached through
        # update-interview-state.sh --industry-pack. No caller passes it on main.
        callers = []
        # Only the dirs a build or interview step can live in — a whole-repo walk costs ~45 s.
        for d in ("23-ai-workforce-blueprint/scripts", "shared-utils", "scripts", "core"):
            for py in (REPO / d).rglob("*.py"):
                try:
                    src = py.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if re.search(r"--industry-pack\b", src):
                    callers.append(py.relative_to(REPO).as_posix())
        self.assertEqual(
            [], callers,
            "something now passes --industry-pack; if the pack is built, remove LATER-J4 "
            f"and update this test. Callers found: {callers}")

    def test_b3_the_recorder_and_the_pass_through_both_still_exist(self):
        # The gap is the wiring, not missing tools: both tools are present on main.
        for f in (RECORDER, UPDATER):
            self.assertTrue(f.is_file(), f"{f} must exist — the later-list entry describes a gap in wiring")
        upd = UPDATER.read_text(encoding="utf-8", errors="replace")
        self.assertIn("--industry-pack", upd,
                      "update-interview-state.sh must still document the --industry-pack pass-through")

    def _entry(self, header):
        m = re.search(rf"(?ms)^###\s+{re.escape(header)}\b.*?(?=^###\s|\Z)", self.text)
        self.assertIsNotNone(m, f"no {header} entry")
        return m.group(0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
