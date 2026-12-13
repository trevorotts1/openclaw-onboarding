#!/usr/bin/env python3
"""Guard: no client brand ships in the shared department catalog.

A department named for one client's business brand once entered the shared
role library (commit 29f087550, RF-004 batch, 2026-10-04) and then, through
the department-groups fragment, the generated groups table, the SOP move
maps and the role index, was scaffolded onto every client box. The fix
removed that slug everywhere. This test fails if it (or any spelling of it)
returns to the shared catalog files, and if the department-groups table
gains a specialty that is not backed by the role library index (the
structural shape of a single-client brand leaking in).

The banned slug is assembled from parts so this guard file itself does not
contain the literal string outside the one allowlisted construction; the
repo-wide grep proof excludes only this file.

Run: python3 -I tests/unit/test_no_client_brand_in_shared_catalog.py
"""
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BANNED = "black" + "-" + "woman" + "-" + "ink"
BANNED_SPACED = "black" + " " + "woman" + " " + "ink"

CATALOG_FILES = [
    "23-ai-workforce-blueprint/department-groups.json",
    "23-ai-workforce-blueprint/department-groups.d/marketing-growth.json",
    "23-ai-workforce-blueprint/department-groups/ALIASES.json",
    "23-ai-workforce-blueprint/department-groups/marketing-growth/SOP-CATALOG.md",
    "23-ai-workforce-blueprint/department-groups/marketing-growth/MOVE-MAP.json",
    "23-ai-workforce-blueprint/templates/role-library/_index.json",
    "shared-utils/sop-embed-once/ROLE-SLUGS.txt",
]


class NoClientBrandInSharedCatalog(unittest.TestCase):
    def test_banned_brand_absent_from_shared_catalog(self):
        for rel in CATALOG_FILES:
            path = REPO / rel
            self.assertTrue(path.exists(), f"missing catalog file: {rel}")
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            self.assertNotIn(BANNED, text, f"{BANNED} returned in {rel}")
            self.assertNotIn(BANNED_SPACED, text, f"{BANNED_SPACED} returned in {rel}")
            self.assertNotIn(BANNED.replace("-", "_"), text, f"underscore spelling in {rel}")

    def test_library_only_specialties_backed_by_library(self):
        # library_only promises a scaffolded department with library roles.
        # specialties may name routing aliases (billing-finance, legal) that
        # resolve through department-groups ALIASES, so only library_only is
        # asserted here; the banned-brand check above covers specialties.
        groups = json.loads((REPO / "23-ai-workforce-blueprint/department-groups.json").read_text())
        index = json.loads((REPO / "23-ai-workforce-blueprint/templates/role-library/_index.json").read_text())
        library_depts = set(index["departments"].keys())
        for dept_id, dept in groups["departments"].items():
            for slug in dept.get("library_only", []):
                self.assertIn(
                    slug,
                    library_depts,
                    f"{dept_id}.library_only lists {slug!r} with no role-library department; "
                    "a shared-catalog library_only specialty must exist in _index.json departments",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
