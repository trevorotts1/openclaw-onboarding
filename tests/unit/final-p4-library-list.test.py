#!/usr/bin/env python3
"""FINAL P4: each head's "My library" names the box's real folders.

Row P4 (canary-fixes/FLEET-READY-REPO-FIXES-20261211.md line 95): the list
was the generic department-groups.json union, written only when missing,
so written heads never refreshed. Mac evidence: finance-legal listed
``accounting`` (real: ``billing``, ``legal-compliance``);
operations-delivery named 7 absent folders; marketing-growth named 4;
custom departments were named by no head.

Fix under test (core_agent_files.library/render_identity/head_files):
derive the list from the head folder's real child directories when the
folder exists on disk (shipped names first in table order, then the rest
sorted; ``00-director-of-*`` and ``identity-archive`` excluded), fall
back to the table union when no folder exists yet, and refresh the
existing IDENTITY span in place -- bytes outside the CORE-05 markers
stay identical. MEMORY.md indexes the same real list.

Prove line::

    python3 -I tests/unit/final-p4-library-list.test.py

Covers: before/after on a snapshot-shaped tree (absent folders listed
before, real folders after), stale head refresh with byte proof outside
the span, custom department folders named, missing-folder fallback, and
idempotence. No box writes: every case runs in a temp tree.
"""
from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MODULE = REPO / "23-ai-workforce-blueprint" / "scripts" / "core_agent_files.py"


def _load():
    spec = importlib.util.spec_from_file_location("core05_files", str(MODULE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


files = _load()
TABLE = files.department_table()["departments"]


def library_line(text):
    for line in text.splitlines():
        if line.startswith("My library:"):
            return line
    raise AssertionError("no My library line in:\n" + text)


class TempTree(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="p4f-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))

    def dept(self, dept_id, real_folders):
        dept_dir = self.root / dept_id
        dept_dir.mkdir(parents=True)
        for name in real_folders:
            (dept_dir / name).mkdir()
        return TABLE[dept_id], dept_dir


class TestRealFolders(TempTree):
    def test_finance_legal_before_after(self):
        dept, dept_dir = self.dept(
            "finance-legal", ["billing", "billing-finance", "legal", "legal-compliance"])
        (dept_dir / "00-director-of-finance-legal").mkdir()
        (dept_dir / "identity-archive").mkdir()
        name = files.head_display_name(dept["label"])

        before = library_line(files.render_identity(name, dept))
        self.assertIn("accounting", before)  # generic union, pre-fix shape

        after = library_line(files.render_identity(name, dept, dept_dir=dept_dir))
        self.assertNotIn("accounting", after)
        for real in ("billing", "billing-finance", "legal", "legal-compliance"):
            self.assertIn(real, after)
        self.assertNotIn("00-director-of-", after)
        self.assertNotIn("identity-archive", after)
        self.assertEqual(files.library(dept, dept_dir),
                         ["billing-finance", "legal", "billing", "legal-compliance"])

    def test_operations_absent_dropped_custom_named(self):
        dept, dept_dir = self.dept(
            "operations-delivery",
            ["scheduling-dispatch", "logistics-fulfillment", "coaching", "hr",
             "launch-operations", "operations", "general-task", "daily-briefing-dept"])
        line = library_line(files.render_identity("Head Of Operations & Delivery", dept, dept_dir=dept_dir))
        for absent in ("client-coaches", "course-creator", "showings", "closing-coordinator", "field-operations"):
            self.assertNotIn(absent, line)
        for real in ("scheduling-dispatch", "logistics-fulfillment", "coaching", "hr",
                     "launch-operations", "operations", "general-task", "daily-briefing-dept"):
            self.assertIn(real, line)

    def test_marketing_absent_dropped(self):
        dept, dept_dir = self.dept(
            "marketing-growth",
            ["marketing", "communications", "social-media", "paid-advertisement",
             "anthology", "black-woman-ink", "copywriting", "listings"])
        line = library_line(files.render_identity("Head Of Marketing & Growth", dept, dept_dir=dept_dir))
        for absent in ("community-management", "lead-generation", "open-house", "merchandising"):
            self.assertNotIn(absent, line)
        self.assertIn("anthology", line)

    def test_missing_folder_falls_back_to_table(self):
        dept = TABLE["finance-legal"]
        gone = self.root / "not-laid-yet"
        self.assertEqual(files.library(dept, gone), files.library(dept))
        self.assertIn("accounting", library_line(files.render_identity("H", dept, dept_dir=gone)))

    def test_custom_department_row_uses_real_folders(self):
        dept_dir = self.root / "daily-briefing-dept"
        (dept_dir / "briefings").mkdir(parents=True)
        (dept_dir / "digests").mkdir()
        custom = {"id": "daily-briefing-dept", "label": "Daily Briefing Dept",
                  "charter": "Client briefings.", "boundary": "Briefings only.",
                  "specialties": [], "industry": [], "library_only": [], "compatibility": []}
        card = files.render_identity("Head Of Daily Briefing", custom, dept_dir=dept_dir)
        line = library_line(card)
        self.assertIn("briefings", line)
        self.assertIn("digests", line)


class TestRefreshExistingHead(TempTree):
    def test_stale_head_refreshed_outside_span_byte_identical(self):
        dept, dept_dir = self.dept("finance-legal", ["billing", "legal", "legal-compliance"])
        name = files.head_display_name(dept["label"])
        identity = dept_dir / "IDENTITY.md"
        stale = (
            "# %s\n" % name
            + files.BLOCK % files.IDENTITY_BLOCK + "\n"
            + "I lead Finance & Legal for the company. I report to the CEO.\n"
            + "My library: billing-finance, legal, accounting.\n"
            + files.END % files.IDENTITY_BLOCK + "\n"
            + "\n## My own notes\nClient bytes the roll must never touch.\n"
        )
        identity.write_text(stale, encoding="utf-8")

        outcome = files.write_head_files(dept, dept_dir, name)
        self.assertEqual(outcome[str(identity)], "updated")

        after = identity.read_text(encoding="utf-8")
        line = library_line(after)
        self.assertNotIn("accounting", line)
        for real in ("billing", "legal", "legal-compliance"):
            self.assertIn(real, line)
        self.assertTrue(after.endswith("\n## My own notes\nClient bytes the roll must never touch.\n"))
        # Byte proof: everything before the marker span and after the END
        # marker is exactly the stale file's bytes outside the span.
        begin, end = files.BLOCK % files.IDENTITY_BLOCK, files.END % files.IDENTITY_BLOCK
        self.assertEqual(after[: after.index(begin)], stale[: stale.index(begin)])
        self.assertEqual(after[after.index(end):], stale[stale.index(end):])

    def test_second_run_idempotent_and_memory_index_real(self):
        dept, dept_dir = self.dept("marketing-growth", ["marketing", "anthology"])
        name = files.head_display_name(dept["label"])
        files.write_head_files(dept, dept_dir, name)
        first = {leaf: (dept_dir / leaf).read_bytes()
                 for leaf in ("IDENTITY.md", "SOUL.md", "MEMORY.md")}
        outcome = files.write_head_files(dept, dept_dir, name)
        self.assertEqual(sorted(outcome.values()), ["unchanged"] * 3)
        for leaf, data in first.items():
            self.assertEqual((dept_dir / leaf).read_bytes(), data, leaf)
        memory = (dept_dir / "MEMORY.md").read_text(encoding="utf-8")
        self.assertIn("- anthology/MEMORY.md", memory)
        self.assertNotIn("community-management", memory)


if __name__ == "__main__":
    unittest.main(verbosity=2)
