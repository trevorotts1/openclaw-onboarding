#!/usr/bin/env python3
"""Z16: the packaged selector resolves the same parent map as the canonical one.

Run: python3 -I -B tests/unit/persona-selector-embed-map.test.py

The defect (CC job 150842655727, 2026-12-13): persona-selector-v2.py loads
department-groups.json from "one folder up from scripts/". The canonical copy
sits in 23-ai-workforce-blueprint/scripts/ and finds it. The SAME bytes also
ship embedded under the presentation package, where that folder is
<resources>/ and has never carried the map — so the packaged copy answered an
empty department home index and every department id fell to the generic pool
while the canonical copy answered 103. Byte-identical copies, different
coaching pools.

EVERY assertion below runs the REAL selector module out of the REAL tree. The
"canonical" half is the control: if both halves return the same index this
test could pass on a broken tree, so each half is also required to be
non-empty.
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
S23 = ROOT / "23-ai-workforce-blueprint"
CANONICAL = S23 / "scripts" / "persona-selector-v2.py"
EMBED = (S23 / "templates" / "role-library" / "presentations" / "scripts"
         / "presentation_job" / "persona_service" / "resources" / "scripts"
         / "persona-selector-v2.py")
MIRROR_EMBED = (S23 / "department-groups" / "creative-media"
                / str(S23.relative_to(ROOT)) / "templates" / "role-library"
                / "presentations" / "scripts" / "presentation_job"
                / "persona_service" / "resources" / "scripts"
                / "persona-selector-v2.py")
EMBED_MAP = EMBED.parent.parent / "department-groups.json"
EMBED_HELPERS = EMBED.parent.parent / "helpers"


def load(path: Path):
    """Import a selector by path, with its package's helpers importable."""
    sys.path.insert(0, str(path.parent.parent / "helpers"))
    sys.path.insert(0, str(path.parent))
    try:
        spec = importlib.util.spec_from_file_location(f"z16_{path.stem}_{abs(hash(path))}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.pop(0)
        sys.path.pop(0)


class EmbedMapResolution(unittest.TestCase):
    def test_embed_map_ships_beside_the_selector(self):
        """The map the embedded loader resolves is the package's own copy."""
        self.assertTrue(EMBED.is_file(), f"embedded selector missing: {EMBED}")
        self.assertTrue(EMBED_MAP.is_file(),
                        "the presentation package ships no department-groups.json "
                        "at persona_service/resources/; the embedded selector cannot "
                        "resolve a department home index")

    def test_embed_resolves_the_same_parent_map_as_canonical(self):
        canon = load(CANONICAL)
        embed = load(EMBED)
        want = canon._dept_home_index()
        got = embed._dept_home_index()
        self.assertGreater(len(want), 0, "canonical selector resolved no map — control failed")
        self.assertEqual(got, want,
                         "the embedded selector resolves a different department home "
                         "index than the canonical copy")

    def test_department_lookups_agree(self):
        """The behaviour the card names: same coaching choice from both copies."""
        canon = load(CANONICAL)
        embed = load(EMBED)
        for identity in ("creative-media", "presentations", "graphics",
                         "general-task", "marketing-growth"):
            self.assertEqual(embed._dept_tags(identity), canon._dept_tags(identity),
                             f"_dept_tags({identity!r}) differs between the copies")
        for dept in ("creative-media", "operations-delivery", "marketing-growth"):
            self.assertEqual(embed._dept_union_from_groups(dept),
                             canon._dept_union_from_groups(dept),
                             f"_dept_union_from_groups({dept!r}) differs between the copies")

    def test_all_tracked_copies_resolve_a_map(self):
        """Canonical, the package embed and the creative-media mirror all find one."""
        for path in (CANONICAL, EMBED, MIRROR_EMBED):
            if not path.exists():
                self.skipTest(f"{path} not present in this tree")
            mod = load(path)
            self.assertGreater(len(mod._dept_home_index()), 0,
                               f"{path} resolved no department-groups.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
