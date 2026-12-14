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

EVERY assertion below runs the REAL selector module out of the REAL tree in its
own subprocess (isolation matters: loading canonical first leaves its scripts/
dir on sys.path, making department_groups importable to the embed and hiding a
missing loader there — Z16-D2). The canonical half is the control.
"""
from __future__ import annotations

import json
import os
import subprocess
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
MIRROR_EMBED_MAP = MIRROR_EMBED.parent.parent / "department-groups.json"
EMBED_HELPERS = EMBED.parent.parent / "helpers"

DEPARTMENTS = ["creative-media", "customer-success", "finance-legal",
               "general", "leadership-planning", "marketing-growth",
               "operations-delivery", "personal-assistance",
               "quality-reliability", "sales-partnerships",
               "technology-automation"]
IDENTITIES = DEPARTMENTS + ["general-task", "presentations", "graphics"]

_SNIPPET = r'''
import contextlib, importlib.util, io, json, sys
path = sys.argv[1]
from pathlib import Path as _P
_here = _P(path).parent
sys.path.insert(0, str(_here.parent / "helpers"))
sys.path.insert(0, str(_here))
spec = importlib.util.spec_from_file_location("z16_iso", path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
depts = sys.argv[2].split(",")
out = {
    "home_index": mod._dept_home_index(),
    "physical_home": mod._dept_physical_home(),
    "dept_tags": {d: mod._dept_tags(d) for d in sys.argv[3].split(",")},
    "union": {d: mod._dept_union_from_groups(d) for d in depts},
}
pool = getattr(mod, "pool_for", None)
if pool is not None:
    # pool_for returns an int rc and PRINTS its JSON; capturing stdout is the
    # only way to compare real pool facts. Feed every copy the one shared
    # persona-categories.json (the embed's own relative categories path does
    # not exist, so an unshared call would compare an empty pool).
    _cats = {}
    for _anc in _here.parents:
        _cand = _anc / "22-book-to-persona-coaching-leadership-system" / "persona-categories.json"
        if _cand.is_file():
            _cats = json.loads(_cand.read_text(encoding="utf-8"))
            break
    out["pool"] = {}
    for d in depts:
        _buf = io.StringIO()
        with contextlib.redirect_stdout(_buf):
            pool(d, categories_data=_cats)
        _parsed = json.loads(_buf.getvalue())
        out["pool"][d] = {"kind": _parsed["kind"], "tags": _parsed["tags"],
                          "count": _parsed["count"], "pool": _parsed["pool"]}
print(json.dumps(out, sort_keys=True))
'''


def load_isolated(path: Path) -> dict:
    """Run one selector copy in a fresh process; return its lookup answers."""
    r = subprocess.run(
        [sys.executable, "-I", "-B", "-c", _SNIPPET, str(path),
         ",".join(DEPARTMENTS), ",".join(IDENTITIES)],
        capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    if r.returncode != 0:
        raise AssertionError(f"isolated load of {path} failed:\n{r.stderr}")
    return json.loads(r.stdout.strip().splitlines()[-1])


class EmbedMapResolution(unittest.TestCase):
    def test_embed_map_ships_beside_the_selector(self):
        """The map the embedded loader resolves is the package's own copy."""
        self.assertTrue(EMBED.is_file(), f"embedded selector missing: {EMBED}")
        self.assertTrue(EMBED_MAP.is_file(),
                        "the presentation package ships no department-groups.json "
                        "at persona_service/resources/; the embedded selector cannot "
                        "resolve a department home index")

    def test_mirror_map_link_resolves_without_resolve(self):
        """Direct stat through the mirror path (no resolve): dangling link fails."""
        if not MIRROR_EMBED.exists():
            self.skipTest("mirror tree not present in this tree")
        self.assertTrue(os.path.exists(MIRROR_EMBED_MAP),
                        f"mirror map link is dangling: {MIRROR_EMBED_MAP}")

    def test_copies_agree_in_isolated_processes(self):
        """Same home index, PHYSICAL_HOME, tags, unions and pools from both copies.

        Covers all 11 department ids plus general-task; operations-delivery is
        the PHYSICAL_HOME case (general-task folder) that diverged 47 vs 76.
        """
        canon = load_isolated(CANONICAL)
        embed = load_isolated(EMBED)
        self.assertGreater(len(canon["home_index"]), 0,
                           "canonical selector resolved no map — control failed")
        for dept, fact in canon.get("pool", {}).items():
            self.assertIsInstance(fact, dict,
                                  f"pool[{dept}] is an rc int, not captured pool facts")
            self.assertIn("count", fact)
        for key in ("home_index", "physical_home", "dept_tags", "union", "pool"):
            if key in canon:
                self.assertEqual(embed.get(key), canon[key],
                                 f"{key} differs between canonical and embed")

    def test_all_tracked_copies_resolve_a_map(self):
        """Canonical, the package embed and the creative-media mirror all find one."""
        for path in (CANONICAL, EMBED, MIRROR_EMBED):
            if not path.exists():
                self.skipTest(f"{path} not present in this tree")
            got = load_isolated(path)
            self.assertGreater(len(got["home_index"]), 0,
                               f"{path} resolved no department-groups.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
